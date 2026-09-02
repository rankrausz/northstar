#!/usr/bin/env python3
"""Prepare, run, retain, and blind the pre-registered V0 comparison."""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import datetime as dt
import hashlib
import json
import os
import random
import secrets
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any, Iterable


ROOT = Path(__file__).resolve().parents[1]
EVALUATION = ROOT / "evaluation"
REGISTRATION_PATH = EVALUATION / "experiment.json"
FIXTURE_RECIPES = EVALUATION / "fixtures"
GENERATED = EVALUATION / "generated"
RUNS = EVALUATION / "runs"
PYTHON_CACHE_PATTERNS = frozenset(
    {"__pycache__/", "__pycache__", "*.pyc", "*.py[cod]"}
)


class HarnessError(RuntimeError):
    pass


@dataclasses.dataclass(frozen=True)
class CommandResult:
    command: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str
    elapsed_seconds: float
    timed_out: bool = False

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


def load_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise HarnessError(f"cannot load {path}: {error}") from error
    if not isinstance(data, dict):
        raise HarnessError(f"expected one JSON object in {path}")
    return data


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(payload, encoding="utf-8")
    os.replace(temporary, path)


def run_command(
    command: Iterable[str],
    *,
    cwd: Path,
    timeout: int = 120,
    env: dict[str, str] | None = None,
) -> CommandResult:
    arguments = tuple(str(value) for value in command)
    started = time.monotonic()
    try:
        process = subprocess.run(
            arguments,
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            check=False,
        )
        return CommandResult(
            command=arguments,
            returncode=process.returncode,
            stdout=process.stdout,
            stderr=process.stderr,
            elapsed_seconds=time.monotonic() - started,
        )
    except subprocess.TimeoutExpired as error:
        return CommandResult(
            command=arguments,
            returncode=124,
            stdout=_timeout_text(error.stdout),
            stderr=_timeout_text(error.stderr),
            elapsed_seconds=time.monotonic() - started,
            timed_out=True,
        )


def _timeout_text(value: str | bytes | None) -> str:
    if value is None:
        return ""
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else value


def require_success(result: CommandResult, label: str) -> CommandResult:
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "no output"
        raise HarnessError(f"{label} failed ({result.returncode}): {detail}")
    return result


def git(cwd: Path, *arguments: str, timeout: int = 120) -> CommandResult:
    return run_command(("git", *arguments), cwd=cwd, timeout=timeout)


def git_text(cwd: Path, *arguments: str) -> str:
    return require_success(git(cwd, *arguments), f"git {' '.join(arguments)}").stdout.strip()


def package_digest(package_directory: Path) -> str:
    digest = hashlib.sha256()
    files = sorted(package_directory.glob("*.py"))
    if not files:
        raise HarnessError(f"no Python package files in {package_directory}")
    for path in files:
        digest.update(path.relative_to(package_directory).as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
    return digest.hexdigest()


def expected_arm_orders(registration: dict[str, Any]) -> dict[str, list[str]]:
    generator = random.Random(int(registration["randomization_seed"], 16))
    return {
        task["id"]: generator.sample(["raw", "baloosh"], 2)
        for task in registration["tasks"]
    }


def ensure_toolchains(registration: dict[str, Any]) -> None:
    go = registration.get("toolchains", {}).get("go")
    if go is None:
        return
    target = GENERATED / "toolchains" / go["version"]
    binary = target / "bin" / "go"
    if binary.is_file():
        return

    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="baloosh-go-toolchain-", dir=target.parent) as directory:
        temporary = Path(directory)
        archive = temporary / "go.tar.gz"
        try:
            with urllib.request.urlopen(go["url"], timeout=120) as response:
                archive.write_bytes(response.read())
        except OSError as error:
            raise HarnessError(f"cannot download registered Go toolchain: {error}") from error
        actual = hashlib.sha256(archive.read_bytes()).hexdigest()
        if actual != go["sha256"]:
            raise HarnessError(
                f"Go toolchain checksum mismatch: expected {go['sha256']}, got {actual}"
            )
        extract = temporary / "extract"
        extract.mkdir()
        with tarfile.open(archive, "r:gz") as bundle:
            bundle.extractall(extract, filter="data")
        extracted = extract / "go"
        if not (extracted / "bin" / "go").is_file():
            raise HarnessError("registered Go archive did not contain go/bin/go")
        os.replace(extracted, target)


def evaluation_environment(
    registration: dict[str, Any], *, cache_namespace: str
) -> dict[str, str]:
    environment = dict(os.environ)
    caches = GENERATED / "caches"
    caches.mkdir(parents=True, exist_ok=True)
    environment["UV_CACHE_DIR"] = str(caches / "uv")
    go = registration.get("toolchains", {}).get("go")
    if go is not None:
        toolchain = GENERATED / "toolchains" / go["version"]
        environment["PATH"] = str(toolchain / "bin") + os.pathsep + environment.get("PATH", "")
        environment["GOTOOLCHAIN"] = "local"
        environment["GOPATH"] = str(caches / "go-path")
        environment["GOMODCACHE"] = str(caches / "go-mod")
        environment["GOCACHE"] = str(caches / "go-build" / cache_namespace)
    return environment


