# LAB-488 · Acceptance

[Task](TASK.md) · [Verification](plan.md)

- AC1. A third-batch pause after 8 of 16 deliveries fails the wave before
  builds. Identify the unsettled third and skipped fourth batches. A short
  delivery, explicit partial outcome or unsettled final batch cannot win.
- AC2. Cockpit records failure without advancing the iteration, retains safe
  counts across restart and clears them on the next round. A fully recovered
  Planner split can still complete.
- AC3. Retry temporary contention at Lab entry without holding a partial
  pair. Show the wait, resume once both leases are held, and preserve the Lab
  stage on timeout. Missing lock files fail immediately.
