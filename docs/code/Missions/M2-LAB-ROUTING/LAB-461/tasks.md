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

## 2026-12-23 · Independent Lab endpoint failures

Tested the follow-up to `458116562` on Linux arm64 and in a local preview with
M2 `c450c8601`. The SHA-256 of `git diff --binary 458116562 HEAD -- jiuwenswarm tests`
for this follow-up is `0525fc6828d36394f410fdfd748c666f4993832e68ebb2ae9de7419532936594`.

- V1 and V2 reproduced ten failures before the change. All 34 checks in
  `test_cockpit_device_queue.py` and
  `test_cockpit_tailnet_server.py::test_issue_453_and_471_active_graph_model_order_and_remote_lab_endpoints`
  passed on the M2 preview with a built SPA. The HTTP stub omits health and
  request discovery. Testing the connection and saving it both preserve the
  empty live queue. Chromium confirmed recovery from missing history and
  kept unindexed receipts separate from reported results.
- The preview passed TypeScript, Vite, 30 frontend checks (the three scripts
  in the plan plus `test:cockpit-crash-safety`) and all four tests in
  `tests/factory/test_deterministic_agent_replay_e2e.py`.
- Running the plan with `tests/factory/test_cockpit_delivery_origin.py` added
  passed all 407 tests on the PR branch. The M2 preview gave 412 passes and
  one failure. The same
  `test_full_wave_can_publish_its_winner` failed on unchanged M2. Its fixture
  expects `link-resident` when the dispatcher calls `profile`.
- V4 remains open. A read-only check of the deployed Cockpit on port 19212
  returned 50 records with health available and both queue and request
  capabilities unavailable. Port 19210 required operator authentication.
  No deployment or live GPU submission was made.

## 2026-12-23 · M2 rebase and read-only queue

Replayed both commits from `72eb825ba` on M2 `904ea1d4a`. The resulting
tree matched the clean integration preview. Verification used Linux arm64,
Python 3.12.3, Node 22.24.0 and the production SPA. The SHA-256 of
`git diff --binary 904ea1d4a HEAD -- deploy jiuwenswarm tests` is
`fdd4035a70fefc9cb2e20a56dc6d953090d8854dacde61e7620d6d341acb1bd9`.

- V5 passed. The standalone HTTP viewer showed four devices and one running
  lease from a loopback Manager. Only the queue GET received authorization.
  The protected request index stayed unavailable and configuration writes
  returned HTTP 403. Two targets sharing a GPU counted once. Chromium
  followed Optimize → Lab and showed live devices with incomplete history.
- The paired delivery fixture now asks for profiling to be off because its
  simulated Lab has no profiler. All nine delivery tests passed, including
  publication of the winner. Production profiling defaults are unchanged.
- The 15 suites in the plan passed all 419 checks. The separate Factory
  CI selection passed 574 tests. All four deterministic
  replays, 30 frontend checks, TypeScript and Vite passed.
- V4 is still open. The paid live test remained disabled. The HTTP checks
  used simulated device heartbeats. The Bluezone viewer requires operator
  configuration and a restart before the new queue view can be verified there.
