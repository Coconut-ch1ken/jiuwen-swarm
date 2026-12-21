# LAB-488 · Managed wave completion and GPU waits

[Register](../TASKS.md) · [Acceptance](spec.md) · [Plan](plan.md) · [Evidence](tasks.md)

Lab / Codex · 2026-12-21 · M2 `1826be15a` · [Issue #488](https://github.com/Stellven/Inferece-Engine-SW-Factory/issues/488)

## LAB-IF-488 r1

For standard managed waves, Factory counts candidates with verified source
custody before any build or launch deduplication. The worker's delivery verdict
and Cockpit's current iteration snapshot carry `requested_deliveries`,
`actual_deliveries`, `unsettled_batches` (batch IDs) and `batch_failures`
(`batch_id`, `phase`, `reason`). Detailed evidence stays in `batch-failures.json`.
Old worker results without accounting remain readable.

Lab reports `lab_queued` while retrying a busy GPU pair. It restores `lab`
when the wait ends. The underlying [device lease agreement](../LAB-379/TASK.md#lab-if-379-r2)
and the setup availability probe are unchanged.
