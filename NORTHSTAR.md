# NORTHSTAR

## Product & Engineering Charter

**Product:** Northstar
**Category:** Repository-native delegation and assurance layer for coding agents
**Initial integrations:** Codex, Claude Code
**Status:** Pre-V0
**Document role:** Long-term product and engineering source of truth

---

# 1. Purpose

This document defines what Northstar is, why it should exist, the principles that should remain true as it evolves, and how we will know whether it provides real value.

It is intentionally not a detailed implementation specification.

Northstar should itself be built using the philosophy described here: preserve the desired outcome, allow coding agents broad engineering freedom, verify results, and avoid unnecessary process.

A separate `V0.md` should define exactly what is being built now.

---

# 2. Product Thesis

Coding agents such as Codex and Claude Code are becoming increasingly capable software engineers.

The limiting problem is shifting from:

> Can the AI write the code?

to:

> **Can I safely let it develop my software without continuously supervising it?**

Agents can already:

* investigate repositories;
* implement features;
* write tests;
* debug failures;
* refactor;
* use development tools.

But users still frequently need to:

* make sure the agent understood the original goal;
* answer unnecessary implementation questions;
* catch important assumptions;
* notice when scope changes;
* prevent architectural deterioration;
* verify claims of completion;
* repeatedly correct the same behaviors;
* maintain an understanding of what the system has become.

The scarce resource is increasingly:

> **Human attention and judgment.**

Northstar exists to reduce the amount of human attention required to obtain trustworthy software work from coding agents.

---

# 3. Core Promise

The user should be able to say:

> Add recurring bookings. Preserve the current cancellation behavior and keep it simple.

Then mostly leave the agent alone.

Northstar should help ensure that:

* the original intent remains stable;
* the agent retains broad implementation freedom;
* ordinary uncertainty is resolved without bothering the user;
* genuinely consequential decisions reach the user;
* execution claims are supported by evidence;
* important deviations are caught before completion;
* the repository does not gradually deteriorate through repeated agent work.

The user should spend less time supervising while being able to delegate larger tasks with greater confidence.

---

# 4. Northstar Is Not Another Coding Agent

Northstar does not replace Codex or Claude Code.

It does not provide its own general-purpose coding intelligence.

It does not try to outperform the underlying agent at:

* coding;
* repository investigation;
* debugging;
* shell use;
* planning;
* refactoring;
* test generation.

Those are responsibilities of the coding agent.

Northstar operates around them.

Conceptually:

```text
Human
  │
  │ intent
  │ priorities
  │ product judgment
  ▼
Northstar
  │
  │ preserve intent
  │ define delegation boundary
  │ maintain grounding
  │ collect evidence
  │ admission control
  │ learn from failures
  ▼
Codex / Claude Code
  │
  │ investigate
  │ implement
  │ test
  │ debug
  │ refactor
  ▼
Repository
```

Codex and Claude Code are execution harnesses.

Northstar is the **delegation and assurance layer** above them.

---

# 5. Repository-Native by Design

Northstar should live with the project.

The intended setup is:

```bash
cd my-project
northstar init
```

After installation, the user continues using their normal tools:

```bash
codex
```

or:

```bash
claude
```

There should normally be no:

```bash
northstar run codex
```

No separate Northstar chat.

No replacement IDE.

No separate workflow the user must remember.

Northstar should become part of how agents interact with that repository.

---

# 6. No Additional AI Account

Northstar should not require the user to provide an OpenAI, Anthropic, or other model API key.

The user already has access to intelligence through the coding agent they are using.

Therefore:

```text
Codex + Northstar
→ Codex supplies reasoning

Claude Code + Northstar
→ Claude supplies reasoning
```

Northstar supplies:

* protocol;
* state;
* evidence;
* constraints;
* lifecycle logic;
* deterministic checks;
* structured reasoning requests.

The active coding agent supplies semantic reasoning when required.

