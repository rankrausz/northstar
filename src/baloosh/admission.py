"""Repository evidence and completion admission for Baloosh V0."""

from __future__ import annotations

import hashlib
import os
import stat
import subprocess
import tempfile
import threading
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO, Callable

from baloosh.core import (
    Check,
    Config,
    BalooshError,
    Repository,
    locked_repository_operation,
)
from baloosh.protocol import admission_protocol as render_admission_request
from baloosh.tasks import (
    ADMISSION_ADMITTED,
    ADMISSION_FIELDS,
    ADMISSION_WITHHELD,
    CHECK_AMBIGUOUS,
    CHECK_CONFIRMED_FAILURE,
    CHECK_CONFIRMED_SUCCESS,
    CHECK_NOT_VERIFIED,
    Admission,
    CheckEvidence,
    Evidence,
    Task,
    StopBlocker,
    UntrackedFileEvidence,
    load_task,
    request_admission_review,
    store_admission,
    store_evidence,
    store_terminal_withheld,
)


MAX_DIFF_BYTES = 200_000
MAX_UNTRACKED_CONTENT_BYTES = 100_000
MAX_UNTRACKED_FILES = 1_000
MAX_CHECK_OUTPUT_BYTES = 32_000
STREAM_CHUNK_BYTES = 64 * 1024
TRUNCATION_MARKER = b"\n... Baloosh output truncated ...\n"


@dataclass(frozen=True)
class RepositorySnapshot:
    fingerprint: str
    tracked_diff: str
    tracked_diff_size_bytes: int
    tracked_diff_stat: str
    tracked_diff_truncated: bool
    untracked_files: tuple[UntrackedFileEvidence, ...]
    untracked_file_count: int
    untracked_files_truncated: bool
    untracked_paths: tuple[str, ...]


@dataclass(frozen=True)
class _StreamDigest:
    size: int
    sha256: bytes


