"""Deterministic repository initialization and state for Northstar V0."""

from __future__ import annotations

import fcntl
import json
import os
import shlex
import shutil
import stat
import subprocess
import tempfile
import threading
import tomllib
from contextlib import contextmanager
from dataclasses import dataclass
from functools import wraps
from pathlib import Path
from typing import Any, Callable, Iterator, TypeVar


CONFIG_VERSION = 1
CONFIG_RELATIVE_PATH = Path(".northstar/config.json")
TASKS_RELATIVE_PATH = Path(".northstar/tasks")
TASKS_IGNORE_RELATIVE_PATH = TASKS_RELATIVE_PATH / ".gitignore"
DISABLED_RELATIVE_PATH = TASKS_RELATIVE_PATH / ".disabled"
TASK_LOCK_RELATIVE_PATH = TASKS_RELATIVE_PATH / ".lock"
HOOKS_RELATIVE_PATH = Path(".codex/hooks.json")
CODEX_CONFIG_RELATIVE_PATH = Path(".codex/config.toml")

DEFAULT_CONFIG: dict[str, Any] = {
    "version": CONFIG_VERSION,
    "checks": [],
}

NORTHSTAR_HOOK_GROUPS: dict[str, dict[str, Any]] = {
    "UserPromptSubmit": {
        "hooks": [
            {
                "type": "command",
                "command": "northstar hook UserPromptSubmit",
                "timeout": 10,
                "statusMessage": "Preserving task intent",
            }
        ]
    },
    "PreToolUse": {
        "matcher": "Edit|Write",
        "hooks": [
            {
                "type": "command",
                "command": "northstar hook PreToolUse",
                "timeout": 10,
                "statusMessage": "Checking task grounding",
            }
        ],
    },
    "Stop": {
        "hooks": [
            {
                "type": "command",
                "command": "northstar hook Stop",
                "timeout": 600,
                "statusMessage": "Reviewing completion",
            }
        ]
    },
}

LEGACY_NORTHSTAR_HOOK_GROUPS: dict[str, tuple[dict[str, Any], ...]] = {
    "UserPromptSubmit": (
        {
            "hooks": [
                {
                    "type": "command",
                    "command": "northstar hook UserPromptSubmit",
                    "timeout": 10,
                }
            ]
        },
    ),
    "PreToolUse": (
        {
            "matcher": "Edit|Write",
            "hooks": [
                {
                    "type": "command",
                    "command": "northstar hook PreToolUse",
                    "timeout": 10,
                }
            ],
        },
    ),
    "Stop": (
        {
            "hooks": [
                {
                    "type": "command",
                    "command": "northstar hook Stop",
                    "timeout": 600,
                }
            ]
        },
        {
            "hooks": [
                {
                    "type": "command",
                    "command": "northstar hook Stop",
                    "timeout": 30,
                }
            ]
        },
    )
}

NORTHSTAR_HOOK_COMMANDS = frozenset(
    handler["command"]
    for group in NORTHSTAR_HOOK_GROUPS.values()
    for handler in group["hooks"]
)

SUPPORTED_HOOK_EVENTS = frozenset(
    {
        "PermissionRequest",
        "PostCompact",
        "PostToolUse",
        "PreCompact",
        "PreToolUse",
        "SessionEnd",
        "SessionStart",
        "Stop",
        "SubagentStart",
        "SubagentStop",
        "UserPromptSubmit",
    }
)


class NorthstarError(Exception):
    """An expected, actionable Northstar failure."""


@dataclass(frozen=True)
class Check:
    command: tuple[str, ...]
    timeout_seconds: int


@dataclass(frozen=True)
class Config:
    version: int
    checks: tuple[Check, ...]


@dataclass(frozen=True)
class Repository:
    root: Path
    git_executable: str


@dataclass(frozen=True)
class InitResult:
    root: Path
    changed_paths: tuple[Path, ...]
    config: Config

    @property
    def changed(self) -> bool:
        return bool(self.changed_paths)


@dataclass(frozen=True)
class _InitFileState:
    existed: bool
    content: bytes
    mode: int


_R = TypeVar("_R")
_held_repository_locks = threading.local()