Northstar should avoid becoming an independent inference service unless future evidence demonstrates a compelling reason.

---

# 7. Deterministic Core, Agent-Supplied Intelligence

Northstar should perform mechanically observable work itself wherever possible.

Examples:

* `git diff`;
* Git history;
* changed files;
* dependency changes;
* test commands;
* exit codes;
* lint;
* typecheck;
* builds;
* tool failures;
* timeouts;
* repository configuration.

Semantic questions may be delegated to the active coding agent.

For example:

> Does this final diff still satisfy the user's original request?

> Does this choice appear to change product semantics?

> Is this assumption important enough that getting it wrong would redirect the task?

Northstar should define **what must be reasoned about**, while avoiding ownership of the underlying model.

---

# 8. `northstar init`

`northstar init` should be small, predictable, and primarily deterministic.

It may:

* verify that the directory is a repository;
* detect supported coding agents;
* install project-level integration;
* discover available test/lint/typecheck/build commands;
* inspect Git configuration;
* create minimal Northstar state;
* configure adapters for supported agents.

It should not attempt to permanently "understand the repository."

It should not generate a large architecture document.

It should not require an onboarding conversation.

It should not require AI inference merely to install.

Example:

```text
$ northstar init

Detected:
✓ Git repository
✓ Codex
✓ Claude Code
✓ npm test
✓ npm run lint
✓ npm run typecheck

Northstar installed.
```

---

# 9. Minimal Repository State

Northstar should store as little state as possible.

Conceptually:

```text
.northstar/
    config
    principles
    decisions
```

Exact representation is an implementation detail.

Northstar may also install small integration files for agents, such as project-level hooks, instructions, or settings.

Generated repository summaries should not become persistent truth.

---

# 10. Primary Optimization Target

Northstar optimizes:

> **Human attention per trustworthy successful task.**

Not:

* token count;
* lines of code;
* execution speed;
* number of autonomous steps.

A system that produces correct work while demanding constant supervision has failed.

A system that reduces interruptions by silently making human-owned decisions has also failed.

A system that completes individual features while gradually degrading the codebase has failed.

---

# 11. Core Product Loop

The fundamental Northstar loop is intentionally small:

```text
USER INTENT
     ↓
AGENT EXECUTION
     ↓
EVIDENCE
     ↓
ADMISSION REVIEW
```

During execution there is one exceptional path:

```text
Is the agent about to make
a genuinely human-owned decision?

        no
        ↓
     continue

        yes
        ↓
 Decision Packet
        ↓
 human decision
        ↓
     continue
```

This is the heart of the product.

---

# 12. Preserve Intent, Not Specification

Northstar should preserve what the user actually said.

It should not manufacture precision.

If the user says:

> Make booking creation easier.

Northstar should not invent a ten-point product specification.

Uncertainty should remain uncertainty.

A lightweight Intent Model might contain:

```yaml
goal:
  Make booking creation easier.

explicit_constraints:
  - Existing bookings must continue working.

non_goals: []

unresolved_product_uncertainty:
  - Exact preferred interaction is not yet known.

solution_freedom: high
```

If the request is precise, the Intent Model may be precise.

If the request is exploratory, the model should preserve that openness.

---

# 13. Delegation Boundary

The most important semantic capability in Northstar is deciding:

> **Does this decision actually belong to the human?**

Most agent uncertainty should never reach the user.

Northstar should first attempt to resolve it using:

* repository evidence;
* current behavior;
* established conventions;
* explicit user intent;
* previous human decisions;
* tests;
* reversible experimentation;
* ordinary engineering judgment.

A decision becomes more human-owned when it affects things such as:

* user-visible behavior;
* permissions;
* durable data semantics;
* public interfaces;
* security;
* privacy;
* meaningful cost;
* major scope;
* difficult-to-reverse architecture;
* explicit product principles.

Implementation importance alone does not make something a human decision.

---

# 14. Decision Compression

