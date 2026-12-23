"""Exercise the optional Lab Manager device queue through the offline Cockpit."""
import os
import sys
from socket import socket

from fastapi.testclient import TestClient
import pytest

import test_cockpit_ux_e2e as ux
from deploy.factory.cockpit_tailnet_server import _parse_args, create_cockpit_app
from jiuwenswarm.factory import cockpit_adapters
from jiuwenswarm.factory.lab_mailbox import now
from test_cockpit_ux_e2e import browser  # noqa: F401
from test_lab_device_dispatch import cluster, heart, rid, send  # noqa: F401

ACTIVE = 'labreq-0123456789abcdef01234567'
RETAINED = 'labreq-0123456789abcdef89abcdef'


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    for name in tuple(os.environ):
        if name.startswith(('FACTORY_', 'RSI_')):
            monkeypatch.delenv(name)
    monkeypatch.setenv('HOME', str(tmp_path))


@pytest.fixture
def gateway(tmp_path, monkeypatch):
    device = dict(profile='bluezone-sm89', lease_owner=None, gpu_uuid=None, free_vram_bytes=None,
                  observed_at='2026-12-15T14:01:21Z', queue_depth=0)
    queue = dict(
        devices=[
            dict(device, target_id='bluezone-0', state='busy', lease_owner=ACTIVE, queue_depth=2,
                 gpu_uuid='GPU-00000000-1111-2222-3333-444444444444', free_vram_bytes=7 << 30, internal='private'),
            dict(device, target_id='bluezone-1', state='idle', gpu_uuid='GPU-00000000-1111-2222-3333-555555555555',
                 free_vram_bytes=0),
            dict(device, target_id='spark-a', profile='spark-gb10', state='stale', available_unified_bytes=83 << 30),
            dict(device, target_id='spark-b', profile='spark-gb10', state='offline', lease_owner=RETAINED,
                 observed_at=None),
        ],
        pending=[
            dict(request_id='req-wait', target_id=None, state='queued'),
            dict(request_id='req-pinned', target_id=None, target_affinity='bluezone-0', state='queued'),
            dict(request_id=ACTIVE, target_id='bluezone-0', state='active'),
            dict(request_id=RETAINED, target_id='spark-b', state='active'),
        ],
        deliveries=[dict(request_id='req-assigned', target_id='bluezone-0', state='requested')],
        unavailable_targets=['spark-b'],
    )

    def remote(url, method, path, **kwargs):
        data = {'/v1/health': {}, '/v1/requests': {'requests': []}, '/v1/queue': queue}
        return (200, data[path]) if path in data else (404, {})

    monkeypatch.setattr(cockpit_adapters, '_http_json', remote)
    app = create_cockpit_app(dist_dir=ux.DIST, lab_url='http://lab.test', rsi_url='', rsi_ops_dir=tmp_path / 'rsi')
    with TestClient(app, base_url=ux.OFFLINE_ORIGIN) as client:
        yield client, queue


def test_endpoint_credentials_follow_normalized_lab_url(monkeypatch):
    monkeypatch.setenv('FACTORY_LAB_TOKEN', 'factory-token')
    monkeypatch.setenv('FACTORY_LAB_RSI_TOKEN', 'rsi-token')
    url = 'http://lab.test:19225/manager'
    configured = cockpit_adapters.LabBridgeAdapter(manager_url=url + '/')
    same = configured.for_endpoint(f' {url}/// ', '')
    assert same._resolved_url() == url
    assert same.secrets() == ('factory-token', 'rsi-token')
    for other in ('http://lab.test:19225/other', 'https://lab.test:19225/manager', 'http://other.test:19225/manager'):
        assert same.for_endpoint(other, '').secrets() == ()
        assert same.for_endpoint(other, 'new-token').secrets() == ('new-token',)
    assert configured.secrets() == ('factory-token', 'rsi-token')

    preview = cockpit_adapters.LabBridgeAdapter(manager_url=url, queue_token='viewer-key')
    assert preview.for_endpoint(url + '/', '').secrets() == ('viewer-key',)
    assert preview.for_endpoint(url + '/different', '').secrets() == ()
    assert preview._remote_headers() == {}


