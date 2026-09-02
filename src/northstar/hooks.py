"""Codex lifecycle hook handlers for Northstar V0."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from northstar.admission import (
    collect_evidence,
    deterministic_blockers,
    mark_review_requested,
    record_terminal_withheld,
    snapshot_repository,
)
from northstar.core import (
    Config,
    NorthstarError,
    Repository,
    discover_repository,
    northstar_is_enabled,
    repository_lock,
    status,
    working_tree_is_clean,
)
from northstar.protocol import (
    admission_protocol,
    completion_protocol,
    decision_message_problems,
    decision_pause_protocol,
    decision_resolution_protocol,
    edit_awaits_decision_protocol,
    edit_requires_intent_protocol,
    initial_session_protocol,
    intent_refresh_protocol,
    missing_admission_record_protocol,
    missing_intent_at_stop_protocol,
    terminal_withheld_protocol,
)
from northstar.tasks import (
    ADMISSION_ADMITTED,
    ADMISSION_WITHHELD,
    LIFECYCLE_LIGHTWEIGHT,
    StopBlocker,
    Task,
    clear_stop_blocker,
    load_task,
    record_stop_blocker,
    start_or_update_task,
)


COMPLETION_HANDOFF_MAX_CHARS = 1200


def parse_hook_input(raw_input: bytes, expected_event: str) -> dict[str, Any]:
    try:
        data = json.loads(raw_input)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise NorthstarError(f"hook input is not valid JSON: {error}") from error
    if not isinstance(data, dict):
        raise NorthstarError("hook input must be a JSON object")
    if data.get("hook_event_name") != expected_event:
        raise NorthstarError(
            f"hook input event must be {expected_event!r}, got "
            f"{data.get('hook_event_name')!r}"
        )
    for field in ("session_id", "cwd"):
        value = data.get(field)
        if not isinstance(value, str) or not value:
            raise NorthstarError(f"hook field `{field}` must be a non-empty string")
    return data


def handle_hook(event: str, raw_input: bytes) -> dict[str, Any]:
    data = parse_hook_input(raw_input, event)
    discovered = discover_repository(Path(data["cwd"]))
    with repository_lock(discovered):
        if not northstar_is_enabled(discovered):
            return {}
        repository, config = status(Path(data["cwd"]))

        if event == "UserPromptSubmit":
            return _handle_prompt(repository, data)
        if event == "PreToolUse":
            return _handle_pre_tool(repository, data)
        if event == "Stop":
            return _handle_stop(repository, config, data)
        raise NorthstarError(f"unsupported Northstar hook event {event!r}")


def hook_failure(event: str, error: Exception) -> dict[str, Any]:
    reason = f"Northstar could not safely handle {event}: {error}"
    if event == "PreToolUse":
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }
    if event == "UserPromptSubmit":
        return {"decision": "block", "reason": reason}
    return {"decision": "block", "reason": reason, "systemMessage": reason}


def _handle_prompt(
    repository: Repository, data: dict[str, Any]
) -> dict[str, Any]:
    turn_id = data.get("turn_id")
    prompt = data.get("prompt")
    if not isinstance(turn_id, str) or not turn_id:
        raise NorthstarError("hook field `turn_id` must be a non-empty string")
    if not isinstance(prompt, str):
        raise NorthstarError("hook field `prompt` must be a string")

    task, _created = start_or_update_task(
        repository,
        session_id=data["session_id"],
        turn_id=turn_id,
        prompt=prompt,
    )
    if task.lifecycle == LIFECYCLE_LIGHTWEIGHT:
        context = initial_session_protocol(task.session_id)
    elif task.pending_decision is not None and task.pending_decision.response is not None:
        context = decision_resolution_protocol(task.session_id)
    else:
        context = intent_refresh_protocol(task.session_id)
    return {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": context,
        }
    }


def _handle_pre_tool(
    repository: Repository, data: dict[str, Any]
) -> dict[str, Any]:
    task = load_task(repository, data["session_id"])
    if task.intent_is_current and task.pending_decision is None:
        return {}
    if task.pending_decision is not None:
        if task.pending_decision.response is None:
            reason = edit_awaits_decision_protocol()
        else:
            reason = decision_resolution_protocol(task.session_id)
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": edit_requires_intent_protocol(task.session_id),
        }
    }


def _handle_stop(
    repository: Repository, config: Config, data: dict[str, Any]
) -> dict[str, Any]:
    stop_hook_active = data.get("stop_hook_active")
    proposed_message = data.get("last_assistant_message")
    if not isinstance(stop_hook_active, bool):
        raise NorthstarError("hook field `stop_hook_active` must be a boolean")
    if proposed_message is not None and not isinstance(proposed_message, str):
        raise NorthstarError(
            "hook field `last_assistant_message` must be a string or null"
        )

    task = load_task(repository, data["session_id"])
    if task.lifecycle == LIFECYCLE_LIGHTWEIGHT:
        return {}
    pending_decision = task.pending_decision
    if pending_decision is not None:
        current = snapshot_repository(
            repository, task.starting_commit, check_artifacts=task.check_artifacts
        )
        if pending_decision.response is not None:
            reason = "the retained decision response has not been resolved"
            return _continue_or_withhold(
                repository,
                task=task,
                fingerprint=current.fingerprint,
                stop_hook_active=stop_hook_active,
                kind="unresolved_decision_response",
                reasons=(reason,),
                corrective_guidance=decision_resolution_protocol(task.session_id),
            )
        presentation_problems = decision_message_problems(
            pending_decision.packet, proposed_message or ""
        )
        if not presentation_problems:
            clear_stop_blocker(repository, session_id=task.session_id)
            return {}
        reason = "the decision pause omits registered decision content"
        return _continue_or_withhold(
            repository,
            task=task,
            fingerprint=current.fingerprint,
            stop_hook_active=stop_hook_active,
            kind="invalid_decision_pause",
            reasons=(reason,),
            corrective_guidance=decision_pause_protocol(
                pending_decision.packet, presentation_problems
            ),
        )

    current = snapshot_repository(
        repository, task.starting_commit, check_artifacts=task.check_artifacts
    )
    admission = task.admission
    if not task.intent_is_current:
        reason = "the sparse intent is missing or stale"
        return _continue_or_withhold(
            repository,
            task=task,
            fingerprint=current.fingerprint,
            stop_hook_active=stop_hook_active,
            kind="missing_intent",
            reasons=(reason,),
            corrective_guidance=missing_intent_at_stop_protocol(task.session_id),
        )

    handoff_problem = _completion_handoff_problem(proposed_message)
    if handoff_problem is not None:
        return _continue_or_withhold(
            repository,
            task=task,
            fingerprint=current.fingerprint,
            stop_hook_active=stop_hook_active,
            kind="invalid_handoff",
            reasons=(handoff_problem,),
            corrective_guidance=completion_protocol(
                "the completion handoff contract is not satisfied: " + handoff_problem
            ),
        )

    if not working_tree_is_clean(repository, check_artifacts=task.check_artifacts):
        reason = "the working tree is dirty and the task changes are not committed"
        return _continue_or_withhold(
            repository,
            task=task,
            fingerprint=current.fingerprint,
            stop_hook_active=stop_hook_active,
            kind="dirty_working_tree",
            reasons=(reason,),
            corrective_guidance=completion_protocol(reason),
        )

    if (
        admission is not None
        and admission.fingerprint == current.fingerprint
        and task.evidence is not None
        and task.evidence.proposed_final_message == proposed_message
    ):
        if admission.status == ADMISSION_ADMITTED:
            clear_stop_blocker(repository, session_id=task.session_id)
            return {}
        if admission.source == "agent":
            return _terminal_warning(admission.reasons)

    if (
        admission is None
        and task.review_requested_fingerprint == current.fingerprint
    ):
        reason = "the admission continuation ended without recording a review result"
        return _continue_or_withhold(
            repository,
            task=task,
            fingerprint=current.fingerprint,
            stop_hook_active=stop_hook_active,
            kind="missing_admission_record",
            reasons=(reason,),
            corrective_guidance=missing_admission_record_protocol(task.session_id),
        )

    task, evidence = collect_evidence(
        repository,
        config,
        task,
        proposed_final_message=proposed_message or "",
    )
    blockers = deterministic_blockers(task)
    if blockers:
        return _continue_or_withhold(
            repository,
            task=task,
            fingerprint=evidence.fingerprint,
            stop_hook_active=stop_hook_active,
            kind="deterministic_evidence",
            reasons=blockers,
            source="deterministic",
            corrective_guidance=completion_protocol(
                "current deterministic evidence is insufficient or failed: "
                + "; ".join(blockers)
            ),
        )

    task = mark_review_requested(repository, task)
    record_stop_blocker(
        repository,
        session_id=task.session_id,
        blocker=StopBlocker(
            fingerprint=evidence.fingerprint,
            kind="missing_admission_record",
            reasons=(
                "the admission continuation ended without recording a review result",
            ),
        ),
    )
    return {"decision": "block", "reason": admission_protocol(task)}


def _continue_or_withhold(
    repository: Repository,
    *,
    task: Task,
    fingerprint: str,
    stop_hook_active: bool,
    kind: str,
    reasons: tuple[str, ...],
    corrective_guidance: str,
    source: str = "protocol",
) -> dict[str, Any]:
    blocker = StopBlocker(fingerprint=fingerprint, kind=kind, reasons=reasons)
    if (
        task.admission is not None
        and task.admission.status == ADMISSION_WITHHELD
        and task.admission.fingerprint == fingerprint
        and task.stop_blocker == blocker
    ):
        return _terminal_warning(reasons)
    if stop_hook_active and task.stop_blocker == blocker:
        record_terminal_withheld(
            repository,
            task=task,
            blocker=blocker,
            source=source,
        )
        return _terminal_warning(reasons)
    record_stop_blocker(
        repository, session_id=task.session_id, blocker=blocker
    )
    return {"decision": "block", "reason": corrective_guidance}


def _terminal_warning(reasons: tuple[str, ...]) -> dict[str, str]:
    return {
        "systemMessage": (
            terminal_withheld_protocol(reasons)
        )
    }


def _completion_handoff_problem(message: str | None) -> str | None:
    if message is None or not message.strip():
        return "the response is empty"
    if len(message.strip()) > COMPLETION_HANDOFF_MAX_CHARS:
        return f"the response exceeds {COMPLETION_HANDOFF_MAX_CHARS} characters"
    return None
