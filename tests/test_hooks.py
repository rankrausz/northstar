from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from northstar.core import NORTHSTAR_HOOK_GROUPS, initialize
from northstar.hooks import handle_hook, hook_failure
from northstar.tasks import load_task, record_intent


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

    def git(self, *arguments: str) -> None:
        subprocess.run(
            ["git", *arguments],
            cwd=self.root,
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

    @staticmethod
    def intent() -> dict[str, object]:
        return {
            "goal": "Implement recurring bookings",
            "explicit_constraints": ["Preserve cancellation behavior"],
            "explicit_non_goals": [],
            "unresolved_product_uncertainty": [],
        }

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
        self.assertIn("before any file edit", context)
        self.assertIn("northstar task intent --session-id session-1", context)
        for field in self.intent():
            self.assertIn(field, context)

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

    def test_hook_failures_block_prompt_and_edit_but_stop_is_valid_json(
        self,
    ) -> None:
        prompt_failure = hook_failure("UserPromptSubmit", ValueError("broken state"))
        edit_failure = hook_failure("PreToolUse", ValueError("broken state"))

        self.assertEqual(prompt_failure["decision"], "block")
        self.assertEqual(
            edit_failure["hookSpecificOutput"]["permissionDecision"], "deny"
        )
        self.assertEqual(
            handle_hook(
                "Stop",
                self.payload(
                    "Stop",
                    turn_id="turn-1",
                    stop_hook_active=False,
                    last_assistant_message="Done",
                ),
            ),
            {},
        )


def initialize_repository(root: Path):
    from northstar.core import status

    return status(root)[0]


if __name__ == "__main__":
    unittest.main()
