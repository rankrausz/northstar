"""Repository evidence and completion admission for Northstar V0."""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import stat
import subprocess
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any

from northstar.core import (
    Check,
    Config,
    NorthstarError,
    Repository,
    locked_repository_operation,
)
from northstar.tasks import (
    ADMISSION_ADMITTED,
    ADMISSION_WITHHELD,
    CHECK_AMBIGUOUS,
    CHECK_CONFIRMED_FAILURE,
    CHECK_CONFIRMED_SUCCESS,
    CHECK_NOT_VERIFIED,
    Admission,
    CheckEvidence,
    Evidence,
    Task,
    UntrackedFileEvidence,
    load_task,
    request_admission_review,
    store_admission,
    store_evidence,
)


MAX_DIFF_BYTES = 200_000
MAX_UNTRACKED_CONTENT_BYTES = 100_000
MAX_CHECK_OUTPUT_BYTES = 32_000


@dataclass(frozen=True)
class RepositorySnapshot:
    fingerprint: str
    tracked_diff: str
    tracked_diff_truncated: bool
    untracked_files: tuple[UntrackedFileEvidence, ...]


def snapshot_repository(repository: Repository, starting_commit: str) -> RepositorySnapshot:
    """Capture the task-visible repository state and an exact content fingerprint."""

    head = _git_bytes(repository, "rev-parse", "--verify", "HEAD^{commit}").strip()
    status_output = _git_bytes(
        repository,
        "status",
        "--porcelain=v1",
        "-z",
        "--untracked-files=all",
    )
    diff_output = _git_bytes(
        repository,
        "diff",
        "--binary",
        "--no-ext-diff",
        starting_commit,
        "--",
    )
    untracked_output = _git_bytes(
        repository,
        "ls-files",
        "--others",
        "--exclude-standard",
        "-z",
    )
    raw_paths = [item for item in untracked_output.split(b"\0") if item]

    digest = hashlib.sha256()
    _hash_part(digest, b"northstar-repository-snapshot-v1")
    for part in (starting_commit.encode("utf-8"), head, status_output, diff_output):
        _hash_part(digest, part)

    remaining_content = MAX_UNTRACKED_CONTENT_BYTES
    untracked_files: list[UntrackedFileEvidence] = []
    for raw_path in raw_paths:
        _hash_part(digest, raw_path)
        filesystem_path = repository.root / os.fsdecode(raw_path)
        try:
            metadata = filesystem_path.lstat()
            mode = stat.S_IFMT(metadata.st_mode)
            if stat.S_ISREG(metadata.st_mode):
                kind = "file"
                content_bytes = filesystem_path.read_bytes()
                if len(content_bytes) != metadata.st_size:
                    raise NorthstarError(
                        f"untracked file changed while it was inspected: "
                        f"{_display_path(raw_path)}"
                    )
            elif stat.S_ISLNK(metadata.st_mode):
                kind = "symlink"
                content_bytes = os.fsencode(os.readlink(filesystem_path))
            else:
                raise NorthstarError(
                    "cannot fingerprint unsupported untracked file type: "
                    f"{_display_path(raw_path)}"
                )
        except NorthstarError:
            raise
        except OSError as error:
            raise NorthstarError(
                f"cannot inspect untracked file {_display_path(raw_path)!r}: {error}"
            ) from error

        _hash_part(digest, mode.to_bytes(4, "big", signed=False))
        _hash_part(digest, content_bytes)
        file_digest = hashlib.sha256(content_bytes).hexdigest()
        preview_limit = min(remaining_content, len(content_bytes))
        preview_bytes = content_bytes[:preview_limit]
        remaining_content -= preview_limit
        is_text = b"\0" not in content_bytes
        try:
            preview = preview_bytes.decode("utf-8") if is_text else None
        except UnicodeDecodeError:
            preview = None
        truncated = preview_limit < len(content_bytes)
        untracked_files.append(
            UntrackedFileEvidence(
                path=_display_path(raw_path),
                kind=kind,
                size_bytes=len(content_bytes),
                sha256=file_digest,
                content=preview,
                content_truncated=truncated,
            )
        )

    tracked_diff, tracked_diff_truncated = _bounded_bytes(
        diff_output, MAX_DIFF_BYTES
    )
    return RepositorySnapshot(
        fingerprint=digest.hexdigest(),
        tracked_diff=tracked_diff,
        tracked_diff_truncated=tracked_diff_truncated,
        untracked_files=tuple(untracked_files),
    )


