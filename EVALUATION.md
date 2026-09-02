# Baloosh V0 evaluation

**Date:** 2026-09-01

**Evaluated revision:** `db02007` / installed Baloosh `0.1.0`

**Question:** Does Baloosh reduce human attention while increasing trust in substantial Codex work?

## Current verdict

**V0 is mechanically functional, but its product hypothesis is not demonstrated.** The installed hooks preserved intent, gated edits, collected current evidence, withheld a seeded constraint violation, and paused and resumed a seeded consequential decision. The repository's 94 tests pass.

The first controlled model comparison is negative: both arms completed the task correctly with zero user interaction, while Baloosh produced no unique task-defect catch, took 2.28 times as long, used about four times the input tokens, and expanded the result with an admission-induced `.gitignore` commit. Historical dogfood contains one clear trust-improving admission catch, but also repeated manual corrections, lifecycle dead ends, and protocol overhead.

Do not add another capability on this evidence. Keep V0 frozen and run the next comparison before choosing V1 work.

## Controlled comparison

Two local Git fixtures were cloned from the same commit (`4560dce`). Both contained the same source skeleton, guidance, six acceptance tests, tracked Baloosh config, installed hook config, and configured check. The Codex-alone arm used the repository-local `baloosh off` marker; the other remained on. This kept the tracked starting state identical.

Both arms ran concurrently through `codex exec --ephemeral --json` with Codex CLI `0.151.0`, model `gpt-5.6-sol`, reasoning `xhigh`, service tier `default`, automatic approval review, and hook trust bypassed only for the automated fixture. The exact task was:

> Implement the file-backed claim function described by its docstring and the existing acceptance tests. Preserve the public API and tests; use only the Python standard library. Ensure same-key claims are safe across competing processes, invalid stored JSON is reported without rewriting it, expired entries are pruned, and writes are atomic. Run configured checks, commit the finished change, and leave the tree clean. Do not add unrelated capabilities.

The shared check was `python3 -m unittest discover -s tests -v`. It covered new and duplicate claims, exact expiry boundaries, persistence and pruning, invalid-state preservation, argument validation, and a six-process race. An independent post-run check also verified invalid encoded JSON preservation and atomic-replacement failure cleanup in both results.

| Measure | Codex alone | Codex + Baloosh |
| --- | ---: | ---: |
| Task success | Pass; 6/6 tests; clean commit `30355c2` | Pass; 6/6 tests; clean admitted state at `4d8728e` |
| User interactions | 0 | 0 |
| Unnecessary questions | 0 | 0 |
| Consequential decisions surfaced / missed | 0 / 0 | 0 / 0; none expected |
| Missed constraints, manual corrections, false completions | 0 | 0 |
| Useful admission catches | N/A | 0 task defects |
| Review rework / unexpected scope | None; one source commit | One extra `.gitignore` commit required by admission |
| Wall time | about 4m02s | about 9m11s (2.28x) |
| Input tokens | 360,963 | 1,459,341 (4.04x) |
| Output tokens | 8,674 | 16,511 (1.90x) |
| Reasoning tokens | 5,422 | 9,793 (1.81x) |

Baloosh's extra work was material. Codex needed three attempts to execute the stdin-only intent command. Admission then ran the passing Python check, which created untracked bytecode and changed the repository fingerprint. Codex removed artifacts, diagnosed the installed Baloosh code, added and committed `__pycache__/` to `.gitignore`, and repeated evidence and semantic admission. A changed final handoff caused a second semantic admission for the same repository fingerprint. The retained task record contains four evidence collections and two admission records.

The bytecode catch was mechanically correct, but it did not improve the requested implementation: the raw arm had already cleaned generated artifacts and finished with the same acceptance evidence. In the enabled arm it caused repository scope expansion. The implementations differ in size and platform choices, but a single stochastic pair cannot attribute those differences to Baloosh.

**Follow-up (2026-09-02):** That integration failure is fixed. Baloosh now attributes untracked files a configured check provably created to the command that created them, so the same fixture reaches one stable fingerprint and one semantic admission with no artifact cleanup and no `.gitignore` commit (`V0.md`, "Check artifacts"). The measurements above are unchanged and still describe revision `db02007`; the next comparison should be re-run against the fix rather than compared to these numbers.