def test_read_only_queue_uses_only_explicit_manager_credentials(cluster, monkeypatch):
    manager, api, workers = cluster
    send(api, 1, target_affinity='pc-b')
    send(api, 2)
    monkeypatch.setenv('FACTORY_LAB_TOKEN_FILE', str(manager.factory_token_file))
    monkeypatch.setenv('FACTORY_LAB_MANAGER_URL', api.url)
    path = '/api/factory/cockpit/lab/requests'
    settings = dict(dist_dir=ux.DIST, lab_url=api.url, rsi_url='', read_only=True)
    with TestClient(create_cockpit_app(**settings)) as client:
        lab = client.get(path).json()
        assert lab['gateway_capabilities']['health']
        assert not lab['gateway_capabilities']['queue']

    # A preview may publish device counts, without authorizing history, downloads, or writes.
    reads = []
    http = cockpit_adapters._http_json

    def trace(url, method, route, **kwargs):
        if (kwargs.get('headers') or {}).get('Authorization'):
            reads.append((url, method, route))
        return http(url, method, route, **kwargs)

    monkeypatch.setattr(cockpit_adapters, '_http_json', trace)
    app = create_cockpit_app(**settings, lab_queue_token_file=manager.factory_token_file)
    with TestClient(app) as client:
        lab = client.get(path).json()
        assert lab['gateway_capabilities']['queue'] and not lab['gateway_capabilities']['requests']
        assert lab['summary']['queue_depth'] == 2 and lab['queue']['shared_pending'] == 1
        assert len(lab['queue']['devices']) == 4
        assert lab['queue']['deliveries'] == []
        assert all(not d['lease_owner'] and not d['gpu_uuid'] for d in lab['queue']['devices'])
        assert rid(1) not in str(lab['queue']) and rid(2) not in str(lab['queue'])
        config = '/api/factory/cockpit/remote-lab/config'
        assert not client.get(config).json()['has_token']
        assert client.post(config, json={'lab_url': 'http://other.test'}).status_code == 403
        assert client.post('/api/factory/cockpit/continuous-runs', json={}).status_code == 403
        client.get(path + '/' + rid(1))
        assert reads == [(api.url, 'GET', '/v1/queue')]

        heart(workers['pc-b'], 0)  # Two targets now name the same GPU.
        manager.dispatcher.tick()
        lab = client.get(path).json()
        assert lab['summary']['running_count'] == 1
        assert lab['summary']['online_devices'] == 3
        assert not lab['queue']['deliveries']
        assert rid(1) not in str(lab['queue']) and rid(2) not in str(lab['queue'])
        assert 'GPU-12345678' not in str(lab['queue'])
        assert reads == [(api.url, 'GET', '/v1/queue')] * 2


@pytest.mark.parametrize('status, reason', [(403, 'token file'), (200, 'delivery receipts')])
def test_queue_preview_withholds_protected_history(monkeypatch, status, reason):
    def remote(url, method, path, **kwargs):
        if path == '/v1/queue':
            return status, {'deliveries': [{'request_id': 'private'}], 'unavailable_targets': ['private']}
        return 401, {}

    monkeypatch.setattr(cockpit_adapters, '_http_json', remote)
    viewer = cockpit_adapters.LabBridgeAdapter(manager_url='http://lab.test', queue_token='viewer-key')
    lab = viewer.collect()
    assert not lab['gateway_capabilities']['queue']
    assert 'private' not in str(lab)
    assert reason in lab['queue']['unavailable_reason']


def test_queue_preview_cli_requires_operator_selected_url(tmp_path, monkeypatch):
    monkeypatch.setenv('FACTORY_LAB_MANAGER_URL', 'http://inherited.test')
    monkeypatch.setattr(sys, 'argv', ['viewer'])
    assert _parse_args().lab_url == 'http://inherited.test'
    key = tmp_path / 'queue.key'
    args = ['viewer', '--lab-queue-token-file', str(key)]
    monkeypatch.setattr(sys, 'argv', args)
    with pytest.raises(SystemExit, match='2'):
        _parse_args()
    args.extend(['--lab-url', 'http://manager.test'])
    assert _parse_args().lab_queue_token_file == key
    assert _parse_args().lab_url == 'http://manager.test'
    args.append('--allow-writes')
    with pytest.raises(SystemExit, match='2'):
        _parse_args()


def test_queue_preview_requires_an_explicit_read_only_destination(tmp_path, monkeypatch):
    key = tmp_path / 'queue.key'
    key.write_text('sample-token')
    monkeypatch.setenv('FACTORY_LAB_MANAGER_URL', 'http://inherited.test')
    for settings in ({}, {'lab_url': ''}, {'lab_url': 'file:///tmp'}, {'lab_url': 'https://host?query'},
                     {'lab_url': 'http://host', 'read_only': False},
                     {'lab_url': 'http://host', 'use_lab_credentials': True},
                     {'lab_url': 'http://host', 'remote_cockpit_proxy': True},
                     {'lab_url': 'http://host', 'dist_dir': tmp_path}):
        with pytest.raises(ValueError):
            create_cockpit_app(**settings, lab_queue_token_file=key)
    for value in ('  ', 'invalid\nkey'):
        key.write_text(value)
        with pytest.raises(ValueError):
            create_cockpit_app(lab_url='http://host', lab_queue_token_file=key)


