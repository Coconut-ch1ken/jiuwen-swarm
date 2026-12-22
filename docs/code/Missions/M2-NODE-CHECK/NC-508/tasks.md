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