def run_check(repository: Repository, check: Check) -> CheckEvidence:
    """Run one configured command and classify only mechanically known outcomes."""

    started_at = _now()
    try:
        result = subprocess.run(
            list(check.command),
            cwd=repository.root,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=check.timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        ended_at = _now()
        stdout, stdout_truncated = _bounded_text_value(error.stdout)
        stderr, stderr_truncated = _bounded_text_value(error.stderr)
        timeout_detail = f"command timed out after {check.timeout_seconds} seconds"
        stderr = f"{stderr}\n{timeout_detail}".strip()
        return CheckEvidence(
            command=check.command,
            timeout_seconds=check.timeout_seconds,
            started_at=started_at,
            ended_at=ended_at,
            exit_code=None,
            stdout=stdout,
            stderr=stderr,
            output_truncated=stdout_truncated or stderr_truncated,
            state=CHECK_AMBIGUOUS,
        )
    except OSError as error:
        return CheckEvidence(
            command=check.command,
            timeout_seconds=check.timeout_seconds,
            started_at=started_at,
            ended_at=_now(),
            exit_code=None,
            stdout="",
            stderr=f"could not launch command: {error}",
            output_truncated=False,
            state=CHECK_AMBIGUOUS,
        )

    stdout, stdout_truncated = _bounded_text_value(result.stdout)
    stderr, stderr_truncated = _bounded_text_value(result.stderr)
    return CheckEvidence(
        command=check.command,
        timeout_seconds=check.timeout_seconds,
        started_at=started_at,
        ended_at=_now(),
        exit_code=result.returncode,
        stdout=stdout,
        stderr=stderr,
        output_truncated=stdout_truncated or stderr_truncated,
        state=(
            CHECK_CONFIRMED_SUCCESS
            if result.returncode == 0
            else CHECK_CONFIRMED_FAILURE
        ),
    )


@locked_repository_operation
def collect_evidence(
    repository: Repository,
    config: Config,
    task: Task,
    proposed_final_message: str,
) -> tuple[Task, Evidence]:
    """Run configured checks and persist evidence tied to the resulting files."""

    before = snapshot_repository(repository, task.starting_commit)
    checks = tuple(run_check(repository, check) for check in config.checks)
    after = snapshot_repository(repository, task.starting_commit)
    if before.fingerprint != after.fingerprint:
        checks = tuple(
            replace(
                check,
                state=CHECK_NOT_VERIFIED,
                stderr=(
                    f"{check.stderr}\nrepository changed while configured checks ran; "
                    "this result is not verified for the current fingerprint"
                ).strip(),
            )
            for check in checks
        )
    evidence = Evidence(
        fingerprint=after.fingerprint,
        collected_at=_now(),
        proposed_final_message=proposed_final_message,
        tracked_diff=after.tracked_diff,
        tracked_diff_truncated=after.tracked_diff_truncated,
        untracked_files=after.untracked_files,
        checks=checks,
    )
    updated = store_evidence(
        repository, session_id=task.session_id, evidence=evidence
    )
    return updated, evidence


def deterministic_blockers(task: Task) -> tuple[str, ...]:
    """Return reasons that make semantic admission impossible."""

    reasons: list[str] = []
    if not task.intent_is_current:
        reasons.append("the sparse intent is missing or stale")
    elif task.intent is not None and task.intent.unresolved_product_uncertainty:
        reasons.append(
            "unresolved product uncertainty remains: "
            + "; ".join(task.intent.unresolved_product_uncertainty)
        )
    if task.pending_decision is not None:
        reasons.append("a human-owned decision is still pending resolution")
    if task.evidence is not None:
        for check in task.evidence.checks:
            if check.state != CHECK_CONFIRMED_SUCCESS:
                command = " ".join(check.command)
                detail = check.stderr.strip() or check.stdout.strip() or "no output"
                reasons.append(f"check `{command}`: {check.state}: {detail}")
    return tuple(reasons)


@locked_repository_operation
def record_agent_admission(
    repository: Repository, *, session_id: str, data: dict[str, Any]
) -> Task:
    """Validate and store the active agent's semantic admission result."""

    expected = {"fingerprint", "status", "reasons"}
    if set(data) != expected:
        missing = sorted(expected - set(data))
        unknown = sorted(set(data) - expected)
        details = []
        if missing:
            details.append("missing: " + ", ".join(missing))
        if unknown:
            details.append("unsupported: " + ", ".join(unknown))
        raise NorthstarError(
            "admission input must contain exactly fingerprint, status, and reasons"
            + (f" ({'; '.join(details)})" if details else "")
        )
    fingerprint = data["fingerprint"]
    status = data["status"]
    reasons = data["reasons"]
    if not isinstance(fingerprint, str) or not fingerprint:
        raise NorthstarError("admission fingerprint must be a non-empty string")
    if status not in {ADMISSION_ADMITTED, ADMISSION_WITHHELD}:
        raise NorthstarError("admission status must be `admitted` or `withheld`")
    if (
        not isinstance(reasons, list)
        or not reasons
        or any(not isinstance(reason, str) or not reason.strip() for reason in reasons)
    ):
        raise NorthstarError("admission reasons must be an array of non-empty strings")

    task = load_task(repository, session_id)
    if task.evidence is None or task.evidence.fingerprint != fingerprint:
        raise NorthstarError("admission fingerprint does not match collected evidence")
    current = snapshot_repository(repository, task.starting_commit)
    if current.fingerprint != fingerprint:
        raise NorthstarError("repository changed after evidence collection; review again")
    if task.review_requested_fingerprint != fingerprint:
        raise NorthstarError("no semantic admission review is pending for this fingerprint")
    if status == ADMISSION_ADMITTED:
        blockers = deterministic_blockers(task)
        if blockers:
            raise NorthstarError("cannot admit completion: " + "; ".join(blockers))

    admission = Admission(
        fingerprint=fingerprint,
        status=status,
        reasons=tuple(reasons),
        recorded_at=_now(),
        source="agent",
    )
    return store_admission(
        repository, session_id=session_id, admission=admission
    )


@locked_repository_operation
def record_withheld(
    repository: Repository,
    *,
    task: Task,
    fingerprint: str,
    reasons: tuple[str, ...],
    source: str,
) -> Task:
    admission = Admission(
        fingerprint=fingerprint,
        status=ADMISSION_WITHHELD,
        reasons=reasons,
        recorded_at=_now(),
        source=source,
    )
    return store_admission(
        repository, session_id=task.session_id, admission=admission
    )


def render_admission_request(task: Task) -> str:
    if task.evidence is None or task.intent is None:
        raise NorthstarError("cannot render admission request without intent and evidence")
    evidence = task.evidence
    packet = {
        "original_prompt": task.original_prompt,
        "user_messages": [message.to_dict() for message in task.user_messages],
        "intent": task.intent.to_dict(),
        "resolved_decisions": [
            decision.to_dict() for decision in task.resolved_decisions
        ],
        "starting_commit": task.starting_commit,
        "repository_fingerprint": evidence.fingerprint,
        "tracked_diff": evidence.tracked_diff,
        "tracked_diff_truncated": evidence.tracked_diff_truncated,
        "untracked_files": [item.to_dict() for item in evidence.untracked_files],
        "configured_checks": [check.to_dict() for check in evidence.checks],
        "proposed_final_message": evidence.proposed_final_message,
    }
    command = (
        "northstar admission record --session-id " + shlex.quote(task.session_id)
    )
    return (
        "Northstar withheld completion pending semantic admission. Review the packet "
        "against only these V0 questions: goal and explicit constraints; explicit "
        "non-goals or unexpected scope; consistency with every resolved task-local "
        "decision and no unapproved human-owned decisions; sufficiency and success of "
        "configured checks; obvious local quality regressions; and whether the proposed "
        "brief natural completion handoff leads with the outcome, gives only the "
        "simplified details the user needs, and says what should happen next without "
        "delegating checks, review, or committing back to the user.\n\n"
        "<northstar_admission_packet>\n"
        + json.dumps(packet, indent=2, ensure_ascii=False)
        + "\n</northstar_admission_packet>\n\n"
        f"Send one JSON object to `{command}` on stdin with exactly `fingerprint`, "
        "`status` (`admitted` or `withheld`), and a non-empty `reasons` array. Use "
        f"fingerprint `{evidence.fingerprint}`. If withheld, repair fixable problems "
        "without asking the user, then attempt completion again. Any repository edit "
        "invalidates this review."
    )


def mark_review_requested(repository: Repository, task: Task) -> Task:
    if task.evidence is None:
        raise NorthstarError("cannot request admission without evidence")
    return request_admission_review(
        repository,
        session_id=task.session_id,
        fingerprint=task.evidence.fingerprint,
    )


def _git_bytes(repository: Repository, *arguments: str) -> bytes:
    try:
        result = subprocess.run(
            [repository.git_executable, *arguments],
            cwd=repository.root,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
    except OSError as error:
        raise NorthstarError(f"could not inspect repository: {error}") from error
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip() or "unknown Git error"
        raise NorthstarError(f"could not inspect repository: {detail}")
    return result.stdout


def _hash_part(digest: Any, part: bytes) -> None:
    digest.update(len(part).to_bytes(8, "big"))
    digest.update(part)


def _display_path(raw_path: bytes) -> str:
    return raw_path.decode("utf-8", "backslashreplace")


def _bounded_bytes(value: bytes, limit: int) -> tuple[str, bool]:
    if len(value) <= limit:
        return value.decode("utf-8", "replace"), False
    marker = b"\n... Northstar output truncated ...\n"
    side = max(0, (limit - len(marker)) // 2)
    bounded = value[:side] + marker + value[-side:]
    return bounded.decode("utf-8", "replace"), True


def _bounded_text_value(value: str | bytes | None) -> tuple[str, bool]:
    if value is None:
        return "", False
    raw = value.encode("utf-8", "replace") if isinstance(value, str) else value
    return _bounded_bytes(raw, MAX_CHECK_OUTPUT_BYTES)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()
