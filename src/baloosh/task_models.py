"""Current in-memory task-state model for Baloosh V0."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


TASK_VERSION = 9
SUPPORTED_TASK_VERSIONS = frozenset(range(1, TASK_VERSION + 1))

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
DECISION_RESOLUTION_FIELDS = ("resolution",)
ADMISSION_FIELDS = ("fingerprint", "status", "reasons")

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
            response = {"turn_id": self.response_turn_id, "prompt": self.response}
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
    tracked_diff_size_bytes: int | None
    tracked_diff_stat: str
    tracked_diff_truncated: bool
    untracked_files: tuple[UntrackedFileEvidence, ...]
    untracked_file_count: int
    untracked_files_truncated: bool
    checks: tuple[CheckEvidence, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "fingerprint": self.fingerprint,
            "collected_at": self.collected_at,
            "proposed_final_message": self.proposed_final_message,
            "tracked_diff": self.tracked_diff,
            "tracked_diff_size_bytes": self.tracked_diff_size_bytes,
            "tracked_diff_stat": self.tracked_diff_stat,
            "tracked_diff_truncated": self.tracked_diff_truncated,
            "untracked_files": [item.to_dict() for item in self.untracked_files],
            "untracked_file_count": self.untracked_file_count,
            "untracked_files_truncated": self.untracked_files_truncated,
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
class StopBlocker:
    fingerprint: str
    kind: str
    reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "fingerprint": self.fingerprint,
            "kind": self.kind,
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True)
class Task:
    version: int
    session_id: str
    starting_commit: str
    working_tree_clean: bool
    lightweight_start_fingerprint: str | None
    lifecycle: str
    original_prompt: str
    user_messages: tuple[UserMessage, ...]
    intent: Intent | None
    intent_message_count: int
    pending_decision: Decision | None
    resolved_decisions: tuple[Decision, ...]
    phase: str
    evidence: Evidence | None
    check_artifacts: tuple[str, ...]
    admission: Admission | None
    review_requested_fingerprint: str | None
    stop_blocker: StopBlocker | None
    events: tuple[dict[str, Any], ...]

    @property
    def intent_is_current(self) -> bool:
        return self.intent is not None and self.intent_message_count == len(
            self.user_messages
        )
