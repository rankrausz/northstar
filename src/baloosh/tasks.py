"""Compatibility facade for Baloosh's task-state implementation.

The public imports used by the CLI, hooks, admission code, and tests remain here.
Implementation responsibilities live in focused task_* modules.
"""

from baloosh.core import BalooshError, atomic_write
from baloosh.protocol import (
    decision_message_problems,
    render_decision_message,
)
from baloosh.task_codec import (
    decode_task,
    encode_task,
    parse_decision_packet,
    parse_intent,
    parse_task,
    validate_task,
)
from baloosh.task_lifecycle import (
    clear_stop_blocker,
    confirm_intent,
    lightweight_repository_changed,
    open_decision,
    record_stop_blocker,
    record_intent,
    request_admission_review,
    reuse_evidence_for_handoff,
    resolve_decision,
    start_or_update_task,
    store_admission,
    store_evidence,
    store_terminal_withheld,
)
from baloosh.task_models import (
    ADMISSION_ADMITTED,
    ADMISSION_FIELDS,
    ADMISSION_STATES,
    ADMISSION_WITHHELD,
    CHECK_AMBIGUOUS,
    CHECK_CONFIRMED_FAILURE,
    CHECK_CONFIRMED_SUCCESS,
    CHECK_NOT_VERIFIED,
    CHECK_STATES,
    DECISION_PACKET_FIELDS,
    DECISION_RESOLUTION_FIELDS,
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
from baloosh.task_store import (
    BYPASSED_TASKS_RELATIVE_PATH,
    COMPLETED_TASKS_RELATIVE_PATH,
    MalformedTaskRecord,
    TaskInspection,
    archive_all_bypassed_tasks,
    archive_bypassed_task,
    archive_completed_task,
    load_active_task,
    load_lightweight_tasks,
    load_task,
    load_tasks,
    inspect_tasks,
    task_path,
)


# Compatibility names for the V0 facade; implementation lives in protocol.py.
render_decision_packet = render_decision_message


def decision_packet_is_visible(packet: DecisionPacket, message: str) -> bool:
    return not decision_message_problems(packet, message)


__all__ = [name for name in globals() if not name.startswith("_")]
