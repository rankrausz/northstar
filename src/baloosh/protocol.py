"""State-specific internal protocol for the Codex integration.

Hooks select a lifecycle state; this module owns the instructions, command
construction, JSON shapes, and natural decision-presentation checks.
"""

from __future__ import annotations

import json
import math
import re
import shlex
import unicodedata
from collections.abc import Iterable

from baloosh.core import BalooshError
from baloosh.task_models import (
    ADMISSION_FIELDS,
    Admission,
    DECISION_PACKET_FIELDS,
    DECISION_RESOLUTION_FIELDS,
    INTENT_FIELDS,
    DecisionPacket,
    Task,
)


INITIAL_PROTOCOL_MAX_CHARS = 700
INITIAL_PROTOCOL_MAX_WORDS = 80
ADMISSION_DIFF_EXCERPT_MAX_BYTES = 12_000
ADMISSION_DIFF_STAT_MAX_BYTES = 8_000

_COMMAND_PATHS = {
    "intent": ("task", "intent"),
    "decision_open": ("decision", "open"),
    "decision_resolve": ("decision", "resolve"),
    "admission_record": ("admission", "record"),
}

_FIELD_SHAPES = {
    INTENT_FIELDS: {
        "goal": "<string>",
        "explicit_constraints": [],
        "explicit_non_goals": [],
        "unresolved_product_uncertainty": [],
    },
    DECISION_PACKET_FIELDS: {
        "decision": "<string>",
        "why_it_matters": "<string>",
        "options": ["<string>"],
        "recommendation": "<string>",
        "why_this_belongs_to_human": "<string>",
    },
    DECISION_RESOLUTION_FIELDS: {"resolution": "<string>"},
    ADMISSION_FIELDS: {
        "fingerprint": "<string>",
        "status": "<admitted|withheld>",
        "reasons": ["<string>"],
    },
}


def command(name: str, session_id: str) -> str:
    """Build one internal Baloosh command without shell interpolation."""

    try:
        path = _COMMAND_PATHS[name]
    except KeyError as error:
        raise ValueError(f"unknown Baloosh protocol command {name!r}") from error
    return shlex.join(("baloosh", *path, "--session-id", session_id))


def json_shape(fields: tuple[str, ...]) -> str:
    """Render the canonical compact example for a command's JSON input."""

    try:
        shape = _FIELD_SHAPES[fields]
    except KeyError as error:
        raise ValueError(f"unknown Baloosh JSON field set {fields!r}") from error
    return json.dumps(shape, ensure_ascii=False, separators=(",", ":"))


def json_command(name: str, session_id: str, fields: tuple[str, ...]) -> str:
    """Build an unambiguous argument-form invocation for one JSON command."""

    return shlex.join(
        (*shlex.split(command(name, session_id)), "--json", json_shape(fields))
    )


def initial_session_protocol(session_id: str) -> str:
    """Instructions for a new lightweight session before any edit."""

    return (
        "Baloosh retained the original prompt in a lightweight session. "
        "Investigate freely and treat that prompt as authoritative. A read-only "
        "answer may finish normally. Before the first file edit or implementation "
        "claim, record sparse intent by running `"
        + json_command("intent", session_id, INTENT_FIELDS)
        + "`, replacing placeholders with actual values. Include only the user's "
        "actual goal, explicit constraints and "
        "non-goals, and unresolved product uncertainty; do not turn inferred "
        "preferences or implementation choices into requirements."
    )


def promotion_protocol(session_id: str) -> str:
    """Execution boundary introduced exactly when a session is promoted."""

    return (
        "Baloosh promoted this to the managed implementation task. Work "
        "autonomously from explicit intent, repository behavior and tests, existing "
        "conventions, reversible investigation, and ordinary engineering judgment. "
        "Pause only when evidence cannot resolve a consequential human-owned choice "
        "about user-visible behavior, security or privacy, durable data semantics, a "
        "public interface, meaningful cost or scope, difficult-to-reverse architecture, "
        "or an explicit product principle. Before asking, register one internal "
        "decision by running `"
        + json_command("decision_open", session_id, DECISION_PACKET_FIELDS)
        + "`, replacing placeholders with concise values. Ask the user naturally, preserving the decision, why "
        "it matters, meaningful options, your recommendation, and why human judgment "
        "is needed. Do not expose the JSON shape or unnecessary implementation detail; "
        "make a short reply sufficient."
    )