def test_connect_lab_requires_protected_manager_access(cluster, tmp_path, monkeypatch):
    manager, api, _ = cluster
    base = '/api/factory/cockpit/remote-lab'
    app = create_cockpit_app(dist_dir=ux.DIST, lab_url=api.url, rsi_url='', read_only=False,
                             extra_stores=[tmp_path], rsi_ops_dir=tmp_path / 'rsi')
    with TestClient(app, base_url=ux.OFFLINE_ORIGIN) as client:
        def probe(**kwargs):
            payload = {'lab_url': api.url + '/', **kwargs}
            return client.post(base + '/test', json=payload).json()

        # Manager targets are public, but the queue requires the Factory role.
        for token, status in [('', 401), ('wrong-credential', 401), ('rsi', 403)]:
            result = probe(token=token)
            assert not result['ok'] and not result['auth_ok'] and result['reachable']
            assert result['status'] == 'auth_failed' and result['http_status'] == status
            assert str(status) in result['error'] and 'wrong-credential' not in result['error']
        monkeypatch.setenv('FACTORY_LAB_TOKEN_FILE', str(tmp_path / 'absent'))
        assert not client.get(base + '/config').json()['has_token']
        monkeypatch.setenv('FACTORY_LAB_TOKEN_FILE', str(manager.factory_token_file))
        verified = probe()
        assert verified['ok'] and verified['auth_ok'] and verified['targets_count'] == 4
        assert not probe(token='wrong-credential')['ok']
        assert client.get('/api/factory/cockpit/lab/requests').json()['queue']['devices']
        # A direct mailbox at another URL accepts the same Factory token. It
        # must not receive that credential from a blank test or a blank save.
        mailbox = manager.targets_cfg['pc-a']['mailbox_url']
        assert probe(lab_url=mailbox)['http_status'] == 401
        worker = probe(lab_url=mailbox, token='worker')
        assert worker['status'] == 'auth_failed' and not worker['ok'] and not worker['auth_ok']
        receipts = probe(lab_url=mailbox, token='factory')
        assert receipts['ok'] and 'delivery receipts' in receipts['summary']
        assert client.get(base + '/config').json()['lab_url'] == api.url
        saved = client.post(base + '/config', json={'lab_url': mailbox}).json()['config']
        assert not saved['has_token']
        assert probe(lab_url=mailbox)['http_status'] == 401
        assert not os.environ.get('FACTORY_LAB_MANAGER_URL')
        assert '401' in client.get('/api/factory/cockpit/lab/requests').json()['queue']['unavailable_reason']


@pytest.mark.parametrize('code, body, expected', [
    (200, {'raw': '<html>private</html>'}, 'Invalid queue response'),
    (200, {'targets': []}, 'Invalid queue response'),
    (200, {'deliveries': ['private']}, 'Invalid queue response'),
    (200, {'devices': [dict(target_id='pc', state='idle', queue_depth=2**53)], 'pending': []},
     'Invalid queue response'),
    (200, {'devices': [dict(target_id='pc', state='idle', queue_depth=2**53 - 1)],
           'pending': [dict(request_id='extra', state='queued')]}, 'Invalid queue response'),
    (200, {'devices': [], 'pending': [dict(request_id='test', state='active', target_id={})]},
     'Invalid queue response'),
    (302, {}, 'HTTP 302'),
    (404, {}, 'HTTP 404'),
    (503, {'error': 'private'}, 'HTTP 503'),
    (None, None, 'network'),
])
def test_connect_lab_rejects_unusable_queue(gateway, monkeypatch, code, body, expected):
    def remote(url, method, path, **kwargs):
        if path == '/v1/queue':
            if code is None:
                raise TimeoutError('private')
            return code, body
        return 200, {'targets': []}

    monkeypatch.setattr(cockpit_adapters, '_http_json', remote)
    result = cockpit_adapters.LabBridgeAdapter(manager_url='http://lab.test').test_queue_access()
    assert not result['ok'] and not result['auth_ok']
    assert result['reachable'] == bool(code)
    assert expected in result['error'] and 'private' not in result['error']
    client, _ = gateway
    lab = client.get('/api/factory/cockpit/lab/requests').json()
    assert not lab['gateway_capabilities']['queue']
    assert lab['queue']['unavailable_reason'] == result['error']


