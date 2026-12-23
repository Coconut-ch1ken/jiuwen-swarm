# LAB-461 · Verification plan

[Task](TASK.md) · [Acceptance](spec.md) · [Evidence](tasks.md)

| Check | Block and dependency | Procedure |
| --- | --- | --- |
| V1 | AC1 · LabBridgeAdapter and FactoryCockpitService | Probe the protected queue with the same credential selection used for reads. Exercise a real loopback Manager plus negative HTTP fixtures through the Cockpit API. |
| V2 | AC2 · Cockpit queue schema and Lab workbench | Build the SPA and check unavailable, historical, active and empty queues in Chromium with controlled responses. |
| V3 | AC3 · Agent bootstrap and WaveExecutor | Initialize an isolated home with two test GPU UUIDs. Check the Fresh admission path, frozen model and dispatcher inventory. Hold a lock across a worker launch, release it and try again. Verify explicit settings win and missing locks remain absent. |
| V4 | AC4 · integrated M2 and available Lab | Use the issue's UI recipe with a free campaign slot. Verify the wave ID, active GPU lease and matching verified lab-report.json. |
| V5 | AC5 · read-only Cockpit | Trace credential use against the loopback Manager. Test explicit and inherited URLs, duplicate GPU aliases, a live lease, denied writes and receipt-only responses. Check that Chromium displays the queue separately from unavailable history. |

From the repository root with Python 3.12, Factory dependencies, Node 22 and Playwright Chromium, run the following checks.

```bash
(
  cd jiuwenswarm/channels/web/frontend
  npm run test:cockpit-day3
  npm run test:cockpit-day5
  npm run test:paired-lab
  npm run test:cockpit-crash-safety
  ./node_modules/.bin/tsc --noEmit --pretty false
  ./node_modules/.bin/vite build
)
export BLUEZONE_LIVE=0 BLUEZONE_LIVE_E2E=0 COCKPIT_TEST_BUILT_SPA=1
export PYTHONPATH=.:jiuwenbox/src
python -m pytest -p no:cacheprovider -o addopts='' -o log_cli=false -q --tb=short -ra \
  tests/factory/test_installers_and_lab_bootstrap.py \
  tests/factory/test_cockpit_device_queue.py tests/factory/test_cockpit_tailnet_server.py \
  tests/factory/test_factory_cockpit_http.py \
  tests/factory/test_cockpit_delivery_origin.py \
  tests/factory/test_cockpit_ux_e2e.py::test_issue_471_connect_lab_modal_and_default_model_ordering \
  tests/factory/test_gui_wave_attempts.py \
  tests/factory/test_gui_wave_delivery_status.py tests/factory/test_lab_device_dispatch.py \
  tests/factory/test_bluezone_fast_screen.py tests/factory/test_bluezone_wave_dispatch.py \
  tests/factory/test_bluezone_wave_notifications.py tests/factory/test_bluezone_wave_verification.py \
  tests/factory/test_multi_user_parallel_runs.py tests/factory/test_fresh_bluezone.py
```