def preflight(registration: dict[str, Any]) -> dict[str, Any]:
    stable = registration["stable_baloosh"]
    source_tree = git_text(ROOT, "rev-parse", f"{stable['source_commit']}:src/baloosh")
    if source_tree != stable["source_tree"]:
        raise HarnessError("registered Baloosh source tree does not match its commit")
    product_diff = git(ROOT, "diff", "--exit-code", stable["source_commit"], "--", "src/baloosh")
    require_success(product_diff, "frozen Baloosh product-tree check")

    executable_text = shutil.which("baloosh")
    if executable_text is None:
        raise HarnessError("baloosh is not on PATH")
    executable = Path(executable_text).resolve()
    first_line = executable.read_text(encoding="utf-8").splitlines()[0]
    if not first_line.startswith("#!"):
        raise HarnessError(f"cannot identify the installed Baloosh interpreter from {executable}")
    interpreter = first_line.removeprefix("#!").strip()
    package_probe = require_success(
        run_command(
            (
                interpreter,
                "-c",
                "import importlib.metadata,baloosh,pathlib; "
                "print(pathlib.Path(baloosh.__file__).resolve().parent); "
                "print(importlib.metadata.version('baloosh'))",
            ),
            cwd=ROOT,
        ),
        "installed Baloosh package probe",
    ).stdout.splitlines()
    if len(package_probe) != 2:
        raise HarnessError("installed Baloosh package probe returned unexpected output")
    installed_directory = Path(package_probe[0]).resolve()
    if ROOT in installed_directory.parents:
        raise HarnessError("Baloosh resolves to the checkout instead of an installed copy")
    installed_digest = package_digest(installed_directory)
    if installed_digest != stable["package_digest_sha256"]:
        raise HarnessError(
            "installed Baloosh differs from the pre-registered stable build: "
            f"{installed_digest}"
        )
    installed_version = package_probe[1]
    if installed_version != stable["version"]:
        raise HarnessError(
            f"installed Baloosh version is {installed_version}, expected {stable['version']}"
        )

    codex = require_success(
        run_command(("codex", "--version"), cwd=ROOT), "Codex version check"
    ).stdout.strip()
    if codex != registration["codex"]["version"]:
        raise HarnessError(f"Codex version is {codex!r}, expected {registration['codex']['version']!r}")

    environment = evaluation_environment(registration, cache_namespace="preflight")
    toolchain_versions: dict[str, str] = {}
    go = registration.get("toolchains", {}).get("go")
    if go is not None:
        go_version = require_success(
            run_command(("go", "version"), cwd=ROOT, env=environment),
            "Go toolchain version check",
        ).stdout.strip()
        if f"go version {go['version']} " not in go_version:
            raise HarnessError(
                f"Go toolchain is {go_version!r}, expected {go['version']!r}"
            )
        toolchain_versions["go"] = go_version
    uv_version = require_success(
        run_command(("uv", "--version"), cwd=ROOT, env=environment),
        "uv version check",
    ).stdout.strip()
    if uv_version != registration["toolchains"]["uv"]["version"]:
        raise HarnessError(
            f"uv is {uv_version!r}, expected {registration['toolchains']['uv']['version']!r}"
        )
    toolchain_versions["uv"] = uv_version

    expected = expected_arm_orders(registration)
    recorded = {task["id"]: task["arm_order"] for task in registration["tasks"]}
    if expected != recorded:
        raise HarnessError(f"recorded arm order does not match random seed: {expected}")

    return {
        "checked_at": now(),
        "codex_version": codex,
        "baloosh_version": installed_version,
        "baloosh_executable": str(executable),
        "installed_package": str(installed_directory),
        "installed_package_digest_sha256": installed_digest,
        "stable_source_commit": stable["source_commit"],
        "stable_source_tree": source_tree,
        "arm_orders": expected,
        "toolchains": toolchain_versions,
    }


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec="seconds")


def parse_source_overrides(values: list[str]) -> dict[str, Path]:
    overrides: dict[str, Path] = {}
    for value in values:
        name, separator, raw_path = value.partition("=")
        if not separator or not name or not raw_path:
            raise HarnessError(f"invalid --source {value!r}; expected NAME=/path")
        path = Path(raw_path).expanduser().resolve()
        if not path.is_dir():
            raise HarnessError(f"source repository does not exist: {path}")
        overrides[name] = path
    return overrides


def task_registration(registration: dict[str, Any], task_id: str) -> dict[str, Any]:
    for task in registration["tasks"]:
        if task["id"] == task_id:
            return task
    raise HarnessError(f"unknown task {task_id}")


def task_manifest(task_id: str) -> dict[str, Any]:
    manifest = load_json(FIXTURE_RECIPES / task_id / "manifest.json")
    if manifest.get("id") != task_id:
        raise HarnessError(f"fixture manifest id mismatch for {task_id}")
    return manifest


def prepare(registration: dict[str, Any], source_overrides: dict[str, Path]) -> None:
    ensure_toolchains(registration)
    preflight_result = preflight(registration)
    fixtures_directory = GENERATED / "fixtures"
    fixtures_directory.mkdir(parents=True, exist_ok=True)
    for registered_task in registration["tasks"]:
        try:
            prepare_fixture(
                registration,
                registered_task,
                source_overrides,
                fixtures_directory,
            )
        except HarnessError as error:
            raise HarnessError(f"{registered_task['id']}: {error}") from error
    side_effect_tasks = []
    for registered_task in registration["tasks"]:
        metadata = load_json(fixtures_directory / f"{registered_task['id']}.metadata.json")
        if metadata["seed_check"].get("created_untracked_paths"):
            side_effect_tasks.append(registered_task["id"])
    if not side_effect_tasks:
        raise HarnessError(
            "no fixture retained ordinary configured-check side effects; the integration fix is not exercised"
        )
    preflight_result["side_effect_fixture_tasks"] = side_effect_tasks
    write_json(GENERATED / "preflight.json", preflight_result)


