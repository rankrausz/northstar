"""Intent-preserving task state for Northstar V0."""

from __future__ import annotations

import hashlib
import os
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


TASK_VERSION = 4
SUPPORTED_TASK_VERSIONS = frozenset({1, 2, 3, 4})
COMPLETED_TASKS_RELATIVE_PATH = TASKS_RELATIVE_PATH / "completed"
BYPASSED_TASKS_RELATIVE_PATH = TASKS_RELATIVE_PATH / "bypassed"
INTENT_FIELDS = (
    "goal",
    "explicit_constraints",
    "explicit_non_goals",
    "unresolved_product_uncertainty",
)
DECISION_PACKET_FIELDS = (
    "decision",
    "why_it_matters",
    "options",
    "recommendation",
    "why_this_belongs_to_human",
)
PHASE_AWAITING_INTENT = "awaiting_intent"
PHASE_LIGHTWEIGHT = "lightweight"
PHASE_AWAITING_DECISION = "awaiting_decision"
PHASE_RESOLVING_DECISION = "resolving_decision"
PHASE_EXECUTING = "executing"
PHASE_AWAITING_ADMISSION = "awaiting_admission"
PHASE_ADMITTED = "admitted"
PHASE_WITHHELD = "withheld"

CHECK_CONFIRMED_SUCCESS = "confirmed success"
CHECK_CONFIRMED_FAILURE = "confirmed failure"
CHECK_AMBIGUOUS = "ambiguous result"
CHECK_NOT_VERIFIED = "not verified"
CHECK_STATES = frozenset(
    {
        CHECK_CONFIRMED_SUCCESS,
        CHECK_CONFIRMED_FAILURE,
        CHECK_AMBIGUOUS,
        CHECK_NOT_VERIFIED,
    }
)
ADMISSION_ADMITTED = "admitted"
ADMISSION_WITHHELD = "withheld"
ADMISSION_STATES = frozenset({ADMISSION_ADMITTED, ADMISSION_WITHHELD})
LIFECYCLE_LIGHTWEIGHT = "lightweight"
LIFECYCLE_IMPLEMENTATION = "implementation"
LIFECYCLES = frozenset({LIFECYCLE_LIGHTWEIGHT, LIFECYCLE_IMPLEMENTATION})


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
class DecisionPacket:
    decision: str
    why_it_matters: str
    options: tuple[str, ...]
    recommendation: str
    why_this_belongs_to_human: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision,
            "why_it_matters": self.why_it_matters,
            "options": list(self.options),
            "recommendation": self.recommendation,
            "why_this_belongs_to_human": self.why_this_belongs_to_human,
        }


@dataclass(frozen=True)
class Decision:
    packet: DecisionPacket
    response_turn_id: str | None
    response: str | None
    resolution: str | None

    def to_dict(self) -> dict[str, Any]:
        response = None
        if self.response_turn_id is not None and self.response is not None:
            response = {
                "turn_id": self.response_turn_id,
                "prompt": self.response,
            }
        return {
            "packet": self.packet.to_dict(),
            "response": response,
            "resolution": self.resolution,
        }


@dataclass(frozen=True)
class UntrackedFileEvidence:
    path: str
    kind: str
    size_bytes: int
    sha256: str
    content: str | None
    content_truncated: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "kind": self.kind,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "content": self.content,
            "content_truncated": self.content_truncated,
        }


@dataclass(frozen=True)
class CheckEvidence:
    command: tuple[str, ...]
    timeout_seconds: int
    started_at: str | None
    ended_at: str | None
    exit_code: int | None
    stdout: str
    stderr: str
    output_truncated: bool
    state: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "command": list(self.command),
            "timeout_seconds": self.timeout_seconds,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "exit_code": self.exit_code,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "output_truncated": self.output_truncated,
            "state": self.state,
        }


@dataclass(frozen=True)
class Evidence:
    fingerprint: str
    collected_at: str
    proposed_final_message: str
    tracked_diff: str
    tracked_diff_truncated: bool
    untracked_files: tuple[UntrackedFileEvidence, ...]
    checks: tuple[CheckEvidence, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "fingerprint": self.fingerprint,
            "collected_at": self.collected_at,
            "proposed_final_message": self.proposed_final_message,
            "tracked_diff": self.tracked_diff,
            "tracked_diff_truncated": self.tracked_diff_truncated,
            "untracked_files": [item.to_dict() for item in self.untracked_files],
            "checks": [check.to_dict() for check in self.checks],
        }


@dataclass(frozen=True)
class Admission:
    fingerprint: str
    status: str
    reasons: tuple[str, ...]
    recorded_at: str
    source: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "fingerprint": self.fingerprint,
            "status": self.status,
            "reasons": list(self.reasons),
            "recorded_at": self.recorded_at,
            "source": self.source,
        }


