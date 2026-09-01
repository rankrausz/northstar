# Frozen task-state fixtures

These files preserve representative JSON shapes written by historical Northstar
task-state versions. They are intentionally independent of the current writer.

Do not rewrite an older fixture when task state evolves. Compatibility tests
decode each fixture into current semantics and verify that subsequent writes use
the one current encoder; historical records are not expected to serialize back
into their original shape.