@pytest.mark.parametrize('health_status', [404, 503, None])
@pytest.mark.parametrize('requests_status', [200, 503])
def test_queue_and_request_index_survive_health_failure(monkeypatch, health_status, requests_status):
    def remote(url, method, path, **kwargs):
        if path == '/v1/health':
            if health_status is None:
                raise TimeoutError('private')
            return health_status, {'error': 'private'}
        if path == '/v1/queue':
            return 200, {'devices': [], 'pending': [{'request_id': 'job', 'state': 'queued'}]}
        if path == '/v1/requests':
            return requests_status, {'requests': ['job']}
        return 404, {}

    monkeypatch.setattr(cockpit_adapters, '_http_json', remote)
    adapter = cockpit_adapters.LabBridgeAdapter(manager_url='http://lab.test')
    assert adapter.test_queue_access()['ok']
    lab = adapter.collect()
    caps = lab['gateway_capabilities']
    assert lab['status'] == 'live' and caps['queue']
    assert not caps['health'] and lab['health'] == {}
    assert lab['queue']['shared_pending'] == 1
    assert caps['requests'] == (requests_status == 200)
    assert [item['request_id'] for item in lab['requests']] == (['job'] if requests_status == 200 else [])


@pytest.mark.parametrize('status, body, reason', [
    (401, {'error': 'private'}, 'HTTP 401'),
    (200, {'deliveries': []}, 'Only delivery receipts'),
    (200, {'devices': [], 'pending': 'bad'}, 'Invalid queue response'),
])
def test_queue_result_survives_missing_indexes_and_stored_history(monkeypatch, status, body, reason):
    def remote(url, method, path, **kwargs):
        if path == '/v1/queue':
            return status, body
        return (404 if path == '/v1/health' else 503), {'error': 'private'}

    monkeypatch.setattr(cockpit_adapters, '_http_json', remote)
    adapter = cockpit_adapters.LabBridgeAdapter(manager_url='http://lab.test')
    stored = [dict(request_id='prior', state='reported', source='factory_sqlite')]
    lab = adapter.collect(stored_lab_requests=stored)
    assert lab['requests'] == stored
    assert reason in lab['queue']['unavailable_reason']
    assert 'private' not in str(lab)
    assert lab['gateway_capabilities']['queue'] == adapter.test_queue_access()['ok']
    assert lab['status'] == ('live' if 'deliveries' in body else 'degraded_file_fallback')


def test_cockpit_tracks_real_manager_assignments_and_offline_leases(cluster, tmp_path, monkeypatch):
    manager, api, workers = cluster
    heart(workers['pc-a'], 1)  # Two mailbox names share one GPU. Only pc-b owns the request.
    spark = workers['spark-a']
    spark.publish_device(dict(spark.device(), observed_at=now(), profile='spark-gb10',
                              free_vram_bytes=None, available_unified_bytes=81 << 30))
    send(api, 1, target_affinity='pc-b')
    send(api, 2)
    send(api, 3, target_affinity='pc-b')
    monkeypatch.setenv('FACTORY_LAB_TOKEN_FILE', str(manager.factory_token_file))
    app = create_cockpit_app(dist_dir=ux.DIST, lab_url=api.url, rsi_url='', rsi_ops_dir=tmp_path / 'rsi',
                             read_only=False)
    with TestClient(app, base_url=ux.OFFLINE_ORIGIN) as client, socket() as offline:
        queued = client.get('/api/factory/cockpit/lab/requests').json()
        assert queued['summary']['queue_depth'] == 3 and queued['queue']['shared_pending'] == 1
        manager.dispatcher.tick()
        offline.bind(('127.0.0.1', 0))  # Owned but never listening.
        manager.targets_cfg['pc-b']['mailbox_url'] = f'http://127.0.0.1:{offline.getsockname()[1]}'
        reads = []
        http = cockpit_adapters._http_json

        def trace(url, method, path, **kwargs):
            if path.startswith(f'/v1/requests/{rid(1)}/'):
                reads.append(path.rsplit('/', 1)[1])
            return http(url, method, path, **kwargs)

        monkeypatch.setattr(cockpit_adapters, '_http_json', trace)
        snapshot = client.get('/api/factory/cockpit/snapshot').json()
        lab = snapshot['loops']['lab']
        assert reads == ['package']  # The Manager still has it. Worker-only reads would time out.
        devices = {d['target_id']: d for d in lab['queue']['devices']}
        assert len(devices) == 4 and snapshot['kpi']['lab']['online_devices'] == 3
        assert devices['spark-a']['available_unified_bytes'] == 81 << 30
        assert devices['spark-a']['free_vram_bytes'] is None
        assert devices['pc-b']['state'] == 'offline' and devices['pc-b']['queue_depth'] == 1
        assert devices['pc-b']['lease_owner'] == devices['pc-a']['lease_owner'] == rid(1)
        assert lab['summary']['queue_depth'] == 2 and lab['summary']['running_count'] == 1
        assigned = next(item for item in lab['requests'] if item['request_id'] == rid(1))
        assert assigned['target_id'] == 'pc-b' and assigned['accepted_by'] is None


