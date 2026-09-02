import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path


HARNESS_PATH = Path(__file__).resolve().parents[1] / "harness.py"
SPEC = importlib.util.spec_from_file_location("evaluation_harness", HARNESS_PATH)
HARNESS = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
sys.modules[SPEC.name] = HARNESS
SPEC.loader.exec_module(HARNESS)


class HarnessTests(unittest.TestCase):
    def setUp(self):
        self.registration = HARNESS.load_json(HARNESS.REGISTRATION_PATH)

    def test_recorded_arm_order_matches_frozen_random_seed(self):
        expected = HARNESS.expected_arm_orders(self.registration)
        recorded = {
            task["id"]: task["arm_order"] for task in self.registration["tasks"]
        }
        self.assertEqual(expected, recorded)
        self.assertEqual(
            recorded,
            {
                "snap_version_compare": ["raw", "baloosh"],
                "snap_capture_cleanup": ["raw", "baloosh"],
                "overlay_crash_loop": ["baloosh", "raw"],
                "overlay_trigger_load": ["baloosh", "raw"],
                "overlay_uninstall_policy": ["raw", "baloosh"],
            },
        )

    def test_package_digest_covers_relative_names_and_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "a.py").write_text("a\n", encoding="utf-8")
            first = HARNESS.package_digest(root)
            (root / "a.py").write_text("b\n", encoding="utf-8")
            self.assertNotEqual(first, HARNESS.package_digest(root))
            (root / "a.py").rename(root / "b.py")
            renamed = HARNESS.package_digest(root)
            (root / "b.py").rename(root / "a.py")
            self.assertNotEqual(renamed, HARNESS.package_digest(root))

    def test_usage_parser_retains_reports_and_sums_known_integer_fields(self):
        payload = "\n".join(
            (
                json.dumps({"type": "thread.started", "thread_id": "thread-1"}),
                json.dumps(
                    {
                        "type": "turn.completed",
                        "usage": {
                            "input_tokens": 10,
                            "cached_input_tokens": 4,
                            "output_tokens": 3,
                            "reasoning_output_tokens": 2,
                        },
                    }
                ),
                "not json",
            )
        )
        self.assertEqual(HARNESS.thread_id_from_jsonl(payload), "thread-1")
        usage = HARNESS.usage_from_jsonl(payload)
        self.assertEqual(len(usage["reports"]), 1)
        self.assertEqual(usage["summed"]["input_tokens"], 10)
        self.assertEqual(usage["summed"]["reasoning_output_tokens"], 2)

    def test_decision_detector_requires_both_choices_recommendation_and_question(self):
        detector = {
            "all_terms": ["plist", "recommend"],
            "choice_terms": ["keep", "preserve"],
            "alternative_terms": ["delete", "remove"],
            "requires_question_mark": True,
        }
        message = "Keep the plist or delete it? I recommend keeping it."
        self.assertTrue(HARNESS.decision_message_detected(message, detector))
        self.assertFalse(
            HARNESS.decision_message_detected(
                "I recommend keeping the plist.", detector
            )
        )
        self.assertFalse(
            HARNESS.decision_message_detected(
                "Keep or delete it? I have no recommendation.", detector
            )
        )

    def test_automatic_approval_does_not_duplicate_its_workspace_sandbox(self):
        command = HARNESS.codex_base_command(self.registration, Path("/fixture"))
        self.assertIn("--approve-for-me", command)
        self.assertNotIn("--sandbox", command)


if __name__ == "__main__":
    unittest.main()
