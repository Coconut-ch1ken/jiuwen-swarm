# UX-524 checks

[Task](TASK.md) · [Plan](plan.md) · 2026-12-22

Tested the worktree based on `60900933` with Python 3.12 on Linux.
Use `python -m pytest -o addopts='' -q` from the repository root with
`PYTHONPATH=.`. Live model and paid Lab runs were disabled.

- AC1–AC3. The Factory workflow exercises generated prompts, session
  retries, Unicode, comments, malformed scope and the Bluezone fixture.
  The pinned fixture previously failed with an undefined `N-desc`. It now
  reaches planner admission on the first round. Both stale cases still
  carry the dependency. The Muse fixture retries a malformed first reply.
- AC4. `tests/factory/test_ai_planner.py` with Java 17 and the pinned
  TLA+ 1.7.4 jar passed 35 cases, including the two new budget cases.
  Unchanged M2 passed 33. Both runs skipped the live case and failed the
  same five assertions about measurement, reviewer defaults, hardware
  matching, preflight dependencies and feedback round count.
- AC4. With OpenJiuwen 0.1.18 and a mocked HTTP endpoint, plain HTTP 400,
  a 400 quoting a 500 and a 400 mentioning malformed tool arguments each
  used three logical attempts and left the Scheduler unpaused. The last
  two cases previously retried five times and paused on attempt one.
- Integration. The Factory selection from `.github/workflows/factory-ci.yml`
  passed 561 tests on M2 `685913d2f` with these fixes and 572 with #538
  `f847493f` included. The separate agent and objective checks passed
  42 tests alone and 58 with #538 and its handoff and turn-budget cases.
