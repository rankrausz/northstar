"""Codex lifecycle hook handlers for Northstar V0."""

from __future__ import annotations

import json
import shlex
from pathlib import Path
from typing import Any

from northstar.admission import (
    collect_evidence,
    deterministic_blockers,
    mark_review_requested,
    record_terminal_withheld,
    render_admission_request,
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
from northstar.tasks import (
    ADMISSION_ADMITTED,
    ADMISSION_WITHHELD,
    LIFECYCLE_LIGHTWEIGHT,
    StopBlocker,
    Task,
    clear_stop_blocker,
    decision_packet_is_visible,
    load_task,
    record_stop_blocker,
    render_decision_packet,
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
    command = f"northstar task intent --session-id {shlex.quote(task.session_id)}"
    decision_command = (
        "northstar decision open --session-id " + shlex.quote(task.session_id)
    )
    resolution_command = (
        "northstar decision resolve --session-id " + shlex.quote(task.session_id)
    )
    if task.lifecycle == LIFECYCLE_LIGHTWEIGHT:
        context = (
            "Northstar retained this as a lightweight session. Read-only responses may "
            "finish normally without completion admission and this session does not "
            "occupy the implementation-task slot. Preserve the original user prompt as "
            "authoritative and investigate freely. If the request requires file edits "
            "or an implementation completion claim, first send one JSON "
            f"object to `{command}` on stdin with exactly: `goal` (string), "
            "`explicit_constraints` (array), `explicit_non_goals` (array), and "
            "`unresolved_product_uncertainty` (array). Keep the projection sparse: do "
            "not promote inferred preferences or implementation choices into explicit "
            "requirements. Recording intent atomically promotes this session to the "
            "single managed implementation task and enforces a clean baseline. Resolve "
            "ordinary engineering choices autonomously. Pause "
            "only for a consequential choice that remains human-owned after repository "
            "evidence and ordinary judgment are exhausted: user-visible behavior, "
            "security or privacy, durable data semantics, a public interface, meaningful "
            "cost or scope, difficult-to-reverse architecture, or an explicit product "
            "principle. Before asking, send one complete internal JSON Decision Packet to "
            f"`{decision_command}` with exactly "
            "`decision`, `why_it_matters`, `options`, `recommendation`, and "
            "`why_this_belongs_to_human`. Keep every field concise and in plain language, "
            "then present the rendered message naturally: ask for the decision, explain "
            "only why it matters, give the meaningful options and recommendation, and say "
            "why the user's judgment is needed. Do not expose the packet structure or "
            "implementation detail the user does not need. Make a short reply sufficient. "
            "On completion, write a brief, natural handoff. Lead with a plain completion "
            "signal or outcome, give only the simplified details the user needs, and say "
            "what should happen next. Do not force labeled sections or expose Northstar's "
            "internal protocol. Before that handoff, perform "
            "all available checks and reviews, commit the task changes, and leave the "
            "working tree clean. Do not delegate checking, reviewing, or committing "
            "back to the user; the recommended next step must come after the current "
            "task is fully handed off."
        )
    elif task.pending_decision is not None and task.pending_decision.response is not None:
        context = (
            "Northstar retained this message verbatim as the response to the pending "
            "Decision Packet in the same task. Interpret the response, then send one "
            f"JSON object to `{resolution_command}` on stdin with exactly `resolution` "
            "(a non-empty string). Next, update the current sparse intent with "
            f"`{command}` if the decision changes it, or re-record the unchanged intent. "
            "Both records are required before the next file edit."
        )
    else:
        context = (
            "Northstar retained this user message verbatim. Before the next file edit, "
            f"send the current four-field sparse intent to `{command}` on stdin. Apply "
            "explicit scope or constraint changes without rewriting the original "
            "prompt or earlier message history; otherwise re-record the unchanged "
            "intent."
        )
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
    command = f"northstar task intent --session-id {shlex.quote(task.session_id)}"
    if task.pending_decision is not None:
        if task.pending_decision.response is None:
            reason = (
                "Northstar blocked this file edit because a Decision Packet is awaiting "
                "the user's response. Pause with the complete registered packet."
            )
        else:
            resolution_command = (
                "northstar decision resolve --session-id "
                + shlex.quote(task.session_id)
            )
            reason = (
                "Northstar blocked this file edit because the retained decision response "
                f"has not been resolved. Record it with `{resolution_command}`, then "
                f"record the current sparse intent with `{command}`."
            )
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
            "permissionDecisionReason": (
                "Northstar blocked this file edit because the sparse intent is missing "
                "or does not include the latest user message. Record it (promoting a "
                "lightweight session when needed) with "
                f"`{command}` using exactly the four V0 intent fields, then retry "
                "the edit."
            ),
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
        current = snapshot_repository(repository, task.starting_commit)
        if pending_decision.response is not None:
            command = (
                "northstar decision resolve --session-id "
                + shlex.quote(task.session_id)
            )
            reason = "the retained decision response has not been resolved"
            return _continue_or_withhold(
                repository,
                task=task,
                fingerprint=current.fingerprint,
                stop_hook_active=stop_hook_active,
                kind="unresolved_decision_response",
                reasons=(reason,),
                corrective_guidance=(
                    "Northstar withheld completion because the retained decision "
                    "response has not been resolved. Send "
                    f"`{{\"resolution\": \"...\"}}` to `{command}` on stdin, refresh "
                    "sparse intent, and continue the task."
                ),
            )
        if proposed_message is not None and decision_packet_is_visible(
            pending_decision.packet, proposed_message
        ):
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
            corrective_guidance=(
                "Northstar withheld this decision pause because the proposed response "
                "does not communicate all registered decision content. Present this "
                "concise version naturally without attempting completion:\n\n"
                + render_decision_packet(pending_decision.packet)
            ),
        )

    current = snapshot_repository(repository, task.starting_commit)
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
            corrective_guidance=(
                "Northstar withheld completion because the sparse intent is missing or "
                "stale. Record the current four-field intent and continue the task."
            ),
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
            corrective_guidance=(
                "Northstar withheld completion because the proposed final response "
                f"does not satisfy the completion handoff contract: {handoff_problem}. "
                "Respond briefly and naturally: lead with the outcome, include only the "
                "simplified details the user needs, and say what should happen next."
            ),
        )

    if not working_tree_is_clean(repository):
        reason = "the working tree is dirty and the task changes are not committed"
        return _continue_or_withhold(
            repository,
            task=task,
            fingerprint=current.fingerprint,
            stop_hook_active=stop_hook_active,
            kind="dirty_working_tree",
            reasons=(reason,),
            corrective_guidance=(
                "Northstar withheld completion because the working tree is dirty. "
                "Perform the relevant checks and final review, commit the task changes, "
                "and attempt completion again without asking the user to do that work."
            ),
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
            corrective_guidance=(
                "Northstar withheld completion because the requested admission review "
                "was not recorded. Record an explicit admitted or withheld result for "
                "the current packet, then attempt completion again."
            ),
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
            corrective_guidance=(
                "Northstar withheld completion because current deterministic evidence "
                "is insufficient or failed:\n- "
                + "\n- ".join(blockers)
                + "\nRepair fixable problems without asking the user, then attempt "
                "completion again."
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
    return {"decision": "block", "reason": render_admission_request(task)}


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
            "Warning: Northstar withheld completion after an unchanged Stop "
            "continuation returned with the same unresolved blocker. This result was "
            "not admitted and the task did not complete successfully: "
            + "; ".join(reasons)
        )
    }


def _completion_handoff_problem(message: str | None) -> str | None:
    if message is None or not message.strip():
        return "the response is empty"
    if len(message.strip()) > COMPLETION_HANDOFF_MAX_CHARS:
        return f"the response exceeds {COMPLETION_HANDOFF_MAX_CHARS} characters"
    return None