@contextmanager
def repository_lock(repository: Repository) -> Iterator[None]:
    """Hold the repository's exclusive task-state lock, reentrantly per thread."""

    path = repository.root / TASK_LOCK_RELATIVE_PATH
    _validate_file_target(repository.root, path)
    key = str(path)
    process_id = os.getpid()
    held = getattr(_held_repository_locks, "locks", None)
    if held is None:
        held = {}
        _held_repository_locks.locks = held
    current = held.get(key)
    if current is not None and current[0] == process_id:
        held[key] = (process_id, current[1], current[2] + 1)
        try:
            yield
        finally:
            latest = held[key]
            held[key] = (process_id, latest[1], latest[2] - 1)
        return
    if current is not None:
        # A forked child must acquire its own lock rather than inheriting the
        # parent's thread-local reentrancy bookkeeping.
        held.pop(key, None)
        os.close(current[1])

    flags = os.O_RDWR | os.O_CREAT
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor: int | None = None
    try:
        descriptor = os.open(path, flags, 0o600)
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise NorthstarError(f"expected a lock file at {path}")
        fcntl.flock(descriptor, fcntl.LOCK_EX)
    except (OSError, NorthstarError) as error:
        if descriptor is not None:
            os.close(descriptor)
        if isinstance(error, NorthstarError):
            raise
        raise NorthstarError(
            f"cannot acquire Northstar repository lock {path}: {error}"
        ) from error

    held[key] = (process_id, descriptor, 1)
    try:
        yield
    finally:
        held.pop(key, None)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
        finally:
            os.close(descriptor)


def locked_repository_operation(
    function: Callable[..., _R],
) -> Callable[..., _R]:
    """Run a repository-first operation under the interprocess lock."""

    @wraps(function)
    def locked(repository: Repository, *args: Any, **kwargs: Any) -> _R:
        with repository_lock(repository):
            return function(repository, *args, **kwargs)

    return locked


def initialize(cwd: Path) -> InitResult:
    """Initialize Slice 1 state in the Git repository containing *cwd*."""

    repository = discover_repository(cwd)
    _verify_codex()

    config_path = repository.root / CONFIG_RELATIVE_PATH
    hooks_path = repository.root / HOOKS_RELATIVE_PATH
    codex_config_path = repository.root / CODEX_CONFIG_RELATIVE_PATH
    tasks_ignore_path = repository.root / TASKS_IGNORE_RELATIVE_PATH

    for target in (config_path, hooks_path, codex_config_path, tasks_ignore_path):
        _validate_file_target(repository.root, target)

    _refuse_ignored_tracked_file(repository, CONFIG_RELATIVE_PATH)
    _refuse_ignored_tracked_file(repository, HOOKS_RELATIVE_PATH)
    _validate_codex_config(codex_config_path)

    if config_path.exists():
        config = load_config(config_path)
        config_payload: bytes | None = None
    else:
        config = parse_config(DEFAULT_CONFIG, config_path)
        config_payload = _json_bytes(DEFAULT_CONFIG)

    hooks_payload = _prepare_hooks(hooks_path)
    tasks_ignore_payload = _prepare_tasks_ignore(repository, tasks_ignore_path)

    writes = tuple(
        (path, payload)
        for path, payload in (
            (config_path, config_payload),
            (hooks_path, hooks_payload),
            (tasks_ignore_path, tasks_ignore_payload),
        )
        if payload is not None
    )

    directories = (
        config_path.parent,
        hooks_path.parent,
        tasks_ignore_path.parent,
    )
    original_files = {path: _capture_init_file(path) for path, _ in writes}
    intended_files = dict(writes)
    created_directories: list[Path] = []
    attempted_writes: list[Path] = []
    action = "prepare initialization"
    try:
        for directory in directories:
            if not directory.exists():
                action = f"create {directory.relative_to(repository.root)}"
                directory.mkdir()
                created_directories.append(directory)
        for path, payload in writes:
            action = f"write {path.relative_to(repository.root)}"
            attempted_writes.append(path)
            original = original_files[path]
            atomic_write(path, payload, mode=original.mode if original.existed else 0o644)

        action = f"verify {TASKS_RELATIVE_PATH} ignore rules"
        task_probe = TASKS_RELATIVE_PATH / ".northstar-task.json"
        if not _is_ignored(repository, task_probe):
            raise NorthstarError(
                f"{TASKS_RELATIVE_PATH} is not ignored by Git; add an ignore rule "
                "for Northstar task JSON files and run `northstar init` again"
            )
    except BaseException as error:
        rollback_errors = _rollback_initialization(
            attempted_writes, original_files, intended_files, created_directories
        )
        if rollback_errors:
            detail = "; ".join(rollback_errors)
            raise NorthstarError(
                f"cannot {action}: {error}; initialization rollback was incomplete: "
                f"{detail}"
            ) from error
        if isinstance(error, NorthstarError):
            raise
        if isinstance(error, OSError):
            raise NorthstarError(f"cannot {action}: {error}") from error
        raise

    return InitResult(
        root=repository.root,
        changed_paths=tuple(path.relative_to(repository.root) for path, _ in writes),
        config=config,
    )


