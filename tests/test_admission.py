from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from baloosh.admission import (
    MAX_CHECK_OUTPUT_BYTES,
    MAX_DIFF_BYTES,
    MAX_UNTRACKED_CONTENT_BYTES,
    collect_evidence,
    record_agent_admission,
    render_admission_request,
    run_check,
    snapshot_repository,
)
from baloosh.core import (
    CONFIG_RELATIVE_PATH,
    Check,
    Config,
    BalooshError,
    initialize,
    status,
)
from baloosh.hooks import handle_hook
from baloosh.tasks import (
    ADMISSION_ADMITTED,
    ADMISSION_WITHHELD,
    CHECK_AMBIGUOUS,
    CHECK_CONFIRMED_FAILURE,
    CHECK_CONFIRMED_SUCCESS,
    CHECK_NOT_VERIFIED,
    load_task,
    open_decision,
    record_intent,
    resolve_decision,
)


class AdmissionTestCase(unittest.TestCase):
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
        with mock.patch("baloosh.core._verify_codex"):
            initialize(self.root)
        self.git("add", ".codex/hooks.json", ".baloosh/config.json")
        self.git("commit", "--quiet", "-m", "Initialize Baloosh")
        self.repository, self.config = status(self.root)

    def git(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *arguments],
            cwd=self.root,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
        )

    def commit_all(self, message: str) -> None:
        self.git("add", "--all")
        self.git("commit", "--quiet", "-m", message)

    def payload(self, event: str, **fields: object) -> bytes:
        data: dict[str, object] = {
            "session_id": "session-1",
            "cwd": str(self.root),
            "hook_event_name": event,
        }
        data.update(fields)
        return json.dumps(data).encode("utf-8")

    def start_task(self) -> None:
        handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit",
                turn_id="turn-1",
                prompt="Implement weekly recurring bookings",
            ),
        )
        record_intent(
            self.repository,
            session_id="session-1",
            data={
                "goal": "Implement weekly recurring bookings",
                "explicit_constraints": ["Preserve cancellation behavior"],
                "explicit_non_goals": ["Monthly recurrence"],
                "unresolved_product_uncertainty": [],
            },
        )

    def stop(
        self,
        *,
        active: bool,
        message: str = (
            "Done — weekly recurring bookings are implemented and verified.\n\n"
            "The requested behavior is in place. The next useful step is to start "
            "the next planned task."
        ),
    ) -> dict[str, object]:
        return handle_hook(
            "Stop",
            self.payload(
                "Stop",
                turn_id="turn-1",
                stop_hook_active=active,
                last_assistant_message=message,
            ),
        )

    def set_checks(self, checks: list[dict[str, object]]) -> None:
        (self.root / CONFIG_RELATIVE_PATH).write_text(
            json.dumps({"version": 1, "checks": checks}), encoding="utf-8"
        )
        self.git("add", str(CONFIG_RELATIVE_PATH))
        self.git("commit", "--quiet", "-m", "Configure checks")
        self.repository, self.config = status(self.root)


