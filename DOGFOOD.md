# Dogfood Log

Real observations from building Northstar with Codex.

Use this file to capture behavior that Northstar should eventually prevent, improve, or preserve.

Do not record hypothetical problems.

---

## Entries

<!--
### YYYY-MM-DD — Short description

**Task:** What I asked Codex to do.

**Observed behavior:** What happened.

**Why it matters:** Why this affected trust, attention, or code quality.

**Northstar implication:** What capability or rule might address this, if any.
-->

### 2026-08-31 — Initialization leaked a filesystem failure

**Task:** Implement and exercise the first V0 installation slice in the Northstar repository.

**Observed behavior:** The first real initialization attempt could not create the sandbox-protected `.codex` directory, emitted a Python traceback, and left an empty `.northstar` directory behind.

**Why it matters:** A predictable permission problem became an implementation-level failure and left partial state, reducing trust in an operation intended to establish assurance.

**Northstar implication:** Initialization must translate filesystem failures into concise actionable errors and clean up directories it created when setup cannot proceed.

### 2026-08-31 — Completion handoff obscured the human action

**Task:** Complete Slice 1 and explain the resulting status and next step.

**Observed behavior:** The handoff said Codex required a one-time hook review and trust action, but did not plainly say whether the user needed to act, why the action belonged to the user, whether Northstar was currently active, or what should happen next.

**Why it matters:** The user had to interpret a technical security mechanism and reconstruct the project state, which is precisely the attention and supervision Northstar is meant to remove.

**Northstar implication:** Every handoff should clearly separate completed work, current operational state, agent-owned next work, and any human-owned action. A human action must include the reason it belongs to the human, a recommendation, and the exact minimal action required.

### 2026-08-31 — Next-task handoff omitted the actual task

**Task:** Commit the accepted Slice 1 and Slice 2 baseline and explain what should happen next.

**Observed behavior:** The handoff told the user to start a new Codex task with the next substantial implementation request, but did not identify that request as Slice 3 or provide the concrete task wording.

**Why it matters:** The user had to reconstruct the roadmap before delegating again, creating avoidable planning and supervision work.

**Northstar implication:** A handoff that requires a new task must name the exact next outcome and provide concise, ready-to-use task wording.
