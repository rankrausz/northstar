# Dogfood Log

Real observations from building Baloosh with Codex.

Use this file to capture behavior that Baloosh should eventually prevent, improve, or preserve.

Do not record hypothetical problems.

---

## Entries

<!--
### YYYY-MM-DD — Short description

**Task:** What I asked Codex to do.

**Observed behavior:** What happened.

**Why it matters:** Why this affected trust, attention, or code quality.

**Baloosh implication:** What capability or rule might address this, if any.
-->

### 2026-09-02 — Shell edits escaped the lightweight completion boundary

**Task:** Close the admission bypass for implementation work performed through
shell commands before a session records sparse intent.

**Observed behavior:** The edit hook matched only Codex's normal Edit and Write
tools, while Stop allowed every lightweight session through unconditionally. A
session could therefore change repository files through Bash and claim
completion without promotion, evidence collection, or admission.

**Why it matters:** An implementation-shaped result could bypass Baloosh's
core completion promise while appearing to finish normally.

**Baloosh implication:** A lightweight session needs a deterministic starting
repository fingerprint, and Stop must visibly withhold the result if that state
changes without promotion. Read-only sessions whose repository state is
unchanged must remain outside the admission lifecycle.

### 2026-09-02 — Early hook failures bypassed the Stop-loop terminator

**Task:** Close the fail-closed reliability gap for persistent Stop-hook failures.

**Observed behavior:** A corrupted task record or a session record archived after
re-enabling Baloosh failed before the task-backed repeated-blocker state could
load. Every recursive Stop therefore returned another block. Unexpected exception
types also escaped the hook command as tracebacks without hook JSON.

**Why it matters:** Baloosh could trap Codex in the same unbounded loop the
terminal-withholding path was intended to prevent, while its outer failure boundary
did not reliably preserve the hook protocol.

**Baloosh implication:** Stop-failure repetition must be tracked outside the task
record, and the hook CLI boundary must turn every ordinary exception into truthful
JSON with a visibly failed terminal escape.

### 2026-09-01 — Installed intent command required trial and error

**Task:** Run the same isolated implementation task with Baloosh enabled through the installed Codex hooks.

**Observed behavior:** The prompt hook told Codex to send JSON to the intent command, but Codex first supplied the JSON as a positional argument, received an argument error, opened command help, and then retried the stdin-only command interactively. It recovered without user input, but needed three command attempts before the first edit.

**Why it matters:** A mandatory protocol step added time, tokens, and failure surface before useful work without improving the task result.

**Baloosh implication:** Installed protocol instructions must be reliably executable by Codex as presented; direct handler and CLI tests are not sufficient evidence that the agent can perform the exchange efficiently.

### 2026-09-01 — Admission expanded a correct task to stabilize its own check

**Task:** Compare Codex alone with Codex plus Baloosh on identical file-backed idempotency-store fixtures.

**Observed behavior:** Both arms implemented the requested function and passed the six-test suite. In the enabled arm, Baloosh's admission-time Python check created untracked bytecode, invalidated its own repository fingerprint, and withheld completion. Codex then inspected the installed Baloosh implementation and added a separate `.gitignore` commit so admission could succeed; the raw arm had already finished cleanly without that repository change.

**Why it matters:** Assurance added more than five minutes, roughly quadrupled input tokens, and expanded the diff without catching a defect in the requested work.

**Baloosh implication:** Evaluation must include checks with ordinary side effects and count integration-induced cleanup as overhead or unexpected scope, not as product value.

### 2026-09-01 — Internal protocol leaked into the conversation

**Task:** Use Baloosh while building Baloosh through the Codex desktop app.

**Observed behavior:** Codex activity exposed raw hook command and environment
details, decision pauses read like rigid forms, and completion messages were
forced into three labeled lines. The user wanted the same important content in
shorter, simpler, natural language and wanted future communication preferences
to carry forward.

**Why it matters:** Baloosh's assurance machinery added visual clutter and
made the agent feel more procedural, increasing the attention needed to follow
work that was supposed to feel easier to delegate.

**Baloosh implication:** Keep machine structure internal. Give hook activity
human-readable labels, present decisions and completion handoffs naturally, and
treat durable delegation and communication preferences as a concrete future
learning requirement rather than inferring or implementing them ad hoc in V0.

### 2026-08-31 — Initialization leaked a filesystem failure

**Task:** Implement and exercise the first V0 installation slice in the Baloosh repository.

**Observed behavior:** The first real initialization attempt could not create the sandbox-protected `.codex` directory, emitted a Python traceback, and left an empty `.baloosh` directory behind.

**Why it matters:** A predictable permission problem became an implementation-level failure and left partial state, reducing trust in an operation intended to establish assurance.

**Baloosh implication:** Initialization must translate filesystem failures into concise actionable errors and clean up directories it created when setup cannot proceed.

### 2026-08-31 — Completion handoff obscured the human action

**Task:** Complete Slice 1 and explain the resulting status and next step.

