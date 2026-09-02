"""Task lifecycle transitions for Baloosh V0."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from baloosh.core import (
    BalooshError,
    Repository,
    current_commit,
    locked_repository_operation,
    working_tree_is_clean,
)
from baloosh.task_codec import parse_decision_packet, parse_intent
from baloosh.task_history import append_event
from baloosh.task_models import (
    ADMISSION_ADMITTED,
    ADMISSION_WITHHELD,
    DECISION_RESOLUTION_FIELDS,
    LIFECYCLE_IMPLEMENTATION,
    LIFECYCLE_LIGHTWEIGHT,
    PHASE_ADMITTED,
    PHASE_AWAITING_ADMISSION,
    PHASE_AWAITING_DECISION,
    PHASE_AWAITING_INTENT,
    PHASE_EXECUTING,
    PHASE_LIGHTWEIGHT,
    PHASE_RESOLVING_DECISION,
    PHASE_WITHHELD,
    TASK_VERSION,
    Admission,
    Decision,
    Evidence,
    Task,
    StopBlocker,
    UserMessage,
)
from baloosh.task_store import (
    archive_completed_task,
    load_active_task,
    load_task,
    restore_archived_task,
    task_path,
    write_task,
)


@locked_repository_operation
def start_or_update_task(
    repository: Repository, *, session_id: str, turn_id: str, prompt: str
) -> tuple[Task, bool]:
    """Start a session task or append its next user message."""

    _validate_identifier(session_id, "session_id")
    _validate_identifier(turn_id, "turn_id")
    if not isinstance(prompt, str):
        raise BalooshError("hook field `prompt` must be a string")
    if task_path(repository, session_id).exists():
        task = load_task(repository, session_id)
        for message in task.user_messages:
            if message.turn_id == turn_id:
                if message.prompt != prompt:
                    raise BalooshError(
                        f"turn {turn_id!r} was already recorded with different text"
                    )
                return task, False
        if task.pending_decision is not None and task.pending_decision.response is not None:
            raise BalooshError(
                "the pending decision already has a user response; record its "
                "resolution before accepting another message"
            )
        message = UserMessage(turn_id=turn_id, prompt=prompt)
        events = append_event(task.events, "user_message_recorded", turn_id=turn_id)
        pending = task.pending_decision
        phase = PHASE_LIGHTWEIGHT if task.lifecycle == LIFECYCLE_LIGHTWEIGHT else PHASE_AWAITING_INTENT
        if pending is not None:
            pending = replace(pending, response_turn_id=turn_id, response=prompt)
            events = append_event(events, "decision_response_recorded", turn_id=turn_id)
            phase = PHASE_RESOLVING_DECISION
        updated = replace(
            task,
            version=TASK_VERSION,
            user_messages=task.user_messages + (message,),
            pending_decision=pending,
            phase=phase,
            evidence=None,
            admission=None,
            review_requested_fingerprint=None,
            stop_blocker=None,
            events=events,
        )
        write_task(repository, updated)
        return updated, False

    message = UserMessage(turn_id=turn_id, prompt=prompt)
    starting_commit = current_commit(repository)
    from baloosh.admission import snapshot_repository

    lightweight_start = snapshot_repository(repository, starting_commit)
    task = Task(
        version=TASK_VERSION,
        session_id=session_id,
        starting_commit=starting_commit,
        working_tree_clean=working_tree_is_clean(repository),
        lightweight_start_fingerprint=lightweight_start.fingerprint,
        lifecycle=LIFECYCLE_LIGHTWEIGHT,
        original_prompt=prompt,
        user_messages=(message,),
        intent=None,
        intent_message_count=0,
        pending_decision=None,
        resolved_decisions=(),
        phase=PHASE_LIGHTWEIGHT,
        evidence=None,
        check_artifacts=(),
        admission=None,
        review_requested_fingerprint=None,
        stop_blocker=None,
        events=append_event((), "session_started", turn_id=turn_id),
    )
    write_task(repository, task)
    return task, True


@locked_repository_operation
def record_intent(
    repository: Repository, *, session_id: str, data: dict[str, Any]
) -> tuple[Task, bool]:
    intent = parse_intent(data, "intent")
    task = load_task(repository, session_id)
    if task.pending_decision is not None:
        raise BalooshError(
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
    updated = replace(
        task,
        version=TASK_VERSION,
        intent=intent,
        intent_message_count=message_count,
        phase=PHASE_EXECUTING,
        evidence=None,
        admission=None,
        review_requested_fingerprint=None,
        stop_blocker=None,
        events=append_event(task.events, event_type, message_count=message_count),
    )
    try:
        write_task(repository, updated)
    except BaseException:
        if archived is not None:
            restore_archived_task(*archived)
        raise
    return updated, True


@locked_repository_operation
def confirm_intent(
    repository: Repository, *, session_id: str
) -> tuple[Task, bool]:
    """Confirm that retained later messages do not change sparse intent."""

    task = load_task(repository, session_id)
    if task.lifecycle != LIFECYCLE_IMPLEMENTATION or task.intent is None:
        raise BalooshError(
            "cannot confirm unchanged intent before sparse intent is recorded"
        )
    if task.pending_decision is not None:
        raise BalooshError(
            "cannot confirm intent while a Decision Packet is pending; resolve the "
            "captured user response first"
        )
    message_count = len(task.user_messages)
    if task.intent_message_count == message_count:
        return task, False
    updated = replace(
        task,
        version=TASK_VERSION,
        intent_message_count=message_count,
        phase=PHASE_EXECUTING,
        evidence=None,
        admission=None,
        review_requested_fingerprint=None,
        stop_blocker=None,
        events=append_event(
            task.events, "intent_confirmed", message_count=message_count
        ),
    )
    write_task(repository, updated)
    return updated, True


@locked_repository_operation
def open_decision(
    repository: Repository, *, session_id: str, data: dict[str, Any]
) -> tuple[Task, bool]:
    task = load_task(repository, session_id)
    if not task.intent_is_current:
        raise BalooshError("cannot open a decision before the sparse intent is current")
    packet = parse_decision_packet(data, "Decision Packet")
    if task.pending_decision is not None:
        if task.pending_decision.packet == packet and task.pending_decision.response is None:
            return task, False
        raise BalooshError(
            "a Decision Packet is already pending; V0 supports one active human "
            "decision at a time"
        )
    updated = replace(
        task,
        version=TASK_VERSION,
        pending_decision=Decision(packet, None, None, None),
        phase=PHASE_AWAITING_DECISION,
        evidence=None,
        admission=None,
        review_requested_fingerprint=None,
        stop_blocker=None,
        events=append_event(task.events, "decision_opened"),
    )
    write_task(repository, updated)
    return updated, True


@locked_repository_operation
def resolve_decision(
    repository: Repository, *, session_id: str, data: dict[str, Any]
) -> tuple[Task, bool]:
    if not isinstance(data, dict) or set(data) != set(DECISION_RESOLUTION_FIELDS):
        raise BalooshError("decision resolution input must contain exactly `resolution`")
    resolution = data.get("resolution")
    if not isinstance(resolution, str) or not resolution.strip():
        raise BalooshError("decision resolution must be a non-empty string")
    task = load_task(repository, session_id)
    decision = task.pending_decision
    if decision is None:
        if (
            task.resolved_decisions
            and task.resolved_decisions[-1].resolution == resolution
            and task.resolved_decisions[-1].response_turn_id == task.user_messages[-1].turn_id
        ):
            return task, False
        raise BalooshError("no Decision Packet is pending for this task")
    if decision.response is None or decision.response_turn_id is None:
        raise BalooshError(
            "cannot resolve the Decision Packet before the user's response is captured"
        )
    resolved = replace(decision, resolution=resolution)
    updated = replace(
        task,
        version=TASK_VERSION,
        pending_decision=None,
        resolved_decisions=task.resolved_decisions + (resolved,),
        phase=PHASE_AWAITING_INTENT,
        evidence=None,
        admission=None,
        review_requested_fingerprint=None,
        stop_blocker=None,
        events=append_event(task.events, "decision_resolved"),
    )
    write_task(repository, updated)
    return updated, True


@locked_repository_operation
def store_evidence(
    repository: Repository,
    *,
    session_id: str,
    evidence: Evidence,
    check_artifacts: tuple[str, ...] = (),
) -> Task:
    task = load_task(repository, session_id)
    if not task.intent_is_current:
        raise BalooshError("cannot collect completion evidence before intent is current")
    if task.pending_decision is not None:
        raise BalooshError(
            "cannot collect completion evidence while a Decision Packet is pending"
        )
    updated = replace(
        task,
        version=TASK_VERSION,
        phase=PHASE_EXECUTING,
        evidence=evidence,
        check_artifacts=check_artifacts,
        admission=None,
        review_requested_fingerprint=None,
        events=append_event(task.events, "evidence_collected", fingerprint=evidence.fingerprint),
    )
    write_task(repository, updated)
    return updated


@locked_repository_operation
def reuse_evidence_for_handoff(
    repository: Repository, *, session_id: str, proposed_final_message: str
) -> Task:
    """Retain current repository evidence while replacing only the handoff."""

    task = load_task(repository, session_id)
    if task.evidence is None:
        raise BalooshError("cannot reuse missing completion evidence")
    if not task.intent_is_current or task.pending_decision is not None:
        raise BalooshError("cannot reuse evidence while task intent is unresolved")
    if (
        task.admission is None
        or task.admission.status != ADMISSION_ADMITTED
        or task.admission.fingerprint != task.evidence.fingerprint
    ):
        raise BalooshError("cannot reuse evidence without a matching admission")
    evidence = replace(
        task.evidence, proposed_final_message=proposed_final_message
    )
    updated = replace(
        task,
        version=TASK_VERSION,
        phase=PHASE_EXECUTING,
        evidence=evidence,
        admission=None,
        review_requested_fingerprint=None,
        stop_blocker=None,
        events=append_event(
            task.events,
            "handoff_evidence_reused",
            fingerprint=evidence.fingerprint,
        ),
    )
    write_task(repository, updated)
    return updated


@locked_repository_operation
def request_admission_review(
    repository: Repository, *, session_id: str, fingerprint: str
) -> Task:
    task = load_task(repository, session_id)
    if task.evidence is None or task.evidence.fingerprint != fingerprint:
        raise BalooshError("cannot request admission review without matching evidence")
    if task.review_requested_fingerprint == fingerprint and task.admission is None:
        return task
    updated = replace(
        task,
        version=TASK_VERSION,
        phase=PHASE_AWAITING_ADMISSION,
        admission=None,
        review_requested_fingerprint=fingerprint,
        events=append_event(task.events, "admission_review_requested", fingerprint=fingerprint),
    )
    write_task(repository, updated)
    return updated


@locked_repository_operation
def store_admission(
    repository: Repository, *, session_id: str, admission: Admission
) -> Task:
    task = load_task(repository, session_id)
    if task.evidence is None or task.evidence.fingerprint != admission.fingerprint:
        raise BalooshError("admission fingerprint does not match current evidence")
    if task.admission == admission:
        return task
    updated = replace(
        task,
        version=TASK_VERSION,
        phase=PHASE_ADMITTED if admission.status == ADMISSION_ADMITTED else PHASE_WITHHELD,
        admission=admission,
        review_requested_fingerprint=None,
        stop_blocker=None,
        events=append_event(
            task.events,
            "admission_recorded",
            fingerprint=admission.fingerprint,
            status=admission.status,
        ),
    )
    write_task(repository, updated)
    return updated


@locked_repository_operation
def record_stop_blocker(
    repository: Repository, *, session_id: str, blocker: StopBlocker
) -> Task:
    task = load_task(repository, session_id)
    if task.stop_blocker == blocker and task.admission is None:
        return task
    review_is_current = task.review_requested_fingerprint == blocker.fingerprint
    if task.pending_decision is not None:
        phase = (
            PHASE_AWAITING_DECISION
            if task.pending_decision.response is None
            else PHASE_RESOLVING_DECISION
        )
    elif not task.intent_is_current:
        phase = PHASE_AWAITING_INTENT
    else:
        phase = PHASE_AWAITING_ADMISSION if review_is_current else PHASE_EXECUTING
    updated = replace(
        task,
        version=TASK_VERSION,
        phase=phase,
        admission=None,
        review_requested_fingerprint=(
            task.review_requested_fingerprint if review_is_current else None
        ),
        stop_blocker=blocker,
        events=append_event(
            task.events,
            "stop_blocker_recorded",
            fingerprint=blocker.fingerprint,
            kind=blocker.kind,
        ),
    )
    write_task(repository, updated)
    return updated


@locked_repository_operation
def clear_stop_blocker(repository: Repository, *, session_id: str) -> Task:
    task = load_task(repository, session_id)
    if task.stop_blocker is None:
        return task
    admission = task.admission
    if (
        admission is not None
        and admission.status == ADMISSION_WITHHELD
        and admission.fingerprint == task.stop_blocker.fingerprint
        and admission.reasons == task.stop_blocker.reasons
    ):
        admission = None
    updated = replace(
        task,
        version=TASK_VERSION,
        admission=admission,
        stop_blocker=None,
    )
    write_task(repository, updated)
    return updated


@locked_repository_operation
def store_terminal_withheld(
    repository: Repository,
    *,
    session_id: str,
    blocker: StopBlocker,
    recorded_at: str,
    source: str,
) -> Task:
    task = load_task(repository, session_id)
    admission = Admission(
        fingerprint=blocker.fingerprint,
        status=ADMISSION_WITHHELD,
        reasons=blocker.reasons,
        recorded_at=recorded_at,
        source=source,
    )
    if task.admission == admission and task.stop_blocker == blocker:
        return task
    if task.pending_decision is not None:
        phase = (
            PHASE_AWAITING_DECISION
            if task.pending_decision.response is None
            else PHASE_RESOLVING_DECISION
        )
    elif not task.intent_is_current:
        phase = PHASE_AWAITING_INTENT
    else:
        phase = PHASE_WITHHELD
    updated = replace(
        task,
        version=TASK_VERSION,
        phase=phase,
        admission=admission,
        review_requested_fingerprint=None,
        stop_blocker=blocker,
        events=append_event(
            task.events,
            "admission_recorded",
            fingerprint=admission.fingerprint,
            status=admission.status,
        ),
    )
    write_task(repository, updated)
    return updated




def _prepare_lightweight_promotion(
    repository: Repository, task: Task
) -> tuple[Task, tuple[Path, Path] | None]:
    if not working_tree_is_clean(repository):
        raise BalooshError(
            "cannot promote this lightweight session while the working tree is dirty; "
            "finish the current repository work before starting implementation"
        )
    active = load_active_task(repository)
    archived: tuple[Path, Path] | None = None
    if active is not None and active.session_id != task.session_id:
        admission = active.admission
        if admission is None or admission.status != ADMISSION_ADMITTED:
            raise BalooshError(
                "another implementation task already occupies this working tree; "
                "finish its admission before promoting this session"
            )
        from baloosh.admission import snapshot_repository

        current = snapshot_repository(
            repository,
            active.starting_commit,
            check_artifacts=active.check_artifacts,
        )
        if admission.fingerprint != current.fingerprint:
            raise BalooshError(
                "the active implementation task's admission is stale; review it "
                "again before promoting this session"
            )
        source = task_path(repository, active.session_id)
        destination = archive_completed_task(repository, session_id=active.session_id)
        archived = (source, destination)
    starting_commit = current_commit(repository)
    promoted = replace(
        task,
        version=TASK_VERSION,
        starting_commit=starting_commit,
        working_tree_clean=True,
        lightweight_start_fingerprint=None,
        lifecycle=LIFECYCLE_IMPLEMENTATION,
        phase=PHASE_AWAITING_INTENT,
        events=append_event(task.events, "task_promoted", starting_commit=starting_commit),
    )
    return promoted, archived


def lightweight_repository_changed(repository: Repository, task: Task) -> bool:
    """Return whether repository state drifted after a lightweight session began."""

    if task.lifecycle != LIFECYCLE_LIGHTWEIGHT:
        raise BalooshError("repository drift applies only to a lightweight session")
    from baloosh.admission import snapshot_repository

    current = snapshot_repository(repository, task.starting_commit)
    baseline = task.lightweight_start_fingerprint
    if baseline is not None:
        return current.fingerprint != baseline

    # Pre-v8 records did not retain an exact baseline. Preserve read-only use on
    # an already-dirty tree while detecting the states that historical fields
    # can establish conclusively.
    return (
        current_commit(repository) != task.starting_commit
        or (
            task.working_tree_clean
            and not working_tree_is_clean(repository)
        )
    )


def _validate_identifier(value: Any, label: str) -> None:
    if not isinstance(value, str) or not value or len(value) > 512:
        raise BalooshError(
            f"{label} must be a non-empty string of at most 512 characters"
        )