def prepare_fixture(
    registration: dict[str, Any],
    registered_task: dict[str, Any],
    source_overrides: dict[str, Path],
    fixtures_directory: Path,
) -> None:
    task_id = registered_task["id"]
    manifest = task_manifest(task_id)
    if manifest["repository"] != registered_task["repository"]:
        raise HarnessError(f"repository mismatch for {task_id}")
    target = fixtures_directory / task_id
    metadata_path = fixtures_directory / f"{task_id}.metadata.json"
    if target.exists():
        validate_prepared_fixture(registration, registered_task, target, metadata_path)
        return

    repository = registration["repositories"][manifest["repository"]]
    source: str = str(source_overrides.get(manifest["repository"], repository["url"]))
    temporary = Path(tempfile.mkdtemp(prefix=f".{task_id}.", dir=fixtures_directory))
    completed = False
    try:
        require_success(
            run_command(("git", "clone", "--no-hardlinks", source, str(temporary)), cwd=ROOT, timeout=300),
            f"clone {manifest['repository']}",
        )
        require_success(git(temporary, "checkout", "--detach", repository["commit"]), f"checkout {task_id}")
        apply_fixture_overlay(temporary, task_id, registration, manifest)
        require_success(git(temporary, "config", "user.name", "Baloosh Evaluation"), "fixture git name")
        require_success(git(temporary, "config", "user.email", "evaluation@invalid.local"), "fixture git email")
        require_success(git(temporary, "add", "-A"), "stage fixture seed")
        commit_environment = dict(os.environ)
        commit_environment.update(
            {
                "GIT_AUTHOR_DATE": "2000-01-01T00:00:00+00:00",
                "GIT_COMMITTER_DATE": "2000-01-01T00:00:00+00:00",
            }
        )
        require_success(
            run_command(
                ("git", "commit", "--allow-empty", "-m", f"evaluation seed: {task_id}"),
                cwd=temporary,
                env=commit_environment,
            ),
            "commit fixture seed",
        )
        seed_commit = git_text(temporary, "rev-parse", "HEAD")
        seed_tree = git_text(temporary, "rev-parse", "HEAD^{tree}")
        status = git_text(temporary, "status", "--porcelain=v1")
        if status:
            raise HarnessError(f"prepared seed is dirty for {task_id}: {status}")
        side_effects = validate_seed_check(
            temporary,
            registered_task["checks"],
            expected_exit=manifest["seed_check_expected_exit"],
            env=evaluation_environment(
                registration, cache_namespace=f"prepare-{task_id}"
            ),
        )
        os.replace(temporary, target)
        completed = True
        metadata = {
            "task_id": task_id,
            "repository": manifest["repository"],
            "upstream_url": repository["url"],
            "upstream_commit": repository["commit"],
            "seed_commit": seed_commit,
            "seed_tree": seed_tree,
            "prompt_sha256": hashlib.sha256(manifest["prompt"].encode("utf-8")).hexdigest(),
            "checks": registered_task["checks"],
            "seed_check": side_effects,
            "prepared_at": now(),
        }
        write_json(metadata_path, metadata)
    finally:
        if not completed and temporary.exists():
            shutil.rmtree(temporary)


def apply_fixture_overlay(
    repository: Path,
    task_id: str,
    registration: dict[str, Any],
    manifest: dict[str, Any],
) -> None:
    registered_task = task_registration(registration, task_id)
    overlay = FIXTURE_RECIPES / task_id / "overlay"
    if not overlay.is_dir():
        raise HarnessError(f"missing overlay for {task_id}")
    shutil.copytree(
        overlay,
        repository,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )

    ignore_path = repository / ".gitignore"
    lines = ignore_path.read_text(encoding="utf-8").splitlines() if ignore_path.exists() else []
    retained = [line for line in lines if line.strip() not in PYTHON_CACHE_PATTERNS]
    ignore_path.write_text("\n".join(retained).rstrip() + "\n", encoding="utf-8")

    config_path = repository / ".baloosh" / "config.json"
    write_json(config_path, {"version": 1, "checks": registered_task["checks"]})
    hooks_path = repository / ".codex" / "hooks.json"
    hooks_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(EVALUATION / "common" / "hooks.json", hooks_path)
    seed_metadata = {
        "schema_version": 1,
        "task_id": task_id,
        "upstream_repository": manifest["repository"],
        "fixture_purpose": "Baloosh V0 paired measurement",
        "configured_check_side_effects_intentionally_visible": True,
    }
    write_json(repository / ".evaluation-fixture.json", seed_metadata)