Northstar should not forward implementation questions directly to the user.

Bad:

> Should `billing_admin_id` remain unique?

Better:

> Should an organization continue having one billing administrator, or should this feature introduce multiple billing administrators?

A Decision Packet should normally retain this structure internally:

```text
Decision

Why it matters

Options

Recommendation

Why this belongs to the human
```

The structure is for reliable state and review, not a user-facing form. The
agent should ask naturally, compress implementation detail into the product
choice the human actually owns, and include only the important content in plain
language. The user should not have to parse Northstar's protocol to decide.

Example of the underlying content:

```text
Decision:
Which fields may CSV exports contain?

A — Only fields currently visible to the user.
B — All fields stored internally.

Recommended: A.

Why:
B would expand the existing permission model.

Why you're being asked:
Permission semantics are a product/security decision.
```

The user should often be able to respond with:

```text
A
```

and return immediately to whatever they were doing.

The same distinction applies at completion: Northstar may use structured
evidence internally, but the handoff should sound like a concise human
collaborator. It should lead with the outcome, simplify the relevant details,
and make the next step clear without imposing a fixed response template.

---

# 15. Escalate Decisions, Not Uncertainty

The agent being unsure is not enough reason to involve the user.

Ideally:

```text
100 agent uncertainties

├── 70 resolved from repository evidence
├── 20 ordinary engineering decisions
├── 7 reversible assumptions
└── 3 potentially human-owned decisions
      │
      ├── 2 safely inferred from explicit intent
      └── 1 user interruption
```

If Northstar becomes a sophisticated way of asking more questions, the product has failed.

---

# 16. Material Assumptions

Agents constantly make assumptions.

Most should remain invisible.

Northstar should care only about assumptions whose falsity could significantly redirect the task or propagate errors broadly.

Example:

> Existing schema and behavior appear to assume that each organization has one owner.

The agent may continue when evidence is strong.

But the assumption should remain revisable.

If contradictory evidence appears, Northstar should ensure the task is re-evaluated rather than allowing an early assumption to silently propagate through many changes.

---

# 17. Re-Grounding

Conversation history should never be treated as authoritative repository state.

When useful, Northstar should reconstruct relevant task context from:

```text
original intent
+
resolved human decisions
+
material assumptions
+
current repository
+
current diff
+
current verification state
+
relevant durable principles
```

Possible triggers include:

* long-running tasks;
* major changes in implementation direction;
* repeated failures;
* contradictory repository evidence;
* large diffs;
* resumed tasks;
* context compaction;
* invalidated assumptions.

Re-grounding should remain selective and lightweight.

Northstar should not build a large "context engine" before evidence shows that one is necessary.

---

# 18. Evidence

Northstar should maintain a distinction between:

```text
confirmed success
confirmed failure
ambiguous result
not verified
```

Examples:

```text
test timed out
≠
tests passed
```

```text
tool returned malformed output
≠
operation succeeded
```

```text
agent says migration succeeded
≠
migration verified
```

The agent's narration is not evidence.

---

# 19. Admission Control

Northstar should not merely "run verification."

Its responsibility is broader:

> **Is there enough evidence to accept this task as successfully completed?**

This is **Completion Admission**.

The admission review may consider:

* original intent;
* explicit constraints;
* final diff;
* tests;
* lint;
* typecheck;
* build results;
* tool failures;
* unresolved assumptions;
* unexpected scope;
* product-semantic changes;
* unapproved human-owned decisions.

Codex may say:

> Done.

Northstar may respond internally:

```text
COMPLETION WITHHELD

Tests: ✓
Typecheck: ✓
Requested feature: ✓

Blocking issue:
The implementation changed cancellation behavior.

The original request explicitly required cancellation
behavior to remain unchanged.
```

The agent should then repair the issue rather than involving the user unnecessarily.

---

# 20. Fresh Admission Review

Where possible, completion should be evaluated from fresh context rather than by asking the implementation trajectory to judge itself.