def test_snapshot_separates_shared_work_from_assigned_deliveries(gateway):
    client, source = gateway
    snapshot = client.get('/api/factory/cockpit/snapshot').json()
    lab = snapshot['loops']['lab']
    assert lab['source'] == 'lab_loop_gateway'
    assert lab['queue'] == client.get('/api/factory/cockpit/lab/requests').json()['queue']
    assert lab['queue']['shared_pending'] == 1
    assert lab['queue']['deliveries'] == source['deliveries']
    assert lab['queue']['unavailable_targets'] == ['spark-b']
    assert 'internal' not in lab['queue']['devices'][0]
    assert lab['queue']['devices'][2]['available_unified_bytes'] == 83 << 30
    assert lab['queue']['devices'][2]['free_vram_bytes'] is None
    assert snapshot['kpi']['lab']['queue_depth'] == 3
    assert snapshot['kpi']['lab']['running_count'] == 2
    assert snapshot['kpi']['lab']['online_devices'] == 2


def test_queue_only_gateway_keeps_blocked_and_duplicate_jobs_distinct(gateway, monkeypatch):
    client, source = gateway
    source['pending'].extend([source['pending'][0], dict(request_id='req-blocked', target_id=None, state='blocked')])
    source['devices'].append(dict(source['devices'][1], target_id='same-physical-gpu'))
    remote = cockpit_adapters._http_json

    def without_requests(url, method, path, **kwargs):
        return (503, {}) if path == '/v1/requests' else remote(url, method, path, **kwargs)

    monkeypatch.setattr(cockpit_adapters, '_http_json', without_requests)
    lab = client.get('/api/factory/cockpit/lab/requests').json()
    assert lab['queue']['shared_pending'] == 2
    assert lab['summary']['queue_depth'] == 4
    assert lab['summary']['online_devices'] == 2


def test_request_index_survives_queue_auth_failure_without_health(monkeypatch):
    def remote(url, method, path, **kwargs):
        if path == '/v1/requests':
            return 200, {'requests': ['request-a', {'request_id': 'request-b'}, 'request-a']}
        if path == '/v1/queue':
            return 403, {'error': 'private'}
        return 404, {}

    monkeypatch.setattr(cockpit_adapters, '_http_json', remote)
    lab = cockpit_adapters.LabBridgeAdapter(manager_url='http://lab.test').collect()
    assert lab['gateway_capabilities']['requests']
    assert not lab['gateway_capabilities']['queue']
    assert 'HTTP 403' in lab['queue']['unavailable_reason']
    assert 'private' not in str(lab)
    assert sorted(item['request_id'] for item in lab['requests']) == ['request-a', 'request-b']
    assert lab['summary']['online_devices'] == 0


def test_offline_lab_does_not_retry_each_optional_index(monkeypatch):
    paths = []

    def offline(url, method, path, **kwargs):
        paths.append(path)
        raise TimeoutError('private')

    monkeypatch.setattr(cockpit_adapters, '_http_json', offline)
    lab = cockpit_adapters.LabBridgeAdapter(manager_url='http://lab.test').collect()
    assert sorted(paths) == ['/v1/health', '/v1/queue', '/v1/requests', '/v1/targets']
    assert lab['status'] == 'degraded_offline'
    assert 'network' in lab['queue']['unavailable_reason']
    assert not any(lab['gateway_capabilities'].values())


def test_one_bad_mailbox_does_not_hide_other_requests_or_queue(monkeypatch):
    def remote(url, method, path, **kwargs):
        if path == '/v1/queue':
            return 200, {'devices': [], 'pending': []}
        if path == '/v1/requests':
            return 200, {'requests': ['good', 'bad']}
        if path == '/v1/requests/bad/messages':
            return 200, {'messages': [{'malformed': 'private'}]}
        return 404, {}

    monkeypatch.setattr(cockpit_adapters, '_http_json', remote)
    stored = [dict(request_id='bad', state='reported', source='factory_sqlite')]
    lab = cockpit_adapters.LabBridgeAdapter(manager_url='http://lab.test').collect(stored_lab_requests=stored)
    assert lab['gateway_capabilities']['queue'] and not lab['gateway_capabilities']['requests']
    assert {r['request_id']: r['source'] for r in lab['requests']} == {'bad': 'factory_sqlite', 'good': 'lab_http'}
    assert 'private' not in str(lab)