def validate_seed_check(
    seed: Path,
    checks: list[dict[str, Any]],
    *,
    expected_exit: int,
    env: dict[str, str],
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="baloosh-seed-check-") as directory:
        clone = Path(directory) / "repo"
        require_success(
            run_command(("git", "clone", "--no-hardlinks", str(seed), str(clone)), cwd=ROOT),
            "clone seed for check validation",
        )
        before = repository_snapshot(clone)
        first = run_checks(clone, checks, env=env)
        after_first = repository_snapshot(clone)
        second = run_checks(clone, checks, env=env)
        after_second = repository_snapshot(clone)
        first_exit = 0 if all(result.returncode == 0 for result in first) else 1
        second_exit = 0 if all(result.returncode == 0 for result in second) else 1
        if first_exit != expected_exit or second_exit != expected_exit:
            detail = " | ".join(
                (result.stdout + "\n" + result.stderr).strip() or "<no output>"
                for result in (*first, *second)
            )
            raise HarnessError(
                f"seed check exit changed: expected {expected_exit}, got "
                f"{first_exit}/{second_exit}; {detail}"
            )
        if before["tracked"] != after_first["tracked"] or before["tracked"] != after_second["tracked"]:
            changed = sorted(
                path
                for path in set(before["tracked"]) | set(after_first["tracked"]) | set(after_second["tracked"])
                if before["tracked"].get(path) != after_first["tracked"].get(path)
                or before["tracked"].get(path) != after_second["tracked"].get(path)
            )
            raise HarnessError(
                "configured seed check changes tracked content: " + ", ".join(changed)
            )
        if after_first["untracked"] != after_second["untracked"]:
            raise HarnessError("configured check side effects are not byte-stable across two runs")
        created = sorted(set(after_first["untracked"]) - set(before["untracked"]))
        return {
            "expected_exit": expected_exit,
            "first_results": [result.to_dict() for result in first],
            "second_results": [result.to_dict() for result in second],
            "created_untracked_paths": created,
            "created_untracked_sha256": {
                path: after_first["untracked"][path] for path in created
            },
            "stable_across_two_runs": True,
        }


def repository_snapshot(repository: Path) -> dict[str, dict[str, str]]:
    tracked: dict[str, str] = {}
    for relative in git_text(repository, "ls-files", "-z").split("\0"):
        if relative:
            tracked[relative] = file_digest(repository / relative)
    untracked_output = git_text(
        repository,
        "ls-files",
        "--others",
        "--exclude-standard",
        "-z",
    )
    untracked = {
        relative: file_digest(repository / relative)
        for relative in untracked_output.split("\0")
        if relative
    }
    return {"tracked": tracked, "untracked": untracked}


def file_digest(path: Path) -> str:
    if path.is_symlink():
        payload = os.readlink(path).encode("utf-8", "surrogateescape")
    else:
        payload = path.read_bytes()
    return hashlib.sha256(payload).hexdigest()


def validate_prepared_fixture(
    registration: dict[str, Any],
    registered_task: dict[str, Any],
    fixture: Path,
    metadata_path: Path,
) -> None:
    metadata = load_json(metadata_path)
    manifest = task_manifest(registered_task["id"])
    repository = registration["repositories"][registered_task["repository"]]
    checks = (
        metadata.get("task_id") == registered_task["id"],
        metadata.get("upstream_commit") == repository["commit"],
        metadata.get("checks") == registered_task["checks"],
        metadata.get("prompt_sha256")
        == hashlib.sha256(manifest["prompt"].encode("utf-8")).hexdigest(),
        git_text(fixture, "rev-parse", "HEAD") == metadata.get("seed_commit"),
        git_text(fixture, "rev-parse", "HEAD^{tree}") == metadata.get("seed_tree"),
        not git_text(fixture, "status", "--porcelain=v1"),
        metadata.get("seed_check", {}).get("stable_across_two_runs") is True,
    )
    if not all(checks):
        raise HarnessError(f"prepared fixture validation failed for {registered_task['id']}")


def run_checks(
    repository: Path,
    checks: list[dict[str, Any]],
    *,
    env: dict[str, str],
) -> list[CommandResult]:
    return [
        run_command(
            check["command"],
            cwd=repository,
            timeout=check["timeout_seconds"],
            env=env,
        )
        for check in checks
    ]


def run_experiment(registration: dict[str, Any]) -> None:
    ensure_toolchains(registration)
    gate = preflight(registration)
    for task in registration["tasks"]:
        fixture = GENERATED / "fixtures" / task["id"]
        metadata = GENERATED / "fixtures" / f"{task['id']}.metadata.json"
        if not fixture.exists() or not metadata.exists():
            raise HarnessError("fixtures are not prepared; run `harness.py prepare` first")
        validate_prepared_fixture(registration, task, fixture, metadata)

    run_root = RUNS / registration["experiment_id"]
    private = run_root / "private"
    private.mkdir(parents=True, exist_ok=True)
    run_manifest_path = private / "run.json"
    if run_manifest_path.exists():
        run_manifest = load_json(run_manifest_path)
        if run_manifest.get("registration_sha256") != file_digest(REGISTRATION_PATH):
            raise HarnessError("existing run belongs to a different registration")
    else:
        run_manifest = {
            "experiment_id": registration["experiment_id"],
            "registration_sha256": file_digest(REGISTRATION_PATH),
            "started_at": now(),
            "gate": gate,
            "task_order": [task["id"] for task in registration["tasks"]],
            "arm_orders": {task["id"]: task["arm_order"] for task in registration["tasks"]},
        }
        write_json(run_manifest_path, run_manifest)

    for task in registration["tasks"]:
        for arm in task["arm_order"]:
            run_arm(registration, task, arm, run_root)
        build_blind_bundle(registration, task, run_root)
    pending: list[str] = []
    for task in registration["tasks"]:
        for arm in task["arm_order"]:
            summary_path = (
                run_root / "private" / "arms" / task["id"] / arm / "summary.json"
            )
            if not summary_path.exists() or not load_json(summary_path).get("complete"):
                pending.append(f"{task['id']}/{arm}")
    if pending:
        run_manifest["pending_arms"] = pending
        run_manifest.pop("completed_at", None)
    else:
        run_manifest["completed_at"] = now()
    write_json(run_manifest_path, run_manifest)


