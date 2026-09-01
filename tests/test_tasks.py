from __future__ import annotations

import json
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from northstar.core import initialize, status
from northstar.tasks import (
    LIFECYCLE_IMPLEMENTATION,
    LIFECYCLE_LIGHTWEIGHT,
    PHASE_AWAITING_DECISION,
    PHASE_AWAITING_INTENT,
    PHASE_EXECUTING,
    PHASE_LIGHTWEIGHT,
    PHASE_RESOLVING_DECISION,
    SUPPORTED_TASK_VERSIONS,
    TASK_VERSION,
    NorthstarError,
    encode_task,
    load_active_task,
    load_lightweight_tasks,
    load_task,
    open_decision,
    record_intent,
    resolve_decision,
    start_or_update_task,
    task_path,
)


class TaskTestCase(unittest.TestCase):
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
        self.repository, _ = status(self.root)

    def git(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *arguments],
            cwd=self.root,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
        )

    @staticmethod
    def intent(goal: str = "Implement recurring bookings") -> dict[str, object]:
        return {
            "goal": goal,
            "explicit_constraints": ["Preserve cancellation behavior"],
            "explicit_non_goals": ["Do not redesign the booking UI"],
            "unresolved_product_uncertainty": [],
        }

    @staticmethod
    def decision_packet() -> dict[str, object]:
        return {
            "decision": "Should cancellation remove one booking or the full series?",
            "why_it_matters": "This changes user-visible cancellation behavior.",
            "options": [
                "Cancel only the selected occurrence",
                "Cancel the selected occurrence and all future occurrences",
            ],
            "recommendation": "Cancel only the selected occurrence.",
            "why_this_belongs_to_human": (
                "The repository does not establish the intended product semantics."
            ),
        }