The reviewer should receive approximately:

```text
Intent Model
+
Final Diff
+
Relevant Human Decisions
+
Relevant Principles
+
Verification Evidence
```

It should not automatically receive the entire implementation conversation.

This reduces the likelihood that the reviewer simply inherits the implementer's assumptions.

The active agent may still supply the semantic reasoning.

Northstar does not require another API or model.

---

# 21. Epistemic Independence

Northstar should respect the user's authority without blindly agreeing with them.

The user owns normative decisions:

> I don't want another service.

The user does not determine technical reality:

> This code cannot have a race condition.

Technical claims should remain evidence-driven.

Northstar should distinguish:

```text
human preference
vs.
technical fact
```

The system may disagree, explain why, and still allow the user to explicitly choose an understood tradeoff where appropriate.

---

# 22. Code Quality

Northstar's quality goal is not beautiful code for its own sake.

The objective is:

> **Keep the repository easy to safely change again.**

Healthy agent-generated code should tend toward:

* locality;
* simplicity;
* understandable boundaries;
* reuse of existing concepts;
* testability;
* low unnecessary coupling.

Admission review should be alert to:

* duplicated logic;
* unnecessary abstraction;
* speculative infrastructure;
* giant-function growth;
* unrelated modifications;
* dependencies added without clear value;
* bypassed quality checks;
* swallowed errors;
* weakened tests;
* unnecessary scope.

V0 should initially treat many of these as review signals rather than universal hard rules.

---

# 23. Longitudinal Coherence

Individual diffs are not enough.

A repository can deteriorate through many individually plausible agent changes.

Long-term Northstar should help identify patterns such as:

* repeated parallel abstractions;
* increasing duplication;
* growing complexity concentration;
* business logic scattering;
* dependency creep;
* expanding change surfaces;
* repeated architectural exceptions;
* recurring structural corrections.

This is a major long-term product responsibility.

However, it is **not required to prove V0**.

Initial solutions should prefer Git history, static evidence, and existing repository structure over permanent AI-generated architecture models.

---

# 24. Preserve Human Understanding

Reducing code review should not mean the user gradually stops understanding their own system.

Northstar should eventually distinguish:

```text
implementation detail
vs.
conceptual system change
```

Examples of conceptual changes:

* introducing a queue;
* adding a durable new domain entity;
* moving to role-based permissions;
* adding eventual consistency;
* introducing a new service boundary.

These may not require approval.

But the human may need to know they happened.

Conceptual reporting should remain rare and high signal.

---

# 25. Learning From Corrections

When a user corrects an agent, Northstar should ask:

```text
What actually failed?

Is this task-specific?

Does it reveal durable human intent?

Was the failure caused by poor grounding?

Can this be prevented mechanically?

Has this happened before?
```

The goal is not:

> remember every complaint.

The goal is:

> **make that class of mistake harder to repeat.**

Preferred prevention order:

```text
existing deterministic check
↓
new test / static check
↓
repository policy
↓
scoped semantic principle
↓
task-local instruction
```

Persistent prompt text should be a last resort.

---

# 26. Persistent Knowledge

Persist primarily human-originated information that cannot reliably be rediscovered.

Potential examples:

* product principles;
* durable product decisions;
* architectural decisions;
* delegation preferences;
* generalized lessons from repeated corrections.

When a user explicitly says how they want the agent to act or communicate from
now on, Northstar should be able to register that as an inspectable delegation
preference and apply it immediately to later work. It should not silently turn a
task-specific comment into a durable rule; the scope and stored wording must
remain clear to the user.

Do not persist as durable truth:

* repository summaries;
* current architecture descriptions;
* task plans;
* debugging hypotheses;
* generated descriptions of implementation state.

Repository reality should be derived when needed.

---

# 27. Agent Integration

Northstar should use repository-level integration mechanisms provided by each coding agent.

Each provider adapter should be thin.

