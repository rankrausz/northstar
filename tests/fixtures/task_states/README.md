# Frozen task-state fixtures

These files preserve representative JSON shapes written by every Northstar
task-state version. They are intentionally independent of the current writer.

Do not rewrite an older fixture when the task schema changes. Add the new
version to `SUPPORTED_TASK_VERSIONS` and commit a new `vN.json` fixture so the
compatibility test continues to exercise every historical reader path.