def status(cwd: Path) -> tuple[Repository, Config]:
    """Validate and return the installed repository state."""

    repository = discover_repository(cwd)
    config_path = repository.root / CONFIG_RELATIVE_PATH
    hooks_path = repository.root / HOOKS_RELATIVE_PATH
    codex_config_path = repository.root / CODEX_CONFIG_RELATIVE_PATH
    tasks_path = repository.root / TASKS_RELATIVE_PATH

    for target in (config_path, hooks_path, codex_config_path):
        _validate_file_target(repository.root, target)
    if tasks_path.is_symlink():
        raise NorthstarError(f"refusing to inspect symlinked path {tasks_path}")
    _validate_codex_config(codex_config_path)

    if not config_path.is_file():
        raise NorthstarError(
            f"Northstar is not initialized in {repository.root}; run `northstar init`"
        )
    config = load_config(config_path)

    if not hooks_path.is_file():
        raise NorthstarError(
            f"Northstar hook configuration is missing at {HOOKS_RELATIVE_PATH}; "
            "run `northstar init`"
        )
    hooks = _load_json_object(hooks_path, "Codex hook configuration")
    _assert_northstar_hooks_installed(hooks, hooks_path)

    if not tasks_path.is_dir():
        raise NorthstarError(
            f"Northstar task storage is missing at {TASKS_RELATIVE_PATH}; "
            "run `northstar init`"
        )
    task_probe = TASKS_RELATIVE_PATH / ".northstar-task.json"
    if not _is_ignored(repository, task_probe):
        raise NorthstarError(
            f"{TASKS_RELATIVE_PATH} is not ignored by Git; run `northstar init`"
        )
    return repository, config


def northstar_is_enabled(repository: Repository) -> bool:
    """Return whether repository hooks should enforce the Northstar protocol."""

    disabled_path = repository.root / DISABLED_RELATIVE_PATH
    _validate_file_target(repository.root, disabled_path)
    return not disabled_path.exists()


@locked_repository_operation
def set_northstar_enabled(repository: Repository, *, enabled: bool) -> bool:
    """Persist the repository-local hook mode and return whether it changed."""

    disabled_path = repository.root / DISABLED_RELATIVE_PATH
    _validate_file_target(repository.root, disabled_path)
    currently_enabled = not disabled_path.exists()
    if currently_enabled == enabled:
        return False
    if not enabled:
        atomic_write(disabled_path, b"Northstar hooks disabled locally.\n")
        return True

    try:
        disabled_path.unlink()
        directory_descriptor = os.open(disabled_path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_descriptor)
        finally:
            os.close(directory_descriptor)
    except OSError as error:
        raise NorthstarError(f"cannot enable Northstar: {error}") from error
    return True


def current_commit(repository: Repository) -> str:
    """Return the repository's current commit identifier."""

    result = _run(
        [repository.git_executable, "rev-parse", "--verify", "HEAD^{commit}"],
        cwd=repository.root,
        timeout=10,
    )
    commit = result.stdout.strip()
    if result.returncode != 0 or not commit:
        detail = result.stderr.strip() or "Git did not report HEAD"
        raise NorthstarError(f"could not inspect the starting commit: {detail}")
    return commit


