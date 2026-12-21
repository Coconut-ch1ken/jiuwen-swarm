# LAB-488 · Work and evidence

[Task](TASK.md) · [Acceptance](spec.md) · [Checks](plan.md)

Local verification on 2026-12-21 used Linux aarch64, Python 3.12,
Node 22 and Chromium on M2 `1826be15a` with the #488 changes.

| Acceptance | Check | Outcome |
| --- | --- | --- |
| AC1 | Worker entry point with simulated Scheduler and Lab | Reproduced 8/16 false completion on M2. The fixed worker exited 1, reported the failed third batch and skipped fourth, and started no builds. A full 16/16 wave retained its winner. |
| AC2 | Subprocess, campaign ledger, restart and Cockpit | The model error and scoped batch counts survived restart. A contradictory handoff failed. A recovered Planner timeout preserved completion. |
| AC3 | Temporary UUID locks and queued stage readback | The second lock was held for six seconds by another process. The pair became available on retry after 7.75 seconds. A simulated clock verified the 60-second cutoff. A missing lock failed immediately. |

The Factory workflow selection passed locally in two groups, 435 tests in
RAM and five catalog tests using the standard temporary directory. The
catalog path redaction test also fails on unchanged M2 when run under
`/run/user`. Both additional delivery and attempt modules passed all
45 tests. The Cockpit suite passed 19 tests, the Vite build succeeded and
all four deterministic replay tests passed. The live Bluezone gate was
skipped. No live model or GPU measurement ran.

The extended archive, CDR, Cockpit, Fresh, heartbeat, dispatcher and
scorecard suites passed 149 tests. Three cases at
`tests/factory/test_gui_wave_cdr_wiring.py:49` failed identically on the
base and candidate. Both predicted 631.29 and 645.76 tok/s in the opposite
order to the assertion.
