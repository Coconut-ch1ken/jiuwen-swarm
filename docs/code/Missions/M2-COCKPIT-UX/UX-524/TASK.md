# UX-524 · Wave objectives and Intent recovery

[Register](../TASKS.md) · Revision 1 · 2026-12-22 · Codex

PR #524 at `4bdf6318d`, integrated with M2 `685913d2f`. Address the review
findings in the wave objective, Intent Compiler and Planner. Leave model
transport and tool-call recovery to #538.

## UX-524-IF-001

Revision 1. The compiler uses the existing grounding field
`subject.engine.inventory_matches_pinned` for the DECLARE dependency.
The assembler and verifier retain their checks under the
[ontology rules](../../../../../system-ontology/compiler/SKILL.md).
No schema or admission changes.

[Acceptance](spec.md) · [Plan](plan.md) · [Evidence](tasks.md)
