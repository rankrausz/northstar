"""Command-line interface for Northstar."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from northstar import __version__
from northstar.admission import record_agent_admission, snapshot_repository
from northstar.core import (
    Config,
    NORTHSTAR_HOOK_GROUPS,
    NorthstarError,
    Repository,
    format_checks,
    initialize,
    northstar_is_enabled,
    locked_repository_operation,
    repository_lock,
    set_northstar_enabled,
    status,
)
from northstar.hooks import clear_hook_failure, handle_hook, hook_failure
from northstar.protocol import promotion_protocol, render_decision_message
from northstar.tasks import (
    ADMISSION_ADMITTED,
    CHECK_NOT_VERIFIED,
    LIFECYCLE_IMPLEMENTATION,
    LIFECYCLE_LIGHTWEIGHT,
    PHASE_ADMITTED,
    PHASE_AWAITING_ADMISSION,
    PHASE_AWAITING_DECISION,
    PHASE_AWAITING_INTENT,
    PHASE_EXECUTING,
    PHASE_RESOLVING_DECISION,
    PHASE_WITHHELD,
    archive_all_bypassed_tasks,
    inspect_tasks,
    load_task,
    open_decision,
    record_intent,
    resolve_decision,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="northstar")
    parser.add_argument("--version", action="version", version=__version__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("init", help="initialize Northstar in this repository")
    subparsers.add_parser("on", help="enable Northstar for this repository")
    subparsers.add_parser("off", help="disable Northstar for this repository")
    subparsers.add_parser("status", help="show Northstar's repository status")

    task_parser = subparsers.add_parser(
        "task", help="manage the current Northstar task"
    )
    task_subparsers = task_parser.add_subparsers(
        dest="task_command", required=True
    )
    intent_parser = task_subparsers.add_parser(
        "intent", help="record the task's sparse intent from JSON on stdin"
    )
    intent_parser.add_argument("--session-id", required=True)

    decision_parser = subparsers.add_parser(
        "decision", help="manage a task-local human-owned decision"
    )
    decision_subparsers = decision_parser.add_subparsers(
        dest="decision_command", required=True
    )
    open_parser = decision_subparsers.add_parser(
        "open", help="register a Decision Packet from JSON on stdin"
    )
    open_parser.add_argument("--session-id", required=True)
    resolve_parser = decision_subparsers.add_parser(
        "resolve", help="record the interpreted decision response from JSON on stdin"
    )
    resolve_parser.add_argument("--session-id", required=True)

    admission_parser = subparsers.add_parser(
        "admission", help="record the current completion admission"
    )
    admission_subparsers = admission_parser.add_subparsers(
        dest="admission_command", required=True
    )
    record_parser = admission_subparsers.add_parser(
        "record", help="record an admitted or withheld result from JSON on stdin"
    )
    record_parser.add_argument("--session-id", required=True)

    hook_parser = subparsers.add_parser(
        "hook", help="run an internal Codex lifecycle hook"
    )
    hook_parser.add_argument("event", choices=tuple(NORTHSTAR_HOOK_GROUPS))
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    arguments = parser.parse_args(argv)
    try:
        if arguments.command == "init":
            return _init()
        if arguments.command == "on":
            return _set_mode(enabled=True)
        if arguments.command == "off":
            return _set_mode(enabled=False)
        if arguments.command == "status":
            return _status()
        if arguments.command == "task" and arguments.task_command == "intent":
            return _task_intent(arguments.session_id)
        if arguments.command == "decision":
            if arguments.decision_command == "open":
                return _decision_open(arguments.session_id)
            if arguments.decision_command == "resolve":
                return _decision_resolve(arguments.session_id)
        if (
            arguments.command == "admission"
            and arguments.admission_command == "record"
        ):
            return _admission_record(arguments.session_id)
        if arguments.command == "hook":
            return _hook(arguments.event)
    except NorthstarError as error:
        print(f"northstar: error: {error}", file=sys.stderr)
        return 1
    except OSError as error:
        print(f"northstar: error: filesystem operation failed: {error}", file=sys.stderr)
        return 1
    parser.error(f"unsupported command: {arguments.command}")
    return 2


def _init() -> int:
    result = initialize(Path.cwd())
    if result.changed:
        print(f"Initialized Northstar in {result.root}.")
        print("Changed:")
        for path in result.changed_paths:
            print(f"  {path}")
    else:
        print(f"Northstar is already initialized in {result.root}.")

    checks = format_checks(result.config)
    if checks:
        print("Verification checks:")
        for check in checks:
            print(f"  {check}")
    else:
        print("Verification checks: none configured.")
    print("Next: start Codex, run /hooks, and review and trust the repository hooks.")
    return 0


def _status() -> int:
    repository, config = status(Path.cwd())
    return _render_status(repository, config)


@locked_repository_operation
def _render_status(repository: Repository, config: Config) -> int:
    print(f"Repository: {repository.root}")
    print(f"Configuration: version {config.version}")
    enabled = northstar_is_enabled(repository)
    print(f"Mode: {'on' if enabled else 'off'}")
    inspection = inspect_tasks(repository)
    implementation_tasks = tuple(
        candidate
        for candidate in inspection.tasks
        if candidate.lifecycle == LIFECYCLE_IMPLEMENTATION
    )
    if len(implementation_tasks) > 1:
        raise NorthstarError(
            "multiple implementation tasks exist; Northstar supports one active "
            "implementation task per working tree"
        )
    task = implementation_tasks[0] if implementation_tasks else None
    lightweight_tasks = tuple(
        candidate
        for candidate in inspection.tasks
        if candidate.lifecycle == LIFECYCLE_LIGHTWEIGHT
    )
    if task is None:
        print("Task: not started")
    else:
        print(f"Task: {'active' if enabled else 'suspended (Northstar is off)'}")
        print(f"Session: {task.session_id}")
        current = snapshot_repository(
            repository, task.starting_commit, check_artifacts=task.check_artifacts
        )
        admission_current = (
            task.admission is not None
            and task.admission.fingerprint == current.fingerprint
        )
        review_current = task.review_requested_fingerprint == current.fingerprint
        if task.pending_decision is not None:
            effective_phase = (
                PHASE_AWAITING_DECISION
                if task.pending_decision.response is None
                else PHASE_RESOLVING_DECISION
            )
        elif not task.intent_is_current:
            effective_phase = PHASE_AWAITING_INTENT
        elif admission_current and task.admission is not None:
            effective_phase = (
                PHASE_ADMITTED
                if task.admission.status == ADMISSION_ADMITTED
                else PHASE_WITHHELD
            )
        elif review_current:
            effective_phase = PHASE_AWAITING_ADMISSION
        else:
            effective_phase = PHASE_EXECUTING
        print(f"Phase: {effective_phase}")
        print(
            "Original prompt: "
            + json.dumps(task.original_prompt, ensure_ascii=False)
        )
        print(f"User messages: {len(task.user_messages)}")
        if task.intent is None:
            print("Intent: not recorded")
        else:
            print("Intent:")
            for field, value in task.intent.to_dict().items():
                print(f"  {field}: {json.dumps(value, ensure_ascii=False)}")
        print(f"Repository fingerprint: {current.fingerprint}")
        if task.check_artifacts:
            print("Check artifacts (generated by configured checks):")
            for artifact in task.check_artifacts:
                print(f"  {artifact}")
        if (
            admission_current
            and task.admission is not None
            and task.admission.status == ADMISSION_ADMITTED
        ):
            print("Admission: admitted")
        elif admission_current and task.admission is not None:
            print("Admission: withheld")
        elif task.admission is not None:
            print(
                "Admission: not admitted "
                f"(stale {task.admission.status} for {task.admission.fingerprint})"
            )
        else:
            print("Admission: not recorded")
        if task.stop_blocker is not None and not admission_current:
            blocker_state = (
                "current"
                if task.stop_blocker.fingerprint == current.fingerprint
                else "stale"
            )
            print(
                f"Stop blocker: {task.stop_blocker.kind} ({blocker_state})"
            )
            for reason in task.stop_blocker.reasons:
                print(f"  {reason}")
        if task.pending_decision is not None:
            print("Pending Decision Packet:")
            for line in render_decision_message(task.pending_decision.packet).splitlines():
                print(f"  {line}")
            if task.pending_decision.response is None:
                print("Decision response: awaiting user")
            else:
                print(
                    "Decision response: "
                    + json.dumps(task.pending_decision.response, ensure_ascii=False)
                )
        if task.resolved_decisions:
            print("Resolved decisions:")
            for index, decision in enumerate(task.resolved_decisions, start=1):
                print(f"  {index}. {decision.packet.decision}")
                print(
                    "     User response: "
                    + json.dumps(decision.response, ensure_ascii=False)
                )
                print(f"     Resolution: {decision.resolution}")
        if task.admission is not None:
            print("Admission reasons:")
            for reason in task.admission.reasons:
                print(f"  {reason}")
        if task.evidence is not None and task.evidence.checks:
            evidence_current = task.evidence.fingerprint == current.fingerprint
            print("Check evidence:")
            for check in task.evidence.checks:
                state = check.state if evidence_current else CHECK_NOT_VERIFIED
                print(f"  {' '.join(check.command)}: {state}")
    print(f"Lightweight sessions: {len(lightweight_tasks)}")
    for lightweight in lightweight_tasks:
        print(
            f"  {lightweight.session_id}: "
            + json.dumps(lightweight.original_prompt, ensure_ascii=False)
        )
    print(f"Malformed task records: {len(inspection.malformed)}")
    for malformed in inspection.malformed:
        label = malformed.declared_session_id or malformed.path.name
        print(f"  {label}: {malformed.error}")
    checks = format_checks(config)
    if checks:
        print("Verification checks:")
        for check in checks:
            print(f"  {check}")
    else:
        print("Verification checks: none configured")
    return 0


def _set_mode(*, enabled: bool) -> int:
    repository, _ = status(Path.cwd())
    changed, archived_sessions = _transition_mode(repository, enabled=enabled)
    if not changed:
        print(
            f"Northstar is already {'on' if enabled else 'off'} "
            f"in {repository.root}."
        )
        return 0

    print(f"Northstar is now {'on' if enabled else 'off'} in {repository.root}.")
    if enabled:
        if archived_sessions:
            print(
                f"Archived {len(archived_sessions)} bypassed session "
                f"record{'s' if len(archived_sessions) != 1 else ''}; "
                "the next Codex prompt starts with fresh assurance."
            )
        else:
            print("New Codex prompts will use Northstar assurance.")
    else:
        print("Codex hooks will bypass Northstar until you run `northstar on`.")
    return 0


@locked_repository_operation
def _transition_mode(
    repository: Repository, *, enabled: bool
) -> tuple[bool, tuple[str, ...]]:
    if northstar_is_enabled(repository) == enabled:
        return False, ()
    archived_sessions = (
        archive_all_bypassed_tasks(repository) if enabled else ()
    )
    set_northstar_enabled(repository, enabled=enabled)
    return True, archived_sessions


def _task_intent(session_id: str) -> int:
    try:
        data = json.load(sys.stdin)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise NorthstarError(f"intent input is not valid JSON: {error}") from error
    if not isinstance(data, dict):
        raise NorthstarError("intent input must be a JSON object")
    repository, _ = status(Path.cwd())
    with repository_lock(repository):
        _require_enabled(repository)
        was_lightweight = (
            load_task(repository, session_id).lifecycle == LIFECYCLE_LIGHTWEIGHT
        )
        task, changed = record_intent(
            repository, session_id=session_id, data=data
        )
    action = "Recorded" if changed else "Intent already current for"
    print(f"{action} Northstar task {task.session_id}.")
    if was_lightweight:
        print()
        print(promotion_protocol(task.session_id))
    return 0


def _decision_open(session_id: str) -> int:
    data = _read_json_input("Decision Packet")
    repository, _ = status(Path.cwd())
    with repository_lock(repository):
        _require_enabled(repository)
        task, changed = open_decision(
            repository, session_id=session_id, data=data
        )
    decision = task.pending_decision
    if decision is None:
        raise NorthstarError("Decision Packet was not persisted")
    action = "Registered" if changed else "Decision Packet already pending for"
    print(f"{action} Northstar task {task.session_id}.")
    print()
    print(render_decision_message(decision.packet))
    return 0


def _decision_resolve(session_id: str) -> int:
    data = _read_json_input("decision resolution")
    repository, _ = status(Path.cwd())
    with repository_lock(repository):
        _require_enabled(repository)
        task, changed = resolve_decision(
            repository, session_id=session_id, data=data
        )
    action = "Recorded" if changed else "Decision resolution already current for"
    print(f"{action} Northstar task {task.session_id}.")
    return 0


def _read_json_input(label: str) -> dict[str, object]:
    try:
        data = json.load(sys.stdin)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise NorthstarError(f"{label} input is not valid JSON: {error}") from error
    if not isinstance(data, dict):
        raise NorthstarError(f"{label} input must be a JSON object")
    return data


def _admission_record(session_id: str) -> int:
    try:
        data = json.load(sys.stdin)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise NorthstarError(f"admission input is not valid JSON: {error}") from error
    if not isinstance(data, dict):
        raise NorthstarError("admission input must be a JSON object")
    repository, _ = status(Path.cwd())
    with repository_lock(repository):
        _require_enabled(repository)
        task = record_agent_admission(
            repository, session_id=session_id, data=data
        )
    admission = task.admission
    if admission is None:
        raise NorthstarError("admission result was not persisted")
    print(
        f"Recorded {admission.status} admission for fingerprint "
        f"{admission.fingerprint}."
    )
    return 0


def _require_enabled(repository: Repository) -> None:
    if not northstar_is_enabled(repository):
        raise NorthstarError(
            "Northstar is off in this repository; run `northstar on` before "
            "recording managed task state"
        )


def _hook(event: str) -> int:
    raw_input: bytes | None = None
    try:
        raw_input = sys.stdin.buffer.read()
        output = handle_hook(event, raw_input)
    except Exception as error:
        output = hook_failure(event, error, raw_input)
    else:
        try:
            clear_hook_failure(raw_input)
        except Exception:
            # Successful hook handling is authoritative. Failure-marker cleanup is
            # best effort and must not turn that success into a new hook failure.
            pass
    print(json.dumps(output, ensure_ascii=False, separators=(",", ":")))
    return 0
