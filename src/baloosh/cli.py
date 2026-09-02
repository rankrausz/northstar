"""Command-line interface for Baloosh."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from baloosh import __version__
from baloosh.admission import record_agent_admission, snapshot_repository
from baloosh.core import (
    Config,
    BALOOSH_HOOK_GROUPS,
    BalooshError,
    Repository,
    format_checks,
    initialize,
    baloosh_is_enabled,
    locked_repository_operation,
    repository_lock,
    set_baloosh_enabled,
    status,
)
from baloosh.hooks import clear_hook_failure, handle_hook, hook_failure
from baloosh.protocol import promotion_protocol, render_decision_message
from baloosh.tasks import (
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
    confirm_intent,
    record_intent,
    resolve_decision,
    task_path,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="baloosh")
    parser.add_argument("--version", action="version", version=__version__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("init", help="initialize Baloosh in this repository")
    subparsers.add_parser("on", help="enable Baloosh for this repository")
    subparsers.add_parser("off", help="disable Baloosh for this repository")
    subparsers.add_parser("status", help="show Baloosh's repository status")

    task_parser = subparsers.add_parser(
        "task", help="manage the current Baloosh task"
    )
    task_subparsers = task_parser.add_subparsers(
        dest="task_command", required=True
    )
    intent_parser = task_subparsers.add_parser(
        "intent", help="record or confirm the task's sparse intent"
    )
    intent_parser.add_argument("--session-id", required=True)
    _add_json_arguments(intent_parser)
    intent_parser.add_argument(
        "--unchanged",
        action="store_true",
        help="confirm retained messages do not change the recorded sparse intent",
    )

    decision_parser = subparsers.add_parser(
        "decision", help="manage a task-local human-owned decision"
    )
    decision_subparsers = decision_parser.add_subparsers(
        dest="decision_command", required=True
    )
    open_parser = decision_subparsers.add_parser(
        "open", help="register a Decision Packet from JSON"
    )
    open_parser.add_argument("--session-id", required=True)
    _add_json_arguments(open_parser)
    resolve_parser = decision_subparsers.add_parser(
        "resolve", help="record the interpreted decision response from JSON"
    )
    resolve_parser.add_argument("--session-id", required=True)
    _add_json_arguments(resolve_parser)

    admission_parser = subparsers.add_parser(
        "admission", help="record the current completion admission"
    )
    admission_subparsers = admission_parser.add_subparsers(
        dest="admission_command", required=True
    )
    record_parser = admission_subparsers.add_parser(
        "record", help="record an admitted or withheld result from JSON"
    )
    record_parser.add_argument("--session-id", required=True)
    _add_json_arguments(record_parser)

    hook_parser = subparsers.add_parser(
        "hook", help="run an internal Codex lifecycle hook"
    )
    hook_parser.add_argument("event", choices=tuple(BALOOSH_HOOK_GROUPS))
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
            return _task_intent(
                arguments.session_id,
                json_option=arguments.json_option,
                json_argument=arguments.json_argument,
                unchanged=arguments.unchanged,
            )
        if arguments.command == "decision":
            if arguments.decision_command == "open":
                return _decision_open(
                    arguments.session_id,
                    json_option=arguments.json_option,
                    json_argument=arguments.json_argument,
                )
            if arguments.decision_command == "resolve":
                return _decision_resolve(
                    arguments.session_id,
                    json_option=arguments.json_option,
                    json_argument=arguments.json_argument,
                )
        if (
            arguments.command == "admission"
            and arguments.admission_command == "record"
        ):
            return _admission_record(
                arguments.session_id,
                json_option=arguments.json_option,
                json_argument=arguments.json_argument,
            )
        if arguments.command == "hook":
            return _hook(arguments.event)
    except BalooshError as error:
        print(f"baloosh: error: {error}", file=sys.stderr)
        return 1
    except OSError as error:
        print(f"baloosh: error: filesystem operation failed: {error}", file=sys.stderr)
        return 1
    parser.error(f"unsupported command: {arguments.command}")
    return 2


def _init() -> int:
    result = initialize(Path.cwd())
    if result.changed:
        print(f"Initialized Baloosh in {result.root}.")
        print("Changed:")
        for path in result.changed_paths:
            print(f"  {path}")
    else:
        print(f"Baloosh is already initialized in {result.root}.")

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
    enabled = baloosh_is_enabled(repository)
    print(f"Mode: {'on' if enabled else 'off'}")
    inspection = inspect_tasks(repository)
    implementation_tasks = tuple(
        candidate
        for candidate in inspection.tasks
        if candidate.lifecycle == LIFECYCLE_IMPLEMENTATION
    )
    if len(implementation_tasks) > 1:
        raise BalooshError(
            "multiple implementation tasks exist; Baloosh supports one active "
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
        print(f"Task: {'active' if enabled else 'suspended (Baloosh is off)'}")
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
        if task.evidence is not None:
            diff_size = task.evidence.tracked_diff_size_bytes
            size_label = (
                f"{diff_size} bytes"
                if diff_size is not None
                else "unknown (legacy evidence)"
            )
            print(
                f"Tracked diff size: {size_label}; bounded evidence at "
                f"{task_path(repository, task.session_id)}"
            )
            print("Tracked diff stat:")
            stat = task.evidence.tracked_diff_stat.rstrip()
            if stat:
                for line in stat.splitlines():
                    print(f"  {line}")
            else:
                print("  (no tracked changes)")
            print(
                "Full tracked diff: git diff --binary --no-ext-diff "
                f"{task.starting_commit} --"
            )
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
            f"Baloosh is already {'on' if enabled else 'off'} "
            f"in {repository.root}."
        )
        return 0

    print(f"Baloosh is now {'on' if enabled else 'off'} in {repository.root}.")
    if enabled:
        if archived_sessions:
            print(
                f"Archived {len(archived_sessions)} bypassed session "
                f"record{'s' if len(archived_sessions) != 1 else ''}; "
                "the next Codex prompt starts with fresh assurance."
            )
        else:
            print("New Codex prompts will use Baloosh assurance.")
    else:
        print("Codex hooks will bypass Baloosh until you run `baloosh on`.")
    return 0


@locked_repository_operation
def _transition_mode(
    repository: Repository, *, enabled: bool
) -> tuple[bool, tuple[str, ...]]:
    if baloosh_is_enabled(repository) == enabled:
        return False, ()
    archived_sessions = (
        archive_all_bypassed_tasks(repository) if enabled else ()
    )
    set_baloosh_enabled(repository, enabled=enabled)
    return True, archived_sessions


def _task_intent(
    session_id: str,
    *,
    json_option: str | None,
    json_argument: str | None,
    unchanged: bool,
) -> int:
    if unchanged and (json_option is not None or json_argument is not None):
        raise BalooshError(
            "intent accepts either --unchanged or JSON, not both; run "
            f"`baloosh task intent --session-id {session_id} --unchanged` or pass "
            "the full intent with `--json '<JSON>'`"
        )
    data = None if unchanged else _read_json_input(
        "intent",
        json_option=json_option,
        json_argument=json_argument,
        command_path="task intent",
    )
    repository, _ = status(Path.cwd())
    with repository_lock(repository):
        _require_enabled(repository)
        was_lightweight = (
            load_task(repository, session_id).lifecycle == LIFECYCLE_LIGHTWEIGHT
        )
        if unchanged:
            task, changed = confirm_intent(repository, session_id=session_id)
        else:
            assert data is not None
            task, changed = record_intent(
                repository, session_id=session_id, data=data
            )
    action = (
        "Confirmed unchanged intent for"
        if unchanged and changed
        else "Recorded"
        if changed
        else "Intent already current for"
    )
    print(f"{action} Baloosh task {task.session_id}.")
    if was_lightweight:
        print()
        print(promotion_protocol(task.session_id))
    return 0


def _decision_open(
    session_id: str, *, json_option: str | None, json_argument: str | None
) -> int:
    data = _read_json_input(
        "Decision Packet",
        json_option=json_option,
        json_argument=json_argument,
        command_path="decision open",
    )
    repository, _ = status(Path.cwd())
    with repository_lock(repository):
        _require_enabled(repository)
        task, changed = open_decision(
            repository, session_id=session_id, data=data
        )
    decision = task.pending_decision
    if decision is None:
        raise BalooshError("Decision Packet was not persisted")
    action = "Registered" if changed else "Decision Packet already pending for"
    print(f"{action} Baloosh task {task.session_id}.")
    print()
    print(render_decision_message(decision.packet))
    return 0


def _decision_resolve(
    session_id: str, *, json_option: str | None, json_argument: str | None
) -> int:
    data = _read_json_input(
        "decision resolution",
        json_option=json_option,
        json_argument=json_argument,
        command_path="decision resolve",
    )
    repository, _ = status(Path.cwd())
    with repository_lock(repository):
        _require_enabled(repository)
        task, changed = resolve_decision(
            repository, session_id=session_id, data=data
        )
    action = "Recorded" if changed else "Decision resolution already current for"
    print(f"{action} Baloosh task {task.session_id}.")
    return 0


def _add_json_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "json_argument",
        nargs="?",
        metavar="JSON",
        help="JSON object (also accepted with --json or on stdin)",
    )
    parser.add_argument(
        "--json",
        dest="json_option",
        metavar="JSON",
        help="JSON object; avoids shell-pipe setup",
    )


def _read_json_input(
    label: str,
    *,
    json_option: str | None,
    json_argument: str | None,
    command_path: str,
) -> dict[str, object]:
    if json_option is not None and json_argument is not None:
        raise BalooshError(
            f"{label} JSON was supplied twice; use exactly one of `--json '<JSON>'`, "
            "a positional JSON argument, or stdin"
        )
    raw = json_option if json_option is not None else json_argument
    if raw is None:
        try:
            raw = sys.stdin.read()
        except UnicodeError as error:
            raise BalooshError(
                f"{label} input is not valid text; run `baloosh {command_path} "
                "--session-id <id> --json '<JSON>'`"
            ) from error
    if not raw.strip():
        raise BalooshError(
            f"{label} input is empty; run `baloosh {command_path} --session-id <id> "
            "--json '<JSON>'` or pipe one JSON object on stdin"
        )
    try:
        data = json.loads(raw)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise BalooshError(
            f"{label} input is not valid JSON: {error}; run `baloosh {command_path} "
            "--session-id <id> --json '<JSON>'` or pipe one JSON object on stdin"
        ) from error
    if not isinstance(data, dict):
        raise BalooshError(
            f"{label} input must be one JSON object; run `baloosh {command_path} "
            "--session-id <id> --json '<JSON>'` or pipe one JSON object on stdin"
        )
    return data


def _admission_record(
    session_id: str, *, json_option: str | None, json_argument: str | None
) -> int:
    data = _read_json_input(
        "admission",
        json_option=json_option,
        json_argument=json_argument,
        command_path="admission record",
    )
    repository, _ = status(Path.cwd())
    with repository_lock(repository):
        _require_enabled(repository)
        task = record_agent_admission(
            repository, session_id=session_id, data=data
        )
    admission = task.admission
    if admission is None:
        raise BalooshError("admission result was not persisted")
    print(
        f"Recorded {admission.status} admission for fingerprint "
        f"{admission.fingerprint}."
    )
    return 0


def _require_enabled(repository: Repository) -> None:
    if not baloosh_is_enabled(repository):
        raise BalooshError(
            "Baloosh is off in this repository; run `baloosh on` before "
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
