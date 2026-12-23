# LAB-461 · Verify Cockpit access to the Lab queue

[Register](../TASKS.md) · [Specification](spec.md) · [Plan](plan.md) · [Evidence](tasks.md)

Lab / Codex · r2 · 2026-12-23 · M2 `904ea1d4a` · `fix/461-lab-handoff`

[Issue #461](https://github.com/Stellven/Inferece-Engine-SW-Factory/issues/461)
requires observable HTTP handoff. This change covers the connection test and
queue in Cockpit and discovery of the local Agent’s shared GPU locks.
It consumes [LAB-IF-379 r2](../LAB-379/TASK.md#lab-if-379-r2)
and the [Lab HTTP roles](../../../../architecture/factory/LAB-MANAGER.md).
Worker routing, lease ownership and deployment remain unchanged.

## LAB-IF-461 r2

The Cockpit adapter supplies the web service and Lab panel with an optional
`queue.unavailable_reason` string when a device queue cannot be displayed.
Only fixed guidance from the adapter is safe to display. Preserve receipt
history and the existing snapshot format. Test Connection checks the same
queue endpoint with the proposed settings, without saving them. The check
can establish read access only. It cannot confirm a GPU run.

The [read-only viewer](../../../../../deploy/factory/README.md#live-lab-queue-on-a-read-only-cockpit)
can use a token file for a single explicitly selected Manager's queue.
Compute running and online counts before removing lease owners and GPU UUIDs.
Keep the request index independent. The default viewer has no queue credential.

For a Bluezone worker without an explicit lock directory, WaveExecutor
reads the standard local Agent installation’s config and passes the lock
directory to that child only. Fresh Bluezone admission checks that same
directory before launch. A different account or nonstandard state location still needs
explicit configuration. Only the installer may create the lock files.
