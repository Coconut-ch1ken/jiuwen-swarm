# UX-524 verification plan

[Task](TASK.md) · [Acceptance](spec.md)

1. Run the objective, prompt and decision tests with scripted model replies.
   Inspect a two-round Muse compile and both retry prompt formats.
2. Compile the Bluezone source-only fixture with matching and stale pins.
   Check the decision, assembled contract and planner admission.
3. Compare planner behavior with M2 using Java and the pinned TLC jar.
   Use a mocked HTTP provider to compare the Scheduler's response to 400s.
4. Run the Factory workflow selection with and without #538. Check both
   Git histories for conflicts and keep paid services disabled.
