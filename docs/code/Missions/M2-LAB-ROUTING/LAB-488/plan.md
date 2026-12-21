# LAB-488 · Implementation and checks

[Agreement](TASK.md#lab-if-488-r1) · [Acceptance](spec.md) · [Evidence](tasks.md)

1. Check Scheduler outcomes and admitted deliveries before the managed build.
   Exercise four planned batches with a failed model request, active work,
   mismatched counts and full delivery through the worker entry point.
2. Validate batch IDs against the current wave before publishing counts.
   Check the subprocess result against the handoff and reopen campaign history.
3. Retry only a busy lease during acquisition. Start at 250 ms, double up
   to 2 s and stop at a 60 s monotonic deadline. Test with temporary POSIX
   lock files, including the case where only the second GPU is busy.

Run from the repository root with Python 3.12 and the Factory CI dependencies.

```bash
PYTHONPATH=. python -m pytest -o addopts='' -q \
  tests/factory/test_gui_wave_delivery_status.py \
  tests/factory/test_gui_wave_attempts.py \
  tests/factory/test_bluezone_fast_screen.py
cd jiuwenswarm/channels/web/frontend
npm run test:cockpit-day5
./node_modules/.bin/vite build
```