class TaskStateTests(TaskTestCase):
    FIXTURE_DIRECTORY = Path(__file__).with_name("fixtures") / "task_states"

    def test_starts_lightweight_session_with_exact_prompt(self) -> None:
        prompt = "Implement recurring bookings.\nPreserve cancellation behavior."

        task, created = start_or_update_task(
            self.repository,
            session_id="session/with unsafe filename characters",
            turn_id="turn-1",
            prompt=prompt,
        )

        self.assertTrue(created)
        self.assertEqual(task.original_prompt, prompt)
        self.assertEqual(task.user_messages[0].prompt, prompt)
        self.assertTrue(task.working_tree_clean)
        self.assertEqual(task.lifecycle, LIFECYCLE_LIGHTWEIGHT)
        self.assertEqual(
            task.starting_commit, self.git("rev-parse", "HEAD").stdout.strip()
        )
        self.assertEqual(task.phase, PHASE_LIGHTWEIGHT)
        path = task_path(self.repository, task.session_id)
        self.assertEqual(path.parent.name, "tasks")
        self.assertNotIn("unsafe", path.name)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(load_task(self.repository, task.session_id), task)

    def test_dirty_tree_allows_lightweight_session_but_refuses_promotion(self) -> None:
        (self.root / "unowned.txt").write_text("existing\n", encoding="utf-8")

        task, created = start_or_update_task(
            self.repository,
            session_id="session-1",
            turn_id="turn-1",
            prompt="What should happen next?",
        )

        self.assertTrue(created)
        self.assertFalse(task.working_tree_clean)
        self.assertEqual(task.lifecycle, LIFECYCLE_LIGHTWEIGHT)
        with self.assertRaisesRegex(NorthstarError, "working tree is dirty"):
            record_intent(
                self.repository, session_id="session-1", data=self.intent()
            )
        self.assertIsNone(load_active_task(self.repository))

    def test_prompt_retry_is_idempotent_and_other_lightweight_session_is_allowed(
        self,
    ) -> None:
        first, _ = start_or_update_task(
            self.repository,
            session_id="session-1",
            turn_id="turn-1",
            prompt="Do work",
        )

        retried, created = start_or_update_task(
            self.repository,
            session_id="session-1",
            turn_id="turn-1",
            prompt="Do work",
        )

        self.assertFalse(created)
        self.assertEqual(retried, first)
        second, second_created = start_or_update_task(
            self.repository,
            session_id="session-2",
            turn_id="turn-2",
            prompt="What should happen next?",
        )
        self.assertTrue(second_created)
        self.assertEqual(second.lifecycle, LIFECYCLE_LIGHTWEIGHT)
        self.assertEqual(len(load_lightweight_tasks(self.repository)), 2)

    def test_recording_intent_promotes_one_session_and_captures_current_baseline(
        self,
    ) -> None:
        task, _ = start_or_update_task(
            self.repository,
            session_id="session-1",
            turn_id="turn-1",
            prompt="Implement recurring bookings",
        )
        original_baseline = task.starting_commit
        self.git("commit", "--allow-empty", "--quiet", "-m", "Advance baseline")

        promoted, changed = record_intent(
            self.repository, session_id="session-1", data=self.intent()
        )

        self.assertTrue(changed)
        self.assertEqual(promoted.lifecycle, LIFECYCLE_IMPLEMENTATION)
        self.assertNotEqual(promoted.starting_commit, original_baseline)
        self.assertEqual(
            promoted.starting_commit,
            self.git("rev-parse", "HEAD").stdout.strip(),
        )
        self.assertEqual(promoted.events[-2]["type"], "task_promoted")
        self.assertEqual(promoted.events[-1]["type"], "intent_recorded")
        self.assertEqual(load_active_task(self.repository), promoted)

    def test_promotion_is_blocked_by_an_executing_implementation_task(self) -> None:
        start_or_update_task(
            self.repository,
            session_id="session-1",
            turn_id="turn-1",
            prompt="Implement recurring bookings",
        )
        active, _ = record_intent(
            self.repository, session_id="session-1", data=self.intent()
        )
        start_or_update_task(
            self.repository,
            session_id="session-2",
            turn_id="turn-2",
            prompt="Implement another feature",
        )

        with self.assertRaisesRegex(NorthstarError, "already occupies"):
            record_intent(
                self.repository, session_id="session-2", data=self.intent()
            )

        self.assertEqual(load_active_task(self.repository), active)
        blocked = load_task(self.repository, "session-2")
        self.assertEqual(blocked.lifecycle, LIFECYCLE_LIGHTWEIGHT)
        self.assertIsNone(blocked.intent)

    def test_failed_intent_write_leaves_session_lightweight(self) -> None:
        original, _ = start_or_update_task(
            self.repository,
            session_id="session-1",
            turn_id="turn-1",
            prompt="Implement recurring bookings",
        )

        with (
            mock.patch(
                "northstar.task_store.atomic_write",
                side_effect=OSError("simulated write failure"),
            ),
            self.assertRaisesRegex(NorthstarError, "cannot write"),
        ):
            record_intent(
                self.repository, session_id="session-1", data=self.intent()
            )

        unchanged = load_task(self.repository, "session-1")
        self.assertEqual(unchanged, original)
        self.assertIsNone(load_active_task(self.repository))

    def test_records_only_four_intent_fields(self) -> None:
        start_or_update_task(
            self.repository,
            session_id="session-1",
            turn_id="turn-1",
            prompt="Do work",
        )
        invalid = self.intent()
        invalid["implementation"] = "Use a service layer"

        with self.assertRaisesRegex(NorthstarError, "exactly the four V0 fields"):
            record_intent(
                self.repository, session_id="session-1", data=invalid
            )

        unchanged = load_task(self.repository, "session-1")
        self.assertIsNone(unchanged.intent)

    def test_scope_correction_is_retained_with_both_intent_revisions(self) -> None:
        original = "Add recurring bookings."
        correction = "Only support weekly recurrence; monthly is out of scope."
        start_or_update_task(
            self.repository,
            session_id="session-1",
            turn_id="turn-1",
            prompt=original,
        )
        first_intent = self.intent()
        task, changed = record_intent(
            self.repository, session_id="session-1", data=first_intent
        )
        self.assertTrue(changed)
        self.assertEqual(task.phase, PHASE_EXECUTING)

        task, _ = start_or_update_task(
            self.repository,
            session_id="session-1",
            turn_id="turn-2",
            prompt=correction,
        )

        self.assertEqual(task.original_prompt, original)
        self.assertEqual(
            [message.prompt for message in task.user_messages],
            [original, correction],
        )
        self.assertEqual(task.phase, PHASE_AWAITING_INTENT)
        self.assertFalse(task.intent_is_current)

        corrected_intent = self.intent("Implement weekly recurring bookings")
        corrected_intent["explicit_non_goals"] = [
            "Monthly recurrence",
            "Booking UI redesign",
        ]
        task, _ = record_intent(
            self.repository, session_id="session-1", data=corrected_intent
        )

        self.assertEqual(task.phase, PHASE_EXECUTING)
        self.assertTrue(task.intent_is_current)
        intent_events = [
            event for event in task.events if event["type"].startswith("intent_")
        ]
        self.assertEqual(len(intent_events), 2)
        self.assertEqual(intent_events[0]["message_count"], 1)
        self.assertEqual(intent_events[1]["message_count"], 2)
        self.assertNotIn("intent", intent_events[0])
        self.assertEqual(task.intent, load_task(self.repository, "session-1").intent)

    def test_malformed_task_state_is_not_silently_reset(self) -> None:
        start_or_update_task(
            self.repository,
            session_id="session-1",
            turn_id="turn-1",
            prompt="Do work",
        )
        path = task_path(self.repository, "session-1")
        data = json.loads(path.read_text(encoding="utf-8"))
        data["future_field"] = True
        path.write_text(json.dumps(data), encoding="utf-8")

        with self.assertRaisesRegex(NorthstarError, "malformed task state"):
            load_task(self.repository, "session-1")

        self.assertTrue(json.loads(path.read_text(encoding="utf-8"))["future_field"])

    def test_decision_response_is_retained_and_resolved_in_the_same_task(self) -> None:
        start_or_update_task(
            self.repository,
            session_id="session-1",
            turn_id="turn-1",
            prompt="Implement recurring bookings",
        )
        record_intent(
            self.repository, session_id="session-1", data=self.intent()
        )

        task, changed = open_decision(
            self.repository,
            session_id="session-1",
            data=self.decision_packet(),
        )

        self.assertTrue(changed)
        self.assertEqual(task.phase, PHASE_AWAITING_DECISION)
        self.assertIsNotNone(task.pending_decision)
        self.assertEqual(task.resolved_decisions, ())
        retried, changed = open_decision(
            self.repository,
            session_id="session-1",
            data=self.decision_packet(),
        )
        self.assertFalse(changed)
        self.assertEqual(retried, task)

        response = "Cancel just the selected occurrence."
        task, created = start_or_update_task(
            self.repository,
            session_id="session-1",
            turn_id="turn-2",
            prompt=response,
        )

        self.assertFalse(created)
        self.assertEqual(task.session_id, "session-1")
        self.assertEqual(task.original_prompt, "Implement recurring bookings")
        self.assertEqual(task.phase, PHASE_RESOLVING_DECISION)
        assert task.pending_decision is not None
        self.assertEqual(task.pending_decision.response, response)
        self.assertEqual(task.pending_decision.response_turn_id, "turn-2")
        with self.assertRaisesRegex(NorthstarError, "resolve"):
            record_intent(
                self.repository, session_id="session-1", data=self.intent()
            )

        resolution = "Cancellation affects only the selected occurrence."
        task, changed = resolve_decision(
            self.repository,
            session_id="session-1",
            data={"resolution": resolution},
        )

        self.assertTrue(changed)
        self.assertIsNone(task.pending_decision)
        self.assertEqual(task.phase, PHASE_AWAITING_INTENT)
        self.assertEqual(len(task.resolved_decisions), 1)
        self.assertEqual(task.resolved_decisions[0].response, response)
        self.assertEqual(task.resolved_decisions[0].resolution, resolution)
        task, _ = record_intent(
            self.repository, session_id="session-1", data=self.intent()
        )
        self.assertEqual(task.phase, PHASE_EXECUTING)
        self.assertTrue(task.intent_is_current)
        self.assertEqual(load_task(self.repository, "session-1"), task)

    def test_decision_packet_must_be_complete_and_only_one_may_be_active(self) -> None:
        start_or_update_task(
            self.repository,
            session_id="session-1",
            turn_id="turn-1",
            prompt="Implement recurring bookings",
        )
        record_intent(
            self.repository, session_id="session-1", data=self.intent()
        )
        incomplete = self.decision_packet()
        incomplete.pop("recommendation")

        with self.assertRaisesRegex(NorthstarError, "exactly"):
            open_decision(
                self.repository, session_id="session-1", data=incomplete
            )

        open_decision(
            self.repository,
            session_id="session-1",
            data=self.decision_packet(),
        )
        different = self.decision_packet()
        different["decision"] = "Should recurrence default to weekly?"
        with self.assertRaisesRegex(NorthstarError, "one active human decision"):
            open_decision(
                self.repository, session_id="session-1", data=different
            )

    def test_frozen_versions_migrate_to_current_semantics(self) -> None:
        fixtures = sorted(self.FIXTURE_DIRECTORY.glob("v*.json"))
        fixture_versions = {
            int(path.stem.removeprefix("v")) for path in fixtures
        }
        self.assertEqual(fixture_versions, set(SUPPORTED_TASK_VERSIONS))
        self.assertEqual(
            SUPPORTED_TASK_VERSIONS, frozenset(range(1, TASK_VERSION + 1))
        )

        for fixture in fixtures:
            with self.subTest(fixture=fixture.name):
                frozen_bytes = fixture.read_bytes()
                frozen_data = json.loads(frozen_bytes)
                self.assertEqual(
                    frozen_data["version"], int(fixture.stem.removeprefix("v"))
                )
                session_id = frozen_data["session_id"]
                path = task_path(self.repository, session_id)
                path.write_bytes(frozen_bytes)
                try:
                    task = load_task(self.repository, session_id)
                    self.assertEqual(task.version, TASK_VERSION)
                    self.assertEqual(task.session_id, session_id)
                    self.assertEqual(task.original_prompt, frozen_data["original_prompt"])
                    self.assertEqual(
                        [message.prompt for message in task.user_messages],
                        [message["prompt"] for message in frozen_data["user_messages"]],
                    )
                    self.assertEqual(path.read_bytes(), frozen_bytes)

                    if frozen_data["version"] < 4:
                        self.assertEqual(task.lifecycle, LIFECYCLE_IMPLEMENTATION)
                    if frozen_data["version"] == 1:
                        self.assertIsNone(task.evidence)
                        self.assertIsNone(task.admission)
                        self.assertEqual(task.resolved_decisions, ())
                    if frozen_data["version"] == 2:
                        self.assertEqual(
                            task.admission.fingerprint,
                            "2" * 64,
                        )
                        self.assertEqual(task.resolved_decisions, ())
                    if frozen_data["version"] == 3:
                        self.assertEqual(len(task.resolved_decisions), 1)
                        self.assertEqual(
                            task.resolved_decisions[0].resolution,
                            "Cancellation affects only the selected occurrence.",
                        )
                    if frozen_data["version"] == 4:
                        self.assertEqual(task.lifecycle, LIFECYCLE_LIGHTWEIGHT)

                    updated, created = start_or_update_task(
                        self.repository,
                        session_id=session_id,
                        turn_id="post-upgrade-turn",
                        prompt="Continue with the current Northstar version.",
                    )
                    self.assertFalse(created)
                    self.assertEqual(updated.version, TASK_VERSION)
                    self.assertEqual(load_task(self.repository, session_id), updated)
                    written = json.loads(path.read_text(encoding="utf-8"))
                    self.assertEqual(written, encode_task(updated))
                    self.assertEqual(written["version"], TASK_VERSION)
                finally:
                    path.unlink(missing_ok=True)

    def test_current_decoder_defaults_additive_fields(self) -> None:
        data = json.loads((self.FIXTURE_DIRECTORY / "v1.json").read_text())
        data["version"] = TASK_VERSION
        path = task_path(self.repository, data["session_id"])
        path.write_text(json.dumps(data), encoding="utf-8")

        task = load_task(self.repository, data["session_id"])

        self.assertEqual(task.version, TASK_VERSION)
        self.assertEqual(task.lifecycle, LIFECYCLE_IMPLEMENTATION)
        self.assertIsNone(task.pending_decision)
        self.assertEqual(task.resolved_decisions, ())
        self.assertIsNone(task.evidence)
        self.assertIsNone(task.admission)

    def test_current_fields_are_authoritative_over_historical_audit_details(self) -> None:
        data = json.loads((self.FIXTURE_DIRECTORY / "v3.json").read_text())
        for event in data["events"]:
            if event["type"] == "intent_updated":
                event["intent"]["goal"] = "Stale audit-only goal"
            if event["type"] == "decision_resolved":
                event["resolution"] = "Stale audit-only resolution"
            if event["type"] == "admission_recorded":
                event["reasons"] = ["Stale audit-only reason"]
        path = task_path(self.repository, data["session_id"])
        path.write_text(json.dumps(data), encoding="utf-8")

        task = load_task(self.repository, data["session_id"])

        self.assertEqual(task.intent.goal, "Implement recurring bookings")
        self.assertEqual(
            task.resolved_decisions[0].resolution,
            "Cancellation affects only the selected occurrence.",
        )
        self.assertEqual(
            task.admission.reasons,
            ("The resolved cancellation semantics are reflected in the implementation.",),
        )
        self.assertNotIn("intent", next(
            event for event in task.events if event["type"] == "intent_updated"
        ))


if __name__ == "__main__":
    unittest.main()
