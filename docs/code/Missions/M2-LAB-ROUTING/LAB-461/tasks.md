# LAB-461 · Work and verification

[Task](TASK.md) · [Criteria](spec.md) · [Checks](plan.md)

2026-12-21 · Linux arm64 · M2 `04fe46976` with the LAB-461 changes
in a temporary source tree. Python 3.12.3 and Node 22.24.0. The SHA-256 of
`git diff --binary 04fe46976...HEAD -- deploy jiuwenswarm tests` was
`a497391a70f034a6d710e8e408c36e3c258025ddfed92b0f31c27ba59bdf6051`.

| Work | Verification | Result |
| --- | --- | --- |
| Verify queue access (AC1) | V1 | Passed. The Manager rejected missing, invalid and wrong-role credentials. Factory and RSI credentials survived trailing-slash changes and stayed scoped to the same endpoint. |
| Show queue status (AC2) | V2 | Passed. Chromium showed the 401 warning, rejected an RSI token, accepted a Factory token and displayed the assigned device from a loopback Manager with four mailboxes. Editing the URL path cleared the pasted token. |
| Reuse installer locks (AC3) | V3 | Passed. The Fresh admission path found the installed directory. A managed worker retained its frozen actor model and found the same two test UUIDs in the dispatcher. It respected a held lock, acquired the pair after release and refused an invalid override or missing UUID lock. |
| Confirm handoff and report (AC4) | V4 | Pending. Read-only observation on Bluezone found no verified receipt for the latest wave. |

The [local suite](plan.md) passed 383 Python and 25 frontend checks,
TypeScript and the production Vite build. These include the merged #435
dispatch and HTTP mailbox tests and #522 multi-user checks. GPU inventory
and measurements used fixtures.

As of 18:40 UTC the deployed Cockpit had no active campaign. Its latest
wave `gui-wave-crun-b7572790dc80-iter1` failed in Factory with
`model_bridge_unavailable` before Lab. The live queue was unavailable.
The 22 requested entries came from Factory SQLite, most recently December 17.
No new live wave was started. Repeat V4 on the integrated deployment before
claiming handoff.
