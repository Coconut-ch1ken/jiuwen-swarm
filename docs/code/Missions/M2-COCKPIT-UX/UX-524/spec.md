# UX-524 acceptance

[Task](TASK.md)

- AC1. Preserve user input and avoid adding a repository name to the objective.
  Include the same forbidden-token guidance on full and session retries.
- AC2. A fresh inventory needs no `N-desc`. Stale inventory needs one on
  DECLARE. Preserve other dependencies and require independent verification.
- AC3. Repair unambiguous prose without losing Unicode. Reject ambiguous
  comments and wrong field types so a malformed response can be retried.
- AC4. Respect the configured planner round budget and explicit overrides.
  Preserve M2 retry handling and compatibility with #538.
