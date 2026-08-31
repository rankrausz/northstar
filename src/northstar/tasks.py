"""Intent-preserving task state for Northstar V0."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from northstar.core import (
    TASKS_RELATIVE_PATH,
    NorthstarError,
    Repository,
    _json_bytes,
    _load_json_object,
    atomic_write,
    current_commit,
    working_tree_is_clean,
)


TASK_VERSION = 1
INTENT_FIELDS = (
    "goal",
    "explicit_constraints",
    "explicit_non_goals",
    "unresolved_product_uncertainty",
)
PHASE_AWAITING_INTENT = "awaiting_intent"
PHASE_EXECUTING = "executing"


@dataclass(frozen=True)
class Intent:
    goal: str
    explicit_constraints: tuple[str, ...]
    explicit_non_goals: tuple[str, ...]
    unresolved_product_uncertainty: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "goal": self.goal,
            "explicit_constraints": list(self.explicit_constraints),
            "explicit_non_goals": list(self.explicit_non_goals),
            "unresolved_product_uncertainty": list(
                self.unresolved_product_uncertainty
            ),
        }


@dataclass(frozen=True)
class UserMessage:
    turn_id: str
    prompt: str

    def to_dict(self) -> dict[str, str]:
        return {"turn_id": self.turn_id, "prompt": self.prompt}


@dataclass(frozen=True)
class Task:
    version: int
    session_id: str
    starting_commit: str
    working_tree_clean: bool
    original_prompt: str
    user_messages: tuple[UserMessage, ...]
    intent: Intent | None
    intent_message_count: int
    phase: str
    events: tuple[dict[str, Any], ...]

    @property
    def intent_is_current(self) -> bool:
        return (
            self.intent is not None
            and self.intent_message_count == len(self.user_messages)
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "session_id": self.session_id,
            "starting_commit": self.starting_commit,
            "working_tree_clean": self.working_tree_clean,
            "original_prompt": self.original_prompt,
            "user_messages": [message.to_dict() for message in self.user_messages],
            "intent": None if self.intent is None else self.intent.to_dict(),
            "intent_message_count": self.intent_message_count,
            "phase": self.phase,
            "events": list(self.events),
        }


def start_or_update_task(
    repository: Repository, *, session_id: str, turn_id: str, prompt: str
) -> tuple[Task, bool]:
    """Start a session task or append its next user message.

    Returns the task and whether a new task was created.
    """

    _validate_identifier(session_id, "session_id")
    _validate_identifier(turn_id, "turn_id")
    if not isinstance(prompt, str):
        raise NorthstarError("hook field `prompt` must be a string")

    path = task_path(repository, session_id)
    existing_tasks = load_tasks(repository)
    matching_tasks = [task for task in existing_tasks if task.session_id == session_id]
    if len(existing_tasks) > 1:
        raise NorthstarError(
            "multiple Northstar task records exist; V0 does not support concurrent "
            "tasks in one working tree"
        )
    if matching_tasks:
        task = load_task(repository, session_id)
        for message in task.user_messages:
            if message.turn_id == turn_id:
                if message.prompt != prompt:
                    raise NorthstarError(
                        f"turn {turn_id!r} was already recorded with different text"
                    )
                return task, False

        message = UserMessage(turn_id=turn_id, prompt=prompt)
        events = task.events + (
            {
                "sequence": len(task.events) + 1,
                "type": "user_message_recorded",
                "turn_id": turn_id,
            },
        )
        updated = replace(
            task,
            user_messages=task.user_messages + (message,),
            phase=PHASE_AWAITING_INTENT,
            events=events,
        )
        _write_task(path, updated)
        return updated, False

    if existing_tasks:
        raise NorthstarError(
            "another Northstar task already exists in this working tree; V0 supports "
            "one managed Codex session at a time"
        )
    if not working_tree_is_clean(repository):
        raise NorthstarError(
            "the working tree is not clean; commit or otherwise resolve existing "
            "changes before starting a V0 managed task"
        )

    message = UserMessage(turn_id=turn_id, prompt=prompt)
    task = Task(
        version=TASK_VERSION,
        session_id=session_id,
        starting_commit=current_commit(repository),
        working_tree_clean=True,
        original_prompt=prompt,
        user_messages=(message,),
        intent=None,
        intent_message_count=0,
        phase=PHASE_AWAITING_INTENT,
        events=(
            {
                "sequence": 1,
                "type": "task_started",
                "turn_id": turn_id,
            },
        ),
    )
    _write_task(path, task)
    return task, True


def record_intent(
    repository: Repository, *, session_id: str, data: dict[str, Any]
) -> tuple[Task, bool]:
    """Record the current four-field intent projection for a task."""

    task = load_task(repository, session_id)
    intent = parse_intent(data, "intent")
    message_count = len(task.user_messages)
    if task.intent == intent and task.intent_message_count == message_count:
        return task, False

    event_type = "intent_recorded" if task.intent is None else "intent_updated"
    events = task.events + (
        {
            "sequence": len(task.events) + 1,
            "type": event_type,
            "message_count": message_count,
            "intent": intent.to_dict(),
        },
    )
    updated = replace(
        task,
        intent=intent,
        intent_message_count=message_count,
        phase=PHASE_EXECUTING,
        events=events,
    )
    _write_task(task_path(repository, session_id), updated)
    return updated, True


def load_task(repository: Repository, session_id: str) -> Task:
    _validate_identifier(session_id, "session_id")
    path = task_path(repository, session_id)
    _validate_task_file(path)
    if not path.is_file():
        raise NorthstarError(
            f"no Northstar task exists for Codex session {session_id!r}"
        )
    data = _load_json_object(path, "Northstar task state")
    task = parse_task(data, path)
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
        raise NorthstarError(
            f"cannot inspect Northstar task storage: {error}"
        ) from error
    tasks: list[Task] = []
    for path in paths:
        _validate_task_file(path)
        tasks.append(parse_task(_load_json_object(path, "Northstar task state"), path))
    return tuple(tasks)


def load_active_task(repository: Repository) -> Task | None:
    tasks = load_tasks(repository)
    if len(tasks) > 1:
        raise NorthstarError(
            "multiple Northstar task records exist; V0 does not support concurrent "
            "tasks in one working tree"
        )
    return tasks[0] if tasks else None


def task_path(repository: Repository, session_id: str) -> Path:
    _validate_identifier(session_id, "session_id")
    digest = hashlib.sha256(session_id.encode("utf-8")).hexdigest()
    return repository.root / TASKS_RELATIVE_PATH / f"{digest}.json"


def parse_intent(data: dict[str, Any], label: str) -> Intent:
    if not isinstance(data, dict):
        raise NorthstarError(f"{label} must be a JSON object")
    fields = set(data)
    expected = set(INTENT_FIELDS)
    if fields != expected:
        missing = sorted(expected - fields)
        unknown = sorted(fields - expected)
        details: list[str] = []
        if missing:
            details.append("missing: " + ", ".join(missing))
        if unknown:
            details.append("unsupported: " + ", ".join(unknown))
        raise NorthstarError(
            f"{label} must contain exactly the four V0 fields ({'; '.join(details)})"
        )

    goal = data["goal"]
    if not isinstance(goal, str) or not goal.strip():
        raise NorthstarError(f"{label}.goal must be a non-empty string")

    arrays: dict[str, tuple[str, ...]] = {}
    for field in INTENT_FIELDS[1:]:
        value = data[field]
        if (
            not isinstance(value, list)
            or any(not isinstance(item, str) or not item.strip() for item in value)
        ):
            raise NorthstarError(
                f"{label}.{field} must be an array of non-empty strings"
            )
        arrays[field] = tuple(value)

    return Intent(
        goal=goal,
        explicit_constraints=arrays["explicit_constraints"],
        explicit_non_goals=arrays["explicit_non_goals"],
        unresolved_product_uncertainty=arrays[
            "unresolved_product_uncertainty"
        ],
    )


def parse_task(data: dict[str, Any], path: Path) -> Task:
    expected = {
        "version",
        "session_id",
        "starting_commit",
        "working_tree_clean",
        "original_prompt",
        "user_messages",
        "intent",
        "intent_message_count",
        "phase",
        "events",
    }
    fields = set(data)
    if fields != expected:
        unknown = sorted(fields - expected)
        missing = sorted(expected - fields)
        details = []
        if missing:
            details.append("missing: " + ", ".join(missing))
        if unknown:
            details.append("unsupported: " + ", ".join(unknown))
        raise NorthstarError(f"malformed task state {path} ({'; '.join(details)})")

    version = data["version"]
    if isinstance(version, bool) or version != TASK_VERSION:
        raise NorthstarError(
            f"unsupported Northstar task version {version!r} in {path}; "
            f"this build supports version {TASK_VERSION}"
        )
    session_id = data["session_id"]
    _validate_identifier(session_id, f"{path} session_id")
    starting_commit = data["starting_commit"]
    if not isinstance(starting_commit, str) or not starting_commit:
        raise NorthstarError(f"{path} starting_commit must be a non-empty string")
    if data["working_tree_clean"] is not True:
        raise NorthstarError(f"{path} must confirm a clean starting working tree")
    original_prompt = data["original_prompt"]
    if not isinstance(original_prompt, str):
        raise NorthstarError(f"{path} original_prompt must be a string")

    raw_messages = data["user_messages"]
    if not isinstance(raw_messages, list) or not raw_messages:
        raise NorthstarError(f"{path} user_messages must be a non-empty array")
    messages: list[UserMessage] = []
    seen_turns: set[str] = set()
    for index, raw_message in enumerate(raw_messages):
        label = f"{path} user_messages[{index}]"
        if not isinstance(raw_message, dict) or set(raw_message) != {
            "turn_id",
            "prompt",
        }:
            raise NorthstarError(f"{label} must contain turn_id and prompt")
        turn_id = raw_message["turn_id"]
        prompt = raw_message["prompt"]
        _validate_identifier(turn_id, f"{label}.turn_id")
        if turn_id in seen_turns:
            raise NorthstarError(f"{path} contains duplicate turn_id {turn_id!r}")
        if not isinstance(prompt, str):
            raise NorthstarError(f"{label}.prompt must be a string")
        seen_turns.add(turn_id)
        messages.append(UserMessage(turn_id=turn_id, prompt=prompt))
    if original_prompt != messages[0].prompt:
        raise NorthstarError(f"{path} original_prompt does not match the first message")

    raw_intent = data["intent"]
    intent = None if raw_intent is None else parse_intent(raw_intent, f"{path} intent")
    intent_message_count = data["intent_message_count"]
    if (
        isinstance(intent_message_count, bool)
        or not isinstance(intent_message_count, int)
        or not 0 <= intent_message_count <= len(messages)
    ):
        raise NorthstarError(f"{path} has an invalid intent_message_count")
    if (intent is None) != (intent_message_count == 0):
        raise NorthstarError(f"{path} intent and intent_message_count disagree")

    expected_phase = (
        PHASE_EXECUTING
        if intent is not None and intent_message_count == len(messages)
        else PHASE_AWAITING_INTENT
    )
    phase = data["phase"]
    if phase != expected_phase:
        raise NorthstarError(
            f"{path} phase {phase!r} does not match its current intent state"
        )
    events = _parse_events(data["events"], path)
    if events[0].get("type") != "task_started" or events[0].get(
        "turn_id"
    ) != messages[0].turn_id:
        raise NorthstarError(f"{path} does not start with its task_started event")
    message_events = [
        event
        for event in events
        if event["type"] in {"task_started", "user_message_recorded"}
    ]
    if [event["turn_id"] for event in message_events] != [
        message.turn_id for message in messages
    ]:
        raise NorthstarError(f"{path} user messages do not match its event history")
    intent_events = [event for event in events if event["type"].startswith("intent_")]
    if intent is None and intent_events:
        raise NorthstarError(f"{path} has intent history without a current intent")
    if intent is not None:
        if not intent_events:
            raise NorthstarError(f"{path} is missing its intent history")
        if intent_events[0]["type"] != "intent_recorded" or any(
            event["type"] != "intent_updated" for event in intent_events[1:]
        ):
            raise NorthstarError(f"{path} has an invalid intent event sequence")
        intent_counts = [event["message_count"] for event in intent_events]
        if intent_counts != sorted(intent_counts) or intent_counts[-1] > len(messages):
            raise NorthstarError(f"{path} has invalid intent history message counts")
        latest = intent_events[-1]
        if (
            latest["message_count"] != intent_message_count
            or parse_intent(latest["intent"], f"{path} latest intent event") != intent
        ):
            raise NorthstarError(f"{path} current intent does not match its history")

    return Task(
        version=version,
        session_id=session_id,
        starting_commit=starting_commit,
        working_tree_clean=True,
        original_prompt=original_prompt,
        user_messages=tuple(messages),
        intent=intent,
        intent_message_count=intent_message_count,
        phase=phase,
        events=events,
    )


def _parse_events(raw_events: Any, path: Path) -> tuple[dict[str, Any], ...]:
    if not isinstance(raw_events, list) or not raw_events:
        raise NorthstarError(f"{path} events must be a non-empty array")
    events: list[dict[str, Any]] = []
    for index, event in enumerate(raw_events):
        if not isinstance(event, dict) or event.get("sequence") != index + 1:
            raise NorthstarError(
                f"{path} events must have consecutive sequence numbers"
            )
        event_type = event.get("type")
        if event_type in {"task_started", "user_message_recorded"}:
            expected = {"sequence", "type", "turn_id"}
            if set(event) != expected:
                raise NorthstarError(f"{path} has a malformed {event_type} event")
            _validate_identifier(event["turn_id"], f"{path} event turn_id")
        elif event_type in {"intent_recorded", "intent_updated"}:
            expected = {"sequence", "type", "message_count", "intent"}
            if set(event) != expected:
                raise NorthstarError(f"{path} has a malformed {event_type} event")
            count = event["message_count"]
            if isinstance(count, bool) or not isinstance(count, int) or count <= 0:
                raise NorthstarError(
                    f"{path} has an invalid intent event message_count"
                )
            parse_intent(event["intent"], f"{path} intent event")
        else:
            raise NorthstarError(f"{path} contains unsupported event {event_type!r}")
        events.append(event)
    return tuple(events)


def _validate_identifier(value: Any, label: str) -> None:
    if not isinstance(value, str) or not value or len(value) > 512:
        raise NorthstarError(
            f"{label} must be a non-empty string of at most 512 characters"
        )


def _validate_task_file(path: Path) -> None:
    if path.is_symlink():
        raise NorthstarError(f"refusing to manage symlinked task state {path}")
    if path.exists() and not path.is_file():
        raise NorthstarError(f"expected a task-state file at {path}")


def _write_task(path: Path, task: Task) -> None:
    _validate_task_file(path)
    try:
        atomic_write(path, _json_bytes(task.to_dict()), mode=0o600)
    except OSError as error:
        raise NorthstarError(
            f"cannot write Northstar task state {path}: {error}"
        ) from error
