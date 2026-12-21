# LAB-420 · Bluezone wave dispatch

[Register](../TASKS.md) · [Spec](spec.md) · [Plan](plan.md) · [Work and evidence](tasks.md)

Lab / Codex · revision 1 · 2026-12-16 · `feat/unified-lab-420` · [Issue #420](https://github.com/Stellven/Inferece-Engine-SW-Factory/issues/420)

Route the built-in Cockpit wave through the Lab queue and mailbox after Scheduler
source custody. Preserve the paired measurements, profiling, release gates and
fresh certification. Leave worker enrollment and screening optimization separate.

## LAB-IF-420 r1

A trusted wave owner submits one two-device job to [LAB-IF-379 r2](../LAB-379/TASK.md#lab-if-379-r2). A sealed
`factory.lab-package/1` names already delivered sources by identity. The Lab
Agent builds and measures them under the paired lease and attaches the native
report. The owner checks the Lab Manager receipt and the exact artifact hashes
before ranking or profiling. Standard tier receipts bind the wave, arm, tier,
executable, stock and model hashes, effective runtime and gate policy. The
dispatcher database is shared across profiles.
Only the wave owner resolves local files and only the Spark Manager selects
physical Spark devices.

For managed runs with [paired sweep timing](../../M2-LAB-SCREENING/SCREENING-431/TASK.md),
the Agent includes the digest of `lab/sweep.json` in the native report.
After winner certification, the parent records full wave time and profiler
references in `managed-sweep.json` bound to that report. Cockpit checks both
digests in `wave-result.json` before displaying the timing. This preserves
the original Manager receipt through profiling and readback.