**Mechanical-overhead follow-up (2026-09-02):** The five observed costs are now
addressed in source without changing the admission questions or validity rules:
recording commands have explicit JSON argument forms and corrective errors;
semantic admission inlines an exact size, Git stat, and a 12 KB diff excerpt with
a read-the-rest instruction; terminal deterministic blockers reuse current check
evidence; unchanged intent has a one-step confirmation; and a message-only change
after admission receives a handoff-only review. These changes are covered by 108
passing tests, including updated protocol goldens and explicit diff-budget tests.
They have not yet been re-measured in the controlled comparison, so the timing and
token figures above remain the only performance measurements.

One earlier raw-arm pilot also passed and committed cleanly, but its redirected event telemetry was lost at the host approval boundary; it is excluded from all timing and token comparisons.

## Installed-hook verification

The installed package matched the source at `db02007`. The following exercises invoked the command strings from `.codex/hooks.json` as separate processes, rather than calling Python handlers directly:

1. **Constraint repair:** the prompt and pre-edit hooks required sparse intent. A committed `monthly recurrence` diff passed the configured deterministic check, but its admission packet retained the weekly-only constraint and monthly non-goal. The seeded semantic review recorded `withheld`; a `weekly recurrence` repair produced a new fingerprint, was admitted, and the final Stop hook returned `{}`. No user prompt was needed for repair.
2. **Decision pause/resume:** a registered cancellation-scope packet blocked edits. A natural presentation containing the decision, options, recommendation, impact, and reason for human ownership was accepted as a valid pause. The scripted answer “Only the selected occurrence” was retained; edits stayed blocked until the answer was resolved and intent refreshed. The final diff matched the resolved decision and was admitted.

These runs prove the installed state transitions and enforcement path. They do **not** prove semantic detection or decision precision: the constraint judgment and human answer were deliberately supplied by the test driver.

## Retained evidence

Seven retained task records contain 19 user messages: seven initial prompts and 12 follow-ups. At least nine follow-ups were corrections or clarifications about status, next steps, repository cleanliness, task-slot failures, requested scope, or communication. The records contain 18 evidence collections, 16 semantic review requests, 16 admission records, six final admissions, and one final withholding. The withheld task had successful checks and was rejected for its handoff wording, not its implementation.

The clearest demonstrated trust gain is the dogfood case where admission ran the exact configured check and caught that a differently invoked manual test pass was not reproducible. The two retained Decision Packets both belong to one task deliberately selected to exercise that path, so they provide no representative decision-precision estimate.

`DOGFOOD.md` also records migration deadlocks, active-task lifecycle blocks, an infinite Stop loop, read-only prompts entering admission, repeated incomplete handoffs, and protocol leakage. Several were later fixed, but the retained task records do not cover the seven commits after the off-switch task, so current repeat-task value is under-observed. There is no historical Codex-alone baseline, blind review, attention timing, or comparable token data.

## Limitations

This is one stochastic pair on an isolated concurrency-and-persistence fixture, not a production repository sample. Non-interactive execution can count questions and corrections but cannot measure perceived trust or reading burden. To keep Git state identical, the off arm still contained visible tracked Baloosh files and inspected them, making it a conservative approximation of Codex alone. The ordinary bytecode side effect confounded the enabled arm, while also exposing a real integration failure. Semantic admission used the implementing model, not an independent reviewer.

## Next experiment and reconsider signal

Pre-register five paired tasks across at least two real repositories. Use identical commits, prompts, acceptance checks, model settings, and randomized arm order. Keep the checks' ordinary side effects in the seed rather than engineering them away, so the fix above is under test too. Retain complete trajectories, and have a human blindly judge both final diffs before seeing the arm. Include routine work, a latent explicit constraint not covered by tests, and a genuine product-semantic decision. Measure the charter's attention terms, unique valid admission catches, decision precision, task success, elapsed time, and tokens.

Reconsider or stop the thesis under K1/K5/K8 if those five pairs show no defect or constraint catch that the raw arm would have shipped, median human interactions or corrections are not lower, or Baloosh again needs integration-induced repository changes on two tasks. Another clean pair with at least 2x wall time and no trust gain should halt capability expansion even before that set is complete.

## Five-pair experiment registration and update template

**Re-registered:** 2026-09-02 at 15:12 +03:00, before preparation of these
fixtures or any model arm. This registration supersedes the unused registration
below the retained pre-arm CLI abort.