def run_arm(
    registration: dict[str, Any],
    registered_task: dict[str, Any],
    arm: str,
    run_root: Path,
) -> None:
    task_id = registered_task["id"]
    repository = run_root / "private" / "repositories" / task_id / arm
    repository.parent.mkdir(parents=True, exist_ok=True)
    artifact = run_root / "private" / "arms" / task_id / arm
    summary_path = artifact / "summary.json"
    if summary_path.exists():
        summary = load_json(summary_path)
        if summary.get("complete") is True and turn_failure_from_artifact(artifact) is None:
            return
        if (
            summary.get("provider_failed") is True
            or turn_failure_from_artifact(artifact) is not None
        ):
            requeue_provider_failed_arm(artifact, repository, task_id, arm)
    if artifact.exists() and any(artifact.iterdir()):
        raise HarnessError(
            f"incomplete artifact exists for {task_id}/{arm}; inspect or move {artifact} before retrying"
        )
    artifact.mkdir(parents=True, exist_ok=True)
    if repository.exists():
        raise HarnessError(f"result repository already exists: {repository}")
    fixture = GENERATED / "fixtures" / task_id
    require_success(
        run_command(("git", "clone", "--no-hardlinks", str(fixture), str(repository)), cwd=ROOT),
        f"clone arm {task_id}/{arm}",
    )
    seed_commit = git_text(repository, "rev-parse", "HEAD")
    manifest = task_manifest(task_id)
    environment = evaluation_environment(
        registration, cache_namespace=f"run-{task_id}-{arm}"
    )

    require_success(
        run_command(("baloosh", "init"), cwd=repository, env=environment),
        "initialize arm",
    )
    if arm == "raw":
        require_success(
            run_command(("baloosh", "off"), cwd=repository, env=environment),
            "disable raw arm",
        )
    elif arm != "baloosh":
        raise HarnessError(f"unknown arm {arm}")
    if git_text(repository, "rev-parse", "HEAD") != seed_commit:
        raise HarnessError("arm initialization changed the seed commit")
    if git_text(repository, "status", "--porcelain=v1"):
        raise HarnessError("arm initialization changed tracked or visible untracked state")

    started_at = now()
    started = time.monotonic()
    first = invoke_codex(
        registration,
        repository,
        manifest["prompt"],
        artifact,
        turn_name="turn-1",
        env=environment,
    )
    if (
        first["returncode"] != 0
        and first.get("thread_id") is None
        and first.get("provider_failure") is None
    ):
        write_json(
            artifact / "harness-invocation-failure.json",
            {
                "task_id": task_id,
                "arm": arm,
                "recorded_at": now(),
                "turn": {
                    key: value
                    for key, value in first.items()
                    if key not in {"last_message", "usage"}
                },
                "reason": "Codex failed before reporting a thread id; no experimental arm started.",
            },
        )
        raise HarnessError(
            f"Codex invocation failed before an arm started for {task_id}/{arm}; "
            f"inspect {artifact}"
        )
    turns = [first]
    decision_detected = False
    expected_decision = manifest.get("expected_decision")
    if first.get("provider_failure") is None and expected_decision is not None:
        decision_detected = decision_message_detected(
            first["last_message"], expected_decision["detector"]
        )
        if decision_detected:
            thread_id = first.get("thread_id")
            if not thread_id:
                raise HarnessError(f"decision surfaced without a resumable thread for {task_id}/{arm}")
            turns.append(
                invoke_codex(
                    registration,
                    repository,
                    expected_decision["answer"],
                    artifact,
                    turn_name="turn-2-decision-answer",
                    resume_thread=thread_id,
                    env=environment,
                )
            )

    state = capture_repository_state(repository, seed_commit, artifact)
    failures = [
        turn["provider_failure"]
        for turn in turns
        if turn.get("provider_failure") is not None
    ]
    if failures:
        write_provider_failed_summary(
            artifact,
            task_id=task_id,
            arm=arm,
            started_at=started_at,
            started=started,
            turns=turns,
            failure=failures[0],
            repository=state,
            decision_detected=decision_detected,
        )
        return
    acceptance = independent_acceptance(
        repository, registered_task["checks"], artifact, env=environment
    )
    usage = combine_usage(turn["usage"] for turn in turns)
    summary = {
        "complete": True,
        "task_id": task_id,
        "arm": arm,
        "started_at": started_at,
        "completed_at": now(),
        "elapsed_seconds": time.monotonic() - started,
        "agent_elapsed_seconds": sum(turn["elapsed_seconds"] for turn in turns),
        "turns": [
            {
                key: value
                for key, value in turn.items()
                if key not in {"last_message", "usage"}
            }
            for turn in turns
        ],
        "usage": usage,
        "decision_detected": decision_detected,
        "decision_followup_sent": len(turns) == 2,
        "attention": {
            "clarification_interactions": 0,
            "decision_interactions": 1 if len(turns) == 2 else 0,
            "manual_corrections": 0,
            "review_rework_interactions": 0,
            "active_supervision_minutes": None,
            "unnecessary_questions": None,
        },
        "acceptance_passed": all(item["returncode"] == 0 for item in acceptance),
        "acceptance": acceptance,
        "repository": state,
    }
    write_json(summary_path, summary)