class _BoundedBytes:
    """Retain exact small output or bounded head and tail previews."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self._small = bytearray()
        self._head = b""
        self._tail = bytearray()
        self.truncated = False

    def feed(self, chunk: bytes) -> None:
        if not chunk:
            return
        if not self.truncated:
            if len(self._small) + len(chunk) <= self.limit:
                self._small.extend(chunk)
                return
            combined = bytes(self._small) + chunk
            side = max(0, (self.limit - len(TRUNCATION_MARKER)) // 2)
            self._head = combined[:side]
            self._tail = bytearray(combined[-side:] if side else b"")
            self._small.clear()
            self.truncated = True
            return
        side = max(0, (self.limit - len(TRUNCATION_MARKER)) // 2)
        if side:
            self._tail.extend(chunk)
            del self._tail[:-side]

    def bytes(self) -> bytes:
        if not self.truncated:
            return bytes(self._small)
        return self._head + TRUNCATION_MARKER + bytes(self._tail)

    def text(self) -> str:
        return self.bytes().decode("utf-8", "replace")


def snapshot_repository(
    repository: Repository,
    starting_commit: str,
    *,
    check_artifacts: tuple[str, ...] = (),
) -> RepositorySnapshot:
    """Capture the task-visible repository state and an exact content fingerprint.

    *check_artifacts* names untracked paths that a configured check created
    during the current task, as established by `collect_evidence`. Those paths
    are left out of the snapshot entirely so that running the configured checks
    does not move the fingerprint that the checks are measured against. Every
    other untracked path is still hashed by name, mode, and exact content, and
    tracked state is hashed regardless.

    The status inspection deliberately excludes untracked files: they are
    covered exactly, path by path, by the listing below, so asking status for
    them would only reintroduce the attributed paths into the fingerprint.
    """

    artifacts = frozenset(check_artifacts)
    head = _git_bytes(repository, "rev-parse", "--verify", "HEAD^{commit}").strip()
    status_before = _git_stream(
        repository,
        "status",
        "--porcelain=v1",
        "-z",
        "--untracked-files=no",
    )
    diff_preview = _BoundedBytes(MAX_DIFF_BYTES)
    diff_result = _git_stream(
        repository,
        "diff",
        "--binary",
        "--no-ext-diff",
        starting_commit,
        "--",
        sink=diff_preview.feed,
    )
    diff_stat = _git_bytes(
        repository,
        "diff",
        "--stat",
        "--no-ext-diff",
        starting_commit,
        "--",
    )

    digest = hashlib.sha256()
    _hash_part(digest, b"baloosh-repository-snapshot-v3")
    _hash_part(digest, starting_commit.encode("utf-8"))
    _hash_part(digest, head)
    _hash_stream_part(digest, status_before)
    _hash_stream_part(digest, diff_result)

    remaining_content = MAX_UNTRACKED_CONTENT_BYTES
    untracked_files: list[UntrackedFileEvidence] = []
    untracked_paths: list[str] = []

    def inspect_path(raw_path: bytes) -> None:
        nonlocal remaining_content
        display_path = _display_path(raw_path)
        if display_path in artifacts:
            return
        untracked_paths.append(display_path)
        _hash_part(digest, raw_path)
        keep_evidence = len(untracked_files) < MAX_UNTRACKED_FILES
        evidence, mode, content_digest = _inspect_untracked_path(
            repository.root,
            raw_path,
            preview_limit=remaining_content if keep_evidence else 0,
        )
        _hash_part(digest, mode.to_bytes(4, "big", signed=False))
        _hash_stream_part(digest, content_digest)
        if keep_evidence:
            untracked_files.append(evidence)
            remaining_content -= min(remaining_content, evidence.size_bytes)

    _git_nul_paths(
        repository,
        "ls-files",
        "--others",
        "--exclude-standard",
        "-z",
        visitor=inspect_path,
    )
    head_after = _git_bytes(repository, "rev-parse", "--verify", "HEAD^{commit}").strip()
    status_after = _git_stream(
        repository,
        "status",
        "--porcelain=v1",
        "-z",
        "--untracked-files=no",
    )
    diff_after = _git_stream(
        repository,
        "diff",
        "--binary",
        "--no-ext-diff",
        starting_commit,
        "--",
    )
    diff_stat_after = _git_bytes(
        repository,
        "diff",
        "--stat",
        "--no-ext-diff",
        starting_commit,
        "--",
    )
    paths_after: list[str] = []

    def collect_path(raw_path: bytes) -> None:
        display_path = _display_path(raw_path)
        if display_path not in artifacts:
            paths_after.append(display_path)

    _git_nul_paths(
        repository,
        "ls-files",
        "--others",
        "--exclude-standard",
        "-z",
        visitor=collect_path,
    )
    if (
        head != head_after
        or status_before != status_after
        or diff_result != diff_after
        or diff_stat != diff_stat_after
        or untracked_paths != paths_after
    ):
        raise BalooshError("repository changed while it was inspected; retry")

    return RepositorySnapshot(
        fingerprint=digest.hexdigest(),
        tracked_diff=diff_preview.text(),
        tracked_diff_size_bytes=diff_result.size,
        tracked_diff_stat=diff_stat.decode("utf-8", "replace"),
        tracked_diff_truncated=diff_preview.truncated,
        untracked_files=tuple(untracked_files),
        untracked_file_count=len(untracked_paths),
        untracked_files_truncated=len(untracked_paths) > len(untracked_files),
        untracked_paths=tuple(untracked_paths),
    )


def run_check(repository: Repository, check: Check) -> CheckEvidence:
    """Run one configured command and classify only mechanically known outcomes."""

    started_at = _now()
    stdout = _BoundedBytes(MAX_CHECK_OUTPUT_BYTES)
    stderr = _BoundedBytes(MAX_CHECK_OUTPUT_BYTES)
    try:
        process = subprocess.Popen(
            list(check.command),
            cwd=repository.root,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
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

    assert process.stdout is not None and process.stderr is not None
    read_errors: list[str] = []
    readers = (
        threading.Thread(
            target=_drain_pipe, args=(process.stdout, stdout, read_errors), daemon=True
        ),
        threading.Thread(
            target=_drain_pipe, args=(process.stderr, stderr, read_errors), daemon=True
        ),
    )
    for reader in readers:
        reader.start()
    timed_out = False
    try:
        exit_code = process.wait(timeout=check.timeout_seconds)
    except subprocess.TimeoutExpired:
        timed_out = True
        process.kill()
        process.wait()
        exit_code = None
    for reader in readers:
        reader.join()
    if timed_out:
        stderr.feed(
            f"\ncommand timed out after {check.timeout_seconds} seconds".encode()
        )
    if read_errors:
        stderr.feed(("\n" + "; ".join(read_errors)).encode("utf-8", "replace"))

    ambiguous = timed_out or bool(read_errors)
    stderr_text = stderr.text().strip() if ambiguous else stderr.text()
    return CheckEvidence(
        command=check.command,
        timeout_seconds=check.timeout_seconds,
        started_at=started_at,
        ended_at=_now(),
        exit_code=exit_code,
        stdout=stdout.text(),
        stderr=stderr_text,
        output_truncated=stdout.truncated or stderr.truncated,
        state=(
            CHECK_AMBIGUOUS
            if ambiguous
            else CHECK_CONFIRMED_SUCCESS
            if exit_code == 0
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

    artifacts = task.check_artifacts
    before = snapshot_repository(
        repository, task.starting_commit, check_artifacts=artifacts
    )
    checks = tuple(run_check(repository, check) for check in config.checks)
    after = snapshot_repository(
        repository, task.starting_commit, check_artifacts=artifacts
    )
    if before.fingerprint != after.fingerprint:
        after, artifacts = _attribute_check_artifacts(
            repository,
            starting_commit=task.starting_commit,
            before=before,
            after=after,
            artifacts=artifacts,
        )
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
        tracked_diff_size_bytes=after.tracked_diff_size_bytes,
        tracked_diff_stat=after.tracked_diff_stat,
        tracked_diff_truncated=after.tracked_diff_truncated,
        untracked_files=after.untracked_files,
        untracked_file_count=after.untracked_file_count,
        untracked_files_truncated=after.untracked_files_truncated,
        checks=checks,
    )
    updated = store_evidence(
        repository,
        session_id=task.session_id,
        evidence=evidence,
        check_artifacts=artifacts,
    )
    return updated, evidence


def _attribute_check_artifacts(
    repository: Repository,
    *,
    starting_commit: str,
    before: RepositorySnapshot,
    after: RepositorySnapshot,
    artifacts: tuple[str, ...],
) -> tuple[RepositorySnapshot, tuple[str, ...]]:
    """Attribute purely additive untracked output to the checks that just ran.

    A configured check that only adds new untracked files leaves every path the
    evidence describes byte-identical, so the recorded state still matches the
    state the check consumed and the result remains verified. Anything else the
    checks did — a tracked edit, a deletion, a new commit, or a change to a file
    that already existed — falsifies the evidence and must not be attributed.

    Rather than trust a path-by-path comparison, this re-snapshots while
    excluding the newly appeared paths and requires the fingerprint to equal the
    pre-check fingerprint exactly. That equality is the proof that the additions
    were the only difference. The attributed paths are returned so they can be
    retained on the task, reported in the admission packet, and left out of
    later snapshots of the same task.
    """

    created = tuple(sorted(set(after.untracked_paths) - set(before.untracked_paths)))
    if not created:
        return after, artifacts
    candidate = tuple(sorted(set(artifacts) | set(created)))
    verified = snapshot_repository(
        repository, starting_commit, check_artifacts=candidate
    )
    if verified.fingerprint != before.fingerprint:
        return after, artifacts
    return verified, candidate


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

    expected = set(ADMISSION_FIELDS)
    if set(data) != expected:
        missing = sorted(expected - set(data))
        unknown = sorted(set(data) - expected)
        details = []
        if missing:
            details.append("missing: " + ", ".join(missing))
        if unknown:
            details.append("unsupported: " + ", ".join(unknown))
        raise BalooshError(
            "admission input must contain exactly fingerprint, status, and reasons"
            + (f" ({'; '.join(details)})" if details else "")
        )
    fingerprint = data["fingerprint"]
    status = data["status"]
    reasons = data["reasons"]
    if not isinstance(fingerprint, str) or not fingerprint:
        raise BalooshError("admission fingerprint must be a non-empty string")
    if status not in {ADMISSION_ADMITTED, ADMISSION_WITHHELD}:
        raise BalooshError("admission status must be `admitted` or `withheld`")
    if (
        not isinstance(reasons, list)
        or not reasons
        or any(not isinstance(reason, str) or not reason.strip() for reason in reasons)
    ):
        raise BalooshError("admission reasons must be an array of non-empty strings")

    task = load_task(repository, session_id)
    if task.evidence is None or task.evidence.fingerprint != fingerprint:
        raise BalooshError("admission fingerprint does not match collected evidence")
    current = snapshot_repository(
        repository, task.starting_commit, check_artifacts=task.check_artifacts
    )
    if current.fingerprint != fingerprint:
        raise BalooshError("repository changed after evidence collection; review again")
    if task.review_requested_fingerprint != fingerprint:
        raise BalooshError("no semantic admission review is pending for this fingerprint")
    if status == ADMISSION_ADMITTED:
        blockers = deterministic_blockers(task)
        if blockers:
            raise BalooshError("cannot admit completion: " + "; ".join(blockers))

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


def record_terminal_withheld(
    repository: Repository,
    *,
    task: Task,
    blocker: StopBlocker,
    source: str,
) -> Task:
    """Persist a repeated unchanged Stop blocker as a failed terminal result."""

    return store_terminal_withheld(
        repository,
        session_id=task.session_id,
        blocker=blocker,
        recorded_at=_now(),
        source=source,
    )


def mark_review_requested(repository: Repository, task: Task) -> Task:
    if task.evidence is None:
        raise BalooshError("cannot request admission without evidence")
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
        raise BalooshError(f"could not inspect repository: {error}") from error
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip() or "unknown Git error"
        raise BalooshError(f"could not inspect repository: {detail}")
    return result.stdout


def _git_stream(
    repository: Repository,
    *arguments: str,
    sink: Callable[[bytes], None] | None = None,
) -> _StreamDigest:
    content_digest = hashlib.sha256()
    size = 0
    with tempfile.TemporaryFile() as stderr_file:
        try:
            process = subprocess.Popen(
                [repository.git_executable, *arguments],
                cwd=repository.root,
                stdout=subprocess.PIPE,
                stderr=stderr_file,
            )
        except OSError as error:
            raise BalooshError(f"could not inspect repository: {error}") from error
        assert process.stdout is not None
        try:
            with process.stdout:
                while chunk := process.stdout.read(STREAM_CHUNK_BYTES):
                    size += len(chunk)
                    content_digest.update(chunk)
                    if sink is not None:
                        sink(chunk)
            return_code = process.wait()
        except BaseException:
            process.kill()
            process.wait()
            raise
        if return_code != 0:
            stderr_file.seek(0)
            detail = _bounded_file(stderr_file, MAX_CHECK_OUTPUT_BYTES).text().strip()
            raise BalooshError(
                f"could not inspect repository: {detail or 'unknown Git error'}"
            )
    return _StreamDigest(size=size, sha256=content_digest.digest())


def _git_nul_paths(
    repository: Repository,
    *arguments: str,
    visitor: Callable[[bytes], None],
) -> _StreamDigest:
    pending = bytearray()

    def consume(chunk: bytes) -> None:
        pending.extend(chunk)
        start = 0
        while (separator := pending.find(0, start)) >= 0:
            if separator > start:
                visitor(bytes(pending[start:separator]))
            start = separator + 1
        if start:
            del pending[:start]

    result = _git_stream(repository, *arguments, sink=consume)
    if pending:
        raise BalooshError("could not inspect repository: malformed Git path output")
    return result


def _inspect_untracked_path(
    root: Path, raw_path: bytes, *, preview_limit: int
) -> tuple[UntrackedFileEvidence, int, _StreamDigest]:
    filesystem_path = root / os.fsdecode(raw_path)
    display_path = _display_path(raw_path)
    try:
        before_path = filesystem_path.lstat()
        if stat.S_ISREG(before_path.st_mode):
            kind = "file"
            flags = os.O_RDONLY
            if hasattr(os, "O_NOFOLLOW"):
                flags |= os.O_NOFOLLOW
            descriptor = os.open(filesystem_path, flags)
            try:
                before_file = os.fstat(descriptor)
                if not _same_file(before_path, before_file):
                    raise BalooshError(
                        f"untracked file changed while it was inspected: {display_path}"
                    )
                content_digest = hashlib.sha256()
                preview_bytes = bytearray()
                size = 0
                is_text = True
                while chunk := os.read(descriptor, STREAM_CHUNK_BYTES):
                    size += len(chunk)
                    content_digest.update(chunk)
                    is_text = is_text and b"\0" not in chunk
                    if len(preview_bytes) < preview_limit:
                        preview_bytes.extend(chunk[: preview_limit - len(preview_bytes)])
                after_file = os.fstat(descriptor)
            finally:
                os.close(descriptor)
            after_path = filesystem_path.lstat()
            if (
                _metadata_changed(before_file, after_file)
                or _metadata_changed(after_file, after_path)
                or size != after_file.st_size
            ):
                raise BalooshError(
                    f"untracked file changed while it was inspected: {display_path}"
                )
            stream_digest = _StreamDigest(size, content_digest.digest())
        elif stat.S_ISLNK(before_path.st_mode):
            kind = "symlink"
            target = os.fsencode(os.readlink(filesystem_path))
            after_path = filesystem_path.lstat()
            if _metadata_changed(before_path, after_path) or target != os.fsencode(
                os.readlink(filesystem_path)
            ):
                raise BalooshError(
                    f"untracked file changed while it was inspected: {display_path}"
                )
            size = len(target)
            preview_bytes = bytearray(target[:preview_limit])
            is_text = b"\0" not in target
            stream_digest = _StreamDigest(size, hashlib.sha256(target).digest())
        else:
            raise BalooshError(
                f"cannot fingerprint unsupported untracked file type: {display_path}"
            )
    except BalooshError:
        raise
    except OSError as error:
        raise BalooshError(
            f"cannot inspect untracked file {display_path!r}: {error}"
        ) from error

    try:
        preview = bytes(preview_bytes).decode("utf-8") if is_text else None
    except UnicodeDecodeError:
        preview = None
    evidence = UntrackedFileEvidence(
        path=display_path,
        kind=kind,
        size_bytes=size,
        sha256=stream_digest.sha256.hex(),
        content=preview,
        content_truncated=preview_limit < size,
    )
    return evidence, before_path.st_mode, stream_digest


def _same_file(left: os.stat_result, right: os.stat_result) -> bool:
    return (
        left.st_dev,
        left.st_ino,
        stat.S_IFMT(left.st_mode),
    ) == (
        right.st_dev,
        right.st_ino,
        stat.S_IFMT(right.st_mode),
    )


def _metadata_changed(left: os.stat_result, right: os.stat_result) -> bool:
    return (
        left.st_dev,
        left.st_ino,
        left.st_mode,
        left.st_size,
        left.st_mtime_ns,
        left.st_ctime_ns,
    ) != (
        right.st_dev,
        right.st_ino,
        right.st_mode,
        right.st_size,
        right.st_mtime_ns,
        right.st_ctime_ns,
    )


def _drain_pipe(
    pipe: BinaryIO, output: _BoundedBytes, errors: list[str]
) -> None:
    try:
        while chunk := pipe.read(STREAM_CHUNK_BYTES):
            output.feed(chunk)
    except OSError as error:
        errors.append(f"could not read command output: {error}")
    finally:
        pipe.close()


def _bounded_file(file: BinaryIO, limit: int) -> _BoundedBytes:
    output = _BoundedBytes(limit)
    while chunk := file.read(STREAM_CHUNK_BYTES):
        output.feed(chunk)
    return output


def _hash_part(digest: Any, part: bytes) -> None:
    digest.update(len(part).to_bytes(8, "big"))
    digest.update(part)


def _hash_stream_part(digest: Any, part: _StreamDigest) -> None:
    digest.update(part.size.to_bytes(8, "big"))
    digest.update(part.sha256)


def _display_path(raw_path: bytes) -> str:
    return raw_path.decode("utf-8", "backslashreplace")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()
