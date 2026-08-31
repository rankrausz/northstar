"""Command-line interface for Northstar."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from northstar import __version__
from northstar.core import (
    NORTHSTAR_HOOK_GROUPS,
    NorthstarError,
    format_checks,
    initialize,
    status,
)
from northstar.hooks import handle_hook, hook_failure
from northstar.tasks import load_active_task, record_intent


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="northstar")
    parser.add_argument("--version", action="version", version=__version__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("init", help="initialize Northstar in this repository")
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
        if arguments.command == "status":
            return _status()
        if arguments.command == "task" and arguments.task_command == "intent":
            return _task_intent(arguments.session_id)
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
    print(f"Repository: {repository.root}")
    print(f"Configuration: version {config.version}")
    task = load_active_task(repository)
    if task is None:
        print("Task: not started")
    else:
        print("Task: active")
        print(f"Session: {task.session_id}")
        print(f"Phase: {task.phase}")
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
    checks = format_checks(config)
    if checks:
        print("Verification checks:")
        for check in checks:
            print(f"  {check}")
    else:
        print("Verification checks: none configured")
    return 0


def _task_intent(session_id: str) -> int:
    try:
        data = json.load(sys.stdin)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise NorthstarError(f"intent input is not valid JSON: {error}") from error
    if not isinstance(data, dict):
        raise NorthstarError("intent input must be a JSON object")
    repository, _ = status(Path.cwd())
    task, changed = record_intent(
        repository, session_id=session_id, data=data
    )
    action = "Recorded" if changed else "Intent already current for"
    print(f"{action} Northstar task {task.session_id}.")
    return 0


def _hook(event: str) -> int:
    raw_input = sys.stdin.buffer.read()
    try:
        output = handle_hook(event, raw_input)
    except (NorthstarError, OSError) as error:
        output = hook_failure(event, error)
    print(json.dumps(output, ensure_ascii=False, separators=(",", ":")))
    return 0
