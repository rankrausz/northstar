from __future__ import annotations

import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from baloosh.admission import (
    collect_evidence,
    mark_review_requested,
)
from baloosh.cli import main
from baloosh.core import CONFIG_RELATIVE_PATH, Config, initialize, status
from baloosh.tasks import (
    BYPASSED_TASKS_RELATIVE_PATH,
    load_active_task,
    load_lightweight_tasks,
    load_task,
    record_intent,
    start_or_update_task,
    task_path,
)


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.git("init", "--quiet")
        self.git("config", "user.email", "baloosh@example.test")
        self.git("config", "user.name", "Baloosh Tests")
        (self.root / "README.md").write_text("fixture\n", encoding="utf-8")
        self.git("add", "README.md")
        self.git("commit", "--quiet", "-m", "Initial commit")

    def git(self, *arguments: str) -> None:
        subprocess.run(
            ["git", *arguments],
            cwd=self.root,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
        )

    def test_init_and_status_output(self) -> None:
        output = io.StringIO()
        with (
            mock.patch("baloosh.cli.Path.cwd", return_value=self.root),
            mock.patch("baloosh.core._verify_codex"),
            redirect_stdout(output),
        ):
            exit_code = main(["init"])

        self.assertEqual(exit_code, 0)
        self.assertIn("Initialized Baloosh", output.getvalue())
        self.assertIn("Verification checks: none configured.", output.getvalue())
        self.assertIn("run /hooks", output.getvalue())

        (self.root / CONFIG_RELATIVE_PATH).write_text(
            json.dumps(
                {
                    "version": 1,
                    "checks": [
                        {
                            "command": ["python3", "-m", "unittest"],
                            "timeout_seconds": 60,
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        output = io.StringIO()
        with (
            mock.patch("baloosh.cli.Path.cwd", return_value=self.root),
            redirect_stdout(output),
        ):
            exit_code = main(["status"])

        self.assertEqual(exit_code, 0)
        self.assertIn("Task: not started", output.getvalue())
        self.assertIn("python3 -m unittest (timeout: 60s)", output.getvalue())

    def test_expected_error_is_concise(self) -> None:
        errors = io.StringIO()
        with (
            mock.patch("baloosh.cli.Path.cwd", return_value=self.root),
            redirect_stderr(errors),
        ):
            exit_code = main(["status"])

        self.assertEqual(exit_code, 1)
        self.assertIn("baloosh: error:", errors.getvalue())
        self.assertIn("not initialized", errors.getvalue())
        self.assertNotIn("Traceback", errors.getvalue())

    def test_second_init_reports_already_initialized(self) -> None:
        with mock.patch("baloosh.core._verify_codex"):
            initialize(self.root)
        output = io.StringIO()
        with (
            mock.patch("baloosh.cli.Path.cwd", return_value=self.root),
            mock.patch("baloosh.core._verify_codex"),
            redirect_stdout(output),
        ):
            exit_code = main(["init"])

        self.assertEqual(exit_code, 0)
        self.assertIn("already initialized", output.getvalue())

    def test_records_intent_and_status_shows_active_task(self) -> None:
        with mock.patch("baloosh.core._verify_codex"):
            initialize(self.root)
        self.git("add", ".codex/hooks.json", ".baloosh/config.json")
        self.git("commit", "--quiet", "-m", "Initialize Baloosh")
        repository, _ = status(self.root)
        start_or_update_task(
            repository,
            session_id="session-1",
            turn_id="turn-1",
            prompt="Implement recurring bookings",
        )
        intent = {
            "goal": "Implement recurring bookings",
            "explicit_constraints": ["Preserve cancellation behavior"],
            "explicit_non_goals": [],
            "unresolved_product_uncertainty": [],
        }
        output = io.StringIO()
        with (
            mock.patch("baloosh.cli.Path.cwd", return_value=self.root),
            redirect_stdout(output),
        ):
            exit_code = main(
                [
                    "task",
                    "intent",
                    "--session-id",
                    "session-1",
                    "--json",
                    json.dumps(intent),
                ]
            )

        self.assertEqual(exit_code, 0)
        self.assertIn("Recorded Baloosh task session-1", output.getvalue())
        self.assertIn("Work autonomously", output.getvalue())
        self.assertIn(
            "baloosh decision open --session-id session-1", output.getvalue()
        )
        self.assertNotIn("completion handoff", output.getvalue())
        self.assertNotIn("admission", output.getvalue())

        output = io.StringIO()
        with (
            mock.patch("baloosh.cli.Path.cwd", return_value=self.root),
            redirect_stdout(output),
        ):
            exit_code = main(["status"])

        self.assertEqual(exit_code, 0)
        self.assertIn("Task: active", output.getvalue())
        self.assertIn("Phase: executing", output.getvalue())
        self.assertIn(
            'Original prompt: "Implement recurring bookings"', output.getvalue()
        )
        self.assertIn('goal: "Implement recurring bookings"', output.getvalue())

    def test_empty_intent_input_explains_both_working_invocations(self) -> None:
        errors = io.StringIO()
        with (
            mock.patch("baloosh.cli.sys.stdin", io.StringIO("")),
            redirect_stderr(errors),
        ):
            exit_code = main(
                ["task", "intent", "--session-id", "session-1"]
            )

        self.assertEqual(exit_code, 1)
        self.assertIn("intent input is empty", errors.getvalue())
        self.assertIn("--json '<JSON>'", errors.getvalue())
        self.assertIn("pipe one JSON object on stdin", errors.getvalue())

    def test_unchanged_intent_confirmation_is_one_argument_free_step(self) -> None:
        with mock.patch("baloosh.core._verify_codex"):
            initialize(self.root)
        self.git("add", ".codex/hooks.json", ".baloosh/config.json")
        self.git("commit", "--quiet", "-m", "Initialize Baloosh")
        repository, _ = status(self.root)
        start_or_update_task(
            repository,
            session_id="session-1",
            turn_id="turn-1",
            prompt="Implement recurring bookings",
        )
        intent = {
            "goal": "Implement recurring bookings",
            "explicit_constraints": [],
            "explicit_non_goals": [],
            "unresolved_product_uncertainty": [],
        }
        record_intent(repository, session_id="session-1", data=intent)
        start_or_update_task(
            repository,
            session_id="session-1",
            turn_id="turn-2",
            prompt="Please continue.",
        )
        output = io.StringIO()
        with (
            mock.patch("baloosh.cli.Path.cwd", return_value=self.root),
            redirect_stdout(output),
        ):
            exit_code = main(
                [
                    "task",
                    "intent",
                    "--session-id",
                    "session-1",
                    "--unchanged",
                ]
            )

        self.assertEqual(exit_code, 0)
        self.assertIn("Confirmed unchanged intent", output.getvalue())
        self.assertTrue(load_task(repository, "session-1").intent_is_current)

    def test_status_lists_lightweight_sessions_separately(self) -> None:
        with mock.patch("baloosh.core._verify_codex"):
            initialize(self.root)
        self.git("add", ".codex/hooks.json", ".baloosh/config.json")
        self.git("commit", "--quiet", "-m", "Initialize Baloosh")
        repository, _ = status(self.root)
        start_or_update_task(
            repository,
            session_id="read-only-session",
            turn_id="turn-1",
            prompt="What should happen next?",
        )

        output = io.StringIO()
        with (
            mock.patch("baloosh.cli.Path.cwd", return_value=self.root),
            redirect_stdout(output),
        ):
            exit_code = main(["status"])

        self.assertEqual(exit_code, 0)
        self.assertIn("Task: not started", output.getvalue())
        self.assertIn("Lightweight sessions: 1", output.getvalue())
        self.assertIn(
            'read-only-session: "What should happen next?"', output.getvalue()
        )

    def test_status_reports_a_malformed_record_without_hiding_healthy_sessions(
        self,
    ) -> None:
        with mock.patch("baloosh.core._verify_codex"):
            initialize(self.root)
        self.git("add", ".codex/hooks.json", ".baloosh/config.json")
        self.git("commit", "--quiet", "-m", "Initialize Baloosh")
        repository, _ = status(self.root)
        start_or_update_task(
            repository,
            session_id="damaged-session",
            turn_id="turn-1",
            prompt="Damaged prompt",
        )
        start_or_update_task(
            repository,
            session_id="healthy-session",
            turn_id="turn-2",
            prompt="Healthy prompt",
        )
        damaged_path = task_path(repository, "damaged-session")
        damaged = json.loads(damaged_path.read_text(encoding="utf-8"))
        damaged["future_field"] = True
        damaged_path.write_text(json.dumps(damaged), encoding="utf-8")

        output = io.StringIO()
        with (
            mock.patch("baloosh.cli.Path.cwd", return_value=self.root),
            redirect_stdout(output),
        ):
            exit_code = main(["status"])

        self.assertEqual(exit_code, 0)
        self.assertIn("Lightweight sessions: 1", output.getvalue())
        self.assertIn('healthy-session: "Healthy prompt"', output.getvalue())
        self.assertIn("Malformed task records: 1", output.getvalue())
        self.assertIn("damaged-session: malformed task state", output.getvalue())

        with (
            mock.patch("baloosh.cli.Path.cwd", return_value=self.root),
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(main(["off"]), 0)
            self.assertEqual(main(["on"]), 0)
        self.assertFalse(damaged_path.exists())
        self.assertEqual(
            len(tuple((self.root / BYPASSED_TASKS_RELATIVE_PATH).glob("*.json"))),
            2,
        )

    def test_off_and_on_toggle_hooks_without_dirtying_tracked_files(self) -> None:
        with mock.patch("baloosh.core._verify_codex"):
            initialize(self.root)
        self.git("add", ".codex/hooks.json", ".baloosh/config.json")
        self.git("commit", "--quiet", "-m", "Initialize Baloosh")
        repository, _ = status(self.root)
        start_or_update_task(
            repository,
            session_id="session-1",
            turn_id="turn-1",
            prompt="Implement recurring bookings",
        )
        record_intent(
            repository,
            session_id="session-1",
            data={
                "goal": "Implement recurring bookings",
                "explicit_constraints": [],
                "explicit_non_goals": [],
                "unresolved_product_uncertainty": [],
            },
        )
        start_or_update_task(
            repository,
            session_id="read-only-session",
            turn_id="turn-1",
            prompt="Explain the current design",
        )

        off_output = io.StringIO()
        with (
            mock.patch("baloosh.cli.Path.cwd", return_value=self.root),
            redirect_stdout(off_output),
        ):
            self.assertEqual(main(["off"]), 0)
        self.assertIn("Baloosh is now off", off_output.getvalue())
        self.assertIn("baloosh on", off_output.getvalue())

        status_output = io.StringIO()
        with (
            mock.patch("baloosh.cli.Path.cwd", return_value=self.root),
            redirect_stdout(status_output),
        ):
            self.assertEqual(main(["status"]), 0)
        self.assertIn("Mode: off", status_output.getvalue())
        self.assertIn(
            "Task: suspended (Baloosh is off)", status_output.getvalue()
        )
        git_status = subprocess.run(
            ["git", "status", "--short", "--untracked-files=all"],
            cwd=self.root,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
        )
        self.assertEqual(git_status.stdout, "")

        on_output = io.StringIO()
        with (
            mock.patch("baloosh.cli.Path.cwd", return_value=self.root),
            redirect_stdout(on_output),
        ):
            self.assertEqual(main(["on"]), 0)
        self.assertIn("Baloosh is now on", on_output.getvalue())
        self.assertIn("Archived 2 bypassed session records", on_output.getvalue())
        self.assertIsNone(load_active_task(repository))
        self.assertEqual(load_lightweight_tasks(repository), ())
        self.assertEqual(
            len(tuple((self.root / BYPASSED_TASKS_RELATIVE_PATH).glob("*.json"))),
            2,
        )

    def test_admission_command_and_status_require_current_fingerprint(self) -> None:
        with mock.patch("baloosh.core._verify_codex"):
            initialize(self.root)
        self.git("add", ".codex/hooks.json", ".baloosh/config.json")
        self.git("commit", "--quiet", "-m", "Initialize Baloosh")
        repository, _ = status(self.root)
        start_or_update_task(
            repository,
            session_id="session-1",
            turn_id="turn-1",
            prompt="Implement recurring bookings",
        )
        record_intent(
            repository,
            session_id="session-1",
            data={
                "goal": "Implement recurring bookings",
                "explicit_constraints": [],
                "explicit_non_goals": [],
                "unresolved_product_uncertainty": [],
            },
        )
        (self.root / "feature.txt").write_text("done\n", encoding="utf-8")
        task = load_task(repository, "session-1")
        task, evidence = collect_evidence(
            repository, Config(version=1, checks=()), task, "Done"
        )
        mark_review_requested(repository, task)
        admission = {
            "fingerprint": evidence.fingerprint,
            "status": "admitted",
            "reasons": ["Reviewed current implementation and scope"],
        }
        output = io.StringIO()
        with (
            mock.patch("baloosh.cli.Path.cwd", return_value=self.root),
            mock.patch(
                "baloosh.cli.sys.stdin", io.StringIO(json.dumps(admission))
            ),
            redirect_stdout(output),
        ):
            exit_code = main(
                ["admission", "record", "--session-id", "session-1"]
            )

        self.assertEqual(exit_code, 0)
        self.assertIn("Recorded admitted admission", output.getvalue())

        current_output = io.StringIO()
        with (
            mock.patch("baloosh.cli.Path.cwd", return_value=self.root),
            redirect_stdout(current_output),
        ):
            self.assertEqual(main(["status"]), 0)
        self.assertIn("Admission: admitted", current_output.getvalue())

        (self.root / "feature.txt").write_text("changed\n", encoding="utf-8")
        stale_output = io.StringIO()
        with (
            mock.patch("baloosh.cli.Path.cwd", return_value=self.root),
            redirect_stdout(stale_output),
        ):
            self.assertEqual(main(["status"]), 0)
        self.assertNotIn("\nAdmission: admitted\n", stale_output.getvalue())
        self.assertIn("stale admitted", stale_output.getvalue())

    def test_decision_commands_and_status_show_pending_then_resolved(self) -> None:
        with mock.patch("baloosh.core._verify_codex"):
            initialize(self.root)
        self.git("add", ".codex/hooks.json", ".baloosh/config.json")
        self.git("commit", "--quiet", "-m", "Initialize Baloosh")
        repository, _ = status(self.root)
        start_or_update_task(
            repository,
            session_id="session-1",
            turn_id="turn-1",
            prompt="Implement recurring bookings",
        )
        intent = {
            "goal": "Implement recurring bookings",
            "explicit_constraints": [],
            "explicit_non_goals": [],
            "unresolved_product_uncertainty": [],
        }
        record_intent(
            repository, session_id="session-1", data=intent
        )
        packet = {
            "decision": "What should cancellation affect?",
            "why_it_matters": "This changes user-visible behavior.",
            "options": ["One occurrence", "This and future occurrences"],
            "recommendation": "One occurrence.",
            "why_this_belongs_to_human": "The intended semantics are not established.",
        }
        output = io.StringIO()
        with (
            mock.patch("baloosh.cli.Path.cwd", return_value=self.root),
            mock.patch(
                "baloosh.cli.sys.stdin", io.StringIO(json.dumps(packet))
            ),
            redirect_stdout(output),
        ):
            self.assertEqual(
                main(["decision", "open", "--session-id", "session-1"]), 0
            )

        self.assertIn("Registered Baloosh task session-1", output.getvalue())
        self.assertIn("I need your call on one thing", output.getvalue())
        self.assertIn("A short reply is enough", output.getvalue())
        self.assertNotIn("Why this belongs to the human", output.getvalue())
        start_or_update_task(
            repository,
            session_id="session-1",
            turn_id="turn-2",
            prompt="Choose one occurrence.",
        )
        resolution = {"resolution": "Cancellation affects one occurrence."}
        with (
            mock.patch("baloosh.cli.Path.cwd", return_value=self.root),
            mock.patch(
                "baloosh.cli.sys.stdin", io.StringIO(json.dumps(resolution))
            ),
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(
                main(["decision", "resolve", "--session-id", "session-1"]), 0
            )
        record_intent(repository, session_id="session-1", data=intent)

        status_output = io.StringIO()
        with (
            mock.patch("baloosh.cli.Path.cwd", return_value=self.root),
            redirect_stdout(status_output),
        ):
            self.assertEqual(main(["status"]), 0)

        self.assertIn("Resolved decisions:", status_output.getvalue())
        self.assertIn(
            "Resolution: Cancellation affects one occurrence.",
            status_output.getvalue(),
        )


if __name__ == "__main__":
    unittest.main()