def working_tree_is_clean(
    repository: Repository, *, check_artifacts: tuple[str, ...] = ()
) -> bool:
    """Return whether tracked and untracked repository files are unchanged.

    *check_artifacts* names untracked paths that a configured check created
    during the current task. They are attributable command output rather than
    uncommitted task content, so they do not make the tree dirty. Every other
    untracked path, and any tracked change, still does.
    """

    result = _run(
        [
            repository.git_executable,
            "status",
            "--porcelain=v1",
            "-z",
            "--untracked-files=all",
        ],
        cwd=repository.root,
        timeout=10,
    )
    if result.returncode != 0:
        detail = result.stderr.strip() or "unknown Git error"
        raise NorthstarError(f"could not inspect the working tree: {detail}")
    if not result.stdout:
        return True
    artifacts = frozenset(check_artifacts)
    # Any record that is not an attributed untracked path means the tree is
    # dirty, so the first such record answers the question without needing to
    # parse the trailing original path of a rename or copy record.
    for record in result.stdout.split("\0"):
        if not record:
            continue
        if not record.startswith("?? ") or record[3:] not in artifacts:
            return False
    return True


def discover_repository(cwd: Path) -> Repository:
    git_executable = shutil.which("git")
    if git_executable is None:
        raise NorthstarError("Git is required but was not found on PATH")

    root_result = _run(
        [git_executable, "rev-parse", "--show-toplevel"], cwd=cwd, timeout=10
    )
    if root_result.returncode != 0:
        raise NorthstarError(f"{cwd} is not inside a Git working tree")

    root_text = root_result.stdout.strip()
    if not root_text:
        raise NorthstarError("Git did not report a repository root")
    root = Path(root_text).resolve()

    commit_result = _run(
        [git_executable, "rev-parse", "--verify", "--quiet", "HEAD^{commit}"],
        cwd=root,
        timeout=10,
    )
    if commit_result.returncode != 0:
        raise NorthstarError(
            f"{root} has no initial commit; create one before initializing Northstar"
        )

    return Repository(root=root, git_executable=git_executable)


def load_config(path: Path) -> Config:
    data = _load_json_object(path, "Northstar configuration")
    return parse_config(data, path)


def parse_config(data: dict[str, Any], path: Path) -> Config:
    unknown_fields = sorted(set(data) - {"version", "checks"})
    if unknown_fields:
        raise NorthstarError(
            f"unsupported field(s) in {path}: {', '.join(unknown_fields)}"
        )

    version = data.get("version")
    if isinstance(version, bool) or not isinstance(version, int):
        raise NorthstarError(f"{path} must contain an integer `version`")
    if version != CONFIG_VERSION:
        raise NorthstarError(
            f"unsupported Northstar config version {version} in {path}; "
            f"this build supports version {CONFIG_VERSION}"
        )

    raw_checks = data.get("checks")
    if not isinstance(raw_checks, list):
        raise NorthstarError(f"{path} must contain a `checks` array")

    checks: list[Check] = []
    for index, raw_check in enumerate(raw_checks):
        label = f"{path} checks[{index}]"
        if not isinstance(raw_check, dict):
            raise NorthstarError(f"{label} must be an object")
        unknown_check_fields = sorted(
            set(raw_check) - {"command", "timeout_seconds"}
        )
        if unknown_check_fields:
            raise NorthstarError(
                f"unsupported field(s) in {label}: "
                + ", ".join(unknown_check_fields)
            )

        command = raw_check.get("command")
        if (
            not isinstance(command, list)
            or not command
            or any(not isinstance(part, str) or not part for part in command)
        ):
            raise NorthstarError(
                f"{label}.command must be a non-empty array of non-empty strings"
            )

        timeout = raw_check.get("timeout_seconds")
        if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0:
            raise NorthstarError(
                f"{label}.timeout_seconds must be a positive integer"
            )
        checks.append(Check(tuple(command), timeout))

    return Config(version=version, checks=tuple(checks))


def format_checks(config: Config) -> tuple[str, ...]:
    return tuple(
        f"{shlex.join(check.command)} (timeout: {check.timeout_seconds}s)"
        for check in config.checks
    )


def atomic_write(path: Path, payload: bytes, *, mode: int = 0o644) -> None:
    """Atomically replace *path* with *payload* and durable file metadata."""

    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as temporary_file:
            os.fchmod(temporary_file.fileno(), mode)
            temporary_file.write(payload)
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        os.replace(temporary_path, path)
        directory_descriptor = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_descriptor)
        finally:
            os.close(directory_descriptor)
    except BaseException:
        temporary_path.unlink(missing_ok=True)
        raise


def _verify_codex() -> None:
    codex_executable = shutil.which("codex")
    if codex_executable is None:
        raise NorthstarError(
            "Codex is required but was not found on PATH; install Codex and retry"
        )
    result = _run([codex_executable, "--version"], cwd=Path.cwd(), timeout=10)
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "unknown error"
        raise NorthstarError(f"Codex is not usable: {detail}")


