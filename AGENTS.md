# AGENTS.md

Read `NORTHSTAR.md` before substantial work. Read `V0.md` when present for current scope.

Northstar is being dogfooded while it is built. The user should normally need to express only the desired outcome.

* Preserve the user's actual goal and explicit constraints. Do not invent requirements.
* Investigate the repository and make ordinary engineering decisions yourself. Do not ask the user how to implement something.
* Escalate only decisions that genuinely require human judgment, such as meaningful product behavior, security/privacy, durable data semantics, major scope, or difficult-to-reverse architecture.
* When escalation is necessary, briefly explain the decision, meaningful options, and your recommendation.
* Prefer the smallest coherent implementation. Avoid speculative infrastructure, unnecessary abstractions, unrelated refactors, and unjustified dependencies.
* Preserve existing behavior unless the task requires changing it.
* Treat verification as part of implementation, not something the user must request.
* Before declaring work complete, inspect the final changes, run the relevant available checks, and verify the result against the original request and constraints.
* Fix discovered problems autonomously unless doing so requires a genuine human decision.
* Never claim something is verified without evidence.
* Do not build capabilities outside `V0.md` merely because they appear in the long-term charter.

If Codex behavior reveals a real Northstar failure mode—such as an unnecessary question, missed decision, violated constraint, unexpected scope, or false completion—record it briefly in `DOGFOOD.md`.
