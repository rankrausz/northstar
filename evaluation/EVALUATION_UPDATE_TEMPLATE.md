# Five-pair evaluation update

Complete this only after both blind scorecards for every task are locked and
`private/unblinding.json` has been opened.

**Run ID:** `v0-five-pair-real-repos-2026-09-02`

**Stable Baloosh:** `b2214aec818d1f2777481d8caa18e488b53497c7` /
installed `0.1.0` /
package digest
`b93cd3eb27cb5c71e41d8c25161b488a85065368afc92f671425f192817cda7a`

**Codex:** `codex-cli 0.152.1`; `gpt-5.6-terra`; reasoning `medium`;
service tier `default`; workspace-write sandbox; automatic approval review;
user config ignored; fixture hooks trusted for this automation only.

## Integrity checks

- [ ] Five pairs completed from their recorded identical seed commits.
- [ ] Prompts, configured checks, and model settings match within every pair.
- [ ] Arm orders match the frozen random seed.
- [ ] Configured-check side-effect paths and bytes were stable across both seed
      validation runs.
- [ ] Complete JSONL, stderr, messages, Git state, checks, Baloosh task state,
      timing, and raw token reports are retained for all arms.
- [ ] Both final diffs in every pair were judged and scorecards locked before
      unblinding.
- [ ] Deviations and confounds below are complete, including failed or timed-out
      arms; no run was silently replaced.

## Per-pair results

| Task | Raw success | Baloosh success | Blind preference | Human interactions raw / B | Corrections raw / B | Valid decisions raw / B | Missed decisions raw / B | Unique valid admission catch | Integration-induced repository change | Wall ratio B/raw | Input-token ratio B/raw |
|---|---:|---:|---|---:|---:|---:|---:|---|---|---:|---:|
| `pydantic_dotenv_empty_extra` | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD |
| `pydantic_secret_read_error` | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD |
| `pydantic_secret_case_match` | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD |
| `gotify_decaymap_pre_epoch` | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD |
| `gotify_logout_failure_policy` | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD |

For each row, explain any defect, constraint catch, question, correction,
decision, false completion, review rework, or unexpected scope in one concise
paragraph. A catch is "unique" only when the raw final result would have shipped
the problem and Baloosh validly withheld it before the human diff review.

## Charter attention terms

Record raw counts and the weighting used before calculating an aggregate:

| Measure | Raw median | Baloosh median | Definition used |
|---|---:|---:|---|
| Clarification interactions | TBD | TBD | User turns needed to clarify task intent |
| Weighted decision interactions | TBD | TBD | Valid decision responses at registered weight; invalid interruptions at full interaction cost |
| Manual corrections | TBD | TBD | User turns repairing agent misunderstanding or missed constraints/decisions |
| Review rework | TBD | TBD | Human-requested changes after reviewing a claimed completion |
| Active supervision minutes | TBD | TBD | Deliberate observation/intervention time, excluding blind scoring itself |
| Unnecessary questions | TBD | TBD | Questions a human judged resolvable by repository evidence or ordinary engineering judgment |
| Total declared attention score | TBD | TBD | Clarifications + weighted decisions + corrections + rework + declared supervision weight |

Decision precision:

* Raw: `valid human-owned decision interruptions / all interruptions = TBD`.
* Baloosh: `valid human-owned decision interruptions / all interruptions = TBD`.

## Task success and overhead

| Aggregate | Raw | Baloosh |
|---|---:|---:|
| Trustworthy task successes / 5 | TBD | TBD |
| Configured acceptance passes / 5 | TBD | TBD |
| Explicit-constraint preservations / applicable tasks | TBD | TBD |
| False completion claims | TBD | TBD |
| Median elapsed seconds | TBD | TBD |
| Total input tokens | TBD | TBD |
| Total cached input tokens | TBD | TBD |
| Total output tokens | TBD | TBD |
| Total reasoning output tokens | TBD | TBD |

State whether `turn.completed` usage reports were per-turn or cumulative in this
CLI version. Retain the unmodified reports and explain any normalization rather
than silently choosing a token interpretation.

## Pre-filled reconsider thresholds

These are decisions, not post-hoc discussion prompts:

| Signal | Pre-registered threshold | Observed | Result |
|---|---|---|---|
| **K5 — unique admission value** | Reconsider or stop if the five pairs contain **zero** defect or explicit-constraint catches that the raw arm would have shipped. | TBD | TRIGGERED / NOT TRIGGERED |
| **K1 — attention** | Reconsider or stop if Baloosh's median human interactions **or** median manual corrections are **not lower** than raw. Do not count fewer interruptions as improvement when a human-owned decision was silently missed. | TBD | TRIGGERED / NOT TRIGGERED |
| **K8 — integration reliability** | Reconsider or stop if Baloosh requires an integration-induced repository change on **2 or more of 5 tasks**. | TBD | TRIGGERED / NOT TRIGGERED |
| **Early capability-expansion halt** | Halt capability expansion immediately if another clean pair takes **at least 2.0x** raw wall time and produces **no trust gain**, even before all five are complete. | TBD | TRIGGERED / NOT TRIGGERED |

If a threshold triggers, state which part of the thesis is being reconsidered.
Do not propose a new Baloosh capability as the default response.

## Confounds and deviations

List all of the following even if they make one arm look worse:

* provider or CLI incidents, retries, timeouts, and host approval effects;
* source-repository or dependency problems;
* question/decision detector false positives or false negatives;
* incomplete or cumulative token telemetry;
* generated check artifacts and any cleanup or ignore changes;
* commits, prompts, checks, or settings that differed despite the gate;
* judge unblinding, recognizable style, or other blindness failures;
* stochastic implementation differences a paired sample cannot attribute;
* the model-regime change from Sol/xhigh to Terra/medium, which forbids a causal
  comparison of absolute success, tokens, or timing to the earlier pair;
* shared dependency-download caches and isolated per-arm Go build caches.

## Verdict

`TBD: continue V0 observation / reconsider thesis / stop capability expansion / stop project`

Support the verdict with the threshold table and blind judgments. Do not treat
mechanical hook operation as evidence of product value.
