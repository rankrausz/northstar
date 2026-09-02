from __future__ import annotations

import json
import unittest
from dataclasses import replace
from pathlib import Path

from baloosh.protocol import (
    ADMISSION_DIFF_EXCERPT_MAX_BYTES,
    ADMISSION_DIFF_STAT_MAX_BYTES,
    INITIAL_PROTOCOL_MAX_CHARS,
    INITIAL_PROTOCOL_MAX_WORDS,
    admission_protocol,
    command,
    completion_protocol,
    decision_resolution_protocol,
    handoff_admission_protocol,
    initial_session_protocol,
    intent_refresh_protocol,
    json_shape,
    promotion_protocol,
)
from baloosh.task_models import (
    ADMISSION_FIELDS,
    Admission,
    DECISION_PACKET_FIELDS,
    DECISION_RESOLUTION_FIELDS,
    INTENT_FIELDS,
    LIFECYCLE_IMPLEMENTATION,
    PHASE_EXECUTING,
    TASK_VERSION,
    Evidence,
    Intent,
    Task,
    UserMessage,
)


class ProtocolTests(unittest.TestCase):
    GOLDEN_DIRECTORY = Path(__file__).parent / "golden" / "protocol"

    def test_every_protocol_state_matches_its_golden_file(self) -> None:
        states = {
            "initial": initial_session_protocol("session-1"),
            "promotion": promotion_protocol("session-1"),
            "intent_refresh": intent_refresh_protocol("session-1"),
            "decision_resolution": decision_resolution_protocol("session-1"),
            "completion": completion_protocol(
                "the working tree is dirty and the task changes are not committed"
            ),
            "admission": admission_protocol(self.admission_task()),
            "handoff": handoff_admission_protocol(
                self.admission_task(),
                Admission(
                    "feedface",
                    "admitted",
                    ("The implementation satisfies the task",),
                    "2026-09-01T00:01:00Z",
                    "agent",
                ),
            ),
        }

        self.assertEqual(
            set(states),
            {path.stem for path in self.GOLDEN_DIRECTORY.glob("*.txt")},
        )
        for state, actual in states.items():
            with self.subTest(state=state):
                expected = (self.GOLDEN_DIRECTORY / f"{state}.txt").read_text(
                    encoding="utf-8"
                ).rstrip("\n")
                self.assertEqual(actual, expected)

    def test_initial_protocol_has_explicit_character_and_word_budgets(self) -> None:
        protocol = initial_session_protocol("session-1")

        self.assertLessEqual(len(protocol), INITIAL_PROTOCOL_MAX_CHARS)
        self.assertLessEqual(len(protocol.split()), INITIAL_PROTOCOL_MAX_WORDS)

    def test_admission_diff_excerpt_has_an_explicit_byte_budget(self) -> None:
        task = self.admission_task()
        assert task.evidence is not None
        large_diff = "head\n" + "middle\n" * 10_000 + "tail\n"
        large_stat = " a/changed-file | 1 +\n" * 1_000
        task = replace(
            task,
            evidence=replace(
                task.evidence,
                tracked_diff=large_diff,
                tracked_diff_size_bytes=len(large_diff.encode("utf-8")),
                tracked_diff_stat=large_stat,
            ),
        )

        protocol = admission_protocol(task)
        encoded = protocol.split("<baloosh_admission_packet>\n", 1)[1].split(
            "\n</baloosh_admission_packet>", 1
        )[0]
        packet = json.loads(encoded)
        excerpt = packet["tracked_diff_excerpt"]
        stat = packet["tracked_diff_stat"]

        self.assertLessEqual(
            len(json.dumps(excerpt, ensure_ascii=False).encode("utf-8")),
            ADMISSION_DIFF_EXCERPT_MAX_BYTES,
        )
        self.assertLessEqual(
            len(json.dumps(stat, ensure_ascii=False).encode("utf-8")),
            ADMISSION_DIFF_STAT_MAX_BYTES,
        )
        self.assertTrue(packet["tracked_diff_summary"]["semantic_excerpt_truncated"])
        self.assertTrue(packet["tracked_diff_summary"]["semantic_stat_truncated"])
        self.assertIn("head", excerpt)
        self.assertIn("tail", excerpt)
        self.assertIn("read the full diff", excerpt)
        self.assertNotIn(large_diff, protocol)

    def test_protocol_is_progressive(self) -> None:
        initial = initial_session_protocol("session-1")
        promoted = promotion_protocol("session-1")
        resolving = decision_resolution_protocol("session-1")

        for deferred_topic in ("decision open", "admission", "commit", "handoff"):
            self.assertNotIn(deferred_topic, initial)
        for stop_topic in ("admission", "commit", "handoff"):
            self.assertNotIn(stop_topic, promoted)
        self.assertIn("Work autonomously", promoted)
        self.assertIn("human-owned choice", promoted)
        self.assertNotIn("user-visible behavior", resolving)
        self.assertNotIn("admission", resolving)
        self.assertNotIn("completion", resolving)
        self.assertIn("--unchanged", intent_refresh_protocol("session-1"))

    def test_commands_and_json_shapes_use_canonical_definitions(self) -> None:
        self.assertEqual(
            command("decision_open", "session with spaces"),
            "baloosh decision open --session-id 'session with spaces'",
        )
        for fields in (
            INTENT_FIELDS,
            DECISION_PACKET_FIELDS,
            DECISION_RESOLUTION_FIELDS,
            ADMISSION_FIELDS,
        ):
            with self.subTest(fields=fields):
                self.assertEqual(tuple(json.loads(json_shape(fields))), fields)

    @staticmethod
    def admission_task() -> Task:
        return Task(
            version=TASK_VERSION,
            session_id="session-1",
            starting_commit="abc123",
            working_tree_clean=True,
            lightweight_start_fingerprint=None,
            lifecycle=LIFECYCLE_IMPLEMENTATION,
            original_prompt="Implement recurring bookings",
            user_messages=(
                UserMessage("turn-1", "Implement recurring bookings"),
            ),
            intent=Intent(
                "Implement recurring bookings",
                ("Preserve cancellation behavior",),
                (),
                (),
            ),
            intent_message_count=1,
            pending_decision=None,
            resolved_decisions=(),
            phase=PHASE_EXECUTING,
            evidence=Evidence(
                "feedface",
                "2026-09-01T00:00:00Z",
                "Done — recurring bookings are ready.",
                "diff --git a/a b/a\n",
                len("diff --git a/a b/a\n"),
                " a | 1 +\n 1 file changed, 1 insertion(+)\n",
                False,
                (),
                0,
                False,
                (),
            ),
            check_artifacts=("tests/__pycache__/test_claim.cpython-313.pyc",),
            admission=None,
            review_requested_fingerprint=None,
            stop_blocker=None,
            events=(),
        )


if __name__ == "__main__":
    unittest.main()
