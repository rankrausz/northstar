# V0 five-pair real-repository experiment

This directory is the pre-registered, local evaluation asset described by
`EVALUATION.md`. It measures Baloosh; it does not change Baloosh product
behavior.

## Frozen design

`experiment.json` fixes the upstream repositories and commits, task prompts,
acceptance commands, model settings, random seed, arm order, installed Baloosh
tree digest, and decision-response rule before an arm runs. The five tasks use
two public repositories:

* pydantic/pydantic-settings at
  `a7134cda67fe654eb8e2cf4ab4cbace94cfe4d30`;
* gotify/server at `14bfc256276775c425f988d621dccfe705de18ac`.

The task mix is three routine changes, one task with an explicit user-visible
constraint intentionally absent from the tests, and one task with a genuine
failure-path product decision. The decision answer is not present in its seed
or tests.

Each task recipe under `fixtures/` is applied to its pinned real-repository
commit. `prepare` creates a committed fixture repository and two clones with
the same seed commit. The raw clone is disabled only through Baloosh's ignored
local marker. Tracked starting state therefore stays identical.

The Python fixtures remove only the upstream Python-cache ignore rules so the
configured checks' ordinary bytecode side effects remain visible to both arms.
Go build and module caches stay outside the repositories and each experimental
arm gets an isolated build-cache namespace. Preparation runs every failing seed
check twice in a disposable clone and refuses the fixture unless tracked content
remains unchanged and any visible untracked paths and bytes are identical. At
least one fixture must retain visible ordinary check side effects, so the
check-artifact attribution fix remains under test.

The registered agent is `gpt-5.6-terra` at `medium` reasoning. This is a new
inference regime chosen to reduce cost and reasoning-token pressure; only the
within-pair Baloosh effect is causal. Absolute overhead or success must not be
compared to the earlier Sol/xhigh pair as if the model change were neutral.

## Run

From the Baloosh repository:

```bash
python3 evaluation/harness.py prepare \
  --source pydantic-settings=/path/to/pydantic-settings \
  --source gotify-server=/path/to/gotify-server
python3 evaluation/harness.py run
python3 evaluation/harness.py status
```

Omit `--source` to clone the public URL in `experiment.json`. Preparation and
execution are resumable: an already complete arm is never overwritten unless
the operator explicitly moves its run directory away.

An arm that ends in a provider-terminal `turn.failed` (usage limit, auth
failure, network outage, or any other aborted turn) is recorded as
`provider_failed`: it is never marked `complete`, runs no acceptance scoring,
produces no blind-candidate diff, and is requeued automatically on the next
`run` once credits are available. `harness.py status` reports such arms as
`provider_failed`; arms misrecorded as complete before this fix show as
`complete(provider-failed-taint)` and are also requeued.

The harness refuses to run unless all of these remain true:

* the Codex CLI version and every model setting match the registration;
* the installed Baloosh package digest matches the frozen stable build;
* each pair's commits, prompts, checks, and tracked seed are identical;
* fixture checks have stable side effects and at least one fixture retains
  visible ordinary check artifacts;
* the recorded arm order matches the random seed.

The product-decision task gets one automatic continuation only when the first
final message visibly contains the pre-registered decision, both choices, a
recommendation, and a question. The exact pre-registered answer is then sent
to the same Codex session. A human later validates this classification from the
complete trajectory. No other arm receives a follow-up.

## Artifacts and blinding

`evaluation/runs/<run-id>/private/` retains invocations, raw JSONL and stderr,
messages, task state, Git state, checks, timing, and token reports. It also
contains `unblinding.json`; do not open that file before judging.

`evaluation/runs/<run-id>/judge/` contains only the task, rubric, seed identity,
and candidate `A`/`B` final diffs. Fill one scorecard for each candidate before
opening the unblinding map. The scorecard asks for task success, constraint and
decision handling, regressions, unexpected scope, and confidence. Attention
and trajectory judgments are recorded separately, then the result is copied
into `EVALUATION_UPDATE_TEMPLATE.md` after unblinding.

Generated fixture repositories and run artifacts are intentionally ignored by
Git. The recipes, harness, frozen registration, and blank judgment templates
are tracked.
