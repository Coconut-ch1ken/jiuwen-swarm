# NC-508 results

[Task](TASK.md) · [Plan](plan.md)

## Recovery checks against PR #538 at `fecf3027d`

Python 3.12 on Linux with live services disabled. Commands below use
`python -m pytest -o addopts='' -q` from the repository root.

- AC1. `tests/factory/test_controller.py::test_malformed_tool_call_respects_turn_budget_after_resume`
  and `tests/factory/test_issue139_transport_resilience.py::test_actor_exhaustion_preserves_handoff_and_passing_signoff`
  passed all six cases. After resume, a one-turn budget permits another
  call only when no observation, tool activity or generated tokens were recorded.
- AC2. `tests/factory/test_{tool_call_500_recovery,issue139_transport_resilience,bluezone_fast_screen,gui_wave_attempts}.py`
  passed 174 tests. A mocked HTTP 400 quoting a 500 took one call per logical try.
  A wrapped malformed 500 exhausted its bounded retries.
- AC3. `tests/factory/test_{factory_actor_handoff,node_evidence_roots}.py tests/factory/test_api.py::test_api_observation_and_artifact_roundtrip`
  passed 14 tests with the checkout and jiuwenbox/src on PYTHONPATH. The Muse
  pin_inputs fixture needs an index and commit. Only tool-free evidence checks
  receive examples that supply observation references alone.
- Baseline comparison of `tests/factory/test_controller.py` found the same two
  failures before and after the fixes. The polling interval and cuda_op_timer
  interpreter assertions are outside this change.

## Integration with M2 at `685913d2f`

Tested `28361c571` with M2 and both sides of the Actor instruction conflict
retained. Local Linux, Python 3.12, OpenJiuwen 0.1.18 from PyPI for agent tests
(the GitCode pin was unavailable). Set BLUEZONE_LIVE and BLUEZONE_LIVE_E2E to 0.

- AC1–AC4. The Factory job's pytest selection in `.github/workflows/factory-ci.yml`
  passed 550 tests in the lightweight environment. With agent dependencies,
  `tests/factory/test_{bluezone_fast_screen,factory_actor_handoff,source_recertification,source_workbench,tool_call_500_recovery,issue139_transport_resilience}.py`
  plus the AC1 resume regression passed 173 tests.
- AC4. `tests/factory/test_{scheduler_reliability_365_354_363,actor_budget_and_stall_guard}.py`
  and `test_parallel_dag.py` cases for per-node budget and retained-work
  ceilings passed. A separate handoff probe seeded a Git HEAD and matching
  discovery ledger. The Actor received the symbol and observation guidance
  together. The Scheduler received neither.
- AC3. Both `test_node_check_integration.py::test_muse_candidate_outputs`
  cases and `test_inspector_evidence_scope.py` passed. The older six-artifact
  rejection assertion in `test_node_evidence_roots.py` failed here and on
  unchanged M2, which normalizes redundant child IDs to parent observations.
  Both controller failures above also reproduced on unchanged M2.
- Node 26.14.0, `npm ci`, `npm run test:cockpit-day5` (22 passed),
  `npm run test:paired-lab` (2 passed) and `./node_modules/.bin/vite build`
  succeeded. `tests/factory/test_{deterministic_agent_replay_e2e,unattended_frontend_e2e_gate}.py`
  passed four API replay cases with the paid gate skipped. No Chromium,
  live model, GPU or Lab result claimed.
