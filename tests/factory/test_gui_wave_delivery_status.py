"""Managed wave delivery accounting through the worker entry point, without live models or GPUs."""
from pathlib import Path
import sys

import pytest
import yaml

from jiuwenswarm.factory import (
    agent_runtime, ai_planner, contract as factory_contract, gui_wave_executor as executor, intent_compiler,
    lab_build, scheduler_handoff,
)
from jiuwenswarm.factory.controller import Controller
from jiuwenswarm.factory.store import Store
from test_bluezone_wave_dispatch import (  # noqa: F401
    isolate_wave_notifications, lock_dir, managed_wave as paired_wave, mismatch_tier, wave,
)


@pytest.fixture
def managed_wave(monkeypatch, wave_java, paired_wave):
    (directory, inputs, gpus, rows, handoff), calls = paired_wave
    delivery = rows[0]
    revision = delivery['source']['base_commit']
    request, output = directory / 'wave-request.json', directory / 'wave-result.json'
    # The paired Lab fixture models delivery and measurement without a profiler.
    executor.write_json(request, dict(campaign_id=handoff['continuous_campaign_id'], wave_id=directory.name,
                                      iteration=1, target_profile=executor.BLUEZONE, prompt='Improve decode',
                                      dimension_shape='4x2x2', deliveries_per_run=16,
                                      profiling={'profile_tier': 'off'}))
    monkeypatch.setattr(sys, 'argv', ['worker', str(request), str(output)])
    monkeypatch.setattr(executor.tla_check, 'MAX_PARALLEL', 4)
    monkeypatch.setenv('FACTORY_ACTOR_MODEL', executor.ACTOR_MODEL)
    monkeypatch.setenv('FACTORY_BLUEZONE_ENGINE_REVISION', revision)
    for key in ('SOURCE_MIRROR_DIR', 'BLUEZONE_FAST_SCREEN', 'BLUEZONE_RESIDENT', 'CAMPAIGN_PROFILE_GAPS'):
        monkeypatch.delenv(f'FACTORY_{key}', raising=False)
    profile = {'top_ops': [dict(op='MUL_MAT', shape=[1536, 1, 1, 1], gpu_us_per_token=12)]}
    executor.write_json(inputs['profile'], profile)
    monkeypatch.setattr(agent_runtime, 'runtime_problems', lambda *args, **kwargs: [])
    monkeypatch.setattr(executor, '_inputs', lambda root, spec: inputs)
    monkeypatch.setattr(executor, '_gpu_ids', lambda: gpus)
    monkeypatch.setattr(executor, 'check_isolation', lambda: None)
    contract = Path(__file__).with_name('fixtures') / 'bluezone-stock-contract.yaml'
    planned = []
    contracts = {}

    async def compile_intent(grounding, folder, *, delivery_count, docs, **kwargs):
        folder.mkdir()
        # Retain the input pins that the real Scheduler would admit for this Intent.
        contracts[folder.name] = {'inputs': {
            doc['id']: dict(sha256=lab_build.sha256_file(Path(doc['path'])), size=Path(doc['path']).stat().st_size)
            for doc in docs
        }}
        document = yaml.safe_load(contract.read_text())
        document['contract']['id'] = grounding['task_id']
        document['subject']['engine']['revision'] = revision
        document['delivery'].update(min_deliveries=delivery_count, max_deliveries=delivery_count)
        (folder / 'contract.yaml').write_text(yaml.safe_dump(document))
        return {'state': 'succeeded'}

    async def synthesize(task, folder, **kwargs):
        planned.append(folder.name)
        folder.mkdir()
        executor.write_json(folder / 'selection.json', {})
        return {'state': 'succeeded'}

    def admit(graph, home, *, task_id, source_intent_id, **kwargs):
        with Store(home) as store:
            store.create_task(dict(task_id=task_id, contract_id=source_intent_id, objective='Improve decode',
                                   source=dict(pre_integration_commit=revision)))
        return dict(task_id=task_id, run_id=graph.parent.name)

    load_for_task = factory_contract.load_for_task

    def load_contract(task, requested_id):
        # Only Intent inputs are fixtures. The Lab Manager verifies its own sealed contract.
        if requested_id in contracts:
            return contracts[requested_id]
        return load_for_task(task, requested_id)

    monkeypatch.setattr(intent_compiler, 'compile_intent', compile_intent)
    monkeypatch.setattr(ai_planner, 'synthesize', synthesize)
    monkeypatch.setattr(scheduler_handoff, 'ingest_graph_for_scheduler', admit)
    monkeypatch.setattr(factory_contract, 'load_for_task', load_contract)
    monkeypatch.setattr(executor, '_retain_winner_source', lambda *args: '2' * 40)

    def run(batch=None, *, outcome='delivered', count=4, active=False):
        scheduled = []

        async def schedule(self, task_id):
            scheduled.append(task_id)
            if len(scheduled) != batch:
                return {'outcome': 'delivered'}
            if outcome == 'paused':
                pause = dict(reason='HTTP 502 Bad Gateway', failure_classification='model_transport_failed')
                return dict(outcome=outcome, paused=pause, pending_attempts=[], active_jobs=['job'] if active else [])
            return {'outcome': outcome}

        def deliveries(store, task_id, *, scorecard):
            number = scheduled.index(task_id) + 1
            size = count if number == batch else 4
            # One admitted source, with a distinct runtime for every delivery.
            first = (number - 1) * 4 + 1
            return [dict(delivery, arm=f'arm-{i}', node_id=f'deliver-{i}', package_id=f'pkg-{i}',
                         custody_id=f'custody-{i}', runtime={'launch': {'--batch-size': str(i)}})
                    for i in range(first, first + size)]

        monkeypatch.setattr(Controller, 'run', schedule)
        monkeypatch.setattr(executor, '_delivery_sources', deliveries)
        code = executor.main()
        result = executor.read_object(output)
        assert len(planned) == 4
        assert len(scheduled) == (batch if outcome == 'paused' else 4)
        if batch is not None:
            assert result['status'] == 'failed' and result['error'] and code == 1
            assert 'winner' not in result and not calls
            assert not (directory / 'builds').exists()
        else:
            assert code == 0 and calls.count('build') == 1
            for gpu in gpus:
                assert {c[2] for c in calls if c[:2] == (gpu, 1)} == {'stock', *map(str, range(1, 17))}
            assert result['lab_dispatch']['report_sha256'] == lab_build.sha256_file(directory / 'lab-report.json')
        assert result['requested_deliveries'] == 16
        return result

    return run