@pytest.mark.parametrize('legacy', [True, False])
def test_bad_or_legacy_device_data_preserves_delivery_history(gateway, legacy):
    client, source = gateway
    if legacy:
        del source['devices'], source['pending']
    else:
        source['devices'][0]['queue_depth'] = True
    queue = client.get('/api/factory/cockpit/lab/requests').json()['queue']
    reason = queue.pop('unavailable_reason')
    assert ('delivery receipts' if legacy else 'Invalid queue response') in reason
    assert queue == dict(deliveries=source['deliveries'], unavailable_targets=['spark-b'])


@pytest.mark.skipif(not (ux.DIST / 'index.html').is_file(), reason='Build the Cockpit SPA first')
def test_queue_preview_in_browser(browser, cluster, tmp_path):
    from playwright.sync_api import expect

    manager, api, _ = cluster
    send(api, 1, target_affinity='pc-b')
    manager.dispatcher.tick()
    manager.factory_token_file = tmp_path / 'viewer.token'
    manager.factory_token_file.write_text('queue-browser-test-credential')
    app = create_cockpit_app(dist_dir=ux.DIST, lab_url=api.url, rsi_url='',
                             lab_queue_token_file=manager.factory_token_file)
    with TestClient(app, base_url=ux.OFFLINE_ORIGIN) as client:
        response = client.get('/api/factory/cockpit/snapshot')
        assert 'queue-browser-test-credential' not in response.text
        assert rid(1) not in str(response.json()['loops']['lab']['queue'])
        page = browser.new_page(viewport={'width': 1280, 'height': 800}, service_workers='block')
        try:
            page.route('**/*', ux.OfflineCockpit(client).route)
            page.route_web_socket('**/*', lambda socket: socket.close())
            page.goto(ux.OFFLINE_ORIGIN + '/optimize')
            page.get_by_test_id('cockpit-nav-lab').click()
            expect(page.get_by_test_id('factory-runs-lab-manager-status')).to_have_text('Queue live')
            device = page.get_by_test_id('factory-runs-lab-device-pc-b')
            expect(device).to_be_visible()
            expect(device).not_to_contain_text(rid(1))
            expect(page.get_by_test_id('factory-runs-lab-history-unavailable')).to_be_visible()
            expect(page.get_by_test_id('factory-runs-lab-queue-unavailable')).to_have_count(0)
        finally:
            page.close()


@pytest.mark.skipif(not (ux.DIST / 'index.html').is_file(), reason='Build the Cockpit SPA first')
def test_connect_lab_recovers_live_queue_in_browser(browser, cluster, tmp_path):
    from playwright.sync_api import expect

    manager, api, _ = cluster
    send(api, 1, target_affinity='pc-b')
    manager.dispatcher.tick()
    # Keep the Manager credential distinct from both the worker token and the
    # literal "factory" keys in the snapshot, which would be redacted.
    credential = 'cockpit-queue-test-credential'
    manager.factory_token_file = tmp_path / 'cockpit.token'
    manager.factory_token_file.write_text(credential)
    app = create_cockpit_app(dist_dir=ux.DIST, lab_url=api.url, rsi_url='', read_only=False,
                             extra_stores=[tmp_path], rsi_ops_dir=tmp_path / 'rsi')
    with TestClient(app, base_url=ux.OFFLINE_ORIGIN) as client:
        backend = ux.OfflineCockpit(client)
        prefix = ux.OFFLINE_ORIGIN + '/api/factory/cockpit/remote-lab/'

        def route_lab(route):
            req = route.request
            if req.method == 'POST' and req.url in (prefix + 'test', prefix + 'config'):
                response = client.post(req.url, json=req.post_data_json)
                assert credential not in response.text
                route.fulfill(status=response.status_code, json=response.json())
            else:
                backend.route(route)

        page = browser.new_page(viewport={'width': 1280, 'height': 800}, service_workers='block')
        try:
            page.route('**/*', route_lab)
            page.route_web_socket('**/*', lambda socket: socket.close())
            page.goto(ux.OFFLINE_ORIGIN + '/software-factory/cockpit?loop=lab')
            notice = page.get_by_test_id('factory-runs-lab-queue-unavailable')
            expect(notice).to_contain_text('HTTP 401')
            expect(page.get_by_text('Lab Status: Health reachable', exact=True)).to_be_visible()
            page.get_by_test_id('cockpit-connect-lab-btn').click()
            expect(page.get_by_test_id('connect-lab-url-input')).to_have_value(api.url)
            for token, message in [('rsi', 'HTTP 403'), (credential, 'Connected')]:
                page.get_by_test_id('connect-lab-token-input').fill(token)
                page.get_by_test_id('connect-lab-test-btn').click()
                expect(page.get_by_test_id('connect-lab-status-banner')).to_contain_text(message)
            page.get_by_test_id('connect-lab-save-btn').click()
            expect(page.get_by_test_id('factory-runs-lab-device-pc-b')).to_contain_text(rid(1))
            expect(page.get_by_text('Lab Status: Queue live', exact=True)).to_be_visible()
            expect(notice).to_have_count(0)
        finally:
            page.close()