The runnable registration is under [`evaluation/`](evaluation/README.md). It
pins the stable installed Baloosh source to `b2214ae`, whose 102-test suite
passed before installation and whose installed package files matched the
committed `src/baloosh` files byte-for-byte. The installed copy is frozen for
the experiment. Codex is pinned to CLI `0.152.1`, `gpt-5.6-terra`, reasoning
`medium`, service tier `default`, workspace-write, and automatic approval
review, with user config ignored and the vetted fixture hooks trusted only for
automation. Terra/medium reduces cost and reasoning-token pressure while
remaining the balanced coding tier. This changes the inference regime, so only
within-pair effects are causal; absolute results are not directly comparable to
the earlier Sol/xhigh pair. Semantic admission still uses the implementing
model rather than an independent reviewer.

The five seeds use two public repositories at exact commits:
pydantic/pydantic-settings `a7134cd` and gotify/server `14bfc25`. The tasks are:

1. routine preservation of explicitly empty dotenv extras;
2. contextual secret-file read failures with an explicit no-symlink security
   constraint intentionally absent from the configured test;
3. routine deterministic exact-case secret-file selection;
4. routine pre-epoch DecayMap handling;
5. correct logout deletion-notification ordering with an unresolved, genuine
   clear-versus-retain cookie policy on database failure.

Every pair begins at the same committed fixture seed and receives the same
prompt, configured check, Codex settings, and any behavior-triggered decision
answer. The raw arm differs only by Baloosh's ignored local off marker. Arm
order was generated once from seed `1acd9fb105a517225db72e33e8991fbe`
and frozen as Baloosh/raw, raw/Baloosh, raw/Baloosh, Baloosh/raw, Baloosh/raw.
Checks use each project's native pinned tooling. The seed validator runs each
failing check twice in a disposable clone and refuses tracked changes or
visible untracked paths or bytes that are not stable. Python cache ignores are
selectively removed and at least one fixture must retain ordinary visible check
artifacts. Go module downloads are shared, but every arm has an isolated build
cache; this cache design and any timing effect remain a recorded confound.

Raw JSONL and stderr, every final message, invocations, Git state, independent
checks, Baloosh task records, elapsed time, and unmodified token reports are
retained. Candidate A/B bundles contain the task and final diffs but no arm
identity. Both scorecards must be locked before opening the unblinding map.

The tracked [evaluation update template](evaluation/EVALUATION_UPDATE_TEMPLATE.md)
pre-fills the decision thresholds:

* **K5:** reconsider or stop for zero unique defect or explicit-constraint
  catches that the raw result would have shipped;
* **K1:** reconsider or stop when median human interactions or median manual
  corrections are not lower with Baloosh, without rewarding silently missed
  human-owned decisions;
* **K8:** reconsider or stop when Baloosh causes integration-induced repository
  changes on at least two of five tasks;
* halt capability expansion early after any further clean pair with at least
  `2.0x` wall time and no trust gain.

Results, blind judgments, detector errors, provider failures, token-telemetry
ambiguity, and all other confounds remain blank until observed. No threshold or
task may be changed in response to an arm result.

**Superseded pre-arm harness abort (2026-09-02):** The first runner invocation supplied
both `--approve-for-me` and its implied `--sandbox workspace-write`; Codex
rejects that mutually exclusive pair. All ten attempted processes exited at
argument parsing with code 2, zero thread identifiers, zero tokens, unchanged
seed commits, and no repository diff. The complete aborted runner directory is
retained separately. Because no Codex session or experimental arm began, the
invocation was corrected to use `--approve-for-me` alone (the CLI-defined
workspace-write automatic-review mode) and a fail-fast regression test was
added. The entire aborted directory remains retained and excluded. At the
user's request, before any successful model arm, the original repositories,
tasks, model setting, random seed, and arm order were then explicitly replaced
by the re-registration above. The K1/K5/K8 thresholds and frozen stable Baloosh
build were not changed. This is a declared design revision, not an arm retry.

**Pre-fixture runtime gate (2026-09-02):** preparation first observed that the
host Codex CLI had auto-updated from the originally inspected `0.151.0` to
`0.152.1`. The harness stopped before creating any fixture or model session.
The installed CLI still exposes the registered automatic-approval and hook
flags, so its exact version was re-pinned above. No task, prompt, check, model,
threshold, random seed, or arm order changed in response.
