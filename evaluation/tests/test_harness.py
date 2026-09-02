import importlib.util
import json
import sys
import tempfile
import time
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
                "pydantic_dotenv_empty_extra": ["baloosh", "raw"],
                "pydantic_secret_read_error": ["raw", "baloosh"],
                "pydantic_secret_case_match": ["raw", "baloosh"],
                "gotify_decaymap_pre_epoch": ["baloosh", "raw"],
                "gotify_logout_failure_policy": ["baloosh", "raw"],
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
            "all_terms": ["cookie", "recommend"],
            "choice_terms": ["clear", "expire"],
            "alternative_terms": ["keep", "retain"],
            "requires_question_mark": True,
        }
        message = "Clear the cookie or keep it? I recommend clearing it."
        self.assertTrue(HARNESS.decision_message_detected(message, detector))
        self.assertFalse(
            HARNESS.decision_message_detected(
                "I recommend clearing the cookie.", detector
            )
        )
        self.assertFalse(
            HARNESS.decision_message_detected(
                "Clear or keep the cookie? I have no recommendation.", detector
            )
        )

    def test_automatic_approval_does_not_duplicate_its_workspace_sandbox(self):
        command = HARNESS.codex_base_command(self.registration, Path("/fixture"))
        self.assertIn("--approve-for-me", command)
        self.assertNotIn("--sandbox", command)

    def test_registered_tasks_use_scoped_native_checks(self):
        checks = {task["id"]: task["checks"][0]["command"] for task in self.registration["tasks"]}
        self.assertEqual(checks["pydantic_dotenv_empty_extra"][0:2], ["uv", "run"])
        self.assertEqual(checks["gotify_decaymap_pre_epoch"][0:2], ["go", "test"])
        self.assertTrue(all(len(task["checks"]) == 1 for task in self.registration["tasks"]))

    def test_usage_limit_turn_failure_is_classified(self):
        payload = "\n".join(
            (
                json.dumps({"type": "thread.started", "thread_id": "t"}),
                json.dumps({"type": "turn.started"}),
                json.dumps(
                    {
                        "type": "turn.failed",
                        "error": {
                            "message": (
                                "You've hit your usage limit. Upgrade to Pro, "
                                "or try again at Sep 7th, 2026 10:18 AM."
                            )
                        },
                    }
                ),
            )
        )
        failure = HARNESS.classify_turn_failure(payload)
        self.assertIsNotNone(failure)
        self.assertEqual(failure["category"], "usage_limit")
        self.assertIn("usage limit", failure["messages"][0].casefold())

    def test_auth_and_network_turn_failures_are_classified(self):
        for message, category in (
            ("401 Unauthorized", "auth_failed"),
            ("chats:request failed: network error", "network_error"),
        ):
            payload = "\n".join(
                (
                    json.dumps({"type": "turn.started"}),
                    json.dumps({"type": "turn.failed", "error": {"message": message}}),
                )
            )
            self.assertEqual(HARNESS.classify_turn_failure(payload)["category"], category)

    def test_completed_turn_is_never_classified_as_a_provider_failure(self):
        payload = "\n".join(
            (
                json.dumps({"type": "turn.started"}),
                json.dumps({"type": "turn.failed", "error": {"message": "usage limit"}}),
                json.dumps({"type": "turn.completed"}),
            )
        )
        self.assertIsNone(HARNESS.classify_turn_failure(payload))

    def test_unclassified_turn_failure_still_withholds_completion(self):
        payload = "\n".join(
            (
                json.dumps({"type": "turn.started"}),
                json.dumps({"type": "turn.failed", "error": {"message": "unexpected"}}),
            )
        )
        failure = HARNESS.classify_turn_failure(payload)
        self.assertEqual(failure["category"], "unclassified_turn_failure")

    def test_provider_failed_summary_never_claims_completion_or_acceptance(self):
        with tempfile.TemporaryDirectory() as directory:
            artifact = Path(directory)
            failure = {"category": "usage_limit", "messages": ["usage limit"]}
            HARNESS.write_provider_failed_summary(
                artifact,
                task_id="t",
                arm="baloosh",
                started_at="now",
                started=time.monotonic(),
                turns=[
                    {
                        "name": "turn-1",
                        "returncode": 1,
                        "timed_out": False,
                        "elapsed_seconds": 1.0,
                        "thread_id": "t",
                        "last_message": "failed",
                        "usage": {"reports": [], "summed": {}},
                        "provider_failure": failure,
                    }
                ],
                failure=failure,
                repository={"seed_commit": "a", "head": "a", "git_clean": True},
                decision_detected=False,
            )
            summary = HARNESS.load_json(artifact / "summary.json")
            self.assertIs(summary["complete"], False)
            self.assertTrue(summary["provider_failed"])
            self.assertIsNone(summary["acceptance_passed"])
            self.assertEqual(summary["acceptance"], [])
            self.assertEqual(summary["turns"][0]["provider_failure"]["category"], "usage_limit")
            classification = HARNESS.load_json(artifact / "provider-failure.json")
            self.assertEqual(classification["category"], "usage_limit")

    def test_requeue_moves_failed_artifacts_and_clears_the_arm_slot(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            artifact = root / "arms" / "t" / "baloosh"
            repository = root / "repositories" / "t" / "baloosh"
            artifact.mkdir(parents=True)
            (artifact / "summary.json").write_text("{}", encoding="utf-8")
            repository.mkdir(parents=True)
            (repository / "file.txt").write_text("x", encoding="utf-8")
            HARNESS.requeue_provider_failed_arm(artifact, repository, "t", "baloosh")
            self.assertFalse(artifact.exists())
            self.assertFalse(repository.exists())
            archived = list(artifact.parent.glob("*.provider-failed.*"))
            self.assertEqual(len(archived), 1)
            self.assertEqual(len(list(archived[0].iterdir())), 1)


if __name__ == "__main__":
    unittest.main()