@pytest.mark.skipif(not (ux.DIST / 'index.html').is_file(), reason='Build the Cockpit SPA first')
def test_overview_distinguishes_device_queue_from_stored_requests(browser, gateway, monkeypatch):
    from playwright.sync_api import expect

    client, queue = gateway
    collect = cockpit_adapters.FactoryLoopAdapter.collect
    remote = cockpit_adapters._http_json
    queue_response = (401, {})
    request_response = (401, {})

    def with_history(factory):
        data = collect(factory)
        data['stored_lab_requests'] = [
            dict(request_id=rid(i), source='factory_sqlite', state='requested') for i in (1, 2)
        ]
        return data

    def manager(url, method, path, **kwargs):
        if path == '/v1/requests':
            return request_response
        if path == '/v1/queue':
            return queue_response
        if path == '/v1/targets':
            return 200, {'targets': [{'target_id': 'pc-a', 'health': {'reachable': True}}]}
        return remote(url, method, path, **kwargs)

    monkeypatch.setattr(cockpit_adapters.FactoryLoopAdapter, 'collect', with_history)
    monkeypatch.setattr(cockpit_adapters, '_http_json', manager)
    snapshot = client.get('/api/factory/cockpit/snapshot').json()
    assert snapshot['loops']['lab']['status'] == 'live'
    assert snapshot['kpi']['lab']['queue_depth'] == 2  # Keep the legacy receipt count for API clients.

    page = browser.new_page(viewport={'width': 1280, 'height': 800}, service_workers='block')
    try:
        page.route('**/*', ux.OfflineCockpit(client).route)
        page.route_web_socket('**/*', lambda socket: socket.close())
        page.goto(ux.OFFLINE_ORIGIN + '/software-factory/cockpit')
        page.get_by_test_id('cockpit-poll-toggle').click()
        card = page.get_by_test_id('factory-runs-lab-kpi-summary')
        diagram = page.get_by_test_id('factory-runs-lab-queue-summary')
        expect(card).to_contain_text('Queue unavailable')
        expect(diagram).to_contain_text('Queue unavailable')
        card.click()
        notice = page.get_by_test_id('factory-runs-lab-queue-unavailable')
        expect(notice).to_contain_text('last recorded status')
        expect(notice).to_contain_text('HTTP 401')
        expect(notice).to_contain_text('Factory token in Connect Lab')
        expect(page.get_by_test_id('factory-runs-lab-device-count')).to_have_text('Reachable targets · 1')
        queue_response = (403, {})
        page.get_by_test_id('cockpit-refresh-btn').click()
        expect(notice).to_contain_text('HTTP 403')
        page.get_by_role('button', name='Open records (2)').click()
        history = page.get_by_test_id('factory-runs-lab-request-queue-scroll')
        request_id = history.get_by_title(f'Copy full ID: {rid(1)}', exact=True)
        expect(request_id).to_be_visible()
        expect(request_id).to_have_attribute('data-raw-id', rid(1))
        page.get_by_test_id('cockpit-nav-overview').click()

        # A usable device queue is authoritative even when the request index is inaccessible.
        for payload, label in (
            (queue, 'Queue 3'),
            (dict(deliveries=queue['deliveries']), 'Queue unavailable'),
            (dict(devices=[], pending=[queue['pending'][0]]), 'Queue 1'),
            (dict(devices=[], pending=[]), 'Queue 0'),
        ):
            queue_response = (200, payload)
            page.get_by_test_id('cockpit-refresh-btn').click()
            expect(card).to_contain_text(label)
            expect(diagram).to_contain_text(label)
        card.click()
        expect(page.get_by_test_id('factory-runs-lab-shared-pending')).to_contain_text('Shared pending · 0')
        expect(notice).to_have_count(0)
        expect(page.get_by_role('button', name='Open records (2)')).to_be_visible()
        index_notice = page.get_by_test_id('factory-runs-lab-history-unavailable')
        expect(index_notice).to_contain_text('history may be incomplete')
        expect(page.get_by_test_id('factory-runs-lab-manager-status')).to_have_text('Last snapshot')
        expect(page.get_by_text('Lab Status: Last snapshot', exact=True)).to_be_visible()
        request_response = (200, {'requests': []})
        page.get_by_test_id('cockpit-refresh-btn').click()
        expect(index_notice).to_have_count(0)
    finally:
        page.close()