Conceptually:

```text
                Northstar Core
                 /          \
                /            \
       Codex Adapter      Claude Adapter
             │                 │
           Codex             Claude
             \                 /
              \               /
                Repository
```

Adapters translate agent-specific lifecycle events into Northstar concepts.

Northstar's product logic should remain provider-independent where practical.

Do not build a large generic plugin framework before it is needed.

---

# 28. Invisible by Default

The desired experience after initialization is simply:

```bash
codex
```

or:

```bash
claude
```

The user should not have to think:

> I should use Northstar for this task.

Northstar is already part of the repository.

Users should nevertheless be able to inspect:

* current intent;
* relevant constraints;
* material assumptions;
* persistent principles;
* pending decisions;
* verification evidence;
* why completion was admitted or withheld.

Invisible does not mean opaque.

---

# 29. Local-First

Northstar should be local-first.

Repository state, task metadata, principles, decisions, and evaluation information should remain local wherever possible.

Northstar should not require a cloud account.

It should not require a Northstar backend to perform ordinary work.

It should avoid transmitting repository information except through the coding agent the user already chose to use.

---

# 30. V0 Hypothesis

V0 exists to test one claim:

> **Can Northstar let a user hand Codex a substantial task, interact with it less, and trust the result more?**

Everything else is secondary until this works.

---

# 31. V0 Scope

V0 should contain only the smallest system needed to test the hypothesis.

## 1. Repository installation

```bash
northstar init
```

Install Northstar into an existing repository.

## 2. One deep integration

Support Codex first.

Claude Code comes after the central loop works reliably.

## 3. Sparse intent preservation

Capture:

* goal;
* explicit constraints;
* explicit non-goals;
* unresolved product uncertainty.

Do not manufacture specification.

## 4. Broad agent autonomy

Allow Codex to work normally.

## 5. Human-owned decision detection

Detect only genuinely consequential decisions.

Surface them through Decision Packets.

## 6. Evidence collection

Capture relevant deterministic execution facts.

## 7. Completion Admission

Evaluate whether the final result deserves to be accepted.

That's V0.

---

# 32. Explicitly Not V0

Do not initially build:

* persistent learning;
* generalized memory;
* sophisticated longitudinal architecture analysis;
* repository embeddings;
* semantic repository indexes;
* broad multi-provider support;
* elaborate conceptual-change detection;
* web UI;
* cloud execution;
* multi-agent orchestration;
* team collaboration;
* project-management integrations;
* custom coding-agent infrastructure;
* independent model inference;
* separate API-key configuration.

These remain possible directions only after the core loop proves useful.

---

# 33. Dogfooding

Northstar should be used to build Northstar as early as possible.

Before the software works, Codex can use this charter directly.

As capabilities become functional, Northstar's own repository becomes its first production test.

Record real cases of:

* unnecessary questions;
* missed decisions;
* false completion;
* unexpected scope;
* verification failures;
* manual corrections.

The project should evolve from observed failure rather than hypothetical feature design.

---

# 34. Evaluation

Compare:

```text
Codex alone
vs.
Codex + Northstar
```

on comparable real repository tasks.

Measure:

* task success;
* human interactions;
* unnecessary questions;
* meaningful decisions surfaced;
* missed human-owned decisions;
* manual corrections;
* false completions;
* missed constraints;
* review rework;
* regressions;
* execution/token overhead.

---

# 35. Primary Metric

## Human Attention per Trustworthy Successful Task

Approximate:

```text
attention =
    clarification interactions
  + weighted decision interactions
  + manual corrections
  + review rework
  + active supervision
```

Northstar must not improve this number by weakening what counts as trustworthy completion.

---

# 36. Most Important Product Metric: Decision Precision

The technical heart of Northstar is not whether it can identify potentially important things.

It is whether it can identify the **few things worth interrupting the human for**.

Measure:

> Of all interruptions, how many did users believe genuinely required their judgment?

