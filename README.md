# Northstar

Northstar is a repository-native delegation and assurance layer for Codex. It
preserves the user's request and sparse intent, keeps ordinary engineering work
with Codex, pauses for genuinely human-owned decisions, collects current
verification evidence, and gates completion on an admission review.

Northstar is not a coding agent, a Codex wrapper, a separate chat or IDE, a
cloud service, or a security boundary. It supplies protocol and deterministic
repository evidence; the active Codex model still investigates, implements,
tests, and performs the semantic review.

## V0 status

The four V0 implementation slices are present and covered by the test suite.
The product hypothesis is still being dogfooded and is not yet proven.

V0 is intentionally limited to local Codex on macOS or Linux, in a Git
repository with an initial commit. A managed implementation task needs a clean
working tree, and only one managed implementation task and one unresolved human
decision may exist at a time. Dirty baselines, concurrent working-tree tasks,
Windows, Claude Code, independent model review, cloud state, accounts, and
enforcement when hooks are disabled are out of scope. Northstar does not proxy
shell commands or attribute changes to an actor. It fingerprints repository
state when a lightweight session starts and visibly withholds that session's
Stop if the state later differs, including when another process made the
change. Edits made and exactly reverted before Stop, changes outside the Git
working tree, work performed while hooks are disabled, and external edits made
without any later Codex Stop hook remain undetectable.
The package uses only the Python standard library and requires no model API key.

## Requirements

- Python 3.11 or newer.
- Git on `PATH`, and a Git repository with at least one commit.
- A usable Codex CLI on `PATH` with repository hook support.

Northstar V0 targets macOS and Linux. Its use of POSIX file locking means
Windows is not currently supported.

## Install and upgrade

Install a committed build into a dedicated virtual environment so the
`northstar` command does not import a mutable source checkout:

```bash
python3 -m venv ~/.local/share/northstar/venv
~/.local/share/northstar/venv/bin/python -m pip install 'git+https://github.com/rankrausz/northstar.git@main'
```

Add `~/.local/share/northstar/venv/bin` to `PATH`, then confirm the command is
the installed copy:

```bash
command -v northstar
northstar --version
```

Until tagged releases exist, `main` is the latest published committed build. A
known-good commit SHA can replace `main` for a reproducible installation.
Upgrade the dedicated environment with:

```bash
~/.local/share/northstar/venv/bin/python -m pip install --upgrade --force-reinstall 'git+https://github.com/rankrausz/northstar.git@main'
```

When Northstar is used to develop itself, install the last known-good committed
build before beginning the task and leave that installed copy unchanged until
the task is complete. Do not use an editable installation for self-dogfooding:
the hooks must not import the source code currently being changed.

## Initialize a repository and trust the hooks

From an existing committed Git repository, run:

```bash
northstar init
```

Initialization is deterministic and idempotent. It creates or validates the
tracked `.northstar/config.json` and merges Northstar's three handlers into
tracked `.codex/hooks.json`; it refuses ambiguous existing Codex hook
configuration instead of overwriting it. It also creates ignored local storage
under `.northstar/tasks/`. Review and commit the tracked files.

Codex does not silently trust repository hooks. Start Codex, run `/hooks`,
review the `UserPromptSubmit`, edit `PreToolUse`, and `Stop` commands, and trust
them for the repository. This is a one-time human trust decision. The hooks
invoke the `northstar` executable on `PATH`, so verify that it resolves to the
stable installation before trusting them.

## Configure verification

Checks are configured in `.northstar/config.json` as argument arrays, not shell
strings. Every check has a positive timeout in seconds. For this repository:

```json
{
  "version": 1,
  "checks": [
    {
      "command": [
        "env",
        "PYTHONPATH=src",
        "python3",
        "-m",
        "unittest",
        "discover",
        "-s",
        "tests",
        "-v"
      ],
      "timeout_seconds": 120
    }
  ]
}
```

Paths and executables are resolved from the repository and the Codex hook
environment. Northstar runs these exact commands during completion admission;
it does not infer missing checks or treat Codex's narration as evidence. Run
`northstar status` after editing the configuration to validate and display it.

## Operate and inspect

Use Codex normally after initialization. Northstar starts a lightweight session
on the first prompt and promotes it to the single managed implementation task
when Codex records sparse intent before editing.

```bash
northstar status
northstar off
northstar on
```

`status` shows whether assurance is on, the active task and phase, preserved
prompt and intent, decision state, repository fingerprint, check evidence, any
files the configured checks generated, and admission result. `off` makes the installed hooks bypass Northstar without
changing tracked hook configuration. `on` archives all session records that
crossed the disabled interval as bypassed and starts fresh assurance from the
next Codex prompt; it does not claim continuity across the disabled interval.

## Task state and recovery

Local task records are permission-restricted JSON files under
`.northstar/tasks/`, named by a hash of the Codex session ID. Completed and
bypassed records are retained in `completed/` and `bypassed/` below that
directory. The entire directory is Git-ignored and is not shared with a clone.
Writes are atomic; malformed or unsupported state fails visibly rather than
being silently reset.

For recovery, start with `northstar status`: stale evidence normally needs a
new admission cycle, and missing tracked configuration can be repaired with an
idempotent `northstar init`. If local task state is damaged or an assured task
must be abandoned, preserve `.northstar/tasks/` for diagnosis, run `northstar
off`, then `northstar on`; re-enabling archives current records as bypassed and
the next prompt starts a fresh session. Do not edit task JSON while hooks are
active.

## Development

No development dependencies or editable install are required. From a checkout,
the exact test command is:

```bash
env PYTHONPATH=src python3 -m unittest discover -s tests -v
```

An editable install may be convenient in an isolated development shell, but it
must not be the `northstar` executable used by this repository's dogfood hooks.

## Project documents

- `NORTHSTAR.md` is the long-term product and engineering charter: purpose,
  principles, and possible direction.
- `V0.md` is the binding scope for the implementation being built now,
  including its acceptance boundary and explicit non-goals.
- `DOGFOOD.md` is an observation log for real Northstar failures and useful
  catches. It is not a roadmap, generated state, or a source of hypothetical
  requirements.