@dataclass(frozen=True)
class Task:
    version: int
    session_id: str
    starting_commit: str
    working_tree_clean: bool
    lifecycle: str
    original_prompt: str
    user_messages: tuple[UserMessage, ...]
    intent: Intent | None
    intent_message_count: int
    pending_decision: Decision | None
    resolved_decisions: tuple[Decision, ...]
    phase: str
    evidence: Evidence | None
    admission: Admission | None
    review_requested_fingerprint: str | None
    events: tuple[dict[str, Any], ...]

    @property
    def intent_is_current(self) -> bool:
        return (
            self.intent is not None
            and self.intent_message_count == len(self.user_messages)
        )

    def to_dict(self) -> dict[str, Any]:
        data = {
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
        if self.version >= 4:
            data["lifecycle"] = self.lifecycle
        if self.version >= 2:
            data.update(
                {
                    "evidence": (
                        None if self.evidence is None else self.evidence.to_dict()
                    ),
                    "admission": (
                        None if self.admission is None else self.admission.to_dict()
                    ),
                    "review_requested_fingerprint": self.review_requested_fingerprint,
                }
            )
        if self.version >= 3:
            data.update(
                {
                    "pending_decision": (
                        None
                        if self.pending_decision is None
                        else self.pending_decision.to_dict()
                    ),
                    "resolved_decisions": [
                        decision.to_dict() for decision in self.resolved_decisions
                    ],
                }
            )
        return data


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
    if len(matching_tasks) > 1:
        raise NorthstarError(
            f"multiple Northstar records exist for Codex session {session_id!r}"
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

        if (
            task.pending_decision is not None
            and task.pending_decision.response is not None
        ):
            raise NorthstarError(
                "the pending decision already has a user response; record its "
                "resolution before accepting another message"
            )

        message = UserMessage(turn_id=turn_id, prompt=prompt)
        new_events: tuple[dict[str, Any], ...] = (
            {
                "sequence": len(task.events) + 1,
                "type": "user_message_recorded",
                "turn_id": turn_id,
            },
        )
        pending_decision = task.pending_decision
        phase = (
            PHASE_LIGHTWEIGHT
            if task.lifecycle == LIFECYCLE_LIGHTWEIGHT
            else PHASE_AWAITING_INTENT
        )
        if pending_decision is not None:
            pending_decision = replace(
                pending_decision,
                response_turn_id=turn_id,
                response=prompt,
            )
            new_events += (
                {
                    "sequence": len(task.events) + 2,
                    "type": "decision_response_recorded",
                    "turn_id": turn_id,
                },
            )
            phase = PHASE_RESOLVING_DECISION
        events = task.events + new_events
        updated = replace(
            task,
            version=TASK_VERSION,
            user_messages=task.user_messages + (message,),
            pending_decision=pending_decision,
            phase=phase,
            evidence=None,
            admission=None,
            review_requested_fingerprint=None,
            events=events,
        )
        _write_task(path, updated)
        return updated, False

    message = UserMessage(turn_id=turn_id, prompt=prompt)
    task = Task(
        version=TASK_VERSION,
        session_id=session_id,
        starting_commit=current_commit(repository),
        working_tree_clean=working_tree_is_clean(repository),
        lifecycle=LIFECYCLE_LIGHTWEIGHT,
        original_prompt=prompt,
        user_messages=(message,),
        intent=None,
        intent_message_count=0,
        pending_decision=None,
        resolved_decisions=(),
        phase=PHASE_LIGHTWEIGHT,
        evidence=None,
        admission=None,
        review_requested_fingerprint=None,
        events=(
            {
                "sequence": 1,
                "type": "session_started",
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

    intent = parse_intent(data, "intent")
    task = load_task(repository, session_id)
    if task.pending_decision is not None:
        raise NorthstarError(
            "cannot record intent while a Decision Packet is pending; resolve the "
            "captured user response first"
        )
    archived: tuple[Path, Path] | None = None
    if task.lifecycle == LIFECYCLE_LIGHTWEIGHT:
        task, archived = _prepare_lightweight_promotion(repository, task)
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
        version=TASK_VERSION,
        intent=intent,
        intent_message_count=message_count,
        phase=PHASE_EXECUTING,
        evidence=None,
        admission=None,
        review_requested_fingerprint=None,
        events=events,
    )
    try:
        _write_task(task_path(repository, session_id), updated)
    except BaseException:
        if archived is not None:
            _restore_archived_task(*archived)
        raise
    return updated, True


def open_decision(
    repository: Repository, *, session_id: str, data: dict[str, Any]
) -> tuple[Task, bool]:
    """Register the one human-owned Decision Packet that may pause the task."""

    task = load_task(repository, session_id)
    if not task.intent_is_current:
        raise NorthstarError(
            "cannot open a decision before the sparse intent is current"
        )
    packet = parse_decision_packet(data, "Decision Packet")
    if task.pending_decision is not None:
        if (
            task.pending_decision.packet == packet
            and task.pending_decision.response is None
        ):
            return task, False
        raise NorthstarError(
            "a Decision Packet is already pending; V0 supports one active human "
            "decision at a time"
        )

    decision = Decision(
        packet=packet,
        response_turn_id=None,
        response=None,
        resolution=None,
    )
    events = task.events + (
        {
            "sequence": len(task.events) + 1,
            "type": "decision_opened",
            "packet": packet.to_dict(),
        },
    )
    updated = replace(
        task,
        version=TASK_VERSION,
        pending_decision=decision,
        phase=PHASE_AWAITING_DECISION,
        evidence=None,
        admission=None,
        review_requested_fingerprint=None,
        events=events,
    )
    _write_task(task_path(repository, session_id), updated)
    return updated, True


def resolve_decision(
    repository: Repository, *, session_id: str, data: dict[str, Any]
) -> tuple[Task, bool]:
    """Record the active agent's interpretation of the retained user response."""

    if not isinstance(data, dict) or set(data) != {"resolution"}:
        raise NorthstarError(
            "decision resolution input must contain exactly `resolution`"
        )
    resolution = data.get("resolution")
    if not isinstance(resolution, str) or not resolution.strip():
        raise NorthstarError("decision resolution must be a non-empty string")

    task = load_task(repository, session_id)
    decision = task.pending_decision
    if decision is None:
        if (
            task.resolved_decisions
            and task.resolved_decisions[-1].resolution == resolution
            and task.resolved_decisions[-1].response_turn_id
            == task.user_messages[-1].turn_id
        ):
            return task, False
        raise NorthstarError("no Decision Packet is pending for this task")
    if decision.response is None or decision.response_turn_id is None:
        raise NorthstarError(
            "cannot resolve the Decision Packet before the user's response is captured"
        )

    resolved = replace(decision, resolution=resolution)
    events = task.events + (
        {
            "sequence": len(task.events) + 1,
            "type": "decision_resolved",
            "resolution": resolution,
        },
    )
    updated = replace(
        task,
        version=TASK_VERSION,
        pending_decision=None,
        resolved_decisions=task.resolved_decisions + (resolved,),
        phase=PHASE_AWAITING_INTENT,
        evidence=None,
        admission=None,
        review_requested_fingerprint=None,
        events=events,
    )
    _write_task(task_path(repository, session_id), updated)
    return updated, True


def render_decision_packet(packet: DecisionPacket) -> str:
    options = "\n".join(f"- {option}" for option in packet.options)
    return (
        "Decision\n\n"
        f"{packet.decision}\n\n"
        "Why it matters\n\n"
        f"{packet.why_it_matters}\n\n"
        "Options\n\n"
        f"{options}\n\n"
        "Recommendation\n\n"
        f"{packet.recommendation}\n\n"
        "Why this belongs to the human\n\n"
        f"{packet.why_this_belongs_to_human}"
    )


def decision_packet_is_visible(packet: DecisionPacket, message: str) -> bool:
    required = (
        "Decision",
        "Why it matters",
        "Options",
        "Recommendation",
        "Why this belongs to the human",
        packet.decision,
        packet.why_it_matters,
        *packet.options,
        packet.recommendation,
        packet.why_this_belongs_to_human,
    )
    return all(value in message for value in required)


def store_evidence(
    repository: Repository, *, session_id: str, evidence: Evidence
) -> Task:
    """Replace stale completion state with evidence for one repository fingerprint."""

    task = load_task(repository, session_id)
    if not task.intent_is_current:
        raise NorthstarError("cannot collect completion evidence before intent is current")
    if task.pending_decision is not None:
        raise NorthstarError(
            "cannot collect completion evidence while a Decision Packet is pending"
        )
    events = task.events + (
        {
            "sequence": len(task.events) + 1,
            "type": "evidence_collected",
            "fingerprint": evidence.fingerprint,
            "check_states": [check.state for check in evidence.checks],
        },
    )
    updated = replace(
        task,
        version=TASK_VERSION,
        phase=PHASE_EXECUTING,
        evidence=evidence,
        admission=None,
        review_requested_fingerprint=None,
        events=events,
    )
    _write_task(task_path(repository, session_id), updated)
    return updated


def request_admission_review(
    repository: Repository, *, session_id: str, fingerprint: str
) -> Task:
    """Mark current evidence as awaiting the active agent's semantic review."""

    task = load_task(repository, session_id)
    if task.evidence is None or task.evidence.fingerprint != fingerprint:
        raise NorthstarError("cannot request admission review without matching evidence")
    if task.review_requested_fingerprint == fingerprint and task.admission is None:
        return task
    events = task.events + (
        {
            "sequence": len(task.events) + 1,
            "type": "admission_review_requested",
            "fingerprint": fingerprint,
        },
    )
    updated = replace(
        task,
        version=TASK_VERSION,
        phase=PHASE_AWAITING_ADMISSION,
        admission=None,
        review_requested_fingerprint=fingerprint,
        events=events,
    )
    _write_task(task_path(repository, session_id), updated)
    return updated


def store_admission(
    repository: Repository, *, session_id: str, admission: Admission
) -> Task:
    """Store an admitted or withheld result against the latest evidence."""

    task = load_task(repository, session_id)
    if task.evidence is None or task.evidence.fingerprint != admission.fingerprint:
        raise NorthstarError("admission fingerprint does not match current evidence")
    if task.admission == admission:
        return task
    events = task.events + (
        {
            "sequence": len(task.events) + 1,
            "type": "admission_recorded",
            "fingerprint": admission.fingerprint,
            "status": admission.status,
            "reasons": list(admission.reasons),
            "source": admission.source,
        },
    )
    updated = replace(
        task,
        version=TASK_VERSION,
        phase=(
            PHASE_ADMITTED
            if admission.status == ADMISSION_ADMITTED
            else PHASE_WITHHELD
        ),
        admission=admission,
        review_requested_fingerprint=None,
        events=events,
    )
    _write_task(task_path(repository, session_id), updated)
    return updated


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


def _prepare_lightweight_promotion(
    repository: Repository, task: Task
) -> tuple[Task, tuple[Path, Path] | None]:
    """Prepare one atomic intent write after validating slot invariants."""

    if not working_tree_is_clean(repository):
        raise NorthstarError(
            "cannot promote this lightweight session while the working tree is dirty; "
            "finish the current repository work before starting implementation"
        )

    active = load_active_task(repository)
    archived: tuple[Path, Path] | None = None
    if active is not None and active.session_id != task.session_id:
        admission = active.admission
        if admission is None or admission.status != ADMISSION_ADMITTED:
            raise NorthstarError(
                "another implementation task already occupies this working tree; "
                "finish its admission before promoting this session"
            )
        # The local import avoids coupling task-state parsing to admission assembly.
        from northstar.admission import snapshot_repository

        current = snapshot_repository(repository, active.starting_commit)
        if admission.fingerprint != current.fingerprint:
            raise NorthstarError(
                "the active implementation task's admission is stale; review it "
                "again before promoting this session"
            )
        source = task_path(repository, active.session_id)
        destination = archive_completed_task(
            repository, session_id=active.session_id
        )
        archived = (source, destination)

    starting_commit = current_commit(repository)
    events = task.events + (
        {
            "sequence": len(task.events) + 1,
            "type": "task_promoted",
            "starting_commit": starting_commit,
        },
    )
    promoted = replace(
        task,
        version=TASK_VERSION,
        starting_commit=starting_commit,
        working_tree_clean=True,
        lifecycle=LIFECYCLE_IMPLEMENTATION,
        phase=PHASE_AWAITING_INTENT,
        events=events,
    )
    return promoted, archived


def _restore_archived_task(source: Path, destination: Path) -> None:
    try:
        os.replace(destination, source)
        for changed_directory in (source.parent, destination.parent):
            descriptor = os.open(changed_directory, os.O_RDONLY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
    except OSError as error:
        raise NorthstarError(
            "intent promotion failed and the previous active task could not be "
            f"restored from {destination}: {error}"
        ) from error


def archive_completed_task(repository: Repository, *, session_id: str) -> Path:
    """Move one completed task out of the active slot without discarding its record."""

    task = load_task(repository, session_id)
    if task.lifecycle != LIFECYCLE_IMPLEMENTATION:
        raise NorthstarError("cannot archive a lightweight session as completed")
    if task.admission is None or task.admission.status != ADMISSION_ADMITTED:
        raise NorthstarError("cannot archive a task without an admitted completion")

    source = task_path(repository, session_id)
    directory = repository.root / COMPLETED_TASKS_RELATIVE_PATH
    if directory.is_symlink():
        raise NorthstarError(f"refusing to manage symlinked path {directory}")
    if directory.exists() and not directory.is_dir():
        raise NorthstarError(f"expected a directory at {directory}")
    try:
        directory.mkdir(mode=0o700, exist_ok=True)
    except OSError as error:
        raise NorthstarError(
            f"cannot create completed task storage {directory}: {error}"
        ) from error

    destination = directory / source.name
    _validate_task_file(destination)
    if destination.exists():
        raise NorthstarError(
            f"completed task state already exists for session {session_id!r}"
        )
    try:
        os.replace(source, destination)
        for changed_directory in (source.parent, destination.parent):
            descriptor = os.open(changed_directory, os.O_RDONLY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
    except OSError as error:
        raise NorthstarError(
            f"cannot archive completed task state {source}: {error}"
        ) from error
    return destination


def archive_bypassed_task(repository: Repository, *, session_id: str) -> Path:
    """Retire session state that crossed a disabled Northstar interval."""

    load_task(repository, session_id)

    source = task_path(repository, session_id)
    directory = repository.root / BYPASSED_TASKS_RELATIVE_PATH
    if directory.is_symlink():
        raise NorthstarError(f"refusing to manage symlinked path {directory}")
    if directory.exists() and not directory.is_dir():
        raise NorthstarError(f"expected a directory at {directory}")
    try:
        directory.mkdir(mode=0o700, exist_ok=True)
    except OSError as error:
        raise NorthstarError(
            f"cannot create bypassed task storage {directory}: {error}"
        ) from error

    destination = directory / source.name
    suffix = 1
    while destination.exists():
        destination = directory / f"{source.stem}.{suffix}{source.suffix}"
        suffix += 1
    _validate_task_file(destination)
    try:
        os.replace(source, destination)
        for changed_directory in (source.parent, destination.parent):
            descriptor = os.open(changed_directory, os.O_RDONLY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
    except OSError as error:
        raise NorthstarError(
            f"cannot archive bypassed task state {source}: {error}"
        ) from error
    return destination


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


def parse_decision_packet(data: dict[str, Any], label: str) -> DecisionPacket:
    if not isinstance(data, dict) or set(data) != set(DECISION_PACKET_FIELDS):
        raise NorthstarError(
            f"{label} must contain exactly: " + ", ".join(DECISION_PACKET_FIELDS)
        )
    for field in (
        "decision",
        "why_it_matters",
        "recommendation",
        "why_this_belongs_to_human",
    ):
        if not isinstance(data[field], str) or not data[field].strip():
            raise NorthstarError(f"{label}.{field} must be a non-empty string")
    options = data["options"]
    if (
        not isinstance(options, list)
        or len(options) < 2
        or any(not isinstance(option, str) or not option.strip() for option in options)
    ):
        raise NorthstarError(
            f"{label}.options must contain at least two non-empty strings"
        )
    return DecisionPacket(
        decision=data["decision"],
        why_it_matters=data["why_it_matters"],
        options=tuple(options),
        recommendation=data["recommendation"],
        why_this_belongs_to_human=data["why_this_belongs_to_human"],
    )


def _parse_decision(data: Any, label: str) -> Decision:
    if not isinstance(data, dict) or set(data) != {
        "packet",
        "response",
        "resolution",
    }:
        raise NorthstarError(f"{label} is malformed")
    packet = parse_decision_packet(data["packet"], f"{label}.packet")
    raw_response = data["response"]
    response_turn_id: str | None = None
    response: str | None = None
    if raw_response is not None:
        if not isinstance(raw_response, dict) or set(raw_response) != {
            "turn_id",
            "prompt",
        }:
            raise NorthstarError(f"{label}.response is malformed")
        response_turn_id = raw_response["turn_id"]
        _validate_identifier(response_turn_id, f"{label}.response.turn_id")
        response = raw_response["prompt"]
        if not isinstance(response, str):
            raise NorthstarError(f"{label}.response.prompt must be a string")
    resolution = data["resolution"]
    if resolution is not None and (
        not isinstance(resolution, str) or not resolution.strip()
    ):
        raise NorthstarError(f"{label}.resolution must be null or non-empty")
    if resolution is not None and response is None:
        raise NorthstarError(f"{label} cannot have a resolution without a response")
    return Decision(
        packet=packet,
        response_turn_id=response_turn_id,
        response=response,
        resolution=resolution,
    )


def _parse_untracked_file(data: Any, label: str) -> UntrackedFileEvidence:
    expected = {
        "path",
        "kind",
        "size_bytes",
        "sha256",
        "content",
        "content_truncated",
    }
    if not isinstance(data, dict) or set(data) != expected:
        raise NorthstarError(f"{label} is malformed")
    if not isinstance(data["path"], str) or not data["path"]:
        raise NorthstarError(f"{label}.path must be a non-empty string")
    if data["kind"] not in {"file", "symlink", "other"}:
        raise NorthstarError(f"{label}.kind is unsupported")
    size_bytes = data["size_bytes"]
    if isinstance(size_bytes, bool) or not isinstance(size_bytes, int) or size_bytes < 0:
        raise NorthstarError(f"{label}.size_bytes must be a non-negative integer")
    digest = data["sha256"]
    if not isinstance(digest, str) or len(digest) != 64:
        raise NorthstarError(f"{label}.sha256 must be a SHA-256 digest")
    content = data["content"]
    if content is not None and not isinstance(content, str):
        raise NorthstarError(f"{label}.content must be a string or null")
    if not isinstance(data["content_truncated"], bool):
        raise NorthstarError(f"{label}.content_truncated must be a boolean")
    return UntrackedFileEvidence(
        path=data["path"],
        kind=data["kind"],
        size_bytes=size_bytes,
        sha256=digest,
        content=content,
        content_truncated=data["content_truncated"],
    )


def _parse_check(data: Any, label: str) -> CheckEvidence:
    expected = {
        "command",
        "timeout_seconds",
        "started_at",
        "ended_at",
        "exit_code",
        "stdout",
        "stderr",
        "output_truncated",
        "state",
    }
    if not isinstance(data, dict) or set(data) != expected:
        raise NorthstarError(f"{label} is malformed")
    command = data["command"]
    if (
        not isinstance(command, list)
        or not command
        or any(not isinstance(part, str) or not part for part in command)
    ):
        raise NorthstarError(f"{label}.command is invalid")
    timeout = data["timeout_seconds"]
    if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0:
        raise NorthstarError(f"{label}.timeout_seconds is invalid")
    for field in ("started_at", "ended_at"):
        if data[field] is not None and (
            not isinstance(data[field], str) or not data[field]
        ):
            raise NorthstarError(f"{label}.{field} is invalid")
    exit_code = data["exit_code"]
    if exit_code is not None and (
        isinstance(exit_code, bool) or not isinstance(exit_code, int)
    ):
        raise NorthstarError(f"{label}.exit_code is invalid")
    for field in ("stdout", "stderr"):
        if not isinstance(data[field], str):
            raise NorthstarError(f"{label}.{field} must be a string")
    if not isinstance(data["output_truncated"], bool):
        raise NorthstarError(f"{label}.output_truncated must be a boolean")
    state = data["state"]
    if state not in CHECK_STATES:
        raise NorthstarError(f"{label}.state is unsupported")
    return CheckEvidence(
        command=tuple(command),
        timeout_seconds=timeout,
        started_at=data["started_at"],
        ended_at=data["ended_at"],
        exit_code=exit_code,
        stdout=data["stdout"],
        stderr=data["stderr"],
        output_truncated=data["output_truncated"],
        state=state,
    )


def _parse_evidence(data: Any, label: str) -> Evidence:
    expected = {
        "fingerprint",
        "collected_at",
        "proposed_final_message",
        "tracked_diff",
        "tracked_diff_truncated",
        "untracked_files",
        "checks",
    }
    if not isinstance(data, dict) or set(data) != expected:
        raise NorthstarError(f"{label} is malformed")
    for field in ("fingerprint", "collected_at"):
        if not isinstance(data[field], str) or not data[field]:
            raise NorthstarError(f"{label}.{field} must be a non-empty string")
    for field in ("proposed_final_message", "tracked_diff"):
        if not isinstance(data[field], str):
            raise NorthstarError(f"{label}.{field} must be a string")
    if not isinstance(data["tracked_diff_truncated"], bool):
        raise NorthstarError(f"{label}.tracked_diff_truncated must be a boolean")
    raw_files = data["untracked_files"]
    raw_checks = data["checks"]
    if not isinstance(raw_files, list) or not isinstance(raw_checks, list):
        raise NorthstarError(f"{label} file and check collections must be arrays")
    return Evidence(
        fingerprint=data["fingerprint"],
        collected_at=data["collected_at"],
        proposed_final_message=data["proposed_final_message"],
        tracked_diff=data["tracked_diff"],
        tracked_diff_truncated=data["tracked_diff_truncated"],
        untracked_files=tuple(
            _parse_untracked_file(item, f"{label}.untracked_files[{index}]")
            for index, item in enumerate(raw_files)
        ),
        checks=tuple(
            _parse_check(item, f"{label}.checks[{index}]")
            for index, item in enumerate(raw_checks)
        ),
    )


def _parse_admission(data: Any, label: str) -> Admission:
    expected = {"fingerprint", "status", "reasons", "recorded_at", "source"}
    if not isinstance(data, dict) or set(data) != expected:
        raise NorthstarError(f"{label} is malformed")
    if not isinstance(data["fingerprint"], str) or not data["fingerprint"]:
        raise NorthstarError(f"{label}.fingerprint must be a non-empty string")
    if data["status"] not in ADMISSION_STATES:
        raise NorthstarError(f"{label}.status is unsupported")
    reasons = data["reasons"]
    if (
        not isinstance(reasons, list)
        or not reasons
        or any(not isinstance(reason, str) or not reason.strip() for reason in reasons)
    ):
        raise NorthstarError(f"{label}.reasons must contain concise reasons")
    if not isinstance(data["recorded_at"], str) or not data["recorded_at"]:
        raise NorthstarError(f"{label}.recorded_at must be a non-empty string")
    if data["source"] not in {"agent", "deterministic", "protocol"}:
        raise NorthstarError(f"{label}.source is unsupported")
    return Admission(
        fingerprint=data["fingerprint"],
        status=data["status"],
        reasons=tuple(reasons),
        recorded_at=data["recorded_at"],
        source=data["source"],
    )


def parse_task(data: dict[str, Any], path: Path) -> Task:
    base_fields = {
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
    version = data.get("version")
    if isinstance(version, bool) or version not in SUPPORTED_TASK_VERSIONS:
        raise NorthstarError(
            f"unsupported Northstar task version {version!r} in {path}; "
            f"this build supports versions 1 through {TASK_VERSION}"
        )
    expected = base_fields
    if version >= 2:
        expected = base_fields | {
            "evidence",
            "admission",
            "review_requested_fingerprint",
        }
    if version >= 3:
        expected = expected | {"pending_decision", "resolved_decisions"}
    if version >= 4:
        expected = expected | {"lifecycle"}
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

    session_id = data["session_id"]
    _validate_identifier(session_id, f"{path} session_id")
    starting_commit = data["starting_commit"]
    if not isinstance(starting_commit, str) or not starting_commit:
        raise NorthstarError(f"{path} starting_commit must be a non-empty string")
    working_tree_clean = data["working_tree_clean"]
    if not isinstance(working_tree_clean, bool):
        raise NorthstarError(f"{path} working_tree_clean must be a boolean")
    lifecycle = LIFECYCLE_IMPLEMENTATION
    if version >= 4:
        lifecycle = data["lifecycle"]
        if lifecycle not in LIFECYCLES:
            raise NorthstarError(f"{path} has an unsupported lifecycle")
    if lifecycle == LIFECYCLE_IMPLEMENTATION and not working_tree_clean:
        raise NorthstarError(f"{path} must confirm a clean implementation baseline")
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

    pending_decision: Decision | None = None
    resolved_decisions: tuple[Decision, ...] = ()
    if version >= 3:
        raw_pending = data["pending_decision"]
        pending_decision = (
            None
            if raw_pending is None
            else _parse_decision(raw_pending, f"{path} pending_decision")
        )
        if pending_decision is not None and pending_decision.resolution is not None:
            raise NorthstarError(f"{path} pending decision is already resolved")
        raw_resolved = data["resolved_decisions"]
        if not isinstance(raw_resolved, list):
            raise NorthstarError(f"{path} resolved_decisions must be an array")
        resolved_decisions = tuple(
            _parse_decision(item, f"{path} resolved_decisions[{index}]")
            for index, item in enumerate(raw_resolved)
        )
        if any(
            item.response is None or item.resolution is None
            for item in resolved_decisions
        ):
            raise NorthstarError(
                f"{path} resolved decisions must contain a response and resolution"
            )

    evidence: Evidence | None = None
    admission: Admission | None = None
    review_requested_fingerprint: str | None = None
    if version >= 2:
        raw_evidence = data["evidence"]
        evidence = (
            None
            if raw_evidence is None
            else _parse_evidence(raw_evidence, f"{path} evidence")
        )
        raw_admission = data["admission"]
        admission = (
            None
            if raw_admission is None
            else _parse_admission(raw_admission, f"{path} admission")
        )
        review_requested_fingerprint = data["review_requested_fingerprint"]
        if review_requested_fingerprint is not None and (
            not isinstance(review_requested_fingerprint, str)
            or not review_requested_fingerprint
        ):
            raise NorthstarError(
                f"{path} review_requested_fingerprint must be null or non-empty"
            )
        if evidence is None and (
            admission is not None or review_requested_fingerprint is not None
        ):
            raise NorthstarError(f"{path} has admission state without evidence")
        if evidence is not None:
            if admission is not None and admission.fingerprint != evidence.fingerprint:
                raise NorthstarError(f"{path} admission does not match its evidence")
            if (
                review_requested_fingerprint is not None
                and review_requested_fingerprint != evidence.fingerprint
            ):
                raise NorthstarError(
                    f"{path} review request does not match its evidence"
                )

    if lifecycle == LIFECYCLE_LIGHTWEIGHT:
        expected_phase = PHASE_LIGHTWEIGHT
    elif pending_decision is not None:
        expected_phase = (
            PHASE_AWAITING_DECISION
            if pending_decision.response is None
            else PHASE_RESOLVING_DECISION
        )
    elif intent is None or intent_message_count != len(messages):
        expected_phase = PHASE_AWAITING_INTENT
    elif admission is not None:
        expected_phase = (
            PHASE_ADMITTED
            if admission.status == ADMISSION_ADMITTED
            else PHASE_WITHHELD
        )
    elif review_requested_fingerprint is not None:
        expected_phase = PHASE_AWAITING_ADMISSION
    else:
        expected_phase = PHASE_EXECUTING
    phase = data["phase"]
    if phase != expected_phase:
        raise NorthstarError(
            f"{path} phase {phase!r} does not match its current intent state"
        )
    events = _parse_events(data["events"], path)
    starting_event_type = events[0].get("type")
    if (
        starting_event_type not in {"task_started", "session_started"}
        or events[0].get("turn_id") != messages[0].turn_id
    ):
        raise NorthstarError(f"{path} does not start with its session event")
    if version < 4 and starting_event_type != "task_started":
        raise NorthstarError(f"{path} has a session event from a newer task version")
    message_events = [
        event
        for event in events
        if event["type"] in {
            "task_started",
            "session_started",
            "user_message_recorded",
        }
    ]
    if [event["turn_id"] for event in message_events] != [
        message.turn_id for message in messages
    ]:
        raise NorthstarError(f"{path} user messages do not match its event history")
    historical_resolved, historical_pending = _decisions_from_events(
        events, tuple(messages), path
    )
    if (
        historical_resolved != resolved_decisions
        or historical_pending != pending_decision
    ):
        raise NorthstarError(f"{path} decisions do not match their event history")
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

    promotion_events = [event for event in events if event["type"] == "task_promoted"]
    if lifecycle == LIFECYCLE_LIGHTWEIGHT:
        if intent is not None or pending_decision is not None or resolved_decisions:
            raise NorthstarError(f"{path} lightweight session has managed task state")
        if evidence is not None or admission is not None or promotion_events:
            raise NorthstarError(f"{path} lightweight session has completion state")
    elif starting_event_type == "session_started":
        if len(promotion_events) != 1:
            raise NorthstarError(f"{path} promoted task must have one promotion event")
        promotion = promotion_events[0]
        if intent is None:
            raise NorthstarError(f"{path} promoted task is missing sparse intent")
        if (
            promotion["starting_commit"] != starting_commit
            or not working_tree_clean
        ):
            raise NorthstarError(f"{path} promotion event does not match its baseline")
        managed_event_types = {
            "intent_recorded",
            "intent_updated",
            "decision_opened",
            "decision_response_recorded",
            "decision_resolved",
            "evidence_collected",
            "admission_review_requested",
            "admission_recorded",
        }
        if any(
            event["type"] in managed_event_types
            and event["sequence"] < promotion["sequence"]
            for event in events
        ):
            raise NorthstarError(f"{path} has managed task history before promotion")

    if evidence is not None:
        evidence_events = [
            event for event in events if event["type"] == "evidence_collected"
        ]
        if not evidence_events:
            raise NorthstarError(f"{path} is missing its evidence history")
        latest_evidence = evidence_events[-1]
        if (
            latest_evidence["fingerprint"] != evidence.fingerprint
            or latest_evidence["check_states"]
            != [check.state for check in evidence.checks]
        ):
            raise NorthstarError(f"{path} current evidence does not match its history")
        evidence_sequence = latest_evidence["sequence"]
        if admission is not None:
            admission_events = [
                event
                for event in events
                if event["type"] == "admission_recorded"
                and event["sequence"] > evidence_sequence
            ]
            if not admission_events:
                raise NorthstarError(f"{path} is missing its admission history")
            latest_admission = admission_events[-1]
            if (
                latest_admission["fingerprint"] != admission.fingerprint
                or latest_admission["status"] != admission.status
                or latest_admission["reasons"] != list(admission.reasons)
                or latest_admission["source"] != admission.source
            ):
                raise NorthstarError(
                    f"{path} current admission does not match its history"
                )
        elif review_requested_fingerprint is not None:
            review_events = [
                event
                for event in events
                if event["type"] == "admission_review_requested"
                and event["sequence"] > evidence_sequence
            ]
            if (
                not review_events
                or review_events[-1]["fingerprint"]
                != review_requested_fingerprint
            ):
                raise NorthstarError(f"{path} is missing its review request history")

    return Task(
        version=version,
        session_id=session_id,
        starting_commit=starting_commit,
        working_tree_clean=working_tree_clean,
        lifecycle=lifecycle,
        original_prompt=original_prompt,
        user_messages=tuple(messages),
        intent=intent,
        intent_message_count=intent_message_count,
        pending_decision=pending_decision,
        resolved_decisions=resolved_decisions,
        phase=phase,
        evidence=evidence,
        admission=admission,
        review_requested_fingerprint=review_requested_fingerprint,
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
        if event_type in {
            "task_started",
            "session_started",
            "user_message_recorded",
        }:
            expected = {"sequence", "type", "turn_id"}
            if set(event) != expected:
                raise NorthstarError(f"{path} has a malformed {event_type} event")
            _validate_identifier(event["turn_id"], f"{path} event turn_id")
        elif event_type == "task_promoted":
            expected = {"sequence", "type", "starting_commit"}
            if set(event) != expected:
                raise NorthstarError(f"{path} has a malformed task_promoted event")
            if (
                not isinstance(event["starting_commit"], str)
                or not event["starting_commit"]
            ):
                raise NorthstarError(f"{path} has an invalid promoted baseline")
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
        elif event_type == "decision_opened":
            expected = {"sequence", "type", "packet"}
            if set(event) != expected:
                raise NorthstarError(f"{path} has a malformed decision_opened event")
            parse_decision_packet(event["packet"], f"{path} decision event")
        elif event_type == "decision_response_recorded":
            expected = {"sequence", "type", "turn_id"}
            if set(event) != expected:
                raise NorthstarError(
                    f"{path} has a malformed decision_response_recorded event"
                )
            _validate_identifier(event["turn_id"], f"{path} event turn_id")
        elif event_type == "decision_resolved":
            expected = {"sequence", "type", "resolution"}
            if set(event) != expected:
                raise NorthstarError(f"{path} has a malformed decision_resolved event")
            resolution = event["resolution"]
            if not isinstance(resolution, str) or not resolution.strip():
                raise NorthstarError(f"{path} has an invalid decision resolution")
        elif event_type == "evidence_collected":
            expected = {"sequence", "type", "fingerprint", "check_states"}
            if set(event) != expected:
                raise NorthstarError(f"{path} has a malformed evidence event")
            if not isinstance(event["fingerprint"], str) or not event["fingerprint"]:
                raise NorthstarError(f"{path} has an invalid evidence fingerprint")
            states = event["check_states"]
            if not isinstance(states, list) or any(
                state not in CHECK_STATES for state in states
            ):
                raise NorthstarError(f"{path} has invalid evidence check states")
        elif event_type == "admission_review_requested":
            expected = {"sequence", "type", "fingerprint"}
            if set(event) != expected:
                raise NorthstarError(f"{path} has a malformed review request event")
            if not isinstance(event["fingerprint"], str) or not event["fingerprint"]:
                raise NorthstarError(f"{path} has an invalid review fingerprint")
        elif event_type == "admission_recorded":
            expected = {
                "sequence",
                "type",
                "fingerprint",
                "status",
                "reasons",
                "source",
            }
            if set(event) != expected:
                raise NorthstarError(f"{path} has a malformed admission event")
            _parse_admission(
                {
                    "fingerprint": event["fingerprint"],
                    "status": event["status"],
                    "reasons": event["reasons"],
                    "recorded_at": "event-history",
                    "source": event["source"],
                },
                f"{path} admission event",
            )
        else:
            raise NorthstarError(f"{path} contains unsupported event {event_type!r}")
        events.append(event)
    return tuple(events)


def _decisions_from_events(
    events: tuple[dict[str, Any], ...],
    messages: tuple[UserMessage, ...],
    path: Path,
) -> tuple[tuple[Decision, ...], Decision | None]:
    prompts = {message.turn_id: message.prompt for message in messages}
    resolved: list[Decision] = []
    pending: Decision | None = None
    for event in events:
        event_type = event["type"]
        if event_type == "decision_opened":
            if pending is not None:
                raise NorthstarError(f"{path} opens a second active decision")
            pending = Decision(
                packet=parse_decision_packet(
                    event["packet"], f"{path} decision event"
                ),
                response_turn_id=None,
                response=None,
                resolution=None,
            )
        elif event_type == "decision_response_recorded":
            turn_id = event["turn_id"]
            if pending is None or pending.response is not None or turn_id not in prompts:
                raise NorthstarError(f"{path} has an invalid decision response event")
            pending = replace(
                pending,
                response_turn_id=turn_id,
                response=prompts[turn_id],
            )
        elif event_type == "decision_resolved":
            if pending is None or pending.response is None:
                raise NorthstarError(f"{path} resolves a decision without a response")
            pending = replace(pending, resolution=event["resolution"])
            resolved.append(pending)
            pending = None
    return tuple(resolved), pending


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