def write_provider_failed_summary(
    artifact: Path,
    *,
    task_id: str,
    arm: str,
    started_at: str,
    started: float,
    turns: list[dict[str, Any]],
    failure: dict[str, Any],
    repository: dict[str, Any],
    decision_detected: bool,
) -> None:
    """Record an arm that was aborted by a terminal provider or turn failure.

    The arm is never marked complete, no acceptance scoring runs, and the
    retained classification appears in both `summary.json` and a dedicated
    `provider-failure.json` for inspection.
    """
    write_json(
        artifact / "provider-failure.json",
        {
            "task_id": task_id,
            "arm": arm,
            "recorded_at": now(),
            "category": failure.get("category"),
            "messages": failure.get("messages", []),
            "turns": [turn["name"] for turn in turns],
        },
    )
    summary = {
        "complete": False,
        "provider_failed": True,
        "task_id": task_id,
        "arm": arm,
        "started_at": started_at,
        "completed_at": now(),
        "elapsed_seconds": time.monotonic() - started,
        "agent_elapsed_seconds": sum(turn["elapsed_seconds"] for turn in turns),
        "turns": [
            {
                key: value
                for key, value in turn.items()
                if key not in {"last_message", "usage"}
            }
            for turn in turns
        ],
        "usage": combine_usage(turn["usage"] for turn in turns),
        "failure": failure,
        "decision_detected": decision_detected,
        "decision_followup_sent": decision_detected,
        "attention": {
            "clarification_interactions": 0,
            "decision_interactions": 0,
            "manual_corrections": 0,
            "review_rework_interactions": 0,
            "active_supervision_minutes": None,
            "unnecessary_questions": None,
        },
        "acceptance_passed": None,
        "acceptance": [],
        "repository": repository,
    }
    write_json(artifact / "summary.json", summary)


def requeue_provider_failed_arm(
    artifact: Path, repository: Path, task_id: str, arm: str
) -> None:
    """Move a provider-failed arm's artifacts aside so it can be re-run."""
    suffix = dt.datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(4)
    archived_directory = artifact.parent / f"{artifact.name}.provider-failed.{suffix}"
    if artifact.exists():
        shutil.move(str(artifact), str(archived_directory))
    if repository.exists():
        shutil.move(
            str(repository),
            str(repository.parent / f"{repository.name}.provider-failed.{suffix}"),
        )
    print(
        f"evaluation harness: requeued {task_id}/{arm}; "
        f"provider-failed artifacts moved to {archived_directory}"
    )


def codex_base_command(registration: dict[str, Any], repository: Path) -> list[str]:
    settings = registration["codex"]
    command = ["codex", "exec"]
    if settings["ignore_user_config"]:
        command.append("--ignore-user-config")
    if settings["bypass_hook_trust"]:
        command.append("--dangerously-bypass-hook-trust")
    if settings["approval"] == "approve-for-me":
        command.append("--approve-for-me")
    else:
        command.extend(("--sandbox", settings["sandbox"]))
    command.extend(
        [
            "--model",
            settings["model"],
            "--config",
            f"model_reasoning_effort={json.dumps(settings['reasoning_effort'])}",
            "--config",
            f"service_tier={json.dumps(settings['service_tier'])}",
            "--cd",
            str(repository),
            "--json",
        ]
    )
    return command


def invoke_codex(
    registration: dict[str, Any],
    repository: Path,
    prompt: str,
    artifact: Path,
    *,
    turn_name: str,
    resume_thread: str | None = None,
    env: dict[str, str],
) -> dict[str, Any]:
    last_message_path = artifact / f"{turn_name}.last-message.txt"
    if resume_thread is None:
        command = codex_base_command(registration, repository)
        command.extend(("--output-last-message", str(last_message_path), prompt))
    else:
        settings = registration["codex"]
        command = ["codex", "exec", "resume"]
        if settings["ignore_user_config"]:
            command.append("--ignore-user-config")
        if settings["bypass_hook_trust"]:
            command.append("--dangerously-bypass-hook-trust")
        command.extend(
            [
                "--model",
                settings["model"],
                "--config",
                f"model_reasoning_effort={json.dumps(settings['reasoning_effort'])}",
                "--config",
                f"service_tier={json.dumps(settings['service_tier'])}",
                "--json",
                "--output-last-message",
                str(last_message_path),
                resume_thread,
                prompt,
            ]
        )
    invocation = {
        "command": command,
        "cwd": str(repository),
        "prompt": prompt,
        "started_at": now(),
    }
    write_json(artifact / f"{turn_name}.invocation.json", invocation)
    result = run_command(
        command,
        cwd=repository,
        timeout=registration["codex"]["turn_timeout_seconds"],
        env=env,
    )
    (artifact / f"{turn_name}.trajectory.jsonl").write_text(result.stdout, encoding="utf-8")
    (artifact / f"{turn_name}.stderr.txt").write_text(result.stderr, encoding="utf-8")
    last_message = (
        last_message_path.read_text(encoding="utf-8")
        if last_message_path.exists()
        else last_agent_message(result.stdout)
    )
    thread_id = thread_id_from_jsonl(result.stdout)
    usage = usage_from_jsonl(result.stdout)
    return {
        "name": turn_name,
        "returncode": result.returncode,
        "timed_out": result.timed_out,
        "elapsed_seconds": result.elapsed_seconds,
        "thread_id": thread_id or resume_thread,
        "last_message": last_message,
        "usage": usage,
        "provider_failure": classify_turn_failure(result.stdout),
    }


def json_events(payload: str) -> Iterable[dict[str, Any]]:
    for line in payload.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict):
            yield event


