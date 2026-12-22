"""Regression tests for local-LLM Intent Compiler and Node Check hardening (#497, #508)."""
from __future__ import annotations

import pytest

from jiuwenswarm.factory import intent_compiler
from jiuwenswarm.factory.node_check import CheckError


def test_quote_yaml11_arms_preserves_quoted_strings():
    """_quote_yaml11_arms must quote bare off/on scalars without corrupting quoted prose."""
    assert intent_compiler._quote_yaml11_arms("arms: [reference, off, on]") == 'arms: [reference, "off", "on"]'
    assert intent_compiler._quote_yaml11_arms("  - id: off\n  - id: on\n") == '  - id: "off"\n  - id: "on"\n'
    quoted_choices = 'choices: ["what is recorded by default and what on request"]'
    assert intent_compiler._quote_yaml11_arms(quoted_choices) == quoted_choices
    quoted_arm = 'arms: [{id: reference, is: "baseline on Bluezone"}]'
    assert intent_compiler._quote_yaml11_arms(quoted_arm) == quoted_arm


def test_configured_max_rounds_allows_up_to_15(monkeypatch):
    monkeypatch.setenv("FACTORY_INTENT_MAX_ROUNDS", "14")
    assert intent_compiler.configured_max_rounds() == 14
    monkeypatch.setenv("FACTORY_INTENT_MAX_ROUNDS", "99")
    assert intent_compiler.configured_max_rounds() == 15


def test_intent_normalizer_cleans_relied_on_evidence_declare_and_withheld():
    raw = """```yaml
schema: intent.decision/1
request_id: test-req
objective:
  kind: improve
scope:
  parts:
    - node_type: memory-planning
      role: relied_on
      stays: {forms: [x], choices: [y], because_quote: "z"}
    - node_type: model-loading
      role: relied_on
      why: keep weights
      stays: {forms: [a], choices: [b], because_quote: "c"}
arms:
  list:
    - id: stock
      role: stock
    - id: cand
      role: candidate
obligations:
  - id: O1
    form: provide
    from: {origin: kind, item: DECLARE}
  - id: O2
    form: provide
    from: {origin: kind, item: EVIDENCE}
  - id: O3
    form: invariant
    statement: Keep parity
    verdict:
      withheld:
        until_then: report
        rule_once_decided: Exact parity
        instrument: parity harness
```"""
    yaml_text, parsed, lookup, err = intent_compiler.parse_decision_reply(raw)
    assert err is None and lookup is None and parsed is not None
    # memory-planning dropped under improve; model-loading stripped of stays
    parts = parsed["scope"]["parts"]
    assert [p["node_type"] for p in parts] == ["model-loading"]
    assert "stays" not in parts[0] and "change" not in parts[0]
    # DECLARE gets N-desc; EVIDENCE gets per_arm=True and declared arms
    obs = {o["id"]: o for o in parsed["obligations"]}
    assert "N-desc" in obs["O1"]["depends_on"]
    assert obs["O2"]["deliverable"]["per_arm"] is True
    assert obs["O2"]["arms"] == ["stock", "cand"]
    # O3 gets observe, judged_by, and flattened verdict
    assert obs["O3"]["observe"] == "Keep parity"
    assert obs["O3"]["judged_by"] == "comparison"
    assert obs["O3"]["verdict"] == {"rule": "Exact parity", "instrument": "parity harness"}


def test_planner_configured_max_rounds_reads_env_and_clamps(monkeypatch):
    from jiuwenswarm.factory import ai_planner

    monkeypatch.delenv('FACTORY_PLANNER_MAX_ROUNDS', raising=False)
    assert ai_planner.configured_max_rounds() == 5
    monkeypatch.setenv('FACTORY_PLANNER_MAX_ROUNDS', '8')
    assert ai_planner.configured_max_rounds() == 8
    monkeypatch.setenv('FACTORY_PLANNER_MAX_ROUNDS', '99')
    assert ai_planner.configured_max_rounds() == 15
    monkeypatch.setenv('FACTORY_PLANNER_MAX_ROUNDS', '0')
    assert ai_planner.configured_max_rounds() == 1
    monkeypatch.setenv('FACTORY_PLANNER_MAX_ROUNDS', 'bad')
    assert ai_planner.configured_max_rounds() == 5


def test_parse_decision_reply_repairs_unquoted_colon_scalars():
    """Fallback quoting recovers `mapping values are not allowed here` on verbatim prose containing `: `."""
    raw = """```yaml
schema: intent.decision/1
request_id: colon-test
objective:
  kind: change
  summary: Optimize model: keep exact greedy parity
scope:
  parts:
    - node_type: layer-compute
      role: changed
      stays:
        forms: [""]
        choices: [which operations are fused]
        because_quote: Use these installed methodology capsules as relevant: profiler.cuda_op_timer, compute.kernel_variant_evolver.
```"""
    yaml_text, parsed, lookup, err = intent_compiler.parse_decision_reply(raw)
    assert err is None and lookup is None and parsed is not None
    assert parsed["objective"]["summary"] == "Optimize model: keep exact greedy parity"
    assert "profiler.cuda_op_timer" in yaml_text

    # Must NOT silently mutate lines containing inline YAML comments (` #`)
    ambiguous = "schema: intent.decision/1\nobjective:\n  summary: foo: bar # comment\n"
    _, parsed_bad, _, err_bad = intent_compiler.parse_decision_reply(ambiguous)
    assert parsed_bad is None and err_bad is not None and "invalid YAML syntax" in err_bad