class SnapshotAndCheckTests(AdmissionTestCase):
    def test_fingerprint_covers_tracked_and_untracked_content(self) -> None:
        starting_commit = self.git("rev-parse", "HEAD").stdout.strip()
        initial = snapshot_repository(self.repository, starting_commit)

        (self.root / "README.md").write_text("changed\n", encoding="utf-8")
        tracked = snapshot_repository(self.repository, starting_commit)
        (self.root / "new.txt").write_text("untracked\n", encoding="utf-8")
        untracked = snapshot_repository(self.repository, starting_commit)

        self.assertNotEqual(initial.fingerprint, tracked.fingerprint)
        self.assertNotEqual(tracked.fingerprint, untracked.fingerprint)
        self.assertIn("README.md", tracked.tracked_diff)
        self.assertEqual(untracked.untracked_files[0].path, "new.txt")
        self.assertEqual(untracked.untracked_files[0].content, "untracked\n")

    def test_large_tracked_diff_preview_is_bounded_but_fingerprint_is_exact(self) -> None:
        large_path = self.root / "large.txt"
        size = MAX_DIFF_BYTES * 4
        large_path.write_text("a" * size + "\n", encoding="utf-8")
        self.commit_all("Add large tracked file")
        starting_commit = self.git("rev-parse", "HEAD").stdout.strip()

        first_content = "b" * size + "\n"
        large_path.write_text(first_content, encoding="utf-8")
        with mock.patch("baloosh.admission.MAX_DIFF_BYTES", 64):
            first = snapshot_repository(self.repository, starting_commit)
        second_content = first_content[: size // 2] + "c" + first_content[size // 2 + 1 :]
        large_path.write_text(second_content, encoding="utf-8")
        with mock.patch("baloosh.admission.MAX_DIFF_BYTES", 64):
            second = snapshot_repository(self.repository, starting_commit)

        self.assertTrue(first.tracked_diff_truncated)
        self.assertLessEqual(len(first.tracked_diff.encode("utf-8")), 64)
        self.assertEqual(first.tracked_diff, second.tracked_diff)
        self.assertNotEqual(first.fingerprint, second.fingerprint)

    def test_large_untracked_file_hash_is_exact_and_preview_is_bounded(self) -> None:
        starting_commit = self.git("rev-parse", "HEAD").stdout.strip()
        content = b"x" * (MAX_UNTRACKED_CONTENT_BYTES * 2)
        path = self.root / "large-untracked.txt"
        path.write_bytes(content)

        first = snapshot_repository(self.repository, starting_commit)
        item = first.untracked_files[0]

        self.assertEqual(item.sha256, hashlib.sha256(content).hexdigest())
        self.assertEqual(item.size_bytes, len(content))
        self.assertEqual(len(item.content.encode("utf-8")), MAX_UNTRACKED_CONTENT_BYTES)
        self.assertTrue(item.content_truncated)

        changed = (
            content[: MAX_UNTRACKED_CONTENT_BYTES + 10]
            + b"y"
            + content[MAX_UNTRACKED_CONTENT_BYTES + 11 :]
        )
        path.write_bytes(changed)
        second = snapshot_repository(self.repository, starting_commit)
        self.assertEqual(item.content, second.untracked_files[0].content)
        self.assertNotEqual(first.fingerprint, second.fingerprint)

    def test_binary_and_symlink_evidence_preserves_existing_semantics(self) -> None:
        starting_commit = self.git("rev-parse", "HEAD").stdout.strip()
        binary = b"before\0after"
        (self.root / "binary.dat").write_bytes(binary)
        os.symlink("README.md", self.root / "readme-link")

        snapshot = snapshot_repository(self.repository, starting_commit)
        by_path = {item.path: item for item in snapshot.untracked_files}

        self.assertIsNone(by_path["binary.dat"].content)
        self.assertEqual(by_path["binary.dat"].kind, "file")
        self.assertEqual(by_path["binary.dat"].sha256, hashlib.sha256(binary).hexdigest())
        self.assertEqual(by_path["readme-link"].kind, "symlink")
        self.assertEqual(by_path["readme-link"].content, "README.md")

    def test_untracked_file_change_during_streaming_is_rejected(self) -> None:
        starting_commit = self.git("rev-parse", "HEAD").stdout.strip()
        (self.root / "changing.txt").write_bytes(b"initial content")

        with mock.patch("baloosh.admission._metadata_changed", return_value=True):
            with self.assertRaisesRegex(
                BalooshError, "untracked file changed while it was inspected"
            ):
                snapshot_repository(self.repository, starting_commit)

    def test_untracked_metadata_and_prompt_packet_are_bounded(self) -> None:
        self.start_task()
        for index in range(3):
            (self.root / f"untracked-{index}.txt").write_text(
                f"content {index}\n", encoding="utf-8"
            )
        task = load_task(self.repository, "session-1")

        with mock.patch("baloosh.admission.MAX_UNTRACKED_FILES", 2):
            updated, evidence = collect_evidence(
                self.repository, self.config, task, proposed_final_message="Done"
            )

        self.assertEqual(evidence.untracked_file_count, 3)
        self.assertEqual(len(evidence.untracked_files), 2)
        self.assertTrue(evidence.untracked_files_truncated)
        packet = render_admission_request(updated)
        self.assertIn('"untracked_file_count": 3', packet)
        self.assertIn('"untracked_files_truncated": true', packet)
        self.assertNotIn("untracked-2.txt", packet)

    def test_large_check_output_is_bounded(self) -> None:
        evidence = run_check(
            self.repository,
            Check(
                (
                    sys.executable,
                    "-c",
                    f"import sys; sys.stdout.write('x' * {MAX_CHECK_OUTPUT_BYTES * 4})",
                ),
                5,
            ),
        )

        self.assertEqual(evidence.state, CHECK_CONFIRMED_SUCCESS)
        self.assertTrue(evidence.output_truncated)
        self.assertLessEqual(len(evidence.stdout.encode("utf-8")), MAX_CHECK_OUTPUT_BYTES)

    def test_check_outcomes_distinguish_success_failure_timeout_and_missing(self) -> None:
        success = run_check(
            self.repository, Check((sys.executable, "-c", "print('ok')"), 5)
        )
        failure = run_check(
            self.repository,
            Check((sys.executable, "-c", "raise SystemExit(7)"), 5),
        )
        timeout = run_check(
            self.repository,
            Check((sys.executable, "-c", "import time; time.sleep(2)"), 1),
        )
        missing = run_check(
            self.repository, Check(("definitely-not-a-real-command",), 5)
        )

        self.assertEqual(success.state, CHECK_CONFIRMED_SUCCESS)
        self.assertEqual(success.exit_code, 0)
        self.assertEqual(failure.state, CHECK_CONFIRMED_FAILURE)
        self.assertEqual(failure.exit_code, 7)
        self.assertEqual(timeout.state, CHECK_AMBIGUOUS)
        self.assertIn("timed out", timeout.stderr)
        self.assertEqual(missing.state, CHECK_AMBIGUOUS)
        self.assertIn("could not launch", missing.stderr)

    def test_check_that_rewrites_reviewed_content_is_not_verified(self) -> None:
        self.start_task()
        task = load_task(self.repository, "session-1")
        config = Config(
            version=1,
            checks=(
                Check(
                    (
                        sys.executable,
                        "-c",
                        "from pathlib import Path; "
                        "Path('generated.txt').write_text('x'); "
                        "Path('README.md').write_text('rewritten by the check\\n')",
                    ),
                    5,
                ),
            ),
        )

        updated, evidence = collect_evidence(
            self.repository, config, task, proposed_final_message="Done"
        )

        self.assertEqual(evidence.checks[0].state, CHECK_NOT_VERIFIED)
        self.assertIn("repository changed", evidence.checks[0].stderr)
        self.assertEqual(updated.check_artifacts, ())
        self.assertIn(
            "generated.txt", [item.path for item in evidence.untracked_files]
        )

    def test_check_generated_artifacts_are_attributed_not_ignored(self) -> None:
        self.start_task()
        task = load_task(self.repository, "session-1")
        starting_commit = self.git("rev-parse", "HEAD").stdout.strip()
        before = snapshot_repository(self.repository, starting_commit)
        config = Config(
            version=1,
            checks=(
                Check(
                    (
                        sys.executable,
                        "-c",
                        "from pathlib import Path; "
                        "Path('build-cache').mkdir(); "
                        "Path('build-cache/out.bin').write_bytes(b'\\0generated')",
                    ),
                    5,
                ),
            ),
        )

        updated, evidence = collect_evidence(
            self.repository, config, task, proposed_final_message="Done"
        )

        self.assertEqual(evidence.checks[0].state, CHECK_CONFIRMED_SUCCESS)
        self.assertEqual(evidence.fingerprint, before.fingerprint)
        self.assertEqual(updated.check_artifacts, ("build-cache/out.bin",))
        self.assertEqual(evidence.untracked_files, ())
        self.assertEqual(evidence.untracked_file_count, 0)
        self.assertIn("build-cache/out.bin", render_admission_request(updated))

    def test_attributed_artifact_does_not_hide_a_later_file_at_a_new_path(self) -> None:
        self.start_task()
        task = load_task(self.repository, "session-1")
        config = Config(
            version=1,
            checks=(
                Check(
                    (
                        sys.executable,
                        "-c",
                        "from pathlib import Path; Path('generated.txt').write_text('x')",
                    ),
                    5,
                ),
            ),
        )
        updated, evidence = collect_evidence(
            self.repository, config, task, proposed_final_message="Done"
        )
        self.assertEqual(updated.check_artifacts, ("generated.txt",))

        (self.root / "stray.txt").write_text("authored later\n", encoding="utf-8")
        current = snapshot_repository(
            self.repository,
            task.starting_commit,
            check_artifacts=updated.check_artifacts,
        )

        self.assertNotEqual(current.fingerprint, evidence.fingerprint)
        self.assertEqual(current.untracked_paths, ("stray.txt",))


class CheckArtifactStopTests(AdmissionTestCase):
    """The observed V0 integration failure: the check mutates the repository.

    `python -m unittest` writes bytecode caches next to the test modules it
    imports. Before check artifacts were attributed, that ordinary passing run
    changed the fingerprint of the evidence it belonged to, so the check was
    reported as not verified, completion was withheld, and every repair attempt
    regenerated the same bytecode.
    """

    def setUp(self) -> None:
        super().setUp()
        tests_directory = self.root / "tests"
        tests_directory.mkdir()
        (tests_directory / "test_claim.py").write_text(
            "import unittest\n\n\n"
            "class ClaimTests(unittest.TestCase):\n"
            "    def test_claim_is_recorded(self) -> None:\n"
            "        self.assertTrue(True)\n",
            encoding="utf-8",
        )
        self.commit_all("Add acceptance tests")
        self.set_checks(
            [
                {
                    "command": [
                        sys.executable,
                        "-m",
                        "unittest",
                        "discover",
                        "-s",
                        "tests",
                    ],
                    "timeout_seconds": 60,
                }
            ]
        )
        # The bytecode side effect is the subject of this fixture, so it must not
        # depend on how the outer test process was invoked.
        environment = mock.patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop("PYTHONDONTWRITEBYTECODE", None)

    def bytecode_files(self) -> list[Path]:
        return sorted((self.root / "tests" / "__pycache__").glob("*.pyc"))

    def test_passing_check_yields_one_fingerprint_and_one_admission(self) -> None:
        self.start_task()
        (self.root / "claim.py").write_text("def claim():\n    return True\n", encoding="utf-8")
        self.commit_all("Implement the claim function")
        task = load_task(self.repository, "session-1")
        before = snapshot_repository(self.repository, task.starting_commit)

        review = self.stop(active=False)

        self.assertTrue(self.bytecode_files(), "the check did not generate bytecode")
        self.assertEqual(review["decision"], "block")
        self.assertIn("baloosh_admission_packet", review["reason"])
        reviewed = load_task(self.repository, "session-1")
        assert reviewed.evidence is not None
        self.assertEqual(reviewed.evidence.checks[0].state, CHECK_CONFIRMED_SUCCESS)
        self.assertEqual(reviewed.evidence.fingerprint, before.fingerprint)
        self.assertEqual(
            reviewed.check_artifacts,
            tuple(
                f"tests/__pycache__/{path.name}" for path in self.bytecode_files()
            ),
        )

        record_agent_admission(
            self.repository,
            session_id="session-1",
            data={
                "fingerprint": reviewed.evidence.fingerprint,
                "status": ADMISSION_ADMITTED,
                "reasons": ["The claim function satisfies the goal and its tests"],
            },
        )

        self.assertEqual(self.stop(active=True), {})
        final = load_task(self.repository, "session-1")
        self.assertEqual(final.admission.status, ADMISSION_ADMITTED)
        self.assertEqual(
            [
                event["type"]
                for event in final.events
                if event["type"] in {"evidence_collected", "admission_recorded"}
            ],
            ["evidence_collected", "admission_recorded"],
        )
        self.assertEqual(
            [
                event["type"]
                for event in final.events
                if event["type"] == "stop_blocker_recorded"
            ],
            ["stop_blocker_recorded"],
        )

    def test_repeated_check_runs_keep_the_same_fingerprint(self) -> None:
        self.start_task()
        (self.root / "claim.py").write_text("def claim():\n    return True\n", encoding="utf-8")
        self.commit_all("Implement the claim function")

        first_message = (
            "Done — the claim function is implemented and its tests pass.\n\n"
            "The next useful step is to start the next planned task."
        )
        self.stop(active=False, message=first_message)
        first = load_task(self.repository, "session-1")
        assert first.evidence is not None
        record_agent_admission(
            self.repository,
            session_id="session-1",
            data={
                "fingerprint": first.evidence.fingerprint,
                "status": ADMISSION_ADMITTED,
                "reasons": ["The implementation and handoff satisfy the task"],
            },
        )

        changed_message = first_message.replace(
            "start the next planned task", "deploy the completed change"
        )
        second_review = self.stop(active=True, message=changed_message)

        self.assertEqual(second_review["decision"], "block")
        second = load_task(self.repository, "session-1")
        assert second.evidence is not None
        self.assertEqual(second.evidence.checks[0].state, CHECK_CONFIRMED_SUCCESS)
        self.assertEqual(second.evidence.fingerprint, first.evidence.fingerprint)
        self.assertEqual(second.check_artifacts, first.check_artifacts)
        self.assertEqual(second.evidence.checks, first.evidence.checks)
        self.assertIn("baloosh_handoff_packet", second_review["reason"])
        event_types = [event["type"] for event in second.events]
        self.assertEqual(event_types.count("evidence_collected"), 1)
        self.assertEqual(event_types.count("handoff_evidence_reused"), 1)

    def test_source_edit_during_the_check_still_invalidates_the_result(self) -> None:
        self.start_task()
        claim = self.root / "claim.py"
        claim.write_text("def claim():\n    return True\n", encoding="utf-8")
        self.commit_all("Implement the claim function")
        self.set_checks(
            [
                {
                    "command": [
                        sys.executable,
                        "-c",
                        "import subprocess, sys, pathlib; "
                        "subprocess.run("
                        "[sys.executable, '-m', 'unittest', 'discover', '-s', 'tests'], "
                        "check=True); "
                        "pathlib.Path('claim.py').write_text("
                        "'def claim():\\n    return False\\n')",
                    ],
                    "timeout_seconds": 60,
                }
            ]
        )

        response = self.stop(active=False)

        self.assertTrue(self.bytecode_files(), "the check did not generate bytecode")
        self.assertEqual(response["decision"], "block")
        self.assertNotIn("baloosh_admission_packet", response["reason"])
        self.assertIn(CHECK_NOT_VERIFIED, response["reason"])
        task = load_task(self.repository, "session-1")
        self.assertEqual(task.check_artifacts, ())


class StopAdmissionTests(AdmissionTestCase):
    def test_stop_continues_until_current_fingerprint_is_admitted(self) -> None:
        self.start_task()
        (self.root / "feature.txt").write_text("weekly\n", encoding="utf-8")
        self.commit_all("Implement weekly recurrence")

        review = self.stop(active=False)

        self.assertEqual(review["decision"], "block")
        self.assertIn("baloosh_admission_packet", review["reason"])
        task = load_task(self.repository, "session-1")
        assert task.evidence is not None
        record_agent_admission(
            self.repository,
            session_id="session-1",
            data={
                "fingerprint": task.evidence.fingerprint,
                "status": ADMISSION_ADMITTED,
                "reasons": ["Goal and constraints are satisfied with focused scope"],
            },
        )

        self.assertEqual(self.stop(active=True), {})

    def test_changed_handoff_is_reviewed_again_after_admission(self) -> None:
        self.start_task()
        (self.root / "feature.txt").write_text("weekly\n", encoding="utf-8")
        self.commit_all("Implement weekly recurrence")
        first_message = (
            "All set — weekly recurring bookings are implemented and verified.\n\n"
            "The next useful step is to start the next planned task."
        )
        self.stop(active=False, message=first_message)
        task = load_task(self.repository, "session-1")
        assert task.evidence is not None
        record_agent_admission(
            self.repository,
            session_id="session-1",
            data={
                "fingerprint": task.evidence.fingerprint,
                "status": ADMISSION_ADMITTED,
                "reasons": ["The implementation and handoff satisfy the task"],
            },
        )

        changed_message = first_message.replace(
            "start the next planned task", "deploy the completed change"
        )
        response = self.stop(active=True, message=changed_message)

        self.assertEqual(response["decision"], "block")
        self.assertIn("baloosh_handoff_packet", response["reason"])
        self.assertNotIn("tracked_diff_excerpt", response["reason"])
        refreshed = load_task(self.repository, "session-1")
        assert refreshed.evidence is not None
        self.assertEqual(refreshed.evidence.proposed_final_message, changed_message)
        self.assertIsNone(refreshed.admission)

    def test_withheld_constraint_violation_is_repaired_and_reviewed_again(self) -> None:
        self.start_task()
        feature = self.root / "feature.txt"
        feature.write_text("monthly recurrence\n", encoding="utf-8")
        self.commit_all("Implement incorrect recurrence")
        self.stop(active=False)
        first = load_task(self.repository, "session-1")
        assert first.evidence is not None
        first_fingerprint = first.evidence.fingerprint
        record_agent_admission(
            self.repository,
            session_id="session-1",
            data={
                "fingerprint": first_fingerprint,
                "status": ADMISSION_WITHHELD,
                "reasons": ["Monthly recurrence violates an explicit non-goal"],
            },
        )

        feature.write_text("weekly recurrence\n", encoding="utf-8")
        self.commit_all("Repair recurrence behavior")
        second_review = self.stop(active=True)
        self.assertEqual(second_review["decision"], "block")
        second = load_task(self.repository, "session-1")
        assert second.evidence is not None
        self.assertNotEqual(second.evidence.fingerprint, first_fingerprint)
        record_agent_admission(
            self.repository,
            session_id="session-1",
            data={
                "fingerprint": second.evidence.fingerprint,
                "status": ADMISSION_ADMITTED,
                "reasons": ["The repair now satisfies the weekly-only constraint"],
            },
        )

        self.assertEqual(self.stop(active=True), {})
        final = load_task(self.repository, "session-1")
        self.assertEqual(final.admission.status, ADMISSION_ADMITTED)
        self.assertEqual(len(final.user_messages), 1)

    def test_diff_that_conflicts_with_resolved_decision_is_withheld(self) -> None:
        self.start_task()
        open_decision(
            self.repository,
            session_id="session-1",
            data={
                "decision": "What should cancelling an occurrence affect?",
                "why_it_matters": "This determines user-visible data behavior.",
                "options": [
                    "Only the selected occurrence",
                    "The selected and all future occurrences",
                ],
                "recommendation": "Only the selected occurrence.",
                "why_this_belongs_to_human": (
                    "The repository does not establish the intended semantics."
                ),
            },
        )
        handle_hook(
            "UserPromptSubmit",
            self.payload(
                "UserPromptSubmit",
                turn_id="turn-2",
                prompt="Only the selected occurrence.",
            ),
        )
        resolve_decision(
            self.repository,
            session_id="session-1",
            data={
                "resolution": "Cancellation affects only the selected occurrence."
            },
        )
        record_intent(
            self.repository,
            session_id="session-1",
            data={
                "goal": "Implement weekly recurring bookings",
                "explicit_constraints": ["Preserve cancellation behavior"],
                "explicit_non_goals": ["Monthly recurrence"],
                "unresolved_product_uncertainty": [],
            },
        )
        (self.root / "feature.txt").write_text(
            "cancelling deletes this and every future occurrence\n",
            encoding="utf-8",
        )
        self.commit_all("Implement cancellation behavior")

        review = self.stop(active=False)

        self.assertIn("resolved_decisions", review["reason"])
        self.assertIn("Only the selected occurrence.", review["reason"])
        self.assertIn(
            "Cancellation affects only the selected occurrence.", review["reason"]
        )
        self.assertIn("consistency with every resolved", review["reason"])
        self.assertIn("brief natural completion handoff", review["reason"])
        self.assertIn(
            "without delegating checks, review, or committing", review["reason"]
        )
        task = load_task(self.repository, "session-1")
        assert task.evidence is not None
        record_agent_admission(
            self.repository,
            session_id="session-1",
            data={
                "fingerprint": task.evidence.fingerprint,
                "status": ADMISSION_WITHHELD,
                "reasons": [
                    "The diff applies cancellation to future occurrences, contrary "
                    "to the resolved decision."
                ],
            },
        )

        withheld = load_task(self.repository, "session-1")
        self.assertEqual(withheld.admission.status, ADMISSION_WITHHELD)

    def test_edit_after_admission_makes_review_stale(self) -> None:
        self.start_task()
        (self.root / "feature.txt").write_text("weekly\n", encoding="utf-8")
        self.commit_all("Implement weekly recurrence")
        self.stop(active=False)
        task = load_task(self.repository, "session-1")
        assert task.evidence is not None
        admitted_fingerprint = task.evidence.fingerprint
        record_agent_admission(
            self.repository,
            session_id="session-1",
            data={
                "fingerprint": admitted_fingerprint,
                "status": ADMISSION_ADMITTED,
                "reasons": ["Reviewed"],
            },
        )

        (self.root / "feature.txt").write_text("weekly changed\n", encoding="utf-8")
        self.commit_all("Change weekly recurrence")
        response = self.stop(active=True)

        self.assertEqual(response["decision"], "block")
        current = load_task(self.repository, "session-1")
        assert current.evidence is not None
        self.assertNotEqual(current.evidence.fingerprint, admitted_fingerprint)
        self.assertIsNone(current.admission)

    def test_unanswered_review_stops_visibly_with_withheld_state(self) -> None:
        self.start_task()
        (self.root / "feature.txt").write_text("weekly\n", encoding="utf-8")
        self.commit_all("Implement weekly recurrence")
        self.stop(active=False)

        response = self.stop(active=True)

        self.assertIn("systemMessage", response)
        self.assertIn("not admitted", response["systemMessage"])
        self.assertIn("did not complete successfully", response["systemMessage"])
        task = load_task(self.repository, "session-1")
        self.assertEqual(task.admission.status, ADMISSION_WITHHELD)
        self.assertEqual(task.admission.source, "protocol")

    def test_failing_check_gets_one_repair_continuation_before_terminal_withholding(
        self,
    ) -> None:
        self.set_checks(
            [
                {
                    "command": [sys.executable, "-c", "raise SystemExit(4)"],
                    "timeout_seconds": 5,
                }
            ]
        )
        self.start_task()
        (self.root / "feature.txt").write_text("weekly\n", encoding="utf-8")
        self.commit_all("Implement weekly recurrence")

        response = self.stop(active=False)

        self.assertEqual(response["decision"], "block")
        self.assertIn(CHECK_CONFIRMED_FAILURE, response["reason"])
        self.assertNotIn("baloosh_admission_packet", response["reason"])
        task = load_task(self.repository, "session-1")
        self.assertIsNone(task.admission)
        self.assertEqual(task.stop_blocker.kind, "deterministic_evidence")

        terminal = self.stop(active=True)

        self.assertNotIn("decision", terminal)
        self.assertIn("systemMessage", terminal)
        self.assertIn("did not complete successfully", terminal["systemMessage"])
        task = load_task(self.repository, "session-1")
        self.assertEqual(task.admission.status, ADMISSION_WITHHELD)
        self.assertEqual(task.admission.source, "deterministic")
        assert task.evidence is not None
        terminal_checks = task.evidence.checks

        repeated = self.stop(active=True)

        self.assertNotIn("decision", repeated)
        self.assertEqual(
            load_task(self.repository, "session-1").evidence.checks,
            terminal_checks,
        )

    def test_deterministic_failure_repair_preserves_the_ordinary_review_loop(
        self,
    ) -> None:
        self.set_checks(
            [
                {
                    "command": [sys.executable, "-c", "raise SystemExit(4)"],
                    "timeout_seconds": 5,
                }
            ]
        )
        self.start_task()
        (self.root / "feature.txt").write_text("weekly\n", encoding="utf-8")
        self.commit_all("Implement weekly recurrence")
        first = self.stop(active=False)
        self.assertIn(CHECK_CONFIRMED_FAILURE, first["reason"])

        self.set_checks(
            [
                {
                    "command": [sys.executable, "-c", "raise SystemExit(0)"],
                    "timeout_seconds": 5,
                }
            ]
        )
        repaired = self.stop(active=True)

        self.assertEqual(repaired["decision"], "block")
        self.assertIn("baloosh_admission_packet", repaired["reason"])
        task = load_task(self.repository, "session-1")
        self.assertIsNone(task.admission)
        self.assertEqual(task.stop_blocker.kind, "missing_admission_record")


if __name__ == "__main__":
    unittest.main()