**Observed behavior:** The handoff said Codex required a one-time hook review and trust action, but did not plainly say whether the user needed to act, why the action belonged to the user, whether Baloosh was currently active, or what should happen next.

**Why it matters:** The user had to interpret a technical security mechanism and reconstruct the project state, which is precisely the attention and supervision Baloosh is meant to remove.

**Baloosh implication:** Every handoff should clearly separate completed work, current operational state, agent-owned next work, and any human-owned action. A human action must include the reason it belongs to the human, a recommendation, and the exact minimal action required.

### 2026-08-31 — Next-task handoff omitted the actual task

**Task:** Commit the accepted Slice 1 and Slice 2 baseline and explain what should happen next.

**Observed behavior:** The handoff told the user to start a new Codex task with the next substantial implementation request, but did not identify that request as Slice 3 or provide the concrete task wording.

**Why it matters:** The user had to reconstruct the roadmap before delegating again, creating avoidable planning and supervision work.

**Baloosh implication:** A handoff that requires a new task must name the exact next outcome and provide concise, ready-to-use task wording.

### 2026-08-31 — State upgrade blocked its own migration edit

**Task:** Implement V0 Slice 3 on top of the live Slice 2-managed task.

**Observed behavior:** Updating the task schema version before adding the legacy-state parser made the active Slice 2 task record unreadable. The pre-edit hook then blocked the very patch that would have completed the migration path.

**Why it matters:** A routine Baloosh upgrade temporarily deadlocked managed development and required a recovery edit outside the normal hooked patch path.

**Baloosh implication:** State-format upgrades must land compatibility reads before activating a new write version, and upgrade tests must begin from the prior live task format.

### 2026-08-31 — Admission caught a non-runnable configured check

**Task:** Complete V0 Slice 3 through Baloosh's first live evidence-backed admission.

**Observed behavior:** The test suite passed when run manually with `PYTHONPATH=src`, but the initially configured admission command omitted that environment and failed to import the package. The Stop hook reported a confirmed failure and continued the task instead of allowing completion.

**Why it matters:** A narrated successful test run did not prove that the repository's configured completion evidence actually worked from the hook environment.

**Baloosh implication:** Admission-time execution against the exact configured command catches evidence gaps that agent narration and differently invoked manual checks can miss.

### 2026-08-31 — Completed handoff left the next task blocked

**Task:** Finish V0 Slice 3 and provide the concrete next task.

**Observed behavior:** Codex reported Slice 3 as complete and told the user to start Slice 4 while the Slice 3 changes were still uncommitted. Baloosh correctly refused to start the next managed task because the working tree was dirty.

**Why it matters:** The handoff shifted repository cleanup back to the user and recommended an action that could not succeed, adding exactly the supervision Baloosh is intended to remove.

**Baloosh implication:** Before recommending a new managed task, Codex must verify that the repository satisfies Baloosh's start conditions and finish the current repository handoff or clearly identify the remaining human-owned action.

### 2026-08-31 — Admitted task record permanently occupied the active slot

**Task:** Start V0 Slice 4 after committing and admitting Slice 3, including after archiving an earlier failed Slice 4 Codex task.

**Observed behavior:** The new session was blocked because Slice 3's admitted JSON record remained in the active task directory. Archiving the Codex UI task did not alter Baloosh's repository-local state, and Baloosh had no completed-task retirement transition.

**Why it matters:** Even after the repository was clean and completion was admitted, the user still could not perform the recommended next step without understanding and manually repairing Baloosh's internal state.

**Baloosh implication:** On a prompt from a new session, Baloosh should preserve and retire a prior task automatically only when its admission is current and the working tree is clean; stale, withheld, or dirty tasks must continue to block.

### 2026-08-31 — Known migration ordering failure recurred

**Task:** Implement V0 Slice 4 on top of the live Slice 3-managed task.

**Observed behavior:** The task schema constant was raised before the version-2 compatibility read was complete. The active version-2 record immediately became unreadable, so the pre-edit hook blocked the compatibility patch and required a minimal recovery edit outside the normal edit tool.

**Why it matters:** A documented dogfood failure repeated during the very next schema upgrade, showing that the lesson had not yet become an effective implementation guardrail.

**Baloosh implication:** Schema changes must be sequenced explicitly: land and exercise backward-compatible reads first, then activate the new write version. A future observed need may justify automating this check, but V0 should not add speculative migration infrastructure.

### 2026-08-31 — Slice 4 handoff omitted operational status again

**Task:** Implement V0 Slice 4 and report completion clearly.

**Observed behavior:** The completion message listed implementation details and verification, but did not plainly state that the worktree was dirty, that admission had not been recorded, or what concrete step should happen next. The user had to request a simpler status handoff.

**Why it matters:** The implementation may be correct, but the user still had to inspect and reconstruct whether the task was actually ready to hand off, repeating an already observed supervision failure.

