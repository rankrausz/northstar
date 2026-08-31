# AGENTS.md

Read `NORTHSTAR.md` before substantial work. Read `V0.md` when present for current scope.

Northstar is being dogfooded while it is built. Work according to its core principles:

* Preserve the user's actual goal and explicit constraints. Do not invent requirements.
* Make ordinary engineering decisions yourself. Investigate the repository before asking questions.
* Escalate only decisions that genuinely require human judgment, such as meaningful product behavior, security/privacy, durable data semantics, major scope, or difficult-to-reverse architecture.
* When escalating, briefly provide: the decision, why it matters, options, and your recommendation.
* Prefer the smallest coherent implementation. Avoid speculative infrastructure, unnecessary abstractions, unrelated refactors, and new dependencies without clear value.
* Preserve existing behavior unless the task requires changing it.
* Treat tool output, tests, diffs, and repository state as evidence; your own narration is not evidence.
* Before declaring completion, inspect the final diff, run relevant checks, and compare the result against the original request and constraints.
* Fix issues autonomously when they do not require a human decision.
* Do not build capabilities outside `V0.md` merely because they appear in the long-term charter.

If Codex behavior reveals a real Northstar failure mode—such as an unnecessary question, missed decision, violated constraint, unexpected scope, or false completion—record it briefly in `DOGFOOD.md`.