def intent_refresh_protocol(session_id: str) -> str:
    """Guidance after an ordinary later user message."""

    return (
        "Baloosh retained this message verbatim. If it plausibly changes the goal, "
        "explicit constraints, non-goals, or product uncertainty, update intent by "
        "running `"
        + json_command("intent", session_id, INTENT_FIELDS)
        + "`, replacing placeholders with current values without rewriting history. "
        "Otherwise confirm it in one step with `"
        + command("intent", session_id)
        + " --unchanged`. One of these is required before the next file edit."
    )


def decision_resolution_protocol(session_id: str) -> str:
    """The only guidance supplied after the user answers a pending decision."""

    return (
        "Baloosh retained this message as the pending decision response. Interpret "
        "it and run `"
        + json_command("decision_resolve", session_id, DECISION_RESOLUTION_FIELDS)
        + "`, replacing the placeholder. Then update sparse intent with the full "
        "JSON command if the decision changed it, or run `"
        + command("intent", session_id)
        + " --unchanged`. Both records are required before editing."
    )


def edit_requires_intent_protocol(session_id: str) -> str:
    return (
        "Baloosh blocked this edit because sparse intent is missing or stale. If the "
        "retained message changed intent, run `"
        + json_command("intent", session_id, INTENT_FIELDS)
        + "` with current values. Otherwise run `"
        + command("intent", session_id)
        + " --unchanged`, then retry."
    )


def edit_awaits_decision_protocol() -> str:
    return (
        "Baloosh blocked this edit because a human-owned decision is pending. "
        "Pause and ask the registered question naturally."
    )


def decision_pause_protocol(packet: DecisionPacket, problems: Iterable[str]) -> str:
    return (
        "Baloosh withheld this decision pause because it omitted: "
        + ", ".join(problems)
        + ". Ask naturally without exposing the internal structure. This concise "
        "fallback retains the registered content:\n\n"
        + render_decision_message(packet)
    )


def completion_protocol(problem: str) -> str:
    """Stop-time guidance for a completion attempt that is not ready."""

    return (
        "Baloosh withheld completion: "
        + problem
        + ". Repair every fixable problem yourself without asking the user. Run the "
        "relevant checks and final "
        "review, commit the task changes, and leave the working tree clean. Then "
        "attempt completion with a brief, natural handoff that leads with the outcome, "
        "includes only the simplified details the user needs, and says what should "
        "happen next. Do not expose internal protocol or delegate checking, review, or "
        "committing to the user."
    )


def missing_intent_at_stop_protocol(session_id: str) -> str:
    return (
        "Baloosh withheld completion because sparse intent is missing or stale. "
        "If a retained message changed intent, run `"
        + json_command("intent", session_id, INTENT_FIELDS)
        + "` with current values; otherwise run `"
        + command("intent", session_id)
        + " --unchanged`. Then continue the task. Completion requirements will be supplied at the "
        "next Stop attempt."
    )


def lightweight_change_withheld_protocol() -> str:
    """Visible terminal result when an unpromoted session changed the repository."""

    return (
        "Warning: Baloosh withheld completion because the repository changed "
        "after this lightweight session began, before sparse intent and admission. "
        "Baloosh cannot attribute or admit those changes, so this result did not "
        "complete successfully. Resolve or preserve the repository work, then start "
        "a fresh Codex session for an assured implementation task."
    )


def missing_admission_record_protocol(session_id: str) -> str:
    return (
        "Baloosh withheld completion because the requested admission review was not "
        "recorded. Run `"
        + json_command("admission_record", session_id, ADMISSION_FIELDS)
        + "` with the current packet's values, then attempt completion again."
    )


def terminal_withheld_protocol(reasons: Iterable[str]) -> str:
    return (
        "Warning: Baloosh withheld completion after an unchanged Stop continuation "
        "returned with the same unresolved blocker. This result was not admitted and "
        "the task did not complete successfully: "
        + "; ".join(reasons)
    )


