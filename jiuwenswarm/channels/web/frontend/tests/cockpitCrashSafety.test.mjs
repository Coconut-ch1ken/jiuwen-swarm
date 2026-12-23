import assert from 'node:assert/strict';
import test from 'node:test';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';

const { CockpitErrorBoundary, safeRenderText, safeIsoTimestamp } = await import(
  '../node_modules/.cache/cockpit-crash-safety/CockpitErrorBoundary.mjs'
);
const { CdrWaveCarryoverPanel } = await import(
  '../node_modules/.cache/cockpit-crash-safety/CdrWaveCarryoverPanel.mjs'
);
const { CdrMatrixInspectorPanel } = await import(
  '../node_modules/.cache/cockpit-crash-safety/CdrMatrixInspectorPanel.mjs'
);
const { HillClimbTrajectoryPanel } = await import(
  '../node_modules/.cache/cockpit-crash-safety/HillClimbTrajectoryPanel.mjs'
);
const { WaveBenchmarkSummary } = await import(
  '../node_modules/.cache/cockpit-crash-safety/WaveBenchmarkSummary.mjs'
);
const { KernelProfileCard } = await import(
  '../node_modules/.cache/cockpit-crash-safety/KernelProfileCard.mjs'
);
const { CompiledTaskGraphCard } = await import(
  '../node_modules/.cache/cockpit-crash-safety/CompiledTaskGraphCard.mjs'
);
const { ThreeLoopFlywheelCanvas } = await import(
  '../node_modules/.cache/cockpit-crash-safety/ThreeLoopFlywheelCanvas.mjs'
);
const { CockpitKpiBar } = await import(
  '../node_modules/.cache/cockpit-crash-safety/CockpitKpiBar.mjs'
);
const { LineageInspectorModal } = await import(
  '../node_modules/.cache/cockpit-crash-safety/LineageInspectorModal.mjs'
);
const { ArtifactModal } = await import(
  '../node_modules/.cache/cockpit-crash-safety/ArtifactModal.mjs'
);
const { CopyableIdBadge } = await import(
  '../node_modules/.cache/cockpit-crash-safety/CopyableIdBadge.mjs'
);
const { activePoolSummary, providerErrorHint } = await import(
  '../node_modules/.cache/cockpit-crash-safety/modelSettingsModel.mjs'
);
const { buildCdrHeatmapModel } = await import(
  '../node_modules/.cache/cockpit-crash-safety/cdrHeatmapModel.mjs'
);
const { buildHillClimbTrajectory, findMatchingLineage, resolveActiveHardwareProfile } = await import(
  '../node_modules/.cache/cockpit-crash-safety/cockpitModel.mjs'
);

test('safeRenderText and safeIsoTimestamp neutralize objects, FastAPI 422 arrays, {C,D,R} dicts, and bad dates', () => {
  assert.equal(safeRenderText({ C: 4, D: 1, R: 2 }), '4×1×2');
  assert.equal(
    safeRenderText([{ type: 'value_error', loc: ['body', 'lab_url'], msg: 'invalid url' }]),
    'lab_url: invalid url',
  );
  assert.equal(safeRenderText({ code: 'ERR', message: 'Boom' }), 'Boom');
  assert.equal(safeRenderText(null, 'fallback'), 'fallback');
  assert.equal(safeIsoTimestamp(1766500000), new Date(1766500000 * 1000).toISOString());
  assert.equal(safeIsoTimestamp('not-a-date', '—'), '—');
  assert.equal(safeIsoTimestamp(Number.NaN, '—'), '—');
});

test('Benchmark CDR components render {C, D, R} dict dimension_shape and partial wave fields without React #31 or TypeError', () => {
  const hw = resolveActiveHardwareProfile(null, 'bluezone-sm89').profile;
  const hostileWave = {
    wave_id: 'gui-wave-crun-deadbeef1234-iter1',
    status: 'completed',
    label: 'Hostile Wave',
    objective: 'test',
    dimension_shape: { C: 4, D: 1, R: 2 },
    target_profile: 'bluezone-sm89',
    model: 'granite-4.0-h-tiny',
    parent_winner: null,
    disjoint: true,
    tlc_passed: true,
    updated_at: null,
    updated_at_iso: null,
    files: ['wave-handoff.json'],
    stock_baseline_decode: 250,
    best_candidate_id: 'cand-1',
    best_quant: 'Q4_K_M',
    best_decode_tok_s: 310,
    best_speedup_x: undefined,
    best_vram_mib: undefined,
    evaluated_count: 1,
    total_candidates: 1,
    pruned_count: 0,
    sweep: {
      elapsed_s: undefined,
      wave_elapsed_s: undefined,
      resident: true,
      profiling: true,
      requested: 2,
      measured: 1,
      exact: 1,
      certified: 1,
      report_sha256: undefined,
    },
    candidates: [
      {
        id: 'cand-1',
        quant: 'Q4_K_M',
        source: 'wave',
        gpu: null,
        target_profile: 'bluezone-sm89',
        model: 'granite-4.0-h-tiny',
        stack: undefined,
        decode_tok_s: 310,
        ttft_ms: null,
        vram_peak_mib: undefined,
        speedup_x: undefined,
        ci95: null,
        comparison_baseline: null,
        comparison_text: '',
        control: false,
        evaluated: true,
        parity: true,
        stage1: true,
        eligible: true,
        is_pareto: true,
        stock_comparison: { decode_tok_s: 250, row: 0 },
      },
    ],
    pruned_decisions: undefined,
  };

  const carryoverHtml = renderToStaticMarkup(
    React.createElement(CdrWaveCarryoverPanel, {
      cdrWaves: { active_profile: null, waves: [hostileWave], carryover_progression: [] },
      activeProfile: hw,
    }),
  );
  assert.match(carryoverHtml, /4×1×2/);
  assert.doesNotMatch(carryoverHtml, /\[object Object\]/);

  const inspectorHtml = renderToStaticMarkup(
    React.createElement(CdrMatrixInspectorPanel, {
      waves: [hostileWave],
      activeProfile: hw,
    }),
  );
  assert.match(inspectorHtml, /4×1×2/);
  assert.doesNotMatch(inspectorHtml, /\[object Object\]/);

  const hillHtml = renderToStaticMarkup(
    React.createElement(HillClimbTrajectoryPanel, {
      waves: [hostileWave],
      activeProfile: hw,
    }),
  );
  assert.match(hillHtml, /4×1×2/);
  assert.doesNotMatch(hillHtml, /\[object Object\]/);

  const summaryHtml = renderToStaticMarkup(
    React.createElement(WaveBenchmarkSummary, { wave: hostileWave }),
  );
  assert.match(summaryHtml, /Dual-GPU measurements/);

  const heatmap = buildCdrHeatmapModel({
    source: 'cdr_report',
    wave_id: hostileWave.wave_id,
    deliveries_budget: 2,
    dimension_shape: { C: 4, D: 1, R: 2 },
    slots: [],
    funnel: {
      raw_total: 8,
      selected_top_k: 2,
      unique_source_builds: 1,
      rejection_samples: [{ stage: 'traits', combo_id: 'r1', reason: { code: 'X', message: 'bad combo' } }],
    },
    matrix: [],
    effectiveness: { delivered_combos: 2, measured_count: 0, compile_dedup_ratio: 1, filtered_out_combos: 6 },
  });
  assert.equal(heatmap.funnelStages[0].deltaLabel, 'Shape 4×1×2');

  const traj = buildHillClimbTrajectory([hostileWave], hw);
  assert.equal(traj.points[0].dimensionShape, '4×1×2');
});

