from __future__ import annotations

import json
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from northstar.core import (
    CONFIG_RELATIVE_PATH,
    DISABLED_RELATIVE_PATH,
    HOOKS_RELATIVE_PATH,
    NORTHSTAR_HOOK_GROUPS,
    TASKS_IGNORE_RELATIVE_PATH,
    TASKS_RELATIVE_PATH,
    NorthstarError,
    atomic_write,
    initialize,
    northstar_is_enabled,
    set_northstar_enabled,
    status,
    working_tree_is_clean,
)


class RepositoryTestCase(unittest.TestCase):
    def make_repository(self, *, commit: bool = True) -> Path:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        self.git(root, "init", "--quiet")
        self.git(root, "config", "user.email", "northstar@example.test")
        self.git(root, "config", "user.name", "Northstar Tests")
        if commit:
            (root / "README.md").write_text("fixture\n", encoding="utf-8")
            self.git(root, "add", "README.md")
            self.git(root, "commit", "--quiet", "-m", "Initial commit")
        return root

    def git(self, root: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *arguments],
            cwd=root,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
        )

    def initialize(self, root: Path):
        with mock.patch("northstar.core._verify_codex"):
            return initialize(root)


class InitializationTests(RepositoryTestCase):
    def test_initializes_clean_repository_with_only_two_trackable_files(self) -> None:
        root = self.make_repository()

        result = self.initialize(root)

        self.assertTrue(result.changed)
        self.assertEqual(
            json.loads((root / CONFIG_RELATIVE_PATH).read_text(encoding="utf-8")),
            {"version": 1, "checks": []},
        )

        hooks = json.loads((root / HOOKS_RELATIVE_PATH).read_text(encoding="utf-8"))
        for event, group in NORTHSTAR_HOOK_GROUPS.items():
            self.assertIn(group, hooks["hooks"][event])
        self.assertEqual(
            hooks["hooks"]["UserPromptSubmit"][0]["hooks"][0]["statusMessage"],
            "Preserving task intent",
        )
        self.assertEqual(
            hooks["hooks"]["PreToolUse"][0]["hooks"][0]["statusMessage"],
            "Checking task grounding",
        )
        self.assertEqual(
            hooks["hooks"]["Stop"][0]["hooks"][0]["statusMessage"],
            "Reviewing completion",
        )

        self.assertTrue((root / TASKS_RELATIVE_PATH).is_dir())
        ignored = subprocess.run(
            [
                "git",
                "check-ignore",
                "--quiet",
                "--no-index",
                ".northstar/tasks/task.json",
            ],
            cwd=root,
            check=False,
        )
        self.assertEqual(ignored.returncode, 0)

        status_lines = self.git(
            root, "status", "--short", "--untracked-files=all"
        ).stdout.splitlines()
        self.assertEqual(
            status_lines,
            ["?? .codex/hooks.json", "?? .northstar/config.json"],
        )

        for relative_path in (
            CONFIG_RELATIVE_PATH,
            HOOKS_RELATIVE_PATH,
            TASKS_IGNORE_RELATIVE_PATH,
        ):
            mode = stat.S_IMODE((root / relative_path).stat().st_mode)
            self.assertEqual(mode, 0o644)

    def test_second_initialization_does_not_rewrite_files(self) -> None:
        root = self.make_repository()
        first = self.initialize(root)
        managed_paths = [root / path for path in first.changed_paths]
        snapshots = {
            path: (path.read_bytes(), path.stat().st_ino, path.stat().st_mtime_ns)
            for path in managed_paths
        }

        second = self.initialize(root)

        self.assertFalse(second.changed)
        self.assertEqual(second.changed_paths, ())
        for path, snapshot in snapshots.items():
            self.assertEqual(
                (path.read_bytes(), path.stat().st_ino, path.stat().st_mtime_ns),
                snapshot,
            )

    def test_initialization_upgrades_exact_prior_northstar_hooks(self) -> None:
        root = self.make_repository()
        self.initialize(root)
        hooks_path = root / HOOKS_RELATIVE_PATH
        hooks = json.loads(hooks_path.read_text(encoding="utf-8"))
        for groups in hooks["hooks"].values():
            for group in groups:
                for handler in group["hooks"]:
                    handler.pop("statusMessage", None)
        hooks_path.write_text(json.dumps(hooks), encoding="utf-8")

        result = self.initialize(root)

        self.assertIn(HOOKS_RELATIVE_PATH, result.changed_paths)
        upgraded = json.loads(hooks_path.read_text(encoding="utf-8"))
        for event, group in NORTHSTAR_HOOK_GROUPS.items():
            self.assertEqual(upgraded["hooks"][event], [group])

    def test_merges_existing_json_hooks_and_preserves_codex_config(self) -> None:
        root = self.make_repository()
        codex_directory = root / ".codex"
        codex_directory.mkdir()
        original_config = "[features]\nhooks = true\n"
        (codex_directory / "config.toml").write_text(
            original_config, encoding="utf-8"
        )
        existing_group = {
            "matcher": "Bash",
            "hooks": [
                {
                    "type": "command",
                    "command": "./scripts/after-command",
                    "timeout": 5,
                }
            ],
        }
        (root / HOOKS_RELATIVE_PATH).write_text(
            json.dumps(
                {
                    "description": "Existing hooks.",
                    "hooks": {"PostToolUse": [existing_group]},
                }
            ),
            encoding="utf-8",
        )

        self.initialize(root)

        merged = json.loads((root / HOOKS_RELATIVE_PATH).read_text(encoding="utf-8"))
        self.assertEqual(merged["description"], "Existing hooks.")
        self.assertEqual(merged["hooks"]["PostToolUse"], [existing_group])
        for event, group in NORTHSTAR_HOOK_GROUPS.items():
            self.assertIn(group, merged["hooks"][event])
        self.assertEqual(
            (codex_directory / "config.toml").read_text(encoding="utf-8"),
            original_config,
        )

    def test_refuses_malformed_existing_hooks_without_partial_initialization(self) -> None:
        root = self.make_repository()
        hooks_path = root / HOOKS_RELATIVE_PATH
        hooks_path.parent.mkdir()
        original = b'{"hooks": []}\n'
        hooks_path.write_bytes(original)

        with self.assertRaisesRegex(NorthstarError, "must contain a `hooks` object"):
            self.initialize(root)

        self.assertEqual(hooks_path.read_bytes(), original)
        self.assertFalse((root / CONFIG_RELATIVE_PATH).exists())
        self.assertFalse((root / TASKS_RELATIVE_PATH).exists())

    def test_refuses_changed_northstar_hook_instead_of_duplicating_it(self) -> None:
        root = self.make_repository()
        hooks_path = root / HOOKS_RELATIVE_PATH
        hooks_path.parent.mkdir()
        changed_group = json.loads(json.dumps(NORTHSTAR_HOOK_GROUPS["Stop"]))
        changed_group["hooks"][0]["timeout"] = 99
        original = json.dumps({"hooks": {"Stop": [changed_group]}}).encode()
        hooks_path.write_bytes(original)

        with self.assertRaisesRegex(NorthstarError, "changed Northstar command"):
            self.initialize(root)

        self.assertEqual(hooks_path.read_bytes(), original)
        self.assertFalse((root / CONFIG_RELATIVE_PATH).exists())

    def test_refuses_inline_hooks_without_changing_existing_configuration(self) -> None:
        root = self.make_repository()
        config_path = root / ".codex/config.toml"
        config_path.parent.mkdir()
        original = b"[hooks]\n"
        config_path.write_bytes(original)

        with self.assertRaisesRegex(NorthstarError, "already defines inline hooks"):
            self.initialize(root)

        self.assertEqual(config_path.read_bytes(), original)
        self.assertFalse((root / HOOKS_RELATIVE_PATH).exists())
        self.assertFalse((root / CONFIG_RELATIVE_PATH).exists())

    def test_refuses_unknown_config_version_without_resetting_it(self) -> None:
        root = self.make_repository()
        config_path = root / CONFIG_RELATIVE_PATH
        config_path.parent.mkdir()
        original = b'{"version": 99, "checks": []}\n'
        config_path.write_bytes(original)

        with self.assertRaisesRegex(NorthstarError, "unsupported Northstar config"):
            self.initialize(root)

        self.assertEqual(config_path.read_bytes(), original)
        self.assertFalse((root / HOOKS_RELATIVE_PATH).exists())

    def test_refuses_repository_without_an_initial_commit(self) -> None:
        root = self.make_repository(commit=False)

        with self.assertRaisesRegex(NorthstarError, "has no initial commit"):
            self.initialize(root)

    def test_refuses_when_codex_is_not_available(self) -> None:
        root = self.make_repository()
        real_which = shutil.which

        def without_codex(command: str) -> str | None:
            if command == "codex":
                return None
            return real_which(command)

        with mock.patch("northstar.core.shutil.which", side_effect=without_codex):
            with self.assertRaisesRegex(NorthstarError, "Codex is required"):
                initialize(root)

        self.assertFalse((root / CONFIG_RELATIVE_PATH).exists())

    def test_refuses_symlinked_managed_directory(self) -> None:
        root = self.make_repository()
        target = root / "elsewhere"
        target.mkdir()
        (root / ".northstar").symlink_to(target, target_is_directory=True)

        with self.assertRaisesRegex(NorthstarError, "symlinked path"):
            self.initialize(root)

    def test_directory_creation_failure_is_actionable_and_cleans_up(self) -> None:
        root = self.make_repository()
        original_mkdir = Path.mkdir

        def fail_for_codex(
            path: Path,
            mode: int = 0o777,
            parents: bool = False,
            exist_ok: bool = False,
        ) -> None:
            if path == root / ".codex":
                raise PermissionError("denied")
            original_mkdir(
                path, mode=mode, parents=parents, exist_ok=exist_ok
            )

        with mock.patch.object(Path, "mkdir", autospec=True, side_effect=fail_for_codex):
            with self.assertRaisesRegex(NorthstarError, "cannot create .codex"):
                self.initialize(root)

        self.assertFalse((root / ".northstar").exists())
        self.assertFalse((root / ".codex").exists())

    def test_failure_after_first_write_rolls_back_new_files_and_directories(self) -> None:
        root = self.make_repository()
        real_atomic_write = atomic_write
        call_count = 0

        def fail_second_write(path: Path, payload: bytes, *, mode: int = 0o644) -> None:
            nonlocal call_count
            call_count += 1
            if call_count == 2:
                raise PermissionError("denied after first write")
            real_atomic_write(path, payload, mode=mode)

        with mock.patch("northstar.core.atomic_write", side_effect=fail_second_write):
            with self.assertRaisesRegex(NorthstarError, "cannot write .codex/hooks.json"):
                self.initialize(root)

        self.assertFalse((root / ".northstar").exists())
        self.assertFalse((root / ".codex").exists())

    def test_failed_init_restores_existing_hooks_content_and_mode(self) -> None:
        root = self.make_repository()
        config_path = root / CONFIG_RELATIVE_PATH
        config_path.parent.mkdir()
        config_content = b'{"version": 1, "checks": []}\n'
        config_path.write_bytes(config_content)
        hooks_path = root / HOOKS_RELATIVE_PATH
        hooks_path.parent.mkdir()
        unrelated_group = {
            "matcher": "Bash",
            "hooks": [{"type": "command", "command": "./existing-hook"}],
        }
        legacy_group = json.loads(json.dumps(NORTHSTAR_HOOK_GROUPS["Stop"]))
        legacy_group["hooks"][0].pop("statusMessage")
        original_hooks = json.dumps(
            {
                "description": "Keep this",
                "hooks": {
                    "PostToolUse": [unrelated_group],
                    "Stop": [legacy_group],
                },
            },
            separators=(",", ":"),
        ).encode()
        hooks_path.write_bytes(original_hooks)
        hooks_path.chmod(0o640)
        real_atomic_write = atomic_write
        call_count = 0

        def fail_ignore_write(path: Path, payload: bytes, *, mode: int = 0o644) -> None:
            nonlocal call_count
            call_count += 1
            if call_count == 2:
                raise PermissionError("ignore write denied")
            real_atomic_write(path, payload, mode=mode)

        with mock.patch("northstar.core.atomic_write", side_effect=fail_ignore_write):
            with self.assertRaisesRegex(
                NorthstarError, "cannot write .northstar/tasks/.gitignore"
            ):
                self.initialize(root)

        self.assertEqual(config_path.read_bytes(), config_content)
        self.assertEqual(hooks_path.read_bytes(), original_hooks)
        self.assertEqual(stat.S_IMODE(hooks_path.stat().st_mode), 0o640)
        self.assertFalse((root / TASKS_RELATIVE_PATH).exists())