**Baloosh implication:** A completion handoff should lead with a compact operational state: implemented or not, verification result, admission state, worktree cleanliness, and the exact next action. If that action belongs to the user, say why; otherwise the agent should perform it.

### 2026-08-31 — Completion contract delegated unfinished work to the user

**Task:** Require a simple completion handoff that summarizes the outcome and recommends the next step.

**Observed behavior:** The resulting handoff recommended that the user manually review and commit the changes, even though those checks and repository operations remained ordinary agent-owned work.

**Why it matters:** The response satisfied the requested format while still shifting supervision and completion work back to the user.

**Baloosh implication:** Completion must require a clean committed repository state, and the recommended next step must follow the completed task rather than delegate checks, review, or committing that the agent can perform.

### 2026-08-31 — Unwritable Git metadata caused an infinite stop loop

**Task:** Guarantee compatibility with historical task-state versions using frozen fixtures and complete the required committed handoff.

**Observed behavior:** The sandbox allowed worktree edits but denied writes to `.git`, so Codex could not create `index.lock` to commit. The Stop hook repeatedly returned the same commit instruction despite multiple identical permission failures and never reached V0's visible withheld escape path.

**Why it matters:** An environmental blocker turned completion admission into an unproductive loop, consuming attention without offering the user a truthful terminal state.

**Baloosh implication:** Repeated identical, non-fixable admission blockers should terminate with explicit withheld state and a concise warning instead of continuing indefinitely.

### 2026-08-31 — Read-only questions entered the implementation lifecycle

**Task:** Ask a lightweight follow-up such as what substantial Baloosh work should happen next.

**Observed behavior:** The prompt hook immediately created a managed task, required sparse intent, reserved the repository's only implementation slot, and sent an answer-only session through the completion admission contract.

**Why it matters:** A question with no repository changes generated lifecycle work and could block the next implementation task, adding process precisely where Baloosh should stay out of the way.

**Baloosh implication:** New sessions should begin lightweight and bypass implementation admission. Recording sparse intent before editing should promote a session atomically and enforce the clean baseline and single implementation-task slot at that boundary.

### 2026-09-02 — Provider usage limit was recorded as a completed failed task

**Task:** Run the registered five-pair real-repository evaluation (`evaluation/`).

**Observed behavior:** After three pydantic tasks consumed the available Codex API quota, both arms of the two remaining gotify tasks failed to start with a `turn.failed` error: "You've hit your usage limit." The harness retained the run, marked each arm as `complete=true`, ran the configured acceptance check against the unchanged seed repository, and recorded `acceptance_passed=false` with empty diffs. The status command reports these arms as `complete` and `judge=ready`, so a blind reviewer would see empty diffs and have to infer a task failure rather than a provider outage.

**Why it matters:** A provider-side quota exhaustion is not a task outcome. Treating it as a completed failed arm pollutes the evaluation, wastes blind-judging effort, and could be misinterpreted as Baloosh or Codex failing to implement the task.

**Baloosh implication:** The evaluation harness must detect terminal provider errors (usage limits, auth failures, network outages) and refuse to mark the affected arms complete. It should report them as `provider_failed`, skip acceptance scoring, and require a re-run once credits are available. This distinction belongs in the harness gate, not in the judge's scorecard.

**Follow-up (2026-09-02):** The harness now classifies any `turn.failed` event without a `turn.completed` in each retained trajectory, records the arm as `provider_failed` instead of `complete`, skips acceptance scoring, and requeues the arm on the next run. Re-inspection of the retained run showed the misrecording was broader than the gotify pairs: the `pydantic_secret_case_match` Baloosh arm also ended in a usage-limit `turn.failed`, yet was recorded `complete=true` with acceptance passed against an uncommitted partial diff and a dirty tree. `harness.py status` now reports both cases as tainted so they cannot be blind-judged.

### 2026-09-01 — A passing check mutated the repository it was evidence for

**Task:** Run the first controlled comparison of Codex alone against Codex with Baloosh on a file-backed claim fixture (see `EVALUATION.md`).

**Observed behavior:** Admission ran the configured `python3 -m unittest discover`, which wrote untracked bytecode caches. That output changed the repository fingerprint the evidence had just been collected for, so the passing check was recorded as not verified and completion was withheld. Codex removed the artifacts, read the installed Baloosh source to diagnose the block, added and committed `__pycache__/` to the fixture's `.gitignore`, and repeated evidence collection and semantic admission. The retained record ended with four evidence collections and two admission records, and roughly double the raw arm's work.

**Why it matters:** Baloosh caused a repository change and several admission cycles for an ordinary side effect of an ordinary check. The friction was entirely integration-induced: it produced no task-defect catch, and the raw arm finished the same implementation without it.

**Baloosh implication:** Untracked files that a configured check demonstrably created must be attributed to that command rather than treated as task content. Attribution has to be provable — the repository must be byte-identical apart from the additions — so a real edit made while checks run still invalidates the review, and the attributed paths must be named in the admission packet rather than silently dropped.