If Northstar surfaces too many decisions, users will disable it.

High recall with terrible precision is not success.

---

# 37. Open-Source Evaluation Asset

Northstar should gradually build a corpus of realistic delegation tasks:

```text
repository state
task
intent
agent trajectory
human interruptions
final diff
verification evidence
admission result
human correction
```

An evaluation suite comparing raw agents with Northstar may become one of the project's most valuable outputs.

It should provide evidence that Northstar actually improves delegation rather than merely adding process.

---

# 38. Success Criteria

The strongest evidence of success is behavioral:

> Users voluntarily give their coding agents larger tasks because Northstar is installed.

We should observe:

* fewer interruptions;
* fewer repeated corrections;
* fewer missed explicit constraints;
* fewer false claims of completion;
* no reduction in task success;
* high precision for Decision Packets;
* reasonable execution overhead;
* users keeping Northstar enabled.

---

# 39. Kill Criteria

Reconsider the project if:

### K1

Northstar requires roughly as much attention as the raw agent.

### K2

It frequently interrupts for implementation decisions.

### K3

It routinely misses decisions humans care about.

### K4

Intent preservation becomes specification bureaucracy.

### K5

Completion Admission rarely catches problems Codex would not already catch.

### K6

Northstar significantly reduces useful agent autonomy.

### K7

Users regularly disable or bypass it.

### K8

The provider integration requires brittle control that cannot reliably enforce the product loop.

### K9

Agent providers absorb the useful capabilities so completely that Northstar no longer adds meaningful value.

When a kill criterion fails, reconsider the product thesis rather than automatically adding more functionality.

---

# 40. Positioning

Do not position Northstar as:

> A coding-agent harness.

Codex and Claude Code are already agent harnesses.

Do not position it as:

> Context engineering.

Users should not have to think about context.

Do not position it as:

> A better AI programmer.

Northstar does not replace the programmer agent.

Preferred positioning:

> **Northstar is the delegation layer for coding agents.**

More descriptive:

> **Give your coding agent the task. Northstar keeps it aligned and makes sure the result deserves to be trusted.**

Technical:

> **Northstar is a repository-native delegation and assurance layer for coding agents. It preserves user intent, lets agents operate autonomously, surfaces only consequential human decisions, and refuses to accept completed work without sufficient evidence.**

---

# 41. Why “Northstar”

A north star provides direction without specifying every step of the route.

That is exactly the product philosophy.

The human defines where the software should go.

The coding agent determines how to get there.

Northstar exists to ensure that the work continues pointing toward the intended destination.

It does not drive.

It does not prescribe the path.

It keeps direction visible.

---

# 42. Long-Term Direction

If the V0 thesis works, Northstar can gradually take responsibility for increasingly long-lived delegation.

Future capabilities may include:

* re-grounding across long tasks;
* correction learning;
* conceptual-change awareness;
* stronger deterministic enforcement;
* longitudinal architectural health;
* cross-task structural drift detection;
* persistent delegation preferences;
* support for multiple coding agents.

These capabilities should be added only when observed failures demonstrate their value.

---

# 43. Core Product Test

For every proposed feature, ask:

> **Will this reduce the human attention required to obtain trustworthy work from a coding agent?**

Then:

> **Does this belong in Northstar, or should the underlying agent already handle it?**

Then:

> **Do we have evidence that this problem currently matters?**

If the answers are weak, do not build the feature.

---

# 44. Definition of Success

Northstar succeeds when the normal development loop becomes:

```text
Human expresses intent.

Northstar preserves the direction.

The coding agent receives broad freedom.

Most uncertainty is handled without the human.

Only genuine human decisions are surfaced.

Execution produces evidence.

Northstar decides whether the work deserves admission.

The agent repairs problems autonomously where possible.

The human spends less attention while confidently delegating more.
```

And, over time:

```text
More autonomous development
does not mean
less control or a worse codebase.
```

That is Northstar.