def admission_protocol(task: Task) -> str:
    """Stop-time semantic admission request for current deterministic evidence."""

    if task.evidence is None or task.intent is None:
        raise BalooshError("cannot render admission request without intent and evidence")
    evidence = task.evidence
    diff_excerpt, excerpt_truncated = _bounded_json_excerpt(
        evidence.tracked_diff, ADMISSION_DIFF_EXCERPT_MAX_BYTES
    )
    diff_stat, stat_truncated = _bounded_json_excerpt(
        evidence.tracked_diff_stat, ADMISSION_DIFF_STAT_MAX_BYTES
    )
    packet = {
        "original_prompt": task.original_prompt,
        "user_messages": [message.to_dict() for message in task.user_messages],
        "intent": task.intent.to_dict(),
        "resolved_decisions": [
            decision.to_dict() for decision in task.resolved_decisions
        ],
        "starting_commit": task.starting_commit,
        "repository_fingerprint": evidence.fingerprint,
        "tracked_diff_summary": {
            "size_bytes": evidence.tracked_diff_size_bytes,
            "size_known": evidence.tracked_diff_size_bytes is not None,
            "stored_preview_truncated": evidence.tracked_diff_truncated,
            "semantic_excerpt_truncated": (
                excerpt_truncated or evidence.tracked_diff_truncated
            ),
            "semantic_stat_truncated": stat_truncated,
        },
        "tracked_diff_stat": diff_stat,
        "tracked_diff_excerpt": diff_excerpt,
        "full_tracked_diff_instruction": (
            "Read any omitted content before deciding if it could affect admission: "
            + shlex.join(
                (
                    "git",
                    "diff",
                    "--binary",
                    "--no-ext-diff",
                    task.starting_commit,
                    "--",
                )
            )
            + ". The full repository state remains on disk; retained task evidence "
            "keeps its bounded full-diff preview."
        ),
        "untracked_files": [item.to_dict() for item in evidence.untracked_files],
        "untracked_file_count": evidence.untracked_file_count,
        "untracked_files_truncated": evidence.untracked_files_truncated,
        "check_artifacts": list(task.check_artifacts),
        "configured_checks": [check.to_dict() for check in evidence.checks],
        "proposed_final_message": evidence.proposed_final_message,
    }
    return (
        "Baloosh withheld completion pending semantic admission. Review the packet "
        "only for: goal and explicit constraints; non-goals or unexpected scope; "
        "consistency with every resolved decision and no unapproved human-owned "
        "decision; sufficient, "
        "successful configured checks; obvious local quality regressions; and a brief "
        "natural completion handoff that leads with the outcome, gives only needed "
        "detail, says what happens next, and does so without delegating checks, review, "
        "or committing back to the user.\n\n"
        "<baloosh_admission_packet>\n"
        + json.dumps(packet, indent=2, ensure_ascii=False)
        + "\n</baloosh_admission_packet>\n\n"
        "Run `"
        + json_command("admission_record", task.session_id, ADMISSION_FIELDS)
        + f"` using fingerprint `{evidence.fingerprint}` and non-empty reasons. If "
        "withheld, repair fixable problems without asking the user and retry. "
        "`check_artifacts` lists untracked files the configured checks generated "
        "while running; they are attributed to those commands rather than to the "
        "change under review, and are already excluded from the fingerprint, so "
        "they need no cleanup or ignore rule. Any other repository edit "
        "invalidates this review."
    )


def handoff_admission_protocol(task: Task, prior_admission: Admission) -> str:
    """Review only a changed message when repository admission is still current."""

    if task.evidence is None:
        raise BalooshError("cannot render handoff review without evidence")
    packet = {
        "repository_fingerprint": task.evidence.fingerprint,
        "prior_repository_admission": prior_admission.to_dict(),
        "changed_proposed_final_message": task.evidence.proposed_final_message,
    }
    return (
        "Baloosh withheld the changed completion message for a proportionate handoff "
        "review. The repository fingerprint and previously admitted implementation, "
        "intent, decisions, scope, quality, and configured-check evidence are unchanged; "
        "do not repeat that review. Review only whether the changed message is brief and "
        "natural, leads with the outcome, gives only needed detail, says what happens "
        "next, and does not delegate checks, review, or committing to the user.\n\n"
        "<baloosh_handoff_packet>\n"
        + json.dumps(packet, indent=2, ensure_ascii=False)
        + "\n</baloosh_handoff_packet>\n\n"
        "Run `"
        + json_command("admission_record", task.session_id, ADMISSION_FIELDS)
        + f"` using fingerprint `{task.evidence.fingerprint}` and non-empty reasons. "
        "Withhold and rewrite only if this changed handoff fails the contract. Any "
        "repository edit invalidates the prior admission and requires full review."
    )


