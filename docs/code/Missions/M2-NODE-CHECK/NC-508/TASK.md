# NC-508 · Actor recovery and evidence submission

[Register](../TASKS.md) · Codex · 2026-12-22 · PR #538 at `fecf3027d`

Fix the reported recovery and evidence issues on the PR branch. Preserve M2
source discovery across turns. Leave #508 open for the remaining live work.

## NC-508-IF-001

The transport distinguishes malformed tool arguments from HTTP failures.
The controller pauses after malformed arguments exhaust retries and accounts
for work already performed. Actor examples must agree with the bound checks
and the [host ownership rules](../NC-327/TASK.md). No schema change.

[Acceptance](spec.md) · [Plan](plan.md) · [Results](tasks.md)