@pytest.mark.skipif(not (ux.DIST / 'index.html').is_file(), reason='Build the Cockpit SPA first')
def test_unindexed_receipts_stay_separate_from_request_history(browser, gateway, monkeypatch):
    from playwright.sync_api import expect

    client, queue = gateway
    queue['deliveries'].extend([
        dict(request_id='old', target_id='spark-b', state='reported', stale=True),
        dict(request_id='req-assigned', target_id='pc-a', state='waiting', stale=True),
    ])
    remote = cockpit_adapters._http_json
    index = (503, {})

    def manager(url, method, path, **kwargs):
        if path == '/v1/health':
            return 404, {}
        if path == '/v1/requests':
            return index
        return remote(url, method, path, **kwargs)

    monkeypatch.setattr(cockpit_adapters, '_http_json', manager)
    page = browser.new_page(service_workers='block')
    try:
        page.route('**/*', ux.OfflineCockpit(client).route)
        page.route_web_socket('**/*', lambda socket: socket.close())
        page.goto(ux.OFFLINE_ORIGIN + '/software-factory/cockpit?loop=lab')
        expect(page.get_by_test_id('factory-runs-lab-manager-status')).to_have_text('Queue live')
        expect(page.get_by_test_id('factory-runs-lab-history-unavailable')).to_be_visible()
        page.get_by_test_id('factory-runs-lab-receipts-toggle').click()
        rows = page.get_by_test_id('factory-runs-lab-receipt')
        expect(rows).to_have_count(2)
        expect(rows.first).to_contain_text('bluezone-0')
        expect(rows.last).to_contain_text('Last recorded')
        expect(page.get_by_role('button', name='Reported (0)')).to_be_visible()
        index = (200, {'requests': ['req-assigned']})
        page.get_by_test_id('cockpit-refresh-btn').click()
        expect(rows).to_have_count(1)
        expect(rows.first).to_contain_text('spark-b')
        expect(page.get_by_test_id('factory-runs-lab-history-unavailable')).to_have_count(0)
    finally:
        page.close()


@pytest.mark.skipif(not (ux.DIST / 'index.html').is_file(), reason='Build the Cockpit SPA first')
def test_lab_panel_shows_device_leases_and_unknowns(browser, gateway):
    from playwright.sync_api import expect

    client, _ = gateway
    page = browser.new_page(viewport={'width': 1280, 'height': 800}, service_workers='block')
    try:
        page.route('**/*', ux.OfflineCockpit(client).route)
        page.route_web_socket('**/*', lambda socket: socket.close())
        page.goto(ux.OFFLINE_ORIGIN + '/software-factory/cockpit?loop=lab')
        expect(page.get_by_test_id('factory-runs-lab-shared-pending')).to_contain_text('Shared pending · 1')
        expect(page.get_by_test_id('factory-runs-lab-queue-unavailable')).to_have_count(0)
        expect(page.get_by_role('columnheader', name='Available memory')).to_be_visible()
        busy = page.get_by_test_id('factory-runs-lab-device-bluezone-0')
        expect(busy.get_by_role('cell')).to_have_text([
            'bluezone-0bluezone-sm89', 'GPU-00000000-1111-2222-3333-444444444444', 'busy', '7.0 GiB VRAM',
            '2', ACTIVE, '2026-12-15 14:01:21',
        ])
        expect(page.get_by_test_id('factory-runs-lab-device-bluezone-1')).to_contain_text('0.0 GiB VRAM')
        spark = page.get_by_test_id('factory-runs-lab-device-spark-a')
        expect(spark).to_contain_text('stale')
        expect(spark.get_by_role('cell').nth(3)).to_have_text('83.0 GiB shared')
        offline = page.get_by_test_id('factory-runs-lab-device-spark-b')
        expect(offline).to_contain_text('offline')
        expect(offline).to_contain_text(RETAINED)
        expect(offline.get_by_role('cell').nth(3)).to_have_text('Unknown')
        expect(page.get_by_test_id('lab-filter-active')).to_have_text('Active (0)')
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    finally:
        page.close()