def _bounded_json_excerpt(value: str, limit: int) -> tuple[str, bool]:
    def serialized_size(candidate: str) -> int:
        return len(json.dumps(candidate, ensure_ascii=False).encode("utf-8"))

    if serialized_size(value) <= limit:
        return value, False
    marker = "\n... Baloosh semantic diff excerpt truncated; read the full diff ...\n"
    best = marker
    low = 0
    high = len(value)
    while low <= high:
        kept = (low + high) // 2
        head_size = kept // 2
        tail_size = kept - head_size
        candidate = (
            value[:head_size]
            + marker
            + (value[-tail_size:] if tail_size else "")
        )
        if serialized_size(candidate) <= limit:
            best = candidate
            low = kept + 1
        else:
            high = kept - 1
    return best, True


def render_decision_message(packet: DecisionPacket) -> str:
    """Render a concise natural fallback, never the internal field structure."""

    options = "\n".join(f"- {option}" for option in packet.options)
    return (
        f"I need your call on one thing: {packet.decision}\n\n"
        f"{packet.why_it_matters} {packet.why_this_belongs_to_human}\n\n"
        "The meaningful options are:\n"
        f"{options}\n\n"
        f"I recommend {packet.recommendation}\n\n"
        "A short reply is enough."
    )


_STOP_WORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "because", "but", "by",
        "do", "does", "for", "from", "has", "have", "how", "i", "in", "is",
        "it", "its", "of", "on", "or", "should", "that", "the", "their", "this",
        "to", "we", "what", "when", "which", "why", "with", "would",
    }
)
_TOKEN_ALIASES = {
    "apply": "affect", "effect": "behavior", "outcome": "behavior",
    "semantic": "behavior", "meaning": "behavior", "booking": "occurrence",
    "cancellation": "cancel", "cancelling": "cancel", "cancell": "cancel",
    "event": "occurrence", "instance": "occurrence", "only": "one", "single": "one",
    "just": "one", "later": "future", "subsequent": "future", "recurring": "series",
    "shown": "visible", "see": "visible", "seen": "visible", "customer": "user",
    "people": "user", "define": "establish", "defined": "establish",
    "specify": "establish", "settle": "establish", "choice": "decision",
    "judgment": "decision", "call": "decision", "recommendation": "recommend",
    "preferr": "prefer",
}


def decision_message_problems(packet: DecisionPacket, message: str) -> tuple[str, ...]:
    """Return omitted packet components while allowing natural rewording.

    This is deliberately a lexical completeness gate, not semantic inference. It
    tolerates case, punctuation, inflection, reordering, and a small vocabulary of
    ordinary presentation synonyms while still requiring evidence of every field.
    """

    message_tokens = _content_tokens(message)
    components: list[tuple[str, str, float]] = [
        ("decision", packet.decision, 0.6),
        ("why it matters", packet.why_it_matters, 0.6),
        *(
            (f"option {index}", option, 0.8)
            for index, option in enumerate(packet.options, 1)
        ),
        ("why human judgment is needed", packet.why_this_belongs_to_human, 0.6),
    ]
    missing = [
        label
        for label, value, ratio in components
        if not _covers(_content_tokens(value), message_tokens, ratio)
    ]
    if not _recommendation_is_visible(packet.recommendation, message):
        missing.append("recommendation")
    return tuple(missing)


def _recommendation_is_visible(recommendation: str, message: str) -> bool:
    expected = _content_tokens(recommendation)
    for clause in re.split(r"[.!?;\n]+", message):
        actual = _content_tokens(clause)
        if actual.intersection({"recommend", "prefer", "suggest", "lean"}) and _covers(
            expected, actual, 0.8
        ):
            return True
    return False


def _covers(expected: set[str], actual: set[str], ratio: float) -> bool:
    if not expected:
        return True
    required = max(1, math.ceil(len(expected) * ratio))
    return len(expected.intersection(actual)) >= required


def _content_tokens(value: str) -> set[str]:
    normalized = unicodedata.normalize("NFKD", value.casefold())
    tokens = re.findall(r"[^\W_]+", normalized, flags=re.UNICODE)
    return {
        _canonical_token(token)
        for token in tokens
        if token not in _STOP_WORDS
    }


def _canonical_token(token: str) -> str:
    stemmed = _stem(token)
    return _TOKEN_ALIASES.get(token, _TOKEN_ALIASES.get(stemmed, stemmed))


def _stem(token: str) -> str:
    for suffix in ("ing", "ed", "s"):
        if len(token) >= len(suffix) + 4 and token.endswith(suffix):
            return token[: -len(suffix)]
    return token