def _validate_codex_config(path: Path) -> None:
    if not path.exists():
        return
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as error:
        raise NorthstarError(f"cannot read Codex configuration {path}: {error}") from error

    if "hooks" in data:
        raise NorthstarError(
            f"{path} already defines inline hooks. Move them to "
            f"{HOOKS_RELATIVE_PATH} before running `northstar init` so Codex has "
            "one hook source in this repository layer"
        )

    features = data.get("features")
    if isinstance(features, dict) and (
        features.get("hooks") is False or features.get("codex_hooks") is False
    ):
        raise NorthstarError(
            f"hooks are disabled in {path}; enable them before running `northstar init`"
        )


def _prepare_hooks(path: Path) -> bytes | None:
    if path.exists():
        data = _load_json_object(path, "Codex hook configuration")
    else:
        data = {
            "description": "Northstar repository hooks.",
            "hooks": {},
        }

    if "hooks" not in data:
        hooks: dict[str, Any] = {}
        data["hooks"] = hooks
    elif isinstance(raw_hooks := data["hooks"], dict):
        hooks = raw_hooks
    else:
        raise NorthstarError(f"{path} must contain a `hooks` object")

    changed = not path.exists()
    if _upgrade_known_hooks(hooks):
        changed = True
    _assert_no_hook_collisions(hooks, path)
    for event, desired_group in NORTHSTAR_HOOK_GROUPS.items():
        raw_groups = hooks.get(event)
        if raw_groups is None:
            raw_groups = []
            hooks[event] = raw_groups
        if not isinstance(raw_groups, list):
            raise NorthstarError(f"{path} hooks.{event} must be an array")
        if desired_group not in raw_groups:
            raw_groups.append(desired_group)
            changed = True

    return _json_bytes(data) if changed else None


def _upgrade_known_hooks(hooks: dict[str, Any]) -> bool:
    """Upgrade exact prior Northstar-owned hook groups without touching user hooks."""

    changed = False
    for event, legacy_groups in LEGACY_NORTHSTAR_HOOK_GROUPS.items():
        raw_groups = hooks.get(event)
        if not isinstance(raw_groups, list):
            continue
        desired = NORTHSTAR_HOOK_GROUPS[event]
        for index, group in enumerate(raw_groups):
            if group in legacy_groups:
                if desired in raw_groups:
                    raw_groups.pop(index)
                else:
                    raw_groups[index] = desired
                changed = True
                break
    return changed


def _assert_no_hook_collisions(hooks: dict[str, Any], path: Path) -> None:
    desired_by_command = {
        command: (event, group)
        for event, group in NORTHSTAR_HOOK_GROUPS.items()
        for command in (handler["command"] for handler in group["hooks"])
    }
    found_commands: list[str] = []

    for event, raw_groups in hooks.items():
        if event not in SUPPORTED_HOOK_EVENTS:
            raise NorthstarError(
                f"{path} contains unsupported hook event {event!r}; "
                "update Northstar or remove that event before retrying"
            )
        if not isinstance(raw_groups, list):
            raise NorthstarError(f"{path} hooks.{event} must be an array")
        for group in raw_groups:
            if not isinstance(group, dict):
                raise NorthstarError(f"{path} hooks.{event} entries must be objects")
            handlers = group.get("hooks")
            if not isinstance(handlers, list):
                raise NorthstarError(
                    f"{path} hooks.{event} entries must contain a `hooks` array"
                )
            for handler in handlers:
                if not isinstance(handler, dict):
                    raise NorthstarError(
                        f"{path} hooks.{event} handlers must be objects"
                    )
                command = handler.get("command")
                if command in NORTHSTAR_HOOK_COMMANDS:
                    desired_event, desired_group = desired_by_command[command]
                    if event != desired_event or group != desired_group:
                        raise NorthstarError(
                            f"{path} contains a changed Northstar command `{command}` "
                            f"under hooks.{event}; restore or remove that entry before "
                            "running `northstar init`"
                        )
                    found_commands.append(command)

    if len(found_commands) != len(set(found_commands)):
        raise NorthstarError(
            f"{path} contains duplicate Northstar hook commands; remove the duplicates "
            "and run `northstar init` again"
        )