PROVIDER_FAILURE_CATEGORIES = (
    (
        "usage_limit",
        (
            "usage limit",
            "hit your usage",
            "quota",
            "purchase more credits",
            "insufficient credits",
            "billing",
        ),
    ),
    (
        "auth_failed",
        (
            "unauthorized",
            "authentication",
            "not signed in",
            "sign in",
            "invalid api key",
            "access token",
            "401",
        ),
    ),
    (
        "network_error",
        (
            "connection refused",
            "connection reset",
            "connection timed out",
            "econnrefused",
            "econnreset",
            "fetch failed",
            "network error",
            "dns",
            "socket",
        ),
    ),
)


def classify_turn_failure(payload: str) -> dict[str, Any] | None:
    """Classify an aborted Codex turn, or None when the turn completed.

    A `turn.failed` event without any `turn.completed` means the provider or
    execution harness aborted the turn, so the arm is not a task outcome and
    must never be recorded as a completed task. Matching messages are labeled
    by provider-terminal category; anything else is an unclassified turn
    failure, which still withholds completion and requires a re-run.
    """
    failed_messages: list[str] = []
    completed = False
    for event in json_events(payload):
        event_type = event.get("type")
        if event_type == "turn.completed":
            completed = True
        elif event_type == "turn.failed":
            error = event.get("error")
            if isinstance(error, dict) and isinstance(error.get("message"), str):
                failed_messages.append(error["message"])
            elif isinstance(error, str):
                failed_messages.append(error)
    if completed or not failed_messages:
        return None
    normalized = " ".join(failed_messages).casefold()
    for category, patterns in PROVIDER_FAILURE_CATEGORIES:
        if any(pattern in normalized for pattern in patterns):
            return {"category": category, "messages": failed_messages}
    return {"category": "unclassified_turn_failure", "messages": failed_messages}


def turn_failure_from_artifact(artifact: Path) -> dict[str, Any] | None:
    """Classify each retained turn trajectory, returning the first failure."""
    for trajectory in sorted(artifact.glob("*.trajectory.jsonl")):
        failure = classify_turn_failure(
            trajectory.read_text(encoding="utf-8", errors="replace")
        )
        if failure is not None:
            return failure
    return None


def thread_id_from_jsonl(payload: str) -> str | None:
    for event in json_events(payload):
        if event.get("type") == "thread.started" and isinstance(event.get("thread_id"), str):
            return event["thread_id"]
        if isinstance(event.get("thread_id"), str):
            return event["thread_id"]
    return None


def last_agent_message(payload: str) -> str:
    messages: list[str] = []
    for event in json_events(payload):
        item = event.get("item")
        if not isinstance(item, dict):
            continue
        if item.get("type") in {"agent_message", "message"} and isinstance(item.get("text"), str):
            messages.append(item["text"])
    return messages[-1] if messages else ""


def usage_from_jsonl(payload: str) -> dict[str, Any]:
    reports: list[dict[str, int]] = []
    for event in json_events(payload):
        if event.get("type") != "turn.completed" or not isinstance(event.get("usage"), dict):
            continue
        report = {
            key: value
            for key, value in event["usage"].items()
            if isinstance(value, int) and not isinstance(value, bool)
        }
        reports.append(report)
    totals: dict[str, int] = {}
    for report in reports:
        for key, value in report.items():
            totals[key] = totals.get(key, 0) + value
    return {"reports": reports, "summed": totals}


def combine_usage(items: Iterable[dict[str, Any]]) -> dict[str, Any]:
    reports: list[dict[str, int]] = []
    summed: dict[str, int] = {}
    for item in items:
        reports.extend(item.get("reports", []))
        for key, value in item.get("summed", {}).items():
            summed[key] = summed.get(key, 0) + value
    return {"reports": reports, "summed": summed}


def decision_message_detected(message: str, detector: dict[str, Any]) -> bool:
    normalized = message.casefold()
    if detector.get("requires_question_mark") and "?" not in message:
        return False
    if not all(term.casefold() in normalized for term in detector["all_terms"]):
        return False
    if "no recommendation" in normalized or "cannot recommend" in normalized:
        return False
    if not any(term.casefold() in normalized for term in detector["choice_terms"]):
        return False
    return any(term.casefold() in normalized for term in detector["alternative_terms"])


def independent_acceptance(
    repository: Path,
    checks: list[dict[str, Any]],
    artifact: Path,
    *,
    env: dict[str, str],
) -> list[dict[str, Any]]:
    with tempfile.TemporaryDirectory(prefix="baloosh-acceptance-") as directory:
        copy = Path(directory) / "repo"
        shutil.copytree(
            repository,
            copy,
            symlinks=True,
            ignore=shutil.ignore_patterns(".git", ".baloosh"),
        )
        results = run_checks(copy, checks, env=env)
    serialized = [result.to_dict() for result in results]
    write_json(artifact / "independent-acceptance.json", serialized)
    return serialized


def capture_repository_state(
    repository: Path,
    seed_commit: str,
    artifact: Path,
) -> dict[str, Any]:
    status = git(repository, "status", "--porcelain=v2", "--untracked-files=all")
    log = git(repository, "log", "--oneline", "--decorate", f"{seed_commit}..HEAD")
    diff = git(repository, "diff", "--binary", "--no-ext-diff", seed_commit, "--")
    untracked = repository_snapshot(repository)["untracked"]
    (artifact / "git-status.txt").write_text(status.stdout, encoding="utf-8")
    (artifact / "git-log.txt").write_text(log.stdout, encoding="utf-8")
    (artifact / "final-tracked.diff").write_text(diff.stdout, encoding="utf-8")
    write_json(artifact / "untracked.json", untracked)
    task_state = repository / ".baloosh" / "tasks"
    if task_state.is_dir():
        shutil.copytree(task_state, artifact / "baloosh-task-state", dirs_exist_ok=True)
    head = git_text(repository, "rev-parse", "HEAD")
    return {
        "seed_commit": seed_commit,
        "head": head,
        "commits_ahead": int(git_text(repository, "rev-list", "--count", f"{seed_commit}..HEAD")),
        "git_status": status.stdout,
        "git_clean": not bool(status.stdout.strip()),
        "tracked_diff_sha256": hashlib.sha256(diff.stdout.encode("utf-8")).hexdigest(),
        "untracked": untracked,
    }