@pytest.mark.parametrize('batch,count,active,actual', [
    (3, 0, False, 8),  # HTTP 502 after 8/16 deliveries, with a fourth batch already planned.
    (3, 0, True, 8),
    (1, 0, False, 0),
    (4, 4, False, 16),  # Even with full custody, the scheduler has not settled.
])
def test_paused_wave_reports_unsettled_and_skipped_batches(managed_wave, batch, count, active, actual):
    result = managed_wave(batch, outcome='paused', count=count, active=active)
    assert result['error_id'] == 'model_api_unreachable'
    assert result['actual_deliveries'] == actual
    prefix = result['wave_id'] + '-batch'
    assert result['unsettled_batches'] == [prefix + str(batch)]
    failures = {row['batch_id']: row['reason'] for row in result['batch_failures']}
    assert failures[prefix + str(batch)] == 'unsettled'
    for skipped in range(batch + 1, 5):
        assert failures[prefix + str(skipped)] == 'skipped'


@pytest.mark.parametrize('outcome,count,reason', [
    ('partial', 3, 'partial'), ('partial', 4, 'partial'), ('delivered', 3, 'short'), ('delivered', 0, 'short'),
])
def test_partial_or_short_batch_cannot_publish_a_winner(managed_wave, outcome, count, reason):
    result = managed_wave(3, outcome=outcome, count=count)
    assert result['actual_deliveries'] == 12 + count
    assert result['unsettled_batches'] == []
    failure, = result['batch_failures']
    assert failure['batch_id'] == result['wave_id'] + '-batch3'
    assert failure['phase'] == 'scheduler' and failure['reason'] == reason


def test_full_wave_can_publish_its_winner(managed_wave):
    result = managed_wave()
    assert result['status'] == 'completed' and result['winner']['id']
    assert result['actual_deliveries'] == 16
    assert result['unsettled_batches'] == result['batch_failures'] == []
