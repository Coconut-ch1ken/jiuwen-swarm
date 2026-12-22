# NC-508 verification plan

[Task](TASK.md) · [Acceptance](spec.md)

1. Exercise the controller with a one-turn budget and resume after a tool error.
2. Test explicit and wrapped HTTP errors with simulated provider responses.
3. Check the generated inputs against bound evidence checks and verify the
   Actor receives instructions for publishing supporting artifacts.
4. Run the changed tests and Factory workflow selection against current M2
   with live services disabled.