test('Modals, overview panels, taskgraph, kernel profile, and settings helpers tolerate partial/malformed backend payloads', () => {
  const kpHtml = renderToStaticMarkup(
    React.createElement(KernelProfileCard, {
      profile: {
        profiler_tier: 'nsys',
        achieved_gbps: undefined,
        bottleneck_class: undefined,
        top_kernels: undefined,
        recommended_cc_targets: undefined,
      },
      peakBandwidth: 736,
    }),
  );
  assert.match(kpHtml, /Unavailable/);

  const graphHtml = renderToStaticMarkup(
    React.createElement(CompiledTaskGraphCard, {
      activeGraph: {
        task_id: 't1',
        nodes: [{ node_id: 'n1', kind: undefined, state: undefined, title: 'Step 1', depends_on: undefined }],
      },
      onOpenArtifact: () => {},
    }),
  );
  assert.match(graphHtml, /Compiled TaskGraph/);

  const lineageHtml = renderToStaticMarkup(
    React.createElement(LineageInspectorModal, {
      open: true,
      query: 'abc',
      lineage: {
        schema: 'lineage/1',
        lineage_id: 'lin-1',
        anchors: undefined,
        diagnoses: undefined,
        timeline: [{ loop: undefined, stage: 's1', event: 'ev1', timestamp: 'invalid-ts' }],
      },
      onClose: () => {},
      onNavigate: () => {},
    }),
  );
  assert.match(lineageHtml, /lin-1/);

  const artHtml = renderToStaticMarkup(
    React.createElement(ArtifactModal, {
      artifact: { filename: 'x.json', title: 'X', content: { nested: true }, kind: 'plan_json' },
      onClose: () => {},
    }),
  );
  assert.match(artHtml, /nested/);

  const badgeHtml = renderToStaticMarkup(React.createElement(CopyableIdBadge, { value: 12345 }));
  assert.match(badgeHtml, /12345/);

  const flywheelHtml = renderToStaticMarkup(
    React.createElement(ThreeLoopFlywheelCanvas, {
      snapshot: {
        kpi: {
          factory: { active_schedulers: 0 },
          lab: { online_devices: 0, status: 'offline' },
          rsi: { mode: { bad: true }, autonomy_level: { level: 1 }, pending_approvals: 0 },
          ie_per_hour: { window_1h: { ie_per_hour: 0 } },
        },
        live_benchmark: { series: [], latest_scorecard: { composite_pct: undefined, dimensions: {} } },
        loops: { factory: { runs: [] }, lab: { requests: [], status: 'offline' }, rsi: { status: 'offline' } },
      },
      selectedPoint: null,
      selectedLineage: { lineage_id: undefined },
      activeStep: 0,
      completedStep: 0,
      paused: false,
      onSelectStep: () => {},
      onNavigate: () => {},
    }),
  );
  assert.match(flywheelHtml, /RSI/);

  const kpiHtml = renderToStaticMarkup(
    React.createElement(CockpitKpiBar, {
      snapshot: null,
      activeStepLabel: 'Step 1/8',
      activeGenLabel: 'Standby',
      repoFactoryPct: null,
      onNavigate: () => {},
    }),
  );
  assert.match(kpiHtml, /Standby/);

  const poolSummary = activePoolSummary({ providers: undefined, routing: undefined, summary: undefined });
  assert.equal(poolSummary.activeProvider, 'codex');
  assert.equal(providerErrorHint([{ msg: 'bad field' }], 'gemini'), 'bad field');
  assert.ok(findMatchingLineage({ lineages: [{ lineage_id: undefined, anchors: undefined }] }, null, 'q'));

  const boundaryHtml = renderToStaticMarkup(
    React.createElement(
      CockpitErrorBoundary,
      { scope: 'Test Scope' },
      React.createElement('div', null, 'healthy child'),
    ),
  );
  assert.match(boundaryHtml, /healthy child/);
});