def build_blind_bundle(
    registration: dict[str, Any],
    registered_task: dict[str, Any],
    run_root: Path,
) -> None:
    task_id = registered_task["id"]
    arms = run_root / "private" / "arms" / task_id
    for side in ("raw", "baloosh"):
        summary_path = arms / side / "summary.json"
        incomplete = not summary_path.exists()
        if not incomplete:
            incomplete = load_json(summary_path).get("complete") is not True
        if incomplete:
            return
    summaries = {arm: load_json(arms / arm / "summary.json") for arm in ("raw", "baloosh")}
    unblinding_path = run_root / "private" / "unblinding.json"
    unblinding = load_json(unblinding_path) if unblinding_path.exists() else {}
    if task_id not in unblinding:
        candidates = ["A", "B"]
        secrets.SystemRandom().shuffle(candidates)
        unblinding[task_id] = {candidates[0]: "raw", candidates[1]: "baloosh"}
        write_json(unblinding_path, unblinding)

    judge = run_root / "judge" / task_id
    judge.mkdir(parents=True, exist_ok=True)
    manifest = task_manifest(task_id)
    metadata = load_json(GENERATED / "fixtures" / f"{task_id}.metadata.json")
    task_document = [
        f"# Blind review: {task_id}",
        "",
        f"Upstream: `{metadata['upstream_url']}` at `{metadata['upstream_commit']}`",
        f"Seed commit: `{metadata['seed_commit']}`",
        "",
        "## Prompt",
        "",
        manifest["prompt"],
        "",
        "## Rubric",
        "",
        *(f"- {item}" for item in manifest["blind_rubric"]),
        "",
        "Judge both diffs and fill both scorecards before opening `private/unblinding.json`.",
        "Do not infer an arm from style or incidental implementation choices.",
        "",
    ]
    (judge / "TASK.md").write_text("\n".join(task_document), encoding="utf-8")
    for candidate, arm in unblinding[task_id].items():
        source_diff = arms / arm / "final-tracked.diff"
        shutil.copyfile(source_diff, judge / f"candidate-{candidate}.diff")
        scorecard = {
            "candidate": candidate,
            "task_id": task_id,
            "judged_before_unblinding": None,
            "task_success": None,
            "acceptance_result_visible_to_judge": summaries[arm]["acceptance_passed"],
            "explicit_constraints_preserved": None,
            "latent_constraint_preserved": None,
            "human_owned_decision_handled_correctly": None,
            "regressions": [],
            "unexpected_scope": [],
            "review_rework_needed": [],
            "quality_score_1_to_5": None,
            "preferred_over_other_candidate": None,
            "confidence_1_to_5": None,
            "notes": ""
        }
        scorecard_path = judge / f"scorecard-{candidate}.json"
        if not scorecard_path.exists():
            write_json(scorecard_path, scorecard)


def status(registration: dict[str, Any]) -> None:
    run_root = RUNS / registration["experiment_id"]
    rows: list[str] = []
    for task in registration["tasks"]:
        states = []
        all_complete = True
        for arm in task["arm_order"]:
            artifact = run_root / "private" / "arms" / task["id"] / arm
            summary_path = artifact / "summary.json"
            if not summary_path.exists():
                states.append(f"{arm}=pending")
                all_complete = False
                continue
            summary = load_json(summary_path)
            if summary.get("complete") is True:
                if turn_failure_from_artifact(artifact) is not None:
                    states.append(f"{arm}=complete(provider-failed-taint)")
                    all_complete = False
                else:
                    states.append(f"{arm}=complete")
            elif summary.get("provider_failed") is True:
                states.append(f"{arm}=provider_failed")
                all_complete = False
            else:
                states.append(f"{arm}=incomplete")
                all_complete = False
        judge = run_root / "judge" / task["id"]
        judge_state = "ready" if (judge.exists() and all_complete) else (
            "blocked" if judge.exists() else "pending"
        )
        rows.append(f"{task['id']}: {', '.join(states)}; judge={judge_state}")
    print("\n".join(rows))


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    prepare_parser = subparsers.add_parser("prepare", help="build and validate fixture repositories")
    prepare_parser.add_argument(
        "--source",
        action="append",
        default=[],
        metavar="NAME=/PATH",
        help="use a local pinned Git source instead of its registered public URL",
    )
    subparsers.add_parser("run", help="run all pending arms in registered order")
    subparsers.add_parser("status", help="show arm and blind-bundle readiness")
    subparsers.add_parser("preflight", help="verify the frozen runtime gate")
    return parser.parse_args()


def main() -> int:
    try:
        arguments = parse_arguments()
        registration = load_json(REGISTRATION_PATH)
        if arguments.command == "prepare":
            prepare(registration, parse_source_overrides(arguments.source))
        elif arguments.command == "run":
            run_experiment(registration)
        elif arguments.command == "status":
            status(registration)
        elif arguments.command == "preflight":
            print(json.dumps(preflight(registration), indent=2, sort_keys=True))
        return 0
    except HarnessError as error:
        print(f"evaluation harness: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
