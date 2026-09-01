"""Filesystem persistence and archival for JSON-per-session task state."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from northstar.core import (
    TASKS_RELATIVE_PATH,
    NorthstarError,
    Repository,
    _json_bytes,
    _load_json_object,
    atomic_write,
)
from northstar.task_codec import decode_task, encode_task
from northstar.task_models import (
    ADMISSION_ADMITTED,
    LIFECYCLE_IMPLEMENTATION,
    LIFECYCLE_LIGHTWEIGHT,
    Task,
)


COMPLETED_TASKS_RELATIVE_PATH = TASKS_RELATIVE_PATH / "completed"
BYPASSED_TASKS_RELATIVE_PATH = TASKS_RELATIVE_PATH / "bypassed"


def load_task(repository: Repository, session_id: str) -> Task:
    _validate_identifier(session_id, "session_id")
    path = task_path(repository, session_id)
    _validate_task_file(path)
    if not path.is_file():
        raise NorthstarError(
            f"no Northstar task exists for Codex session {session_id!r}"
        )
    task = decode_task(_load_json_object(path, "Northstar task state"), path)
    if task.session_id != session_id:
        raise NorthstarError(f"task state at {path} belongs to a different session")
    return task


def load_tasks(repository: Repository) -> tuple[Task, ...]:
    directory = repository.root / TASKS_RELATIVE_PATH
    if directory.is_symlink():
        raise NorthstarError(f"refusing to inspect symlinked path {directory}")
    try:
        paths = sorted(directory.glob("*.json"))
    except OSError as error:
        raise NorthstarError(f"cannot inspect Northstar task storage: {error}") from error
    tasks: list[Task] = []
    for path in paths:
        _validate_task_file(path)
        tasks.append(
            decode_task(_load_json_object(path, "Northstar task state"), path)
        )
    return tuple(tasks)


def load_active_task(repository: Repository) -> Task | None:
    tasks = tuple(
        task
        for task in load_tasks(repository)
        if task.lifecycle == LIFECYCLE_IMPLEMENTATION
    )
    if len(tasks) > 1:
        raise NorthstarError(
            "multiple implementation tasks exist; Northstar supports one active "
            "implementation task per working tree"
        )
    return tasks[0] if tasks else None


def load_lightweight_tasks(repository: Repository) -> tuple[Task, ...]:
    return tuple(
        task
        for task in load_tasks(repository)
        if task.lifecycle == LIFECYCLE_LIGHTWEIGHT
    )


def write_task(repository: Repository, task: Task) -> None:
    path = task_path(repository, task.session_id)
    _validate_task_file(path)
    try:
        atomic_write(path, _json_bytes(encode_task(task)), mode=0o600)
    except OSError as error:
        raise NorthstarError(
            f"cannot write Northstar task state {path}: {error}"
        ) from error


def archive_completed_task(repository: Repository, *, session_id: str) -> Path:
    """Move one completed task out of the active slot without discarding it."""

    task = load_task(repository, session_id)
    if task.lifecycle != LIFECYCLE_IMPLEMENTATION:
        raise NorthstarError("cannot archive a lightweight session as completed")
    if task.admission is None or task.admission.status != ADMISSION_ADMITTED:
        raise NorthstarError("cannot archive a task without an admitted completion")
    return _archive_task(
        repository,
        session_id=session_id,
        relative_directory=COMPLETED_TASKS_RELATIVE_PATH,
        collision_suffix=False,
        label="completed",
    )


def archive_bypassed_task(repository: Repository, *, session_id: str) -> Path:
    """Retire session state that crossed a disabled Northstar interval."""

    load_task(repository, session_id)
    return _archive_task(
        repository,
        session_id=session_id,
        relative_directory=BYPASSED_TASKS_RELATIVE_PATH,
        collision_suffix=True,
        label="bypassed",
    )


def restore_archived_task(source: Path, destination: Path) -> None:
    try:
        os.replace(destination, source)
        _sync_directories(source.parent, destination.parent)
    except OSError as error:
        raise NorthstarError(
            "intent promotion failed and the previous active task could not be "
            f"restored from {destination}: {error}"
        ) from error


def task_path(repository: Repository, session_id: str) -> Path:
    _validate_identifier(session_id, "session_id")
    digest = hashlib.sha256(session_id.encode("utf-8")).hexdigest()
    return repository.root / TASKS_RELATIVE_PATH / f"{digest}.json"


def _archive_task(
    repository: Repository,
    *,
    session_id: str,
    relative_directory: Path,
    collision_suffix: bool,
    label: str,
) -> Path:
    source = task_path(repository, session_id)
    directory = repository.root / relative_directory
    if directory.is_symlink():
        raise NorthstarError(f"refusing to manage symlinked path {directory}")
    if directory.exists() and not directory.is_dir():
        raise NorthstarError(f"expected a directory at {directory}")
    try:
        directory.mkdir(mode=0o700, exist_ok=True)
    except OSError as error:
        raise NorthstarError(f"cannot create {label} task storage {directory}: {error}") from error

    destination = directory / source.name
    if collision_suffix:
        suffix = 1
        while destination.exists():
            destination = directory / f"{source.stem}.{suffix}{source.suffix}"
            suffix += 1
    elif destination.exists():
        raise NorthstarError(
            f"completed task state already exists for session {session_id!r}"
        )
    _validate_task_file(destination)
    try:
        os.replace(source, destination)
        _sync_directories(source.parent, destination.parent)
    except OSError as error:
        raise NorthstarError(
            f"cannot archive {label} task state {source}: {error}"
        ) from error
    return destination


def _sync_directories(*directories: Path) -> None:
    for directory in directories:
        descriptor = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _validate_identifier(value: object, label: str) -> None:
    if not isinstance(value, str) or not value or len(value) > 512:
        raise NorthstarError(
            f"{label} must be a non-empty string of at most 512 characters"
        )


def _validate_task_file(path: Path) -> None:
    if path.is_symlink():
        raise NorthstarError(f"refusing to manage symlinked task state {path}")
    if path.exists() and not path.is_file():
        raise NorthstarError(f"expected a task-state file at {path}")
