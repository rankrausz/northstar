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
    record_withheld,
    render_admission_request,
    snapshot_repository,
)
from northstar.core import (
    Config,
    NorthstarError,
    Repository,
    status,
    working_tree_is_clean,
)
from northstar.tasks import (
    ADMISSION_ADMITTED,
    ADMISSION_WITHHELD,
    archive_completed_task,
    decision_packet_is_visible,
    load_active_task,
    load_task,
    render_decision_packet,
    start_or_update_task,
)


COMPLETION_HANDOFF_FIELDS = ("Outcome", "Summary", "Next step")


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

    existing = load_active_task(repository)
    if existing is not None and existing.session_id != data["session_id"]:
        admission = existing.admission
        if admission is not None and admission.status == ADMISSION_ADMITTED:
            if not working_tree_is_clean(repository):
                raise NorthstarError(
                    "the previous task is admitted, but the working tree is dirty; "
                    "finish its repository handoff before starting another task"
                )
            current = snapshot_repository(repository, existing.starting_commit)
            if admission.fingerprint != current.fingerprint:
                raise NorthstarError(
                    "the previous task's admission is stale for the current "
                    "repository; review it again before starting another task"
                )
            archive_completed_task(repository, session_id=existing.session_id)

    task, created = start_or_update_task(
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
    if created:
        context = (
            "Northstar is managing this task. Preserve the original user prompt as "
            "authoritative. Investigate freely, but before any file edit send one JSON "
            f"object to `{command}` on stdin with exactly: `goal` (string), "
            "`explicit_constraints` (array), `explicit_non_goals` (array), and "
            "`unresolved_product_uncertainty` (array). Keep the projection sparse: do "
            "not promote inferred preferences or implementation choices into explicit "
            "requirements. Resolve ordinary engineering choices autonomously. Pause "
            "only for a consequential choice that remains human-owned after repository "
            "evidence and ordinary judgment are exhausted: user-visible behavior, "
            "security or privacy, durable data semantics, a public interface, meaningful "
            "cost or scope, difficult-to-reverse architecture, or an explicit product "
            "principle. Before asking, send one complete JSON Decision Packet to "
            f"`{decision_command}` with exactly "
            "`decision`, `why_it_matters`, `options`, `recommendation`, and "
            "`why_this_belongs_to_human`, then present the rendered packet to the user. "
            "On completion, keep the final response simple and concise with exactly "
            "three labeled lines: `Outcome: ...`, `Summary: ...`, and "
            "`Next step: ...`. State the result plainly, briefly summarize the work "
            "done, and recommend one concrete next step. Before that handoff, perform "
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
                "or does not include the latest user message. Record it with "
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
    pending_decision = task.pending_decision
    if pending_decision is not None:
        if pending_decision.response is not None:
            command = (
                "northstar decision resolve --session-id "
                + shlex.quote(task.session_id)
            )
            return {
                "decision": "block",
                "reason": (
                    "Northstar retained the user's decision response, but no resolution "
                    f"was recorded. Send `{{\"resolution\": \"...\"}}` to `{command}` "
                    "on stdin, refresh sparse intent, and continue the task."
                ),
            }
        if proposed_message is not None and decision_packet_is_visible(
            pending_decision.packet, proposed_message
        ):
            return {}
        return {
            "decision": "block",
            "reason": (
                "Northstar recognizes this as a decision pause, but the proposed response "
                "does not contain the complete registered Decision Packet. Present this "
                "packet to the user without attempting completion:\n\n"
                + render_decision_packet(pending_decision.packet)
            ),
        }

    current = snapshot_repository(repository, task.starting_commit)
    admission = task.admission
    if (
        stop_hook_active
        and admission is not None
        and admission.status == ADMISSION_WITHHELD
        and admission.fingerprint == current.fingerprint
    ):
        return {
            "systemMessage": (
                "Northstar withheld completion for the current repository state: "
                + "; ".join(admission.reasons)
            )
        }

    if (
        stop_hook_active
        and admission is None
        and task.review_requested_fingerprint == current.fingerprint
    ):
        reason = "the admission continuation ended without recording a review result"
        record_withheld(
            repository,
            task=task,
            fingerprint=current.fingerprint,
            reasons=(reason,),
            source="protocol",
        )
        return {"systemMessage": f"Northstar withheld completion: {reason}."}

    handoff_problem = _completion_handoff_problem(proposed_message)
    if handoff_problem is not None:
        return {
            "decision": "block",
            "reason": (
                "Northstar withheld completion because the proposed final response "
                f"does not satisfy the completion handoff contract: {handoff_problem}. "
                "Respond simply and concisely with exactly three labeled lines: "
                "`Outcome: ...`, `Summary: ...`, and `Next step: ...`. State the "
                "result plainly, briefly summarize the work done, and recommend one "
                "concrete next step."
            ),
        }

    if not working_tree_is_clean(repository):
        return {
            "decision": "block",
            "reason": (
                "Northstar withheld completion because the working tree is dirty. "
                "Perform the relevant checks and final review, commit the task changes, "
                "and attempt completion again without asking the user to do that work."
            ),
        }

    if (
        admission is not None
        and admission.status == ADMISSION_ADMITTED
        and admission.fingerprint == current.fingerprint
        and task.evidence is not None
        and task.evidence.proposed_final_message == proposed_message
    ):
        return {}

    task, evidence = collect_evidence(
        repository,
        config,
        task,
        proposed_final_message=proposed_message or "",
    )
    blockers = deterministic_blockers(task)
    if blockers:
        record_withheld(
            repository,
            task=task,
            fingerprint=evidence.fingerprint,
            reasons=blockers,
            source="deterministic",
        )
        return {
            "decision": "block",
            "reason": (
                "Northstar withheld completion because current deterministic evidence "
                "is insufficient or failed:\n- "
                + "\n- ".join(blockers)
                + "\nRepair fixable problems without asking the user, then attempt "
                "completion again."
            ),
        }

    task = mark_review_requested(repository, task)
    return {"decision": "block", "reason": render_admission_request(task)}


def _completion_handoff_problem(message: str | None) -> str | None:
    if message is None or not message.strip():
        return "the response is empty"

    lines = [line.strip() for line in message.splitlines() if line.strip()]
    if len(lines) != len(COMPLETION_HANDOFF_FIELDS):
        return "it must contain only the three required labeled lines"

    for line, field in zip(lines, COMPLETION_HANDOFF_FIELDS, strict=True):
        prefix = f"{field}:"
        if not line.startswith(prefix) or not line[len(prefix) :].strip():
            return f"it needs a non-empty `{prefix} ...` line in the required order"
    return None
