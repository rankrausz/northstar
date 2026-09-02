"""Task-state decoding, migration, current validation, and encoding."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from baloosh.core import BalooshError
from baloosh.task_history import decode_history, validate_history
from baloosh.task_models import (
    ADMISSION_ADMITTED,
    ADMISSION_STATES,
    CHECK_STATES,
    DECISION_PACKET_FIELDS,
    INTENT_FIELDS,
    LIFECYCLE_IMPLEMENTATION,
    LIFECYCLE_LIGHTWEIGHT,
    LIFECYCLES,
    PHASE_ADMITTED,
    PHASE_AWAITING_ADMISSION,
    PHASE_AWAITING_DECISION,
    PHASE_AWAITING_INTENT,
    PHASE_EXECUTING,
    PHASE_LIGHTWEIGHT,
    PHASE_RESOLVING_DECISION,
    PHASE_WITHHELD,
    SUPPORTED_TASK_VERSIONS,
    TASK_VERSION,
    Admission,
    CheckEvidence,
    Decision,
    DecisionPacket,
    Evidence,
    Intent,
    Task,
    StopBlocker,
    UntrackedFileEvidence,
    UserMessage,
)


_REQUIRED_RECORD_FIELDS = frozenset(
    {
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
)
_ADDITIVE_DEFAULTS: dict[str, Any] = {
    "lifecycle": LIFECYCLE_IMPLEMENTATION,
    "lightweight_start_fingerprint": None,
    "pending_decision": None,
    "resolved_decisions": [],
    "evidence": None,
    "check_artifacts": [],
    "admission": None,
    "review_requested_fingerprint": None,
    "stop_blocker": None,
}
_CURRENT_RECORD_FIELDS = _REQUIRED_RECORD_FIELDS | frozenset(_ADDITIVE_DEFAULTS)


def decode_task(data: dict[str, Any], path: Path) -> Task:
    """Migrate a supported historical JSON record to the current representation."""

    if not isinstance(data, dict):
        raise BalooshError(f"task state {path} must be a JSON object")
    source_version = data.get("version")
    if isinstance(source_version, bool) or source_version not in SUPPORTED_TASK_VERSIONS:
        raise BalooshError(
            f"unsupported Baloosh task version {source_version!r} in {path}; "
            f"this build supports versions 1 through {TASK_VERSION}"
        )
    fields = set(data)
    missing = sorted(_REQUIRED_RECORD_FIELDS - fields)
    unknown = sorted(fields - _CURRENT_RECORD_FIELDS)
    if missing or unknown:
        details: list[str] = []
        if missing:
            details.append("missing: " + ", ".join(missing))
        if unknown:
            details.append("unsupported: " + ", ".join(unknown))
        raise BalooshError(f"malformed task state {path} ({'; '.join(details)})")

    migrated = dict(data)
    for field, default in _ADDITIVE_DEFAULTS.items():
        migrated.setdefault(field, list(default) if isinstance(default, list) else default)
    migrated["version"] = TASK_VERSION
    migrated["events"] = decode_history(migrated["events"], str(path))
    task = _decode_current_record(migrated, path)
    validate_task(task, path)
    return task


def encode_task(task: Task) -> dict[str, Any]:
    """Encode only the current task representation."""

    validate_task(task, Path("<current Baloosh task state>"))
    return {
        "version": TASK_VERSION,
        "session_id": task.session_id,
        "starting_commit": task.starting_commit,
        "working_tree_clean": task.working_tree_clean,
        "lightweight_start_fingerprint": task.lightweight_start_fingerprint,
        "lifecycle": task.lifecycle,
        "original_prompt": task.original_prompt,
        "user_messages": [message.to_dict() for message in task.user_messages],
        "intent": None if task.intent is None else task.intent.to_dict(),
        "intent_message_count": task.intent_message_count,
        "pending_decision": (
            None if task.pending_decision is None else task.pending_decision.to_dict()
        ),
        "resolved_decisions": [
            decision.to_dict() for decision in task.resolved_decisions
        ],
        "phase": task.phase,
        "evidence": None if task.evidence is None else task.evidence.to_dict(),
        "check_artifacts": list(task.check_artifacts),
        "admission": None if task.admission is None else task.admission.to_dict(),
        "review_requested_fingerprint": task.review_requested_fingerprint,
        "stop_blocker": (
            None if task.stop_blocker is None else task.stop_blocker.to_dict()
        ),
        "events": [dict(event) for event in task.events],
    }


def parse_intent(data: dict[str, Any], label: str) -> Intent:
    if not isinstance(data, dict):
        raise BalooshError(f"{label} must be a JSON object")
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
        raise BalooshError(
            f"{label} must contain exactly the four V0 fields ({'; '.join(details)})"
        )
    goal = data["goal"]
    if not isinstance(goal, str) or not goal.strip():
        raise BalooshError(f"{label}.goal must be a non-empty string")
    arrays: dict[str, tuple[str, ...]] = {}
    for field in INTENT_FIELDS[1:]:
        value = data[field]
        if not isinstance(value, list) or any(
            not isinstance(item, str) or not item.strip() for item in value
        ):
            raise BalooshError(
                f"{label}.{field} must be an array of non-empty strings"
            )
        arrays[field] = tuple(value)
    return Intent(
        goal=goal,
        explicit_constraints=arrays["explicit_constraints"],
        explicit_non_goals=arrays["explicit_non_goals"],
        unresolved_product_uncertainty=arrays["unresolved_product_uncertainty"],
    )


def parse_decision_packet(data: dict[str, Any], label: str) -> DecisionPacket:
    if not isinstance(data, dict) or set(data) != set(DECISION_PACKET_FIELDS):
        raise BalooshError(
            f"{label} must contain exactly: " + ", ".join(DECISION_PACKET_FIELDS)
        )
    for field in (
        "decision",
        "why_it_matters",
        "recommendation",
        "why_this_belongs_to_human",
    ):
        if not isinstance(data[field], str) or not data[field].strip():
            raise BalooshError(f"{label}.{field} must be a non-empty string")
    options = data["options"]
    if not isinstance(options, list) or len(options) < 2 or any(
        not isinstance(option, str) or not option.strip() for option in options
    ):
        raise BalooshError(
            f"{label}.options must contain at least two non-empty strings"
        )
    return DecisionPacket(
        decision=data["decision"],
        why_it_matters=data["why_it_matters"],
        options=tuple(options),
        recommendation=data["recommendation"],
        why_this_belongs_to_human=data["why_this_belongs_to_human"],
    )


def validate_task(task: Task, path: Path) -> None:
    """Validate invariants of the current in-memory representation."""

    if task.version != TASK_VERSION:
        raise BalooshError(f"{path} is not current task state")
    _validate_identifier(task.session_id, f"{path} session_id")
    if not isinstance(task.starting_commit, str) or not task.starting_commit:
        raise BalooshError(f"{path} starting_commit must be a non-empty string")
    if not isinstance(task.working_tree_clean, bool):
        raise BalooshError(f"{path} working_tree_clean must be a boolean")
    baseline = task.lightweight_start_fingerprint
    if baseline is not None and (
        not isinstance(baseline, str)
        or len(baseline) != 64
        or any(character not in "0123456789abcdef" for character in baseline)
    ):
        raise BalooshError(
            f"{path} lightweight_start_fingerprint must be null or a SHA-256 digest"
        )
    if task.lifecycle not in LIFECYCLES:
        raise BalooshError(f"{path} has an unsupported lifecycle")
    if task.lifecycle == LIFECYCLE_IMPLEMENTATION and not task.working_tree_clean:
        raise BalooshError(f"{path} must confirm a clean implementation baseline")
    if not isinstance(task.original_prompt, str):
        raise BalooshError(f"{path} original_prompt must be a string")
    if not task.user_messages:
        raise BalooshError(f"{path} user_messages must be a non-empty array")
    seen_turns: set[str] = set()
    for index, message in enumerate(task.user_messages):
        label = f"{path} user_messages[{index}]"
        _validate_identifier(message.turn_id, f"{label}.turn_id")
        if message.turn_id in seen_turns:
            raise BalooshError(f"{path} contains duplicate turn_id {message.turn_id!r}")
        if not isinstance(message.prompt, str):
            raise BalooshError(f"{label}.prompt must be a string")
        seen_turns.add(message.turn_id)
    if task.original_prompt != task.user_messages[0].prompt:
        raise BalooshError(f"{path} original_prompt does not match the first message")
    if (
        isinstance(task.intent_message_count, bool)
        or not isinstance(task.intent_message_count, int)
        or not 0 <= task.intent_message_count <= len(task.user_messages)
    ):
        raise BalooshError(f"{path} has an invalid intent_message_count")
    if (task.intent is None) != (task.intent_message_count == 0):
        raise BalooshError(f"{path} intent and intent_message_count disagree")
    if task.intent is not None:
        parse_intent(task.intent.to_dict(), f"{path} intent")
    if task.pending_decision is not None:
        _validate_decision(task.pending_decision, f"{path} pending_decision")
        if task.pending_decision.resolution is not None:
            raise BalooshError(f"{path} pending decision is already resolved")
    for index, decision in enumerate(task.resolved_decisions):
        _validate_decision(decision, f"{path} resolved_decisions[{index}]")
        if decision.response is None or decision.resolution is None:
            raise BalooshError(
                f"{path} resolved decisions must contain a response and resolution"
            )
    _parse_check_artifacts(list(task.check_artifacts), f"{path} check_artifacts")
    if task.evidence is None and task.review_requested_fingerprint is not None:
        raise BalooshError(f"{path} has admission state without evidence")
    if (
        task.evidence is None
        and task.admission is not None
        and task.admission.source != "protocol"
    ):
        raise BalooshError(f"{path} has admission state without evidence")
    if task.evidence is not None:
        _parse_evidence(task.evidence.to_dict(), f"{path} evidence")
        if (
            task.admission is not None
            and task.admission.source != "protocol"
            and task.admission.fingerprint != task.evidence.fingerprint
        ):
            raise BalooshError(f"{path} admission does not match its evidence")
        if task.review_requested_fingerprint is not None and (
            task.review_requested_fingerprint != task.evidence.fingerprint
        ):
            raise BalooshError(f"{path} review request does not match its evidence")
    if task.admission is not None:
        _parse_admission(task.admission.to_dict(), f"{path} admission")
    if task.stop_blocker is not None:
        _parse_stop_blocker(task.stop_blocker.to_dict(), f"{path} stop_blocker")
        if task.admission is not None and (
            task.admission.status == ADMISSION_ADMITTED
            or task.admission.fingerprint != task.stop_blocker.fingerprint
            or task.admission.reasons != task.stop_blocker.reasons
        ):
            raise BalooshError(f"{path} admission disagrees with its stop blocker")
    if task.review_requested_fingerprint is not None and (
        not isinstance(task.review_requested_fingerprint, str)
        or not task.review_requested_fingerprint
    ):
        raise BalooshError(
            f"{path} review_requested_fingerprint must be null or non-empty"
        )
    if task.lifecycle == LIFECYCLE_LIGHTWEIGHT:
        if task.intent is not None or task.pending_decision is not None:
            raise BalooshError(f"{path} lightweight session has managed task state")
        if (
            task.resolved_decisions
            or task.evidence is not None
            or task.check_artifacts
            or task.admission is not None
            or task.stop_blocker is not None
        ):
            raise BalooshError(f"{path} lightweight session has completion state")
    expected_phase = _expected_phase(task)
    if task.phase != expected_phase:
        raise BalooshError(
            f"{path} phase {task.phase!r} does not match its current intent state"
        )
    validate_history(task.events, str(path))


def _decode_current_record(data: dict[str, Any], path: Path) -> Task:
    session_id = data["session_id"]
    _validate_identifier(session_id, f"{path} session_id")
    raw_messages = data["user_messages"]
    if not isinstance(raw_messages, list):
        raise BalooshError(f"{path} user_messages must be a non-empty array")
    messages: list[UserMessage] = []
    for index, raw in enumerate(raw_messages):
        label = f"{path} user_messages[{index}]"
        if not isinstance(raw, dict) or set(raw) != {"turn_id", "prompt"}:
            raise BalooshError(f"{label} must contain turn_id and prompt")
        messages.append(UserMessage(turn_id=raw["turn_id"], prompt=raw["prompt"]))
    raw_intent = data["intent"]
    intent = None if raw_intent is None else parse_intent(raw_intent, f"{path} intent")
    raw_pending = data["pending_decision"]
    pending = None if raw_pending is None else _parse_decision(raw_pending, f"{path} pending_decision")
    raw_resolved = data["resolved_decisions"]
    if not isinstance(raw_resolved, list):
        raise BalooshError(f"{path} resolved_decisions must be an array")
    raw_evidence = data["evidence"]
    evidence = None if raw_evidence is None else _parse_evidence(raw_evidence, f"{path} evidence")
    check_artifacts = _parse_check_artifacts(
        data["check_artifacts"], f"{path} check_artifacts"
    )
    raw_admission = data["admission"]
    admission = None if raw_admission is None else _parse_admission(raw_admission, f"{path} admission")
    raw_stop_blocker = data["stop_blocker"]
    stop_blocker = (
        None
        if raw_stop_blocker is None
        else _parse_stop_blocker(raw_stop_blocker, f"{path} stop_blocker")
    )
    return Task(
        version=TASK_VERSION,
        session_id=session_id,
        starting_commit=data["starting_commit"],
        working_tree_clean=data["working_tree_clean"],
        lightweight_start_fingerprint=data["lightweight_start_fingerprint"],
        lifecycle=data["lifecycle"],
        original_prompt=data["original_prompt"],
        user_messages=tuple(messages),
        intent=intent,
        intent_message_count=data["intent_message_count"],
        pending_decision=pending,
        resolved_decisions=tuple(
            _parse_decision(item, f"{path} resolved_decisions[{index}]")
            for index, item in enumerate(raw_resolved)
        ),
        phase=data["phase"],
        evidence=evidence,
        check_artifacts=check_artifacts,
        admission=admission,
        review_requested_fingerprint=data["review_requested_fingerprint"],
        stop_blocker=stop_blocker,
        events=data["events"],
    )


def _parse_decision(data: Any, label: str) -> Decision:
    if not isinstance(data, dict) or set(data) != {"packet", "response", "resolution"}:
        raise BalooshError(f"{label} is malformed")
    packet = parse_decision_packet(data["packet"], f"{label}.packet")
    raw_response = data["response"]
    response_turn_id: str | None = None
    response: str | None = None
    if raw_response is not None:
        if not isinstance(raw_response, dict) or set(raw_response) != {"turn_id", "prompt"}:
            raise BalooshError(f"{label}.response is malformed")
        response_turn_id = raw_response["turn_id"]
        _validate_identifier(response_turn_id, f"{label}.response.turn_id")
        response = raw_response["prompt"]
        if not isinstance(response, str):
            raise BalooshError(f"{label}.response.prompt must be a string")
    resolution = data["resolution"]
    if resolution is not None and (
        not isinstance(resolution, str) or not resolution.strip()
    ):
        raise BalooshError(f"{label}.resolution must be null or non-empty")
    if resolution is not None and response is None:
        raise BalooshError(f"{label} cannot have a resolution without a response")
    return Decision(packet, response_turn_id, response, resolution)


def _validate_decision(decision: Decision, label: str) -> None:
    parse_decision_packet(decision.packet.to_dict(), f"{label}.packet")
    if (decision.response_turn_id is None) != (decision.response is None):
        raise BalooshError(f"{label}.response is malformed")
    if decision.response_turn_id is not None:
        _validate_identifier(decision.response_turn_id, f"{label}.response.turn_id")
    if decision.resolution is not None and (
        not isinstance(decision.resolution, str) or not decision.resolution.strip()
    ):
        raise BalooshError(f"{label}.resolution must be null or non-empty")
    if decision.resolution is not None and decision.response is None:
        raise BalooshError(f"{label} cannot have a resolution without a response")


def _parse_untracked_file(data: Any, label: str) -> UntrackedFileEvidence:
    expected = {"path", "kind", "size_bytes", "sha256", "content", "content_truncated"}
    if not isinstance(data, dict) or set(data) != expected:
        raise BalooshError(f"{label} is malformed")
    if not isinstance(data["path"], str) or not data["path"]:
        raise BalooshError(f"{label}.path must be a non-empty string")
    if data["kind"] not in {"file", "symlink", "other"}:
        raise BalooshError(f"{label}.kind is unsupported")
    size = data["size_bytes"]
    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        raise BalooshError(f"{label}.size_bytes must be a non-negative integer")
    digest = data["sha256"]
    if not isinstance(digest, str) or len(digest) != 64:
        raise BalooshError(f"{label}.sha256 must be a SHA-256 digest")
    if data["content"] is not None and not isinstance(data["content"], str):
        raise BalooshError(f"{label}.content must be a string or null")
    if not isinstance(data["content_truncated"], bool):
        raise BalooshError(f"{label}.content_truncated must be a boolean")
    return UntrackedFileEvidence(
        data["path"], data["kind"], size, digest, data["content"], data["content_truncated"]
    )


def _parse_check(data: Any, label: str) -> CheckEvidence:
    expected = {
        "command", "timeout_seconds", "started_at", "ended_at", "exit_code",
        "stdout", "stderr", "output_truncated", "state",
    }
    if not isinstance(data, dict) or set(data) != expected:
        raise BalooshError(f"{label} is malformed")
    command = data["command"]
    if not isinstance(command, list) or not command or any(
        not isinstance(part, str) or not part for part in command
    ):
        raise BalooshError(f"{label}.command is invalid")
    timeout = data["timeout_seconds"]
    if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0:
        raise BalooshError(f"{label}.timeout_seconds is invalid")
    for field in ("started_at", "ended_at"):
        if data[field] is not None and (
            not isinstance(data[field], str) or not data[field]
        ):
            raise BalooshError(f"{label}.{field} is invalid")
    exit_code = data["exit_code"]
    if exit_code is not None and (
        isinstance(exit_code, bool) or not isinstance(exit_code, int)
    ):
        raise BalooshError(f"{label}.exit_code is invalid")
    for field in ("stdout", "stderr"):
        if not isinstance(data[field], str):
            raise BalooshError(f"{label}.{field} must be a string")
    if not isinstance(data["output_truncated"], bool):
        raise BalooshError(f"{label}.output_truncated must be a boolean")
    if data["state"] not in CHECK_STATES:
        raise BalooshError(f"{label}.state is unsupported")
    return CheckEvidence(
        tuple(command), timeout, data["started_at"], data["ended_at"], exit_code,
        data["stdout"], data["stderr"], data["output_truncated"], data["state"]
    )


def _parse_evidence(data: Any, label: str) -> Evidence:
    historical = {
        "fingerprint", "collected_at", "proposed_final_message", "tracked_diff",
        "tracked_diff_truncated", "untracked_files", "checks",
    }
    bounded_files = historical | {"untracked_file_count", "untracked_files_truncated"}
    current = bounded_files | {"tracked_diff_size_bytes", "tracked_diff_stat"}
    if not isinstance(data, dict) or set(data) not in (
        historical,
        bounded_files,
        current,
    ):
        raise BalooshError(f"{label} is malformed")
    for field in ("fingerprint", "collected_at"):
        if not isinstance(data[field], str) or not data[field]:
            raise BalooshError(f"{label}.{field} must be a non-empty string")
    for field in ("proposed_final_message", "tracked_diff"):
        if not isinstance(data[field], str):
            raise BalooshError(f"{label}.{field} must be a string")
    if not isinstance(data["tracked_diff_truncated"], bool):
        raise BalooshError(f"{label}.tracked_diff_truncated must be a boolean")
    tracked_diff_size = data.get("tracked_diff_size_bytes")
    if tracked_diff_size is not None and (
        isinstance(tracked_diff_size, bool)
        or not isinstance(tracked_diff_size, int)
        or tracked_diff_size < 0
    ):
        raise BalooshError(f"{label}.tracked_diff_size_bytes is invalid")
    tracked_diff_stat = data.get("tracked_diff_stat", "")
    if not isinstance(tracked_diff_stat, str):
        raise BalooshError(f"{label}.tracked_diff_stat must be a string")
    if not isinstance(data["untracked_files"], list) or not isinstance(data["checks"], list):
        raise BalooshError(f"{label} file and check collections must be arrays")
    untracked_count = data.get("untracked_file_count", len(data["untracked_files"]))
    if (
        isinstance(untracked_count, bool)
        or not isinstance(untracked_count, int)
        or untracked_count < len(data["untracked_files"])
    ):
        raise BalooshError(f"{label}.untracked_file_count is invalid")
    untracked_truncated = data.get("untracked_files_truncated", False)
    if not isinstance(untracked_truncated, bool) or untracked_truncated != (
        untracked_count > len(data["untracked_files"])
    ):
        raise BalooshError(f"{label}.untracked_files_truncated is invalid")
    return Evidence(
        data["fingerprint"], data["collected_at"], data["proposed_final_message"],
        data["tracked_diff"], tracked_diff_size, tracked_diff_stat,
        data["tracked_diff_truncated"],
        tuple(
            _parse_untracked_file(item, f"{label}.untracked_files[{index}]")
            for index, item in enumerate(data["untracked_files"])
        ),
        untracked_count, untracked_truncated,
        tuple(
            _parse_check(item, f"{label}.checks[{index}]")
            for index, item in enumerate(data["checks"])
        ),
    )


def _parse_check_artifacts(data: Any, label: str) -> tuple[str, ...]:
    if not isinstance(data, list) or any(
        not isinstance(item, str) or not item for item in data
    ):
        raise BalooshError(f"{label} must be an array of non-empty paths")
    if list(data) != sorted(set(data)):
        raise BalooshError(f"{label} must be sorted and free of duplicates")
    return tuple(data)


def _parse_admission(data: Any, label: str) -> Admission:
    expected = {"fingerprint", "status", "reasons", "recorded_at", "source"}
    if not isinstance(data, dict) or set(data) != expected:
        raise BalooshError(f"{label} is malformed")
    if not isinstance(data["fingerprint"], str) or not data["fingerprint"]:
        raise BalooshError(f"{label}.fingerprint must be a non-empty string")
    if data["status"] not in ADMISSION_STATES:
        raise BalooshError(f"{label}.status is unsupported")
    reasons = data["reasons"]
    if not isinstance(reasons, list) or not reasons or any(
        not isinstance(reason, str) or not reason.strip() for reason in reasons
    ):
        raise BalooshError(f"{label}.reasons must contain concise reasons")
    if not isinstance(data["recorded_at"], str) or not data["recorded_at"]:
        raise BalooshError(f"{label}.recorded_at must be a non-empty string")
    if data["source"] not in {"agent", "deterministic", "protocol"}:
        raise BalooshError(f"{label}.source is unsupported")
    return Admission(
        data["fingerprint"], data["status"], tuple(reasons), data["recorded_at"], data["source"]
    )


def _parse_stop_blocker(data: Any, label: str) -> StopBlocker:
    expected = {"fingerprint", "kind", "reasons"}
    if not isinstance(data, dict) or set(data) != expected:
        raise BalooshError(f"{label} is malformed")
    for field in ("fingerprint", "kind"):
        if not isinstance(data[field], str) or not data[field]:
            raise BalooshError(f"{label}.{field} must be a non-empty string")
    reasons = data["reasons"]
    if not isinstance(reasons, list) or not reasons or any(
        not isinstance(reason, str) or not reason.strip() for reason in reasons
    ):
        raise BalooshError(f"{label}.reasons must contain concise reasons")
    return StopBlocker(data["fingerprint"], data["kind"], tuple(reasons))


def _expected_phase(task: Task) -> str:
    if task.lifecycle == LIFECYCLE_LIGHTWEIGHT:
        return PHASE_LIGHTWEIGHT
    if task.pending_decision is not None:
        return (
            PHASE_AWAITING_DECISION
            if task.pending_decision.response is None
            else PHASE_RESOLVING_DECISION
        )
    if not task.intent_is_current:
        return PHASE_AWAITING_INTENT
    if task.admission is not None:
        return PHASE_ADMITTED if task.admission.status == ADMISSION_ADMITTED else PHASE_WITHHELD
    if task.review_requested_fingerprint is not None:
        return PHASE_AWAITING_ADMISSION
    return PHASE_EXECUTING


def _validate_identifier(value: Any, label: str) -> None:
    if not isinstance(value, str) or not value or len(value) > 512:
        raise BalooshError(
            f"{label} must be a non-empty string of at most 512 characters"
        )


# Kept as the public compatibility name while callers move to the explicit boundary.
parse_task = decode_task
