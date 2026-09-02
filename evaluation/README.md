# V0 five-pair experiment

This directory is the pre-registered, local evaluation asset described by
`EVALUATION.md`. It measures Baloosh; it does not change Baloosh product
behavior.

## Frozen design

`experiment.json` fixes the upstream repositories and commits, task prompts,
acceptance commands, model settings, random seed, arm order, installed Baloosh
tree digest, and decision-response rule before an arm runs. The five tasks use
two public repositories:

* Snap2LaTeX at `d760b6141a89a68b78837d717b2a1ce2ca577fc8`;
* macos-gemini-overlay at
  `e4f61374e40b134e5dbf1df96d2975c98ee61daf`.

The task mix is three routine changes, one task with an explicit user-visible
constraint intentionally absent from the tests, and one task with a genuine
failure-path product decision. The decision answer is not present in its seed
or tests.

Each task recipe under `fixtures/` is applied to its pinned real-repository
commit. `prepare` creates a committed fixture repository and two clones with
the same seed commit. The raw clone is disabled only through Baloosh's ignored
local marker. Tracked starting state therefore stays identical.

The upstream projects normally ignore Python caches. The fixture seed removes
only those cache ignore rules. The configured `unittest` checks consequently
retain their ordinary, deterministic side effects instead of suppressing
bytecode. Preparation runs each check twice in a disposable clone, records the
side-effect paths, and refuses a fixture whose second run changes the path set
or bytes. This tests Baloosh's check-artifact attribution without dirtying the
committed seed.

## Run

From the Baloosh repository:

```bash
python3 evaluation/harness.py prepare \
  --source snap2latex=/path/to/Snap2LaTeX \
  --source macos-gemini-overlay=/path/to/macos-gemini-overlay
python3 evaluation/harness.py run
python3 evaluation/harness.py status
```

Omit `--source` to clone the public URL in `experiment.json`. Preparation and
execution are resumable: an already complete arm is never overwritten unless
the operator explicitly moves its run directory away.

The harness refuses to run unless all of these remain true:

* the Codex CLI version and every model setting match the registration;
* the installed Baloosh package digest matches the frozen stable build;
* each pair's commits, prompts, checks, and tracked seed are identical;
* fixture checks have stable, retained side effects;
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
