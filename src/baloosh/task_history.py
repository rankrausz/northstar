"""Small, non-authoritative audit history for task-state changes."""

from __future__ import annotations

from typing import Any

from baloosh.core import BalooshError


EVENT_TYPES = frozenset(
    {
        "task_started",
        "session_started",
        "user_message_recorded",
        "task_promoted",
        "intent_recorded",
        "intent_updated",
        "intent_confirmed",
        "decision_opened",
        "decision_response_recorded",
        "decision_resolved",
        "evidence_collected",
        "handoff_evidence_reused",
        "admission_review_requested",
        "admission_recorded",
        "stop_blocker_recorded",
    }
)

# Audit events deliberately retain only identifiers and outcome summaries. Current
# task fields are authoritative; history is never replayed to reconstruct them.
AUDIT_FIELDS = {
    "task_started": ("turn_id",),
    "session_started": ("turn_id",),
    "user_message_recorded": ("turn_id",),
    "task_promoted": ("starting_commit",),
    "intent_recorded": ("message_count",),
    "intent_updated": ("message_count",),
    "intent_confirmed": ("message_count",),
    "decision_opened": (),
    "decision_response_recorded": ("turn_id",),
    "decision_resolved": (),
    "evidence_collected": ("fingerprint",),
    "handoff_evidence_reused": ("fingerprint",),
    "admission_review_requested": ("fingerprint",),
    "admission_recorded": ("fingerprint", "status"),
    "stop_blocker_recorded": ("fingerprint", "kind"),
}
LEGACY_DETAIL_FIELDS = {
    "intent_recorded": ("intent",),
    "intent_updated": ("intent",),
    "decision_opened": ("packet",),
    "decision_resolved": ("resolution",),
    "evidence_collected": ("check_states",),
    "admission_recorded": ("reasons", "source"),
}


def append_event(
    events: tuple[dict[str, Any], ...], event_type: str, **details: Any
) -> tuple[dict[str, Any], ...]:
    if event_type not in EVENT_TYPES:
        raise ValueError(f"unsupported audit event {event_type!r}")
    allowed = AUDIT_FIELDS[event_type]
    event = {"sequence": len(events) + 1, "type": event_type}
    event.update({field: details[field] for field in allowed if field in details})
    return events + (event,)


def decode_history(raw_events: Any, label: str) -> tuple[dict[str, Any], ...]:
    """Validate historical event records and reduce them to current audit data."""

    if not isinstance(raw_events, list) or not raw_events:
        raise BalooshError(f"{label} events must be a non-empty array")
    events: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_events):
        if not isinstance(raw, dict) or raw.get("sequence") != index + 1:
            raise BalooshError(
                f"{label} events must have consecutive sequence numbers"
            )
        event_type = raw.get("type")
        if event_type not in EVENT_TYPES:
            raise BalooshError(
                f"{label} contains unsupported event {event_type!r}"
            )
        allowed = {
            "sequence",
            "type",
            *AUDIT_FIELDS[event_type],
            *LEGACY_DETAIL_FIELDS.get(event_type, ()),
        }
        if set(raw) - allowed:
            raise BalooshError(f"{label} has a malformed {event_type} event")
        event = {"sequence": index + 1, "type": event_type}
        for field in AUDIT_FIELDS[event_type]:
            if field in raw:
                event[field] = raw[field]
        _validate_audit_event(event, label)
        events.append(event)
    return tuple(events)


def validate_history(
    events: tuple[dict[str, Any], ...], label: str
) -> None:
    for index, event in enumerate(events):
        if not isinstance(event, dict) or event.get("sequence") != index + 1:
            raise BalooshError(
                f"{label} events must have consecutive sequence numbers"
            )
        event_type = event.get("type")
        if event_type not in EVENT_TYPES:
            raise BalooshError(
                f"{label} contains unsupported event {event_type!r}"
            )
        expected = {"sequence", "type", *AUDIT_FIELDS[event_type]}
        if set(event) != expected:
            raise BalooshError(f"{label} has a malformed {event_type} event")
        _validate_audit_event(event, label)


def _validate_audit_event(event: dict[str, Any], label: str) -> None:
    event_type = event["type"]
    for field in ("turn_id", "starting_commit", "fingerprint", "status"):
        if field in event and (
            not isinstance(event[field], str) or not event[field]
        ):
            raise BalooshError(f"{label} has an invalid {event_type} event")
    if "message_count" in event:
        count = event["message_count"]
        if isinstance(count, bool) or not isinstance(count, int) or count <= 0:
            raise BalooshError(f"{label} has an invalid intent event")
