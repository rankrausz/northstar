from __future__ import annotations

import io
import json
import multiprocessing
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from northstar.admission import record_agent_admission
from northstar.cli import main
from northstar.core import (
    NORTHSTAR_HOOK_GROUPS,
    initialize,
    repository_lock,
    set_northstar_enabled,
)
from northstar.hooks import handle_hook
from northstar.tasks import (
    ADMISSION_ADMITTED,
    COMPLETED_TASKS_RELATIVE_PATH,
    LIFECYCLE_LIGHTWEIGHT,
    NorthstarError,
    load_active_task,
    load_lightweight_tasks,
    load_task,
    open_decision,
    record_intent,
    render_decision_packet,
    resolve_decision,
    task_path,
)


def _run_prompt_hook_in_process(root, started, results) -> None:
    payload = json.dumps(
        {
            "session_id": "racing-session",
            "cwd": str(root),
            "hook_event_name": "UserPromptSubmit",
            "turn_id": "turn-race",
            "prompt": "Implement racing feature",
        }
    ).encode("utf-8")
    started.put(True)
    results.put(handle_hook("UserPromptSubmit", payload))


class HookTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.git("init", "--quiet")
        self.git("config", "user.email", "northstar@example.test")
        self.git("config", "user.name", "Northstar Tests")
        (self.root / "README.md").write_text("fixture\n", encoding="utf-8")
        self.git("add", "README.md")
        self.git("commit", "--quiet", "-m", "Initial commit")
        with mock.patch("northstar.core._verify_codex"):
            initialize(self.root)
        self.git("add", ".codex/hooks.json", ".northstar/config.json")
        self.git("commit", "--quiet", "-m", "Initialize Northstar")

    def git(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *arguments],
            cwd=self.root,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
        )

    def payload(self, event: str, **fields: object) -> bytes:
        data: dict[str, object] = {
            "session_id": "session-1",
            "cwd": str(self.root),
            "hook_event_name": event,
        }
        data.update(fields)
        return json.dumps(data).encode("utf-8")

    def run_hook_cli(
        self, event: str, payload: bytes
    ) -> tuple[int, dict[str, object], str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        stdin = io.TextIOWrapper(io.BytesIO(payload), encoding="utf-8")
        with (
            mock.patch("northstar.cli.sys.stdin", stdin),
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            exit_code = main(["hook", event])
        lines = stdout.getvalue().splitlines()
        self.assertEqual(len(lines), 1, stdout.getvalue())
        output = json.loads(lines[0])
        self.assertIsInstance(output, dict)
        return exit_code, output, stderr.getvalue()

    @staticmethod
    def intent() -> dict[str, object]:
        return {
            "goal": "Implement recurring bookings",
            "explicit_constraints": ["Preserve cancellation behavior"],
            "explicit_non_goals": [],
            "unresolved_product_uncertainty": [],
        }

    @staticmethod
    def decision_packet() -> dict[str, object]:
        return {
            "decision": "Should cancellation affect one occurrence or the series?",
            "why_it_matters": "The choice changes visible product behavior.",
            "options": [
                "Cancel one occurrence",
                "Cancel this and future occurrences",
            ],
            "recommendation": "Cancel one occurrence.",
            "why_this_belongs_to_human": (
                "Existing behavior does not establish the new series semantics."
            ),
        }

    @staticmethod
    def completion_handoff() -> str:
        return (
            "Done — the requested feature is implemented and verified.\n\n"
            "The focused behavior is in place. The next useful step is to start "
            "the next planned task."
        )

    def admit_clean_task(self) -> None:
        handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit",
                turn_id="turn-1",
                prompt="Implement feature",
            ),
        )
        repository = initialize_repository(self.root)
        record_intent(repository, session_id="session-1", data=self.intent())
        (self.root / "feature.txt").write_text("done\n", encoding="utf-8")
        self.git("add", "feature.txt")
        self.git("commit", "--quiet", "-m", "Implement feature")
        response = handle_hook(
            "Stop",
            self.payload(
                "Stop",
                turn_id="turn-1",
                stop_hook_active=False,
                last_assistant_message=self.completion_handoff(),
            ),
        )
        self.assertEqual(response["decision"], "block")
        task = load_task(repository, "session-1")
        assert task.evidence is not None
        record_agent_admission(
            repository,
            session_id="session-1",
            data={
                "fingerprint": task.evidence.fingerprint,
                "status": ADMISSION_ADMITTED,
                "reasons": ["Reviewed and complete"],
            },
        )

    def test_prompt_hook_starts_task_and_injects_sparse_protocol(self) -> None:
        output = handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit",
                turn_id="turn-1",
                prompt="Implement recurring bookings",
            ),
        )

        task = load_task(initialize_repository(self.root), "session-1")
        self.assertEqual(task.original_prompt, "Implement recurring bookings")
        context = output["hookSpecificOutput"]["additionalContext"]
        self.assertIn("lightweight session", context)
        self.assertIn("Investigate freely", context)
        self.assertIn("northstar task intent --session-id session-1", context)
        for field in self.intent():
            self.assertIn(field, context)
        self.assertNotIn("northstar decision open", context)
        self.assertNotIn("admission", context)
        self.assertNotIn("commit", context)
        self.assertNotIn("handoff", context)

    def test_prompt_loads_only_its_session_when_an_unrelated_record_is_malformed(
        self,
    ) -> None:
        handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit",
                session_id="damaged-session",
                turn_id="turn-1",
                prompt="Explain the current design",
            ),
        )
        repository = initialize_repository(self.root)
        damaged_path = task_path(repository, "damaged-session")
        damaged = json.loads(damaged_path.read_text(encoding="utf-8"))
        damaged["future_field"] = True
        damaged_path.write_text(json.dumps(damaged), encoding="utf-8")

        output = handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit",
                session_id="healthy-session",
                turn_id="turn-2",
                prompt="What should happen next?",
            ),
        )

        self.assertIn("lightweight session", output["hookSpecificOutput"]["additionalContext"])
        healthy = load_task(repository, "healthy-session")
        self.assertEqual(healthy.original_prompt, "What should happen next?")
        with self.assertRaisesRegex(NorthstarError, "malformed task state"):
            load_task(repository, "damaged-session")

    def test_disabled_hooks_are_noops_for_every_event(self) -> None:
        repository = initialize_repository(self.root)
        set_northstar_enabled(repository, enabled=False)

        prompt = handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit",
                turn_id="turn-1",
                prompt="Implement recurring bookings",
            ),
        )
        edit = handle_hook(
            "PreToolUse",
            self.payload("PreToolUse", tool_name="Edit"),
        )
        stop = handle_hook("Stop", self.payload("Stop"))

        self.assertEqual(prompt, {})
        self.assertEqual(edit, {})
        self.assertEqual(stop, {})
        self.assertIsNone(load_active_task(repository))
        self.assertEqual(load_lightweight_tasks(repository), ())

    def test_turning_off_cannot_race_with_a_prompt_state_update(self) -> None:
        repository = initialize_repository(self.root)
        context = multiprocessing.get_context("fork")
        started = context.Queue()
        results = context.Queue()
        process = context.Process(
            target=_run_prompt_hook_in_process,
            args=(self.root, started, results),
        )

        with repository_lock(repository):
            process.start()
            self.assertTrue(started.get(timeout=2))
            set_northstar_enabled(repository, enabled=False)

        process.join(10)
        self.assertFalse(process.is_alive())
        self.assertEqual(process.exitcode, 0)
        self.assertEqual(results.get(timeout=2), {})
        self.assertEqual(load_lightweight_tasks(repository), ())

    def test_empty_completion_handoff_is_rejected_before_admission(self) -> None:
        handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit", turn_id="turn-1", prompt="Implement feature"
            ),
        )
        repository = initialize_repository(self.root)
        record_intent(repository, session_id="session-1", data=self.intent())
        (self.root / "feature.txt").write_text("done\n", encoding="utf-8")

        response = handle_hook(
            "Stop",
            self.payload(
                "Stop",
                turn_id="turn-1",
                stop_hook_active=False,
                last_assistant_message="",
            ),
        )

        self.assertEqual(response["decision"], "block")
        self.assertIn("completion handoff contract", response["reason"])
        self.assertIn("response is empty", response["reason"])
        task = load_task(repository, "session-1")
        self.assertIsNone(task.evidence)
        self.assertIsNone(task.admission)

    def test_excessively_long_completion_handoff_is_rejected(self) -> None:
        handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit", turn_id="turn-1", prompt="Implement feature"
            ),
        )
        repository = initialize_repository(self.root)
        record_intent(repository, session_id="session-1", data=self.intent())

        response = handle_hook(
            "Stop",
            self.payload(
                "Stop",
                turn_id="turn-1",
                stop_hook_active=False,
                last_assistant_message="x" * 1201,
            ),
        )

        self.assertEqual(response["decision"], "block")
        self.assertIn("exceeds 1200 characters", response["reason"])
        self.assertIsNone(load_task(repository, "session-1").evidence)

    def test_repeated_invalid_handoff_records_terminal_withheld_result(self) -> None:
        handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit", turn_id="turn-1", prompt="Implement feature"
            ),
        )
        repository = initialize_repository(self.root)
        record_intent(repository, session_id="session-1", data=self.intent())

        first = handle_hook(
            "Stop",
            self.payload(
                "Stop",
                turn_id="turn-1",
                stop_hook_active=False,
                last_assistant_message="",
            ),
        )
        terminal = handle_hook(
            "Stop",
            self.payload(
                "Stop",
                turn_id="turn-1",
                stop_hook_active=True,
                last_assistant_message="",
            ),
        )

        self.assertEqual(first["decision"], "block")
        self.assertNotIn("decision", terminal)
        self.assertIn("not admitted", terminal["systemMessage"])
        task = load_task(repository, "session-1")
        self.assertEqual(task.admission.status, "withheld")
        self.assertEqual(task.stop_blocker.kind, "invalid_handoff")

        repaired = handle_hook(
            "Stop",
            self.payload(
                "Stop",
                turn_id="turn-1",
                stop_hook_active=True,
                last_assistant_message=self.completion_handoff(),
            ),
        )

        self.assertEqual(repaired["decision"], "block")
        self.assertIn("northstar_admission_packet", repaired["reason"])
        refreshed = load_task(repository, "session-1")
        self.assertIsNone(refreshed.admission)
        self.assertEqual(refreshed.stop_blocker.kind, "missing_admission_record")

    def test_repeated_stale_intent_protocol_blocker_terminates(self) -> None:
        handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit", turn_id="turn-1", prompt="Implement feature"
            ),
        )
        repository = initialize_repository(self.root)
        record_intent(repository, session_id="session-1", data=self.intent())
        handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit",
                turn_id="turn-2",
                prompt="Also preserve the public API",
            ),
        )

        first = handle_hook(
            "Stop",
            self.payload(
                "Stop",
                turn_id="turn-2",
                stop_hook_active=False,
                last_assistant_message=self.completion_handoff(),
            ),
        )
        terminal = handle_hook(
            "Stop",
            self.payload(
                "Stop",
                turn_id="turn-2",
                stop_hook_active=True,
                last_assistant_message=self.completion_handoff(),
            ),
        )

        self.assertEqual(first["decision"], "block")
        self.assertIn("sparse intent", first["reason"])
        self.assertNotIn("decision", terminal)
        self.assertEqual(
            load_task(repository, "session-1").stop_blocker.kind,
            "missing_intent",
        )

    def test_completion_is_blocked_until_agent_commits_task_changes(self) -> None:
        handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit", turn_id="turn-1", prompt="Implement feature"
            ),
        )
        repository = initialize_repository(self.root)
        record_intent(repository, session_id="session-1", data=self.intent())
        (self.root / "feature.txt").write_text("done\n", encoding="utf-8")

        response = handle_hook(
            "Stop",
            self.payload(
                "Stop",
                turn_id="turn-1",
                stop_hook_active=False,
                last_assistant_message=self.completion_handoff(),
            ),
        )

        self.assertEqual(response["decision"], "block")
        self.assertIn("working tree is dirty", response["reason"])
        self.assertIn("without asking the user", response["reason"])
        task = load_task(repository, "session-1")
        self.assertIsNone(task.evidence)
        self.assertIsNone(task.admission)

    def test_unwritable_git_dirty_tree_stop_loop_terminates_truthfully(self) -> None:
        handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit", turn_id="turn-1", prompt="Implement feature"
            ),
        )
        repository = initialize_repository(self.root)
        record_intent(repository, session_id="session-1", data=self.intent())
        (self.root / "feature.txt").write_text("done\n", encoding="utf-8")

        first = handle_hook(
            "Stop",
            self.payload(
                "Stop",
                turn_id="turn-1",
                stop_hook_active=False,
                last_assistant_message=self.completion_handoff(),
            ),
        )
        # This unchanged dirty state is what remains after Git cannot create
        # index.lock in unwritable metadata.
        second = handle_hook(
            "Stop",
            self.payload(
                "Stop",
                turn_id="turn-1",
                stop_hook_active=True,
                last_assistant_message=self.completion_handoff(),
            ),
        )
        third = handle_hook(
            "Stop",
            self.payload(
                "Stop",
                turn_id="turn-1",
                stop_hook_active=True,
                last_assistant_message=self.completion_handoff(),
            ),
        )

        self.assertEqual(first["decision"], "block")
        self.assertIn("working tree is dirty", first["reason"])
        for terminal in (second, third):
            self.assertNotIn("decision", terminal)
            self.assertIn("not admitted", terminal["systemMessage"])
            self.assertIn(
                "did not complete successfully", terminal["systemMessage"]
            )
        task = load_task(repository, "session-1")
        self.assertEqual(task.admission.status, "withheld")
        self.assertEqual(task.admission.source, "protocol")
        self.assertEqual(task.stop_blocker.kind, "dirty_working_tree")

    def test_changed_dirty_repository_starts_a_fresh_stop_attempt(self) -> None:
        handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit", turn_id="turn-1", prompt="Implement feature"
            ),
        )
        repository = initialize_repository(self.root)
        record_intent(repository, session_id="session-1", data=self.intent())
        feature = self.root / "feature.txt"
        feature.write_text("first attempt\n", encoding="utf-8")
        first = handle_hook(
            "Stop",
            self.payload(
                "Stop",
                turn_id="turn-1",
                stop_hook_active=False,
                last_assistant_message=self.completion_handoff(),
            ),
        )
        first_fingerprint = load_task(repository, "session-1").stop_blocker.fingerprint

        feature.write_text("repaired attempt\n", encoding="utf-8")
        changed = handle_hook(
            "Stop",
            self.payload(
                "Stop",
                turn_id="turn-1",
                stop_hook_active=True,
                last_assistant_message=self.completion_handoff(),
            ),
        )

        self.assertEqual(first["decision"], "block")
        self.assertEqual(changed["decision"], "block")
        self.assertNotIn("systemMessage", changed)
        task = load_task(repository, "session-1")
        self.assertNotEqual(task.stop_blocker.fingerprint, first_fingerprint)
        self.assertIsNone(task.admission)

    def test_repaired_invalid_handoff_starts_admission_without_repository_change(
        self,
    ) -> None:
        handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit", turn_id="turn-1", prompt="Implement feature"
            ),
        )
        repository = initialize_repository(self.root)
        record_intent(repository, session_id="session-1", data=self.intent())
        (self.root / "feature.txt").write_text("done\n", encoding="utf-8")
        self.git("add", "feature.txt")
        self.git("commit", "--quiet", "-m", "Implement feature")

        invalid = handle_hook(
            "Stop",
            self.payload(
                "Stop",
                turn_id="turn-1",
                stop_hook_active=False,
                last_assistant_message="",
            ),
        )
        repaired = handle_hook(
            "Stop",
            self.payload(
                "Stop",
                turn_id="turn-1",
                stop_hook_active=True,
                last_assistant_message=self.completion_handoff(),
            ),
        )

        self.assertEqual(invalid["decision"], "block")
        self.assertEqual(repaired["decision"], "block")
        self.assertIn("northstar_admission_packet", repaired["reason"])
        self.assertNotIn("systemMessage", repaired)

    def test_edit_is_denied_until_intent_is_current_then_allowed(self) -> None:
        handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit", turn_id="turn-1", prompt="Implement feature"
            ),
        )
        pre_tool = self.payload(
            "PreToolUse",
            turn_id="turn-1",
            tool_name="apply_patch",
            tool_use_id="call-1",
            tool_input={"command": "*** Begin Patch"},
        )

        denied = handle_hook("PreToolUse", pre_tool)

        decision = denied["hookSpecificOutput"]
        self.assertEqual(decision["permissionDecision"], "deny")
        repository = initialize_repository(self.root)
        record_intent(repository, session_id="session-1", data=self.intent())

        self.assertEqual(handle_hook("PreToolUse", pre_tool), {})

    def test_later_message_makes_intent_stale_until_rerecorded(self) -> None:
        repository = initialize_repository(self.root)
        handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit", turn_id="turn-1", prompt="Implement feature"
            ),
        )
        record_intent(repository, session_id="session-1", data=self.intent())

        handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit",
                turn_id="turn-2",
                prompt="Keep the API backwards compatible",
            ),
        )
        denied = handle_hook(
            "PreToolUse",
            self.payload(
                "PreToolUse",
                turn_id="turn-2",
                tool_name="apply_patch",
                tool_use_id="call-2",
                tool_input={"command": "*** Begin Patch"},
            ),
        )

        self.assertEqual(
            denied["hookSpecificOutput"]["permissionDecision"], "deny"
        )

    def test_investigation_tools_are_not_matched_by_edit_gate(self) -> None:
        group = NORTHSTAR_HOOK_GROUPS["PreToolUse"]

        self.assertEqual(group["matcher"], "Edit|Write")
        self.assertNotIn("Bash", group["matcher"])

    def test_read_only_session_bypasses_admission_and_does_not_take_active_slot(
        self,
    ) -> None:
        handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit", turn_id="turn-1", prompt="Implement feature"
            ),
        )
        repository = initialize_repository(self.root)
        record_intent(repository, session_id="session-1", data=self.intent())

        handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit",
                session_id="session-2",
                turn_id="turn-2",
                prompt="What should we do next?",
            ),
        )

        active = load_active_task(repository)
        assert active is not None
        self.assertEqual(active.session_id, "session-1")
        lightweight = load_task(repository, "session-2")
        self.assertEqual(lightweight.lifecycle, LIFECYCLE_LIGHTWEIGHT)
        self.assertEqual(len(load_lightweight_tasks(repository)), 1)
        response = handle_hook(
            "Stop",
            self.payload(
                "Stop",
                session_id="session-2",
                turn_id="turn-2",
                stop_hook_active=False,
                last_assistant_message="The next task should improve reporting.",
            ),
        )
        self.assertEqual(response, {})
        self.assertIsNone(load_task(repository, "session-2").evidence)

    def test_lightweight_shell_edit_is_visibly_withheld_at_stop(self) -> None:
        handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit",
                turn_id="turn-1",
                prompt="Implement a shell-edited change",
            ),
        )
        subprocess.run(
            ["sh", "-c", "printf 'shell change\\n' >> README.md"],
            cwd=self.root,
            check=True,
        )

        response = handle_hook(
            "Stop",
            self.payload(
                "Stop",
                turn_id="turn-1",
                stop_hook_active=False,
                last_assistant_message="Done — the change is implemented.",
            ),
        )

        self.assertEqual(set(response), {"systemMessage"})
        self.assertIn("withheld completion", response["systemMessage"])
        self.assertIn("before sparse intent and admission", response["systemMessage"])
        self.assertIn("did not complete successfully", response["systemMessage"])
        repository = initialize_repository(self.root)
        task = load_task(repository, "session-1")
        self.assertEqual(task.lifecycle, LIFECYCLE_LIGHTWEIGHT)
        self.assertIsNone(task.evidence)

    def test_read_only_lightweight_session_with_dirty_baseline_passes_through(
        self,
    ) -> None:
        (self.root / "preexisting.txt").write_text("local work\n", encoding="utf-8")
        handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit",
                turn_id="turn-1",
                prompt="Explain the current design",
            ),
        )

        response = handle_hook(
            "Stop",
            self.payload(
                "Stop",
                turn_id="turn-1",
                stop_hook_active=False,
                last_assistant_message="The design uses repository-local hooks.",
            ),
        )

        self.assertEqual(response, {})

    def test_complete_pending_decision_packet_is_a_pause_not_completion(self) -> None:
        handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit", turn_id="turn-1", prompt="Implement feature"
            ),
        )
        repository = initialize_repository(self.root)
        record_intent(repository, session_id="session-1", data=self.intent())
        task, _ = open_decision(
            repository,
            session_id="session-1",
            data=self.decision_packet(),
        )
        assert task.pending_decision is not None

        response = handle_hook(
            "Stop",
            self.payload(
                "Stop",
                turn_id="turn-1",
                stop_hook_active=False,
                last_assistant_message=render_decision_packet(
                    task.pending_decision.packet
                ),
            ),
        )

        self.assertEqual(response, {})
        paused = load_task(repository, "session-1")
        self.assertIsNotNone(paused.pending_decision)
        self.assertIsNone(paused.evidence)
        self.assertIsNone(paused.admission)

    def test_naturally_reworded_pending_decision_is_a_valid_pause(self) -> None:
        handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit", turn_id="turn-1", prompt="Implement feature"
            ),
        )
        repository = initialize_repository(self.root)
        record_intent(repository, session_id="session-1", data=self.intent())
        open_decision(
            repository,
            session_id="session-1",
            data=self.decision_packet(),
        )
        natural_message = (
            "How should cancellation apply: just this booking, or this one and later "
            "bookings too? This changes what users see, and current behavior does not "
            "define recurring-series semantics. I recommend cancelling only this "
            "booking. Your judgment is needed because the intended behavior is not "
            "established."
        )

        response = handle_hook(
            "Stop",
            self.payload(
                "Stop",
                turn_id="turn-1",
                stop_hook_active=False,
                last_assistant_message=natural_message,
            ),
        )

        self.assertEqual(response, {})
        paused = load_task(repository, "session-1")
        self.assertIsNotNone(paused.pending_decision)
        self.assertIsNone(paused.evidence)
        self.assertIsNone(paused.admission)

    def test_incomplete_decision_pause_is_replaced_with_complete_packet(self) -> None:
        handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit", turn_id="turn-1", prompt="Implement feature"
            ),
        )
        repository = initialize_repository(self.root)
        record_intent(repository, session_id="session-1", data=self.intent())
        open_decision(
            repository,
            session_id="session-1",
            data=self.decision_packet(),
        )

        response = handle_hook(
            "Stop",
            self.payload(
                "Stop",
                turn_id="turn-1",
                stop_hook_active=False,
                last_assistant_message="Which option do you want?",
            ),
        )

        self.assertEqual(response["decision"], "block")
        self.assertIn("I need your call on one thing", response["reason"])
        self.assertIn(
            "Existing behavior does not establish the new series semantics.",
            response["reason"],
        )
        self.assertIn("Cancel one occurrence", response["reason"])
        self.assertIsNone(load_task(repository, "session-1").evidence)

    def test_decision_reply_resumes_same_task_after_resolution_and_intent(self) -> None:
        handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit", turn_id="turn-1", prompt="Implement feature"
            ),
        )
        repository = initialize_repository(self.root)
        record_intent(repository, session_id="session-1", data=self.intent())
        open_decision(
            repository,
            session_id="session-1",
            data=self.decision_packet(),
        )

        output = handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit",
                turn_id="turn-2",
                prompt="Cancel only the selected occurrence.",
            ),
        )

        task = load_task(repository, "session-1")
        self.assertEqual(task.session_id, "session-1")
        self.assertEqual(len(task.user_messages), 2)
        assert task.pending_decision is not None
        self.assertEqual(
            task.pending_decision.response,
            "Cancel only the selected occurrence.",
        )
        context = output["hookSpecificOutput"]["additionalContext"]
        self.assertIn("northstar decision resolve --session-id session-1", context)
        self.assertNotIn("user-visible behavior", context)
        self.assertNotIn("admission", context)
        self.assertNotIn("completion", context)
        pre_tool = self.payload(
            "PreToolUse",
            turn_id="turn-2",
            tool_name="apply_patch",
            tool_use_id="call-2",
            tool_input={"command": "*** Begin Patch"},
        )
        denied = handle_hook("PreToolUse", pre_tool)
        self.assertEqual(
            denied["hookSpecificOutput"]["permissionDecision"], "deny"
        )

        resolve_decision(
            repository,
            session_id="session-1",
            data={
                "resolution": "Cancellation affects only the selected occurrence."
            },
        )
        record_intent(repository, session_id="session-1", data=self.intent())

        self.assertEqual(handle_hook("PreToolUse", pre_tool), {})
        resumed = load_task(repository, "session-1")
        self.assertEqual(len(resumed.resolved_decisions), 1)

    def test_new_session_retires_current_admitted_task_and_starts_cleanly(
        self,
    ) -> None:
        self.admit_clean_task()

        output = handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit",
                session_id="session-2",
                turn_id="turn-2",
                prompt="Implement the next slice",
            ),
        )

        repository = initialize_repository(self.root)
        previous = load_active_task(repository)
        assert previous is not None
        self.assertEqual(previous.session_id, "session-1")
        lightweight = load_task(repository, "session-2")
        self.assertEqual(lightweight.lifecycle, LIFECYCLE_LIGHTWEIGHT)
        context = output["hookSpecificOutput"]["additionalContext"]
        self.assertIn("lightweight session", context)

        record_intent(repository, session_id="session-2", data=self.intent())

        active = load_active_task(repository)
        assert active is not None
        self.assertEqual(active.session_id, "session-2")
        self.assertEqual(active.original_prompt, "Implement the next slice")
        archived = list(
            (self.root / COMPLETED_TASKS_RELATIVE_PATH).glob("*.json")
        )
        self.assertEqual(len(archived), 1)
        self.assertEqual(
            json.loads(archived[0].read_text(encoding="utf-8"))["session_id"],
            "session-1",
        )
        self.assertEqual(
            list((self.root / ".northstar/tasks").glob("*.json")),
            [task_path(repository, active.session_id)],
        )
        self.assertEqual(
            self.git("status", "--porcelain=v1", "--untracked-files=all").stdout,
            "",
        )

    def test_failed_promotion_restores_previously_admitted_active_task(self) -> None:
        self.admit_clean_task()
        handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit",
                session_id="session-2",
                turn_id="turn-2",
                prompt="Implement the next slice",
            ),
        )
        repository = initialize_repository(self.root)

        with (
            mock.patch(
                "northstar.task_store.atomic_write",
                side_effect=OSError("simulated write failure"),
            ),
            self.assertRaisesRegex(NorthstarError, "cannot write"),
        ):
            record_intent(repository, session_id="session-2", data=self.intent())

        active = load_active_task(repository)
        assert active is not None
        self.assertEqual(active.session_id, "session-1")
        self.assertEqual(
            load_task(repository, "session-2").lifecycle,
            LIFECYCLE_LIGHTWEIGHT,
        )
        self.assertEqual(
            list((self.root / COMPLETED_TASKS_RELATIVE_PATH).glob("*.json")),
            [],
        )

        recovered, changed = record_intent(
            repository, session_id="session-2", data=self.intent()
        )
        self.assertTrue(changed)
        self.assertEqual(recovered.session_id, "session-2")
        self.assertEqual(load_active_task(repository), recovered)
        self.assertEqual(
            len(list((self.root / COMPLETED_TASKS_RELATIVE_PATH).glob("*.json"))),
            1,
        )

    def test_new_session_does_not_retire_admission_after_repository_changes(
        self,
    ) -> None:
        self.admit_clean_task()
        (self.root / "later.txt").write_text("changed later\n", encoding="utf-8")
        self.git("add", "later.txt")
        self.git("commit", "--quiet", "-m", "Change after admission")

        handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit",
                session_id="session-2",
                turn_id="turn-2",
                prompt="Implement the next slice",
            ),
        )
        with self.assertRaisesRegex(NorthstarError, "admission is stale"):
            record_intent(
                initialize_repository(self.root),
                session_id="session-2",
                data=self.intent(),
            )

        active = load_active_task(initialize_repository(self.root))
        assert active is not None
        self.assertEqual(active.session_id, "session-1")
        self.assertEqual(len(load_lightweight_tasks(initialize_repository(self.root))), 1)
        self.assertFalse(
            (self.root / COMPLETED_TASKS_RELATIVE_PATH).exists()
        )

    def test_new_session_does_not_retire_admitted_task_with_dirty_tree(
        self,
    ) -> None:
        self.admit_clean_task()
        (self.root / "feature.txt").write_text("dirty\n", encoding="utf-8")

        handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit",
                session_id="session-2",
                turn_id="turn-2",
                prompt="Implement the next slice",
            ),
        )
        with self.assertRaisesRegex(NorthstarError, "working tree is dirty"):
            record_intent(
                initialize_repository(self.root),
                session_id="session-2",
                data=self.intent(),
            )

        active = load_active_task(initialize_repository(self.root))
        assert active is not None
        self.assertEqual(active.session_id, "session-1")
        self.assertEqual(len(load_lightweight_tasks(initialize_repository(self.root))), 1)
        self.assertFalse(
            (self.root / COMPLETED_TASKS_RELATIVE_PATH).exists()
        )

    def test_corrupted_task_record_stop_failure_blocks_once_through_cli(self) -> None:
        exit_code, _prompt, stderr = self.run_hook_cli(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit", turn_id="turn-1", prompt="Implement feature"
            ),
        )
        self.assertEqual(exit_code, 0)
        self.assertEqual(stderr, "")
        repository = initialize_repository(self.root)
        record_intent(repository, session_id="session-1", data=self.intent())
        path = task_path(repository, "session-1")
        damaged = json.loads(path.read_text(encoding="utf-8"))
        damaged["future_field"] = True
        path.write_text(json.dumps(damaged), encoding="utf-8")
        stop_payload = self.payload(
            "Stop",
            turn_id="turn-1",
            stop_hook_active=False,
            last_assistant_message=self.completion_handoff(),
        )

        first_code, first, first_stderr = self.run_hook_cli("Stop", stop_payload)
        second_code, second, second_stderr = self.run_hook_cli(
            "Stop",
            self.payload(
                "Stop",
                turn_id="turn-1",
                stop_hook_active=True,
                last_assistant_message=self.completion_handoff(),
            ),
        )
        third_code, third, third_stderr = self.run_hook_cli(
            "Stop",
            self.payload(
                "Stop",
                turn_id="turn-1",
                stop_hook_active=True,
                last_assistant_message=self.completion_handoff(),
            ),
        )

        self.assertEqual((first_code, second_code, third_code), (0, 0, 0))
        self.assertEqual(
            (first_stderr, second_stderr, third_stderr), ("", "", "")
        )
        self.assertEqual(first["decision"], "block")
        self.assertIn("malformed task state", first["reason"])
        for terminal in (second, third):
            self.assertNotIn("decision", terminal)
            self.assertIn("withheld completion", terminal["systemMessage"])
            self.assertIn("not admitted", terminal["systemMessage"])
            self.assertIn("malformed task state", terminal["systemMessage"])

    def test_unexpected_hook_exception_returns_truthful_json_through_cli(self) -> None:
        stop_payload = self.payload(
            "Stop",
            turn_id="turn-1",
            stop_hook_active=False,
            last_assistant_message=self.completion_handoff(),
        )
        with mock.patch(
            "northstar.cli.handle_hook", side_effect=ValueError("unexpected failure")
        ):
            first_code, first, first_stderr = self.run_hook_cli(
                "Stop", stop_payload
            )
            second_code, second, second_stderr = self.run_hook_cli(
                "Stop",
                self.payload(
                    "Stop",
                    turn_id="turn-1",
                    stop_hook_active=True,
                    last_assistant_message=self.completion_handoff(),
                ),
            )

        self.assertEqual((first_code, second_code), (0, 0))
        self.assertEqual((first_stderr, second_stderr), ("", ""))
        self.assertEqual(first["decision"], "block")
        self.assertIn("unexpected failure", first["reason"])
        self.assertNotIn("decision", second)
        self.assertIn("not admitted", second["systemMessage"])
        self.assertIn("unexpected failure", second["systemMessage"])
        self.assertNotIn("Traceback", json.dumps((first, second)))


def initialize_repository(root: Path):
    from northstar.core import status

    return status(root)[0]


if __name__ == "__main__":
    unittest.main()