def _assert_northstar_hooks_installed(data: dict[str, Any], path: Path) -> None:
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        raise NorthstarError(f"{path} must contain a `hooks` object")
    _assert_no_hook_collisions(hooks, path)
    for event, desired_group in NORTHSTAR_HOOK_GROUPS.items():
        groups = hooks.get(event)
        if not isinstance(groups, list) or desired_group not in groups:
            raise NorthstarError(
                f"Northstar's {event} hook is missing or changed in {path}; "
                "run `northstar init`"
            )


def _prepare_tasks_ignore(
    repository: Repository, path: Path
) -> bytes | None:
    task_probe = TASKS_RELATIVE_PATH / ".northstar-task.json"
    if path.exists():
        try:
            path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as error:
            raise NorthstarError(f"cannot read {path}: {error}") from error
        if not _is_ignored(repository, task_probe):
            raise NorthstarError(
                f"{path} does not ignore Northstar task JSON files; update it or "
                "remove it, then run `northstar init` again"
            )
        return None

    if _is_ignored(repository, task_probe):
        return None
    return b"*\n"


def _refuse_ignored_tracked_file(
    repository: Repository, relative_path: Path
) -> None:
    if _is_ignored(repository, relative_path):
        raise NorthstarError(
            f"{relative_path} is ignored by Git, but Northstar needs it tracked; "
            "adjust the repository's ignore rules and retry"
        )


def _is_ignored(repository: Repository, relative_path: Path) -> bool:
    result = _run(
        [
            repository.git_executable,
            "check-ignore",
            "--quiet",
            "--no-index",
            "--",
            str(relative_path),
        ],
        cwd=repository.root,
        timeout=10,
    )
    if result.returncode == 0:
        return True
    if result.returncode == 1:
        return False
    detail = result.stderr.strip() or "unknown Git error"
    raise NorthstarError(f"could not inspect Git ignore rules: {detail}")


def _validate_file_target(root: Path, path: Path) -> None:
    relative = path.relative_to(root)
    current = root
    for index, part in enumerate(relative.parts):
        current /= part
        if current.is_symlink():
            raise NorthstarError(f"refusing to manage symlinked path {current}")
        if not current.exists():
            continue
        is_target = index == len(relative.parts) - 1
        if is_target and not current.is_file():
            raise NorthstarError(f"expected a file at {current}")
        if not is_target and not current.is_dir():
            raise NorthstarError(f"expected a directory at {current}")


def _load_json_object(path: Path, label: str) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise NorthstarError(f"cannot read {label} {path}: {error}") from error
    if not isinstance(data, dict):
        raise NorthstarError(f"{label} {path} must contain a JSON object")
    return data


def _json_bytes(data: dict[str, Any]) -> bytes:
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _capture_init_file(path: Path) -> _InitFileState:
    if not path.exists():
        return _InitFileState(existed=False, content=b"", mode=0o644)
    try:
        metadata = path.stat()
        return _InitFileState(
            existed=True,
            content=path.read_bytes(),
            mode=stat.S_IMODE(metadata.st_mode),
        )
    except OSError as error:
        raise NorthstarError(f"cannot preserve pre-init state for {path}: {error}") from error


def _rollback_initialization(
    attempted_writes: list[Path],
    original_files: dict[Path, _InitFileState],
    intended_files: dict[Path, bytes],
    created_directories: list[Path],
) -> list[str]:
    errors: list[str] = []
    for path in reversed(attempted_writes):
        original = original_files[path]
        try:
            if path.exists():
                current = _capture_init_file(path)
                if (
                    original.existed
                    and current.content == original.content
                    and current.mode == original.mode
                ):
                    continue
                if current.content != intended_files[path]:
                    errors.append(
                        f"did not alter {path} because it changed during initialization"
                    )
                    continue
            if original.existed:
                atomic_write(path, original.content, mode=original.mode)
            else:
                path.unlink(missing_ok=True)
        except (OSError, NorthstarError) as error:
            errors.append(f"could not restore {path}: {error}")
    for directory in reversed(created_directories):
        try:
            directory.rmdir()
        except FileNotFoundError:
            pass
        except OSError as error:
            errors.append(f"could not remove created directory {directory}: {error}")
    return errors


def _run(
    command: list[str], *, cwd: Path, timeout: int
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            command,
            cwd=cwd,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise NorthstarError(f"could not run {shlex.join(command)}: {error}") from error