class StatusTests(RepositoryTestCase):
    def test_reports_unstarted_repository_and_validates_checks(self) -> None:
        root = self.make_repository()
        self.initialize(root)
        (root / CONFIG_RELATIVE_PATH).write_text(
            json.dumps(
                {
                    "version": 1,
                    "checks": [
                        {
                            "command": ["python3", "-m", "unittest"],
                            "timeout_seconds": 120,
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )

        repository, config = status(root)

        self.assertEqual(repository.root, root.resolve())
        self.assertEqual(config.version, 1)
        self.assertEqual(config.checks[0].command, ("python3", "-m", "unittest"))
        self.assertEqual(config.checks[0].timeout_seconds, 120)

    def test_refuses_status_before_initialization(self) -> None:
        root = self.make_repository()

        with self.assertRaisesRegex(NorthstarError, "not initialized"):
            status(root)

    def test_local_mode_is_idempotent_and_ignored_by_git(self) -> None:
        root = self.make_repository()
        self.initialize(root)
        self.git(root, "add", ".codex/hooks.json", ".northstar/config.json")
        self.git(root, "commit", "--quiet", "-m", "Initialize Northstar")
        repository, _ = status(root)

        self.assertTrue(northstar_is_enabled(repository))
        self.assertTrue(set_northstar_enabled(repository, enabled=False))
        self.assertFalse(northstar_is_enabled(repository))
        self.assertTrue((root / DISABLED_RELATIVE_PATH).is_file())
        self.assertFalse(set_northstar_enabled(repository, enabled=False))
        self.assertEqual(
            self.git(root, "status", "--short", "--untracked-files=all").stdout,
            "",
        )

        self.assertTrue(set_northstar_enabled(repository, enabled=True))
        self.assertTrue(northstar_is_enabled(repository))
        self.assertFalse((root / DISABLED_RELATIVE_PATH).exists())
        self.assertFalse(set_northstar_enabled(repository, enabled=True))


class WorkingTreeTests(RepositoryTestCase):
    def test_only_attributed_check_artifacts_leave_the_tree_clean(self) -> None:
        root = self.make_repository()
        self.initialize(root)
        self.git(root, "add", ".codex/hooks.json", ".northstar/config.json")
        self.git(root, "commit", "--quiet", "-m", "Initialize Northstar")
        repository, _ = status(root)
        artifact = root / "cache" / "module.bin"
        artifact.parent.mkdir()
        artifact.write_bytes(b"generated")

        self.assertFalse(working_tree_is_clean(repository))
        self.assertTrue(
            working_tree_is_clean(repository, check_artifacts=("cache/module.bin",))
        )

        (root / "authored.txt").write_text("authored\n", encoding="utf-8")
        self.assertFalse(
            working_tree_is_clean(repository, check_artifacts=("cache/module.bin",))
        )

    def test_attributed_artifacts_do_not_excuse_tracked_changes(self) -> None:
        root = self.make_repository()
        self.initialize(root)
        self.git(root, "add", ".codex/hooks.json", ".northstar/config.json")
        self.git(root, "commit", "--quiet", "-m", "Initialize Northstar")
        repository, _ = status(root)
        artifacts = ("cache/module.bin", "README.md", "RENAMED.md")
        (root / "cache").mkdir()
        (root / "cache" / "module.bin").write_bytes(b"generated")

        self.git(root, "mv", "README.md", "RENAMED.md")

        self.assertFalse(working_tree_is_clean(repository, check_artifacts=artifacts))

        self.git(root, "mv", "RENAMED.md", "README.md")
        (root / "README.md").write_text("edited\n", encoding="utf-8")

        self.assertFalse(working_tree_is_clean(repository, check_artifacts=artifacts))


class AtomicWriteTests(unittest.TestCase):
    def test_failed_replace_preserves_original_and_removes_temporary_file(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "state.json"
            path.write_bytes(b"original\n")

            with mock.patch("northstar.core.os.replace", side_effect=OSError("boom")):
                with self.assertRaises(OSError):
                    atomic_write(path, b"replacement\n")

            self.assertEqual(path.read_bytes(), b"original\n")
            self.assertEqual(list(Path(temporary).glob(".*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
