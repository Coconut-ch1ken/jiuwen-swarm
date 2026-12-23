"""Regression tests for stopping persisted/orphaned continuous-run campaigns across Cockpit restarts."""
from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace
import time

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from jiuwenswarm.factory.cockpit_adapters import ContinuousRunController, FactoryLoopAdapter
from jiuwenswarm.gateway.channel_manager.web.factory_cockpit_http import (
    FactoryCockpitService,
    attach_cockpit_routes,
)


def _write_persisted_campaign(
    wave_root: Path,
    campaign_id: str,
    *,
    status: str = 'running',
    create_lock: bool = True,
) -> tuple[Path, Path]:
    campaigns_dir = wave_root / '.campaigns'
    campaigns_dir.mkdir(parents=True, exist_ok=True)
    wave_id = f'gui-wave-{campaign_id}-iter1'
    now = time.time() - 60.0
    payload = {
        'schema': 'factory.continuous-run/1',
        'campaign_id': campaign_id,
        'prompt': 'Optimize Granite-4.0-H-Tiny decode throughput on bluezone-sm89',
        'target_profile': 'bluezone-sm89',
        'dimension_shape': '4x1x4',
        'iterations_k': 2,
        'deliveries_per_run': 16,
        'total_deliveries_budget': 32,
        'model_id': 'model/qwen2.5-1.5b-instruct',
        'status': status,
        'current_iteration': 1,
        'completed_iterations': 0,
        'stop_after_current': False,
        'wave_id': wave_id,
        'created_at': now,
        'updated_at': now,
        'updated_at_iso': '2026-12-23T15:39:05+00:00',
        'iterations': [
            {
                'iteration': 1,
                'status': 'running' if status == 'running' else status,
                'wave_id': wave_id,
                'started_at': now,
                'finished_at': None,
                'note': '',
            },
            {
                'iteration': 2,
                'status': 'pending',
                'wave_id': None,
                'started_at': None,
                'finished_at': None,
                'note': '',
            },
        ],
        'wave_attempts': [
            {
                'attempt_id': 'attempt-' + ('a' * 32),
                'campaign_id': campaign_id,
                'wave_id': wave_id,
                'iteration': 1,
                'started_at': now,
                'source': 'recorded',
                'status': 'running',
                'stage': 'planner',
                'terminal': False,
            }
        ],
    }
    camp_path = campaigns_dir / f'{campaign_id}.json'
    camp_path.write_text(json.dumps(payload, indent=2) + '\n', encoding='utf-8')
    lock_path = wave_root / f'.gui-wave-{wave_id}.lock'
    if create_lock:
        lock_path.write_text('', encoding='utf-8')
    return camp_path, lock_path


def test_stop_after_current_cleans_up_orphaned_persisted_campaign_after_restart(tmp_path: Path):
    """After a Cockpit restart, stopping a persisted 'running' campaign whose worker exited
    must succeed (HTTP 200), mark it stopped_gracefully on disk, and clear active_campaign_ids.
    """
    store_root = tmp_path / 'studio-runs'
    wave_root = store_root / 'm2-clean'
    cid = 'crun-9422419a377f'
    camp_path, _lock_path = _write_persisted_campaign(wave_root, cid, status='running', create_lock=True)

    app = FastAPI()
    service = FactoryCockpitService(wave_executor=SimpleNamespace(root=store_root, reviewer_blocker=lambda: None))
    # Before stop: persisted campaign is visible as active from disk even though memory is empty.
    before = service.continuous_controller.status()
    assert cid in before['active_campaign_ids']

    attach_cockpit_routes(app, service)
    client = TestClient(app, base_url='http://127.0.0.1')

    resp = client.post(f'/api/factory/cockpit/continuous-runs/{cid}/stop-after-current')
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body['campaign_id'] == cid
    assert body['status'] == 'stopped_gracefully'
    assert body['stop_after_current'] is True
    assert body['iterations'][0]['status'] == 'failed'
    assert body['iterations'][1]['status'] == 'skipped'
    assert body['wave_attempts'][0]['status'] == 'abandoned'

    # Persisted on disk and no longer active on subsequent status polls.
    on_disk = json.loads(camp_path.read_text(encoding='utf-8'))
    assert on_disk['status'] == 'stopped_gracefully'
    assert on_disk['stop_after_current'] is True
    after = service.continuous_controller.status()
    assert cid not in after['active_campaign_ids']


@pytest.mark.skipif(os.name == 'nt', reason='POSIX flock liveness test')
def test_stop_after_current_marks_persisted_campaign_stopping_when_external_worker_holds_lock(tmp_path: Path):
    """When an external worker still holds the wave lock after a Cockpit restart, stop-after-current
    must record stopping_after_current and skip future iterations without killing the running iteration.
    """
    import fcntl

    store_root = tmp_path / 'studio-runs'
    wave_root = store_root / 'm2-clean'
    cid = 'crun-112233445566'
    camp_path, lock_path = _write_persisted_campaign(wave_root, cid, status='running', create_lock=True)

    adapter = FactoryLoopAdapter(extra_store_dirs=[store_root])
    controller = ContinuousRunController(factory_adapter=adapter)

    fd = os.open(lock_path, os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        res = controller.stop_after_current(cid)
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)

    assert res['status'] == 'stopping_after_current'
    assert res['stop_after_current'] is True
    assert res['iterations'][0]['status'] == 'running'
    assert res['iterations'][1]['status'] == 'skipped'
    on_disk = json.loads(camp_path.read_text(encoding='utf-8'))
    assert on_disk['status'] == 'stopping_after_current'


def test_stop_after_current_still_returns_404_for_unknown_or_symlinked_campaign(tmp_path: Path):
    store_root = tmp_path / 'studio-runs'
    wave_root = store_root / 'm2-clean'
    campaigns_dir = wave_root / '.campaigns'
    campaigns_dir.mkdir(parents=True, exist_ok=True)

    outside = tmp_path / 'outside.json'
    outside.write_text(json.dumps({'schema': 'factory.continuous-run/1', 'campaign_id': 'crun-abcdef012345'}), encoding='utf-8')
    (campaigns_dir / 'crun-abcdef012345.json').symlink_to(outside)

    app = FastAPI()
    service = FactoryCockpitService(wave_executor=SimpleNamespace(root=store_root, reviewer_blocker=lambda: None))
    attach_cockpit_routes(app, service)
    client = TestClient(app, base_url='http://127.0.0.1')

    for bad_id in ('crun-000000000000', 'crun-abcdef012345', '../etc/passwd'):
        resp = client.post(f'/api/factory/cockpit/continuous-runs/{bad_id}/stop-after-current')
        assert resp.status_code == 404
        if bad_id != '../etc/passwd':
            assert resp.json()['detail'] == f'Unknown continuous run campaign: {bad_id}'
