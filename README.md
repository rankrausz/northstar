<div align="center">

<img src="assets/baloosh-logo.png" alt="Baloosh" width="132" />

# Baloosh

**The delegation and assurance layer for coding agents.**

`Codex` → `Baloosh` → `reviewed result`

[Install](#quick-start) · [How it works](#how-it-works) · [Docs](#docs)

[![CI](https://github.com/rankrausz/baloosh/actions/workflows/ci.yml/badge.svg)](https://github.com/rankrausz/baloosh/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![Dependencies: stdlib only](https://img.shields.io/badge/dependencies-stdlib%20only-brightgreen)
![Status: pre-V0](https://img.shields.io/badge/status-pre--V0-orange)

</div>

---

The coding agent still writes the code. Baloosh sits underneath it, in your
repository, and does the part the agent is bad at judging about itself: it
**preserves your original request and intent** so they survive a long session,
**surfaces only the decisions that genuinely belong to a human**, **gathers real
verification evidence** by running your configured checks, and **refuses to let
the agent declare victory** until that evidence supports the claim. It is not a
coding agent, a wrapper, a chat UI, a cloud service, or a security boundary.

## Quick start

**1. Install into a dedicated environment.** Keep the `baloosh` command isolated
so it never imports a source checkout you are editing.

```bash
python3 -m venv ~/.local/share/baloosh/venv
~/.local/share/baloosh/venv/bin/python -m pip install 'git+https://github.com/rankrausz/baloosh.git@main'
export PATH="$HOME/.local/share/baloosh/venv/bin:$PATH"
```

**2. Initialize a committed Git repository.** This is deterministic and
idempotent — it writes tracked `.baloosh/config.json`, merges three handlers into
tracked `.codex/hooks.json`, and creates ignored local storage under
`.baloosh/tasks/`. It refuses ambiguous existing Codex hook configuration rather
than overwriting it.

```bash
cd your-repo && baloosh init
```

**3. Tell Baloosh how to verify your work.** Checks are argument arrays, not
shell strings, and each needs a positive timeout.

```jsonc
// .baloosh/config.json
{
  "version": 1,
  "checks": [
    { "command": ["npm", "test"], "timeout_seconds": 300 },
    { "command": ["npm", "run", "typecheck"], "timeout_seconds": 120 }
  ]
}
```

**4. Trust the hooks once, then use Codex normally.** Codex does not silently
trust repository hooks. Start Codex, run `/hooks`, review the `UserPromptSubmit`,
`PreToolUse`, and `Stop` commands, and trust them for this repository. Verify
that `command -v baloosh` resolves to your stable install before you do.

```bash
baloosh status   # assurance mode, phase, intent, evidence, admission
baloosh off      # bypass the installed hooks without touching tracked config
baloosh on       # archive bypassed records and start fresh from the next prompt
```

## How it works

Three Codex hooks, repository-local state, no model API key.

|   | Step | What Baloosh does |
|---|------|-------------------|
| **1** | **Preserve** | On your first prompt it stores your request verbatim and starts a lightweight session. Nothing is paraphrased or summarized away. |
| **2** | **Ground** | Before the first edit, Codex must record sparse intent — goal, explicit constraints, explicit non-goals. That promotes the session to the single managed implementation task. |
| **3** | **Escalate** | Product behavior, security and privacy, durable data semantics, major scope, hard-to-reverse architecture: these pause the task for you. Ordinary engineering does not. |
| **4** | **Admit** | At Stop, Baloosh runs your configured checks, fingerprints the repository, and collects the real diff and output. Completion is admitted against that evidence, or visibly withheld. |

```
  you                     Baloosh                        Codex
  ───                     ───────                        ─────
  prompt  ───────────▶  preserve the request
                        record sparse intent   ────────▶  investigate
                                                          implement
          ◀───────────  surface a real decision            test
  answer  ───────────▶  resolve and record it   ────────▶  continue
                        run configured checks
                        collect diff + output
                        admit  ·  or withhold Stop
          ◀───────────  reviewed result
```

## Why Baloosh?

| Without Baloosh | With Baloosh |
|---|---|
| Intent drifts as the session grows longer | The original request and sparse intent are stored and replayed |
| The agent quietly decides product behavior | Genuinely human decisions pause the task and wait for you |
| "Tests should pass" | Your configured checks actually run, and their output *is* the evidence |
| Completion is a claim you have to audit | Completion is admitted against a fingerprint, or visibly withheld |

Baloosh does not drive and it does not prescribe the path. It keeps direction
visible, and it retrieves evidence rather than reassurance.

## Requirements and scope

- Python 3.11 or newer, standard library only.
- Git on `PATH`, in a repository with at least one commit.
- A Codex CLI on `PATH` with repository hook support.
- macOS or Linux. POSIX file locking means Windows is not supported.

V0 is deliberately narrow, and the product hypothesis is still being dogfooded
rather than proven. A managed implementation task needs a clean working tree, and
only one managed task and one unresolved human decision may exist at a time.
Dirty baselines, concurrent working-tree tasks, Windows, Claude Code, independent
model review, cloud state, accounts, and enforcement while hooks are disabled are
out of scope — see [`V0.md`](V0.md) for the binding boundary.

Baloosh does not proxy shell commands or attribute changes to an actor. It
fingerprints repository state when a lightweight session starts and withholds
that session's Stop if the state later differs, including when another process
made the change. Edits made and exactly reverted before Stop, changes outside the
Git working tree, work done while hooks are disabled, and external edits with no
later Codex Stop remain undetectable.

## Task state and recovery

Task records are permission-restricted JSON under `.baloosh/tasks/`, named by a
hash of the Codex session ID, with `completed/` and `bypassed/` archives beneath.
The directory is Git-ignored and never shared with a clone. Writes are atomic;
malformed or unsupported state fails visibly instead of silently resetting.

Start recovery with `baloosh status`. Stale evidence normally just needs a new
admission cycle, and missing tracked configuration is repaired by an idempotent
`baloosh init`. If local state is damaged or an assured task must be abandoned,
preserve `.baloosh/tasks/` for diagnosis, then run `baloosh off` followed by
`baloosh on` — re-enabling archives current records as bypassed and the next
prompt starts fresh. It does not claim continuity across the disabled interval.
Do not edit task JSON while hooks are active.

## Docs

| Document | Role |
|---|---|
| [`BALOOSH.md`](BALOOSH.md) | Long-term product and engineering charter: purpose, principles, direction |
| [`V0.md`](V0.md) | Binding scope for what is being built now, with its acceptance boundary and non-goals |
| [`DOGFOOD.md`](DOGFOOD.md) | Observation log of real Baloosh failures and useful catches — not a roadmap |
| [`EVALUATION.md`](EVALUATION.md) | Honest assessment of where V0 stands |
| [`AGENTS.md`](AGENTS.md) | Instructions for coding agents working in this repository |

## Contributing

No development dependencies and no editable install are required. From a
checkout, the exact test command is:

```bash
env PYTHONPATH=src python3 -m unittest discover -s tests -v
```

An editable install can be convenient in an isolated development shell, but it
must never be the `baloosh` executable this repository's own hooks invoke — the
hooks must not import the code currently being changed. When Baloosh is used to
develop itself, install the last known-good committed build before starting and
leave it untouched until the task is complete.

Issues and pull requests are welcome. Real dogfood observations are the most
useful contribution right now: if Codex behavior reveals an actual Baloosh
failure mode, record it in `DOGFOOD.md`.

## License

No license has been declared for this project yet, so default copyright applies
and reuse is not yet granted. A `LICENSE` file will be added.
