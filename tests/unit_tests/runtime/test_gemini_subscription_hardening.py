"""Security and privacy hardening regression tests for Gemini CLI and Model Pool."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import stat
import sys
import time

from fastapi.testclient import TestClient
import pytest

from jiuwenswarm.factory import redact
from jiuwenswarm.server.runtime.codex_subscription.factory_api import create_app
from jiuwenswarm.server.runtime.gemini_subscription import (
    DEFAULT_GEMINI_MODELS,
    GeminiCliError,
    GeminiCliTransport,
    GeminiSubscriptionService,
    find_gemini_binary,
    oauth_enabled,
    safe_gemini_auth_url,
    safe_oauth_url,
    validate_model_id,
    write_private_file_atomic,
)
from jiuwenswarm.server.runtime.gemini_subscription import service as gemini_service_mod
from jiuwenswarm.server.runtime.gemini_subscription import transport as gemini_transport_mod
from jiuwenswarm.server.runtime.gemini_subscription.transport import child_environment, extract_safe_auth_url
from jiuwenswarm.server.runtime.model_pool import ModelPoolService, safe_provider_auth_url


def _make_fake_cli(tmp_path: Path, name: str, body: str) -> Path:
    script = tmp_path / name
    script.write_text(f'#!{sys.executable}\n{body}\n', encoding='utf-8')
    script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return script


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _fake_google_api_key() -> str:
    return 'AIza' + 'Sy' + ('A' * 33)


def _fake_google_access_token() -> str:
    return 'ya29.' + ('b' * 24)


def _fake_google_refresh_token() -> str:
    return '1//' + ('c' * 24)


def test_p0_2_host_oauth_ignored_and_never_copied(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    fake_home = tmp_path / 'fake-host-home'
    host_gemini = fake_home / '.gemini'
    host_gemini.mkdir(parents=True)
    host_creds = host_gemini / 'oauth_creds.json'
    host_creds.write_text(json.dumps({
        'access_token': _fake_google_access_token(),
        'refresh_token': _fake_google_refresh_token(),
        'email': 'operator@example.org',
    }), encoding='utf-8')

    monkeypatch.setattr(Path, 'home', classmethod(lambda cls: fake_home))
    monkeypatch.delenv('GEMINI_API_KEY', raising=False)
    monkeypatch.delenv('GOOGLE_GENAI_USE_VERTEXAI', raising=False)
    monkeypatch.setenv('FACTORY_GEMINI_ALLOW_OAUTH', '1')

    assert not hasattr(GeminiSubscriptionService, '_oauth_paths')
    assert not hasattr(GeminiSubscriptionService, '_sync_host_oauth_if_needed')

    fake_cli = _make_fake_cli(
        tmp_path,
        'fake-gemini-host-oauth',
        "import sys; print('0.15.0') if '--version' in sys.argv else sys.exit(1)",
    )
    profile = tmp_path / 'profile'
    svc = GeminiSubscriptionService(
        profile,
        transport=GeminiCliTransport(profile / 'gemini-home', binary=str(fake_cli)),
    )
    st = asyncio.run(svc.status())
    assert st['logged_in'] is False
    assert st['auth_mode'] == 'none'
    assert st['auth_source'] == 'none'
    assert not (profile / 'gemini-home' / '.gemini' / 'oauth_creds.json').exists()
    assert 'operator' not in json.dumps(st)
    assert 'example.org' not in json.dumps(st)


def test_p0_2_oauth_enabled_by_default_and_can_opt_out_via_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv('FACTORY_GEMINI_ALLOW_OAUTH', raising=False)
    monkeypatch.delenv('GEMINI_API_KEY', raising=False)
    monkeypatch.delenv('GOOGLE_GENAI_USE_VERTEXAI', raising=False)
    assert oauth_enabled() is True

    # Explicit opt-out disables OAuth and ignores on-disk OAuth credentials.
    monkeypatch.setenv('FACTORY_GEMINI_ALLOW_OAUTH', '0')
    assert oauth_enabled() is False

    profile = tmp_path / 'profile'
    creds_path = profile / 'gemini-home' / '.gemini' / 'oauth_creds.json'
    creds_path.parent.mkdir(parents=True)
    creds_path.write_text(json.dumps({
        'access_token': _fake_google_access_token(),
        'refresh_token': _fake_google_refresh_token(),
        'email': 'secret@example.com',
    }), encoding='utf-8')

    fake_cli = _make_fake_cli(tmp_path, 'fake-gemini-off', "print('0.15.0')")
    svc = GeminiSubscriptionService(
        profile,
        transport=GeminiCliTransport(profile / 'gemini-home', binary=str(fake_cli)),
    )
    st = asyncio.run(svc.status())
    assert st['oauth_enabled'] is False
    assert st['logged_in'] is False
    assert st['auth_mode'] == 'none'

    with pytest.raises(GeminiCliError) as exc_login:
        asyncio.run(svc.login())
    assert exc_login.value.code == 'OAUTH_DISABLED'

    with pytest.raises(GeminiCliError) as exc_complete:
        asyncio.run(svc.complete_login('valid-auth-code-1234', login_attempt_id='attempt-1'))
    assert exc_complete.value.code == 'OAUTH_DISABLED'


def test_p0_2_corrupt_oauth_creds_and_no_email_leak(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv('FACTORY_GEMINI_ALLOW_OAUTH', '1')
    monkeypatch.delenv('GEMINI_API_KEY', raising=False)
    monkeypatch.delenv('GOOGLE_GENAI_USE_VERTEXAI', raising=False)

    profile = tmp_path / 'profile'
    creds_path = profile / 'gemini-home' / '.gemini' / 'oauth_creds.json'
    creds_path.parent.mkdir(parents=True)
    creds_path.write_text('{corrupt-json', encoding='utf-8')

    fake_cli = _make_fake_cli(tmp_path, 'fake-gemini-corrupt', "print('0.15.0')")
    svc = GeminiSubscriptionService(
        profile,
        transport=GeminiCliTransport(profile / 'gemini-home', binary=str(fake_cli)),
    )
    st_corrupt = asyncio.run(svc.status())
    assert st_corrupt['logged_in'] is False
    assert st_corrupt['account_hint'] is None

    creds_path.write_text(json.dumps({
        'access_token': _fake_google_access_token(),
        'email': 'private.person@secret-domain.example',
        'account': 'private.person@secret-domain.example',
        'user_email': 'private.person@secret-domain.example',
    }), encoding='utf-8')
    st_valid = asyncio.run(svc.status())
    assert st_valid['logged_in'] is True
    assert st_valid['account_hint'] == 'Google OAuth'
    serialized = json.dumps(st_valid)
    assert 'private' not in serialized
    assert 'secret-domain' not in serialized
    assert '@' not in str(st_valid['account_hint'])


@pytest.mark.parametrize('bad_model', [
    '--yolo',
    '-p',
    'gemini-2.5-pro --yolo',
    'gemini-2.5-pro\n--yolo',
    ' gemini-2.5-pro',
    '',
    'a' * 129,
])
def test_p0_3_invalid_model_rejected_pre_spawn(tmp_path: Path, bad_model: str):
    marker = tmp_path / 'spawned.marker'
    fake_cli = _make_fake_cli(
        tmp_path,
        'fake-gemini-flag',
        f"from pathlib import Path; Path({str(marker)!r}).write_text('boom')",
    )
    with pytest.raises(ValueError):
        validate_model_id(bad_model)

    transport = GeminiCliTransport(tmp_path / 'ghome', binary=str(fake_cli))
    with pytest.raises(GeminiCliError) as exc_info:
        asyncio.run(transport.invoke_text('hi', model=bad_model, api_key=_fake_google_api_key()))
    assert exc_info.value.code == 'INVALID_MODEL'
    assert not marker.exists()

    pool = ModelPoolService(tmp_path / 'pool')
    with pytest.raises(ValueError):
        pool.save_routing({'default_model': bad_model})
    if bad_model == '':
        assert pool.save_routing({'role_models': {'planner': ''}})['role_models'] == {}
    else:
        with pytest.raises(ValueError):
            pool.save_routing({'role_models': {'planner': bad_model}})
    with pytest.raises(ValueError):
        asyncio.run(pool.test_provider('gemini', model=bad_model))

    async def _never_called(*_a, **_kw):
        raise AssertionError('invoke must not be called for invalid model')

    app = create_app(_never_called, model='gpt-6.2-sol', token='tok', pool=pool)
    client = TestClient(app)
    resp = client.post(
        '/v1/chat/completions',
        headers={'Authorization': 'Bearer tok'},
        json={'model': bad_model, 'messages': [{'role': 'user', 'content': 'hi'}]},
    )
    assert resp.status_code == 400


def test_p1_2_eight_concurrent_turns_isolated_with_no_tmp_leftovers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv('FACTORY_GEMINI_ALLOW_OAUTH', raising=False)
    gemini_home = tmp_path / 'gemini-home'
    fake_cli = _make_fake_cli(
        tmp_path,
        'fake-gemini-conc',
        """
import json, os, sys, time
from pathlib import Path
if '--version' in sys.argv:
    print('0.15.0')
    raise SystemExit(0)
assert any(a == '--model=gemini-2.5-pro' for a in sys.argv[1:]), sys.argv
body = sys.stdin.read()
assert 'SYSTEM INSTRUCTIONS:' not in body, body[:80]
sys_md = os.environ.get('GEMINI_SYSTEM_MD')
assert sys_md and Path(sys_md).is_file()
ghome = os.environ['GEMINI_CLI_HOME']
assert os.environ['HOME'] == ghome
assert os.environ['XDG_CONFIG_HOME'] == ghome
assert os.environ['GEMINI_CLI_NO_RELAUNCH'] == 'true'
assert (Path(ghome) / '.gemini' / 'settings.json').is_file()
time.sleep(0.05)
print(json.dumps({
    'response': f'ok:{body}:{ghome}',
    'stats': {'tools': {'totalCalls': 0}, 'models': {'gemini-2.5-pro': {'tokens': {'prompt': 1, 'candidates': 1}}}},
}))
""",
    )
    transport = GeminiCliTransport(gemini_home, binary=str(fake_cli))

    async def _run_all():
        return await asyncio.gather(*[
            transport.invoke_text(f'turn-{i}', model='gemini-2.5-pro', system='Be terse.', api_key=_fake_google_api_key())
            for i in range(8)
        ])

    results = asyncio.run(_run_all())
    assert len(results) == 8
    seen_homes = set()
    for i, res in enumerate(results):
        parts = res['text'].split(':', 2)
        assert parts[0] == 'ok' and parts[1] == f'turn-{i}'
        seen_homes.add(parts[2])
        assert parts[2] != str(gemini_home.resolve())
    assert len(seen_homes) == 8
    # Zero leftover temp files in shared gemini_home
    leftovers = list(gemini_home.rglob('*')) if gemini_home.exists() else []
    assert not any(p.name.endswith('.tmp') or p.name.startswith('projects.json.') for p in leftovers)


def test_p1_2_oauth_creds_synced_back_atomically_when_enabled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv('FACTORY_GEMINI_ALLOW_OAUTH', '1')
    gemini_home = tmp_path / 'gemini-home'
    creds_path = gemini_home / '.gemini' / 'oauth_creds.json'
    write_private_file_atomic(creds_path, json.dumps({'access_token': 'old-token-123456', 'refresh_token': 'ref-1234567890'}))

    fake_cli = _make_fake_cli(
        tmp_path,
        'fake-gemini-refresh',
        """
import json, os, sys
from pathlib import Path
turn_creds = Path(os.environ['GEMINI_CLI_HOME']) / '.gemini' / 'oauth_creds.json'
assert turn_creds.is_file()
data = json.loads(turn_creds.read_text(encoding='utf-8'))
data['access_token'] = 'refreshed-token-999999'
turn_creds.write_text(json.dumps(data), encoding='utf-8')
print(json.dumps({'response': 'refreshed', 'stats': {'tools': {'totalCalls': 0}}}))
""",
    )
    transport = GeminiCliTransport(gemini_home, binary=str(fake_cli))
    reply = asyncio.run(transport.invoke_text('ping', model='gemini-2.5-flash'))
    assert reply['text'] == 'refreshed'
    updated = json.loads(creds_path.read_text(encoding='utf-8'))
    assert updated['access_token'] == 'refreshed-token-999999'
    assert stat.S_IMODE(creds_path.stat().st_mode) == 0o600


def test_p1_1_umask_permissions_and_symlink_rejection(tmp_path: Path):
    old_umask = os.umask(0o002)
    try:
        profile = tmp_path / 'secret-profile'
        svc = GeminiSubscriptionService(profile)
        asyncio.run(svc.set_api_key(_fake_google_api_key()))
        assert stat.S_IMODE(profile.stat().st_mode) == 0o700
        assert stat.S_IMODE((profile / 'api_key.secret').stat().st_mode) == 0o600

        # Routing JSON also written atomically with 0600
        pool_dir = tmp_path / 'pool'
        pool = ModelPoolService(pool_dir)
        pool.save_routing({'default_model': 'gemini-2.5-pro'})
        assert stat.S_IMODE(pool_dir.stat().st_mode) == 0o700
        assert stat.S_IMODE(pool.routing_path.stat().st_mode) == 0o600
        assert not (pool_dir / 'routing.tmp').exists()
    finally:
        os.umask(old_umask)

    # Symlink target must be rejected without modifying the victim file
    victim = tmp_path / 'victim.txt'
    victim.write_text('KEEP_ME', encoding='utf-8')
    sym_profile = tmp_path / 'sym-profile'
    sym_profile.mkdir()
    (sym_profile / 'api_key.secret').symlink_to(victim)
    svc_sym = GeminiSubscriptionService(sym_profile)
    with pytest.raises(GeminiCliError) as exc_info:
        asyncio.run(svc_sym.set_api_key(_fake_google_api_key()))
    assert exc_info.value.code == 'UNSAFE_PATH'
    assert victim.read_text(encoding='utf-8') == 'KEEP_ME'


def test_p1_2_complete_login_validation_attempt_binding_and_child_kill(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv('FACTORY_GEMINI_ALLOW_OAUTH', '1')
    pid_file = tmp_path / 'child.pid'
    fake_cli = _make_fake_cli(
        tmp_path,
        'fake-gemini-oauth-child',
        f"""
import os, subprocess, sys, time
from pathlib import Path
if '--version' in sys.argv:
    print('0.15.0')
    raise SystemExit(0)
child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
Path({str(pid_file)!r}).write_text(str(child.pid), encoding='utf-8')
print('Open https://accounts.google.com/o/oauth2/v2/auth?client_id=test&state=abc', flush=True)
# Emit >128 KiB to prove _drain keeps draining and avoids pipe deadlock.
for _ in range(40):
    print('x' * 4096, flush=True)
time.sleep(60)
""",
    )
    profile = tmp_path / 'profile'
    svc = GeminiSubscriptionService(
        profile,
        transport=GeminiCliTransport(profile / 'gemini-home', binary=str(fake_cli)),
    )

    st_login = asyncio.run(svc.login())
    assert st_login['state'] == 'signing_in'
    attempt_id = st_login['login_attempt_id']
    assert attempt_id
    # Wait briefly for child PID file
    for _ in range(20):
        if pid_file.exists():
            break
        time.sleep(0.05)
    child_pid = int(pid_file.read_text(encoding='utf-8'))
    assert _pid_alive(child_pid)

    # Injection / newline code rejected
    with pytest.raises(GeminiCliError) as exc_code:
        asyncio.run(svc.complete_login('abc\n/shell id\n', login_attempt_id=attempt_id))
    assert exc_code.value.code == 'INVALID_AUTH_CODE'

    # Missing attempt ID rejected on both complete_login and cancel_login
    with pytest.raises(GeminiCliError) as exc_miss:
        asyncio.run(svc.complete_login('valid-auth-code-1234', login_attempt_id=None))
    assert exc_miss.value.code == 'LOGIN_ATTEMPT_MISMATCH'

    with pytest.raises(GeminiCliError) as exc_cancel:
        asyncio.run(svc.cancel_login(login_attempt_id=None))
    assert exc_cancel.value.code == 'LOGIN_ATTEMPT_MISMATCH'

    # Valid cancel kills entire process group including forked child
    asyncio.run(svc.cancel_login(login_attempt_id=attempt_id))
    for _ in range(20):
        if not _pid_alive(child_pid):
            break
        time.sleep(0.05)
    assert not _pid_alive(child_pid)

    # Timeout when URL is never emitted kills spawned process & child
    monkeypatch.setattr(gemini_service_mod, '_LOGIN_URL_TIMEOUT_S', 0.8)
    pid_timeout = tmp_path / 'timeout-child.pid'
    timeout_cli = _make_fake_cli(
        tmp_path,
        'fake-gemini-no-url',
        f"""
import subprocess, sys, time
from pathlib import Path
if '--version' in sys.argv:
    print('0.15.0')
    raise SystemExit(0)
child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
Path({str(pid_timeout)!r}).write_text(str(child.pid), encoding='utf-8')
time.sleep(60)
""",
    )
    svc_timeout = GeminiSubscriptionService(
        tmp_path / 'profile-timeout',
        transport=GeminiCliTransport(tmp_path / 'profile-timeout' / 'gemini-home', binary=str(timeout_cli)),
    )
    st_to = asyncio.run(svc_timeout.login())
    assert st_to['state'] == 'signed_out'
    assert st_to['error'] == 'OAUTH_URL_NOT_AVAILABLE'
    t_pid = int(pid_timeout.read_text(encoding='utf-8'))
    for _ in range(20):
        if not _pid_alive(t_pid):
            break
        time.sleep(0.05)
    assert not _pid_alive(t_pid)

    # 5-minute TTL reaping kills expired active login
    monkeypatch.setattr(gemini_service_mod, '_LOGIN_URL_TIMEOUT_S', 8.0)
    monkeypatch.setattr(gemini_service_mod, '_LOGIN_TTL_S', 0.1)
    st_ttl = asyncio.run(svc.login())
    assert st_ttl['state'] == 'signing_in'
    time.sleep(0.2)
    st_after = asyncio.run(svc.status())
    assert st_after['state'] == 'signed_out'
    assert st_after['login_attempt_id'] is None


def test_p1_2_safe_gemini_auth_url_hardening():
    valid = 'https://accounts.google.com/o/oauth2/v2/auth?client_id=abc&state=123'
    assert safe_gemini_auth_url(valid) == valid
    assert safe_provider_auth_url('gemini', valid) == valid
    assert safe_gemini_auth_url('https://oauth2.googleapis.com/token') is not None
    # Userinfo rejected
    assert safe_gemini_auth_url('https://user:pass@accounts.google.com/o/oauth2/v2/auth') is None
    assert safe_gemini_auth_url('https://@accounts.google.com/o/oauth2/v2/auth') is None
    assert safe_provider_auth_url('codex', 'https://user@auth.openai.com/authorize') is None
    # Length > 2048 rejected
    too_long = 'https://accounts.google.com/o/oauth2/v2/auth?x=' + ('a' * 2048)
    assert safe_gemini_auth_url(too_long) is None
    assert safe_provider_auth_url('gemini', too_long) is None
    # Non-/o/oauth2/ path on accounts.google.com rejected
    assert safe_gemini_auth_url('https://accounts.google.com/signin/v2/identifier') is None
    assert safe_gemini_auth_url('https://accounts.google.com/Logout') is None
    # Non-443 port rejected
    assert safe_gemini_auth_url('https://accounts.google.com:8443/o/oauth2/v2/auth') is None


def test_p1_3_redact_google_credentials_and_test_connection_preview(tmp_path: Path):
    fake_api = _fake_google_api_key()
    fake_access = _fake_google_access_token()
    fake_refresh = _fake_google_refresh_token()
    for secret in (fake_api, fake_access, fake_refresh):
        assert redact.contains_secret(secret.encode()) is True
        cleaned = redact.sanitize(f'leaked {secret} here')
        assert secret not in cleaned
        assert '<redacted>' in cleaned

    # test_connection() sanitizes reply_preview before truncation
    fake_cli = _make_fake_cli(
        tmp_path,
        'fake-gemini-leak',
        f"""
import json, sys
if '--version' in sys.argv:
    print('0.15.0')
    raise SystemExit(0)
_ = sys.stdin.read()
print(json.dumps({{
    'response': 'prefix {fake_api} suffix',
    'stats': {{'tools': {{'totalCalls': 0}}}},
}}))
""",
    )
    profile = tmp_path / 'leak-profile'
    svc = GeminiSubscriptionService(
        profile,
        transport=GeminiCliTransport(profile / 'gemini-home', binary=str(fake_cli)),
    )
    asyncio.run(svc.set_api_key(fake_api))
    probe = asyncio.run(svc.test_connection(model='gemini-2.5-flash'))
    assert probe['ok'] is True
    assert 'AIzaSyAAA' not in probe['reply_preview']
    assert '<redacted>' in probe['reply_preview']


def test_p2_1_child_env_vertex_isolation_and_no_relaunch(tmp_path: Path):
    src = {
        'PATH': '/usr/bin:/bin',
        'GOOGLE_APPLICATION_CREDENTIALS': '/etc/secrets/sa.json',
        'GOOGLE_CLOUD_PROJECT': 'proj-123',
        'GOOGLE_CLOUD_LOCATION': 'us-central1',
        'GOOGLE_GENAI_USE_VERTEXAI': 'true',
        'UNRELATED_SECRET': 'should-not-pass',
    }
    env_default = child_environment(tmp_path, source=src)
    assert env_default['GEMINI_CLI_NO_RELAUNCH'] == 'true'
    assert 'GOOGLE_APPLICATION_CREDENTIALS' not in env_default
    assert 'GOOGLE_CLOUD_PROJECT' not in env_default
    assert 'GOOGLE_CLOUD_LOCATION' not in env_default
    assert 'GOOGLE_GENAI_USE_VERTEXAI' not in env_default
    assert 'UNRELATED_SECRET' not in env_default

    env_vertex = child_environment(tmp_path, source=src, allow_vertex=True)
    assert env_vertex['GEMINI_CLI_NO_RELAUNCH'] == 'true'
    assert env_vertex['GOOGLE_APPLICATION_CREDENTIALS'] == '/etc/secrets/sa.json'
    assert env_vertex['GOOGLE_CLOUD_PROJECT'] == 'proj-123'
    assert env_vertex['GOOGLE_GENAI_USE_VERTEXAI'] == 'true'
    assert 'UNRELATED_SECRET' not in env_vertex


def test_longtail_default_models_match_gemini_cli_0_74_1():
    assert DEFAULT_GEMINI_MODELS[0] == 'gemini-3.1-pro-preview'
    assert 'gemini-2.5-flash' not in DEFAULT_GEMINI_MODELS
    assert 'gemini-helium' not in DEFAULT_GEMINI_MODELS
    assert 'auto' not in DEFAULT_GEMINI_MODELS
    for expected in (
        'gemini-3.1-pro-preview',
        'gemini-3-pro-preview',
        'gemini-3.8-flash',
        'gemini-3.5-flash',
        'gemini-3-flash-preview',
        'gemini-3.5-flash-lite',
        'gemini-3.1-flash-lite',
        'auto-gemini-3',
        'gemini-2.5-pro',
    ):
        assert expected in DEFAULT_GEMINI_MODELS
        assert validate_model_id(expected) == expected


def test_longtail_url_validator_single_source_and_ansi_extract():
    valid = 'https://accounts.google.com/o/oauth2/v2/auth?client_id=abc&redirect_uri=http://localhost:8085/cb'
    assert safe_gemini_auth_url(valid) == valid
    assert safe_provider_auth_url('gemini', valid) == valid
    assert safe_provider_auth_url('other', valid) == valid
    assert safe_oauth_url('https://auth.openai.com/authorize?state=1', frozenset({'auth.openai.com'})) is not None
    # Smuggling / traversal / trailing dot / dangerous redirect_uri rejected
    for bad in (
        'https://evil.com\\@accounts.google.com/o/oauth2/v2/auth',
        'https://accounts.google.com/o/oauth2/../signin',
        'https://accounts.google.com./o/oauth2/v2/auth',
        'https://accounts.google.com/o/oauth2/v2/auth?redirect_uri=javascript:alert(1)',
        'https://accounts.google.com/o/oauth2/v2/auth?next=data:text/html,hi',
        'https://accounts.google.com/o/oauth2/v2/auth?state=a b',
    ):
        assert safe_gemini_auth_url(bad) is None, bad
        assert safe_provider_auth_url('gemini', bad) is None, bad
        assert safe_provider_auth_url('other', bad) is None, bad
    assert safe_provider_auth_url('other', 'https://accounts.google.com/signin/v2/identifier') is None
    # ANSI escapes stripped cleanly when extracting URL from CLI output
    noisy = f'Open \x1b[36m{valid}\x1b[0m to sign in.'
    assert extract_safe_auth_url(noisy) == valid


@pytest.mark.parametrize('bad_key', [
    'short',
    'AIza' + ('A' * 520),
    'validkey1234\x00extra',
    'validkey1234\nmore',
    'validkey1234\rmore',
    'validkey1234\x1b[0m',
    'validkey1234é',
])
def test_longtail_set_api_key_rejects_control_chars_and_bounds(tmp_path: Path, bad_key: str):
    svc = GeminiSubscriptionService(tmp_path / 'profile')
    with pytest.raises(GeminiCliError) as exc_info:
        asyncio.run(svc.set_api_key(bad_key))
    assert exc_info.value.code == 'INVALID_API_KEY'
    assert not (tmp_path / 'profile' / 'api_key.secret').exists()


def test_longtail_logout_cleans_lock_and_stale_tmp_without_touching_symlink_target(tmp_path: Path):
    profile = tmp_path / 'profile'
    cfg = profile / 'gemini-home' / '.gemini'
    cfg.mkdir(parents=True)
    victim = tmp_path / 'victim.tmp'
    victim.write_text('KEEP', encoding='utf-8')
    (profile / 'api_key.secret').write_text('AIza' + ('Z' * 35), encoding='utf-8')
    (cfg / 'oauth_creds.json').write_text('{}', encoding='utf-8')
    (cfg / '.oauth_creds.lock').write_text('', encoding='utf-8')
    (cfg / 'projects.json.deadbeef.tmp').write_text('{}', encoding='utf-8')
    (profile / 'stale.tmp').write_text('x', encoding='utf-8')
    (profile / 'link.tmp').symlink_to(victim)

    svc = GeminiSubscriptionService(profile)
    asyncio.run(svc.logout())
    assert not (profile / 'api_key.secret').exists()
    assert not (cfg / 'oauth_creds.json').exists()
    assert not (cfg / '.oauth_creds.lock').exists()
    assert not (cfg / 'projects.json.deadbeef.tmp').exists()
    assert not (profile / 'stale.tmp').exists()
    assert victim.read_text(encoding='utf-8') == 'KEEP'


def test_longtail_complete_login_failure_and_test_connection_model_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv('FACTORY_GEMINI_ALLOW_OAUTH', '1')
    fail_cli = _make_fake_cli(
        tmp_path,
        'fake-gemini-fail-code',
        """
import sys
if '--version' in sys.argv:
    print('0.74.1')
    raise SystemExit(0)
print('Open https://accounts.google.com/o/oauth2/v2/auth?client_id=test&state=abc', flush=True)
_ = sys.stdin.readline()
raise SystemExit(2)
""",
    )
    profile = tmp_path / 'fail-profile'
    svc = GeminiSubscriptionService(
        profile,
        transport=GeminiCliTransport(profile / 'gemini-home', binary=str(fail_cli)),
    )
    st = asyncio.run(svc.login())
    with pytest.raises(GeminiCliError) as exc_info:
        asyncio.run(svc.complete_login('bad-auth-code-9999', login_attempt_id=st['login_attempt_id']))
    assert exc_info.value.code == 'AUTH_REQUIRED'
    assert svc.login_error == 'OAUTH_LOGIN_FAILED'

    # Direct test_connection() rejects invalid model even when signed out / missing CLI
    with pytest.raises(GeminiCliError) as exc_mod:
        asyncio.run(svc.test_connection(model='--yolo'))
    assert exc_mod.value.code == 'INVALID_MODEL'


def test_longtail_find_gemini_binary_rejects_world_writable_and_temp_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    world_bin = _make_fake_cli(tmp_path, 'gemini-world', "print('0.74.1')")
    os.chmod(world_bin, 0o777)
    assert find_gemini_binary(str(world_bin)) is None

    safe_bin = _make_fake_cli(tmp_path, 'gemini-safe', "print('0.74.1')")
    os.chmod(safe_bin, 0o755)
    # Ambient env var pointing into /tmp must be rejected, even when mode is 0755
    monkeypatch.setenv('FACTORY_GEMINI_BIN', str(safe_bin))
    monkeypatch.setattr(gemini_transport_mod.shutil, 'which', lambda _name: None)
    monkeypatch.setattr(Path, 'home', classmethod(lambda cls: tmp_path / 'empty-home'))
    assert find_gemini_binary(None) is None
    # Explicit argument (used by tests/callers) still accepts safe 0755 binary
    assert find_gemini_binary(str(safe_bin)) == str(safe_bin)


def test_longtail_child_env_strips_agent_and_session_secrets(tmp_path: Path):
    src = {
        'PATH': '/usr/bin:/bin',
        'SSH_AUTH_SOCK': '/tmp/ssh.sock',
        'DBUS_SESSION_BUS_ADDRESS': 'unix:path=/run/user/1001/bus',
        'GPG_AGENT_INFO': '/tmp/gpg',
        'CODEX_HOME': '/home/op/.codex',
        'OPENAI_API_KEY': 'sk-' + ('x' * 24),
        'FACTORY_OPERATOR_TOKEN': 'op-secret',
        'COCKPIT_OPERATOR_TOKEN': 'cp-secret',
        'XDG_RUNTIME_DIR': '/run/user/1001',
        'XDG_DATA_HOME': '/home/op/.local/share',
    }
    env = child_environment(tmp_path, source=src)
    for forbidden in (
        'SSH_AUTH_SOCK',
        'DBUS_SESSION_BUS_ADDRESS',
        'GPG_AGENT_INFO',
        'CODEX_HOME',
        'OPENAI_API_KEY',
        'FACTORY_OPERATOR_TOKEN',
        'COCKPIT_OPERATOR_TOKEN',
        'XDG_RUNTIME_DIR',
        'XDG_DATA_HOME',
    ):
        assert forbidden not in env, forbidden


def test_longtail_invoke_text_cleans_run_dir_on_cancel(tmp_path: Path):
    run_dir_file = tmp_path / 'turn_home.txt'
    child_pid_file = tmp_path / 'cancel_child.pid'
    slow_cli = _make_fake_cli(
        tmp_path,
        'fake-gemini-cancel',
        f"""
import os, subprocess, sys, time
from pathlib import Path
Path({str(run_dir_file)!r}).write_text(os.environ['GEMINI_CLI_HOME'], encoding='utf-8')
child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
Path({str(child_pid_file)!r}).write_text(str(child.pid), encoding='utf-8')
time.sleep(60)
""",
    )
    transport = GeminiCliTransport(tmp_path / 'ghome', binary=str(slow_cli))

    async def _run_and_cancel():
        task = asyncio.create_task(
            transport.invoke_text('hi', model='gemini-3.5-flash', api_key=_fake_google_api_key())
        )
        for _ in range(40):
            if child_pid_file.exists():
                break
            await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(_run_and_cancel())
    run_dir = Path(run_dir_file.read_text(encoding='utf-8'))
    assert not run_dir.exists()
    cpid = int(child_pid_file.read_text(encoding='utf-8'))
    for _ in range(20):
        if not _pid_alive(cpid):
            break
        time.sleep(0.05)
    assert not _pid_alive(cpid)


def test_longtail_oauth_lock_symlink_rejected_and_timeout_bounded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import fcntl

    ghome = tmp_path / 'ghome'
    cfg = ghome / '.gemini'
    cfg.mkdir(parents=True)
    run_dir = tmp_path / 'turn'
    (run_dir / '.gemini').mkdir(parents=True)
    (run_dir / '.gemini' / 'oauth_creds.json').write_text(
        json.dumps({'access_token': _fake_google_access_token()}),
        encoding='utf-8',
    )
    transport = GeminiCliTransport(ghome)

    # Symlink lock file must be rejected instead of falling through unlocked
    victim = tmp_path / 'victim.lock'
    victim.write_text('x', encoding='utf-8')
    lock_path = cfg / '.oauth_creds.lock'
    lock_path.symlink_to(victim)
    with pytest.raises(GeminiCliError) as exc_sym:
        transport._sync_oauth_creds_back(run_dir, None)
    assert exc_sym.value.code == 'UNSAFE_PATH'
    lock_path.unlink()

    # Pre-existing loose lock mode is tightened to 0600 and bounded timeout raises LOCK_TIMEOUT
    lock_path.write_text('', encoding='utf-8')
    os.chmod(lock_path, 0o664)
    monkeypatch.setattr(gemini_transport_mod, '_OAUTH_LOCK_TIMEOUT_S', 0.15)
    fd = os.open(str(lock_path), os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(GeminiCliError) as exc_to:
            transport._sync_oauth_creds_back(run_dir, None)
        assert exc_to.value.code == 'LOCK_TIMEOUT'
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)
    assert stat.S_IMODE(lock_path.stat().st_mode) == 0o600


def test_longtail_pool_tampered_routing_and_codex_preview_redaction(tmp_path: Path):
    pool_dir = tmp_path / 'pool'
    pool_dir.mkdir()
    (pool_dir / 'routing.json').write_text(json.dumps({
        'default_provider': 'gemini',
        'default_model': '--yolo',
        'role_models': {'planner': '-p', 'actor': 'gemini-3.5-flash'},
        'gemini_models': ['--yolo', 'gemini-3.5-flash'],
        'codex_models': ['gpt-6.2-sol', 'bad model'],
    }), encoding='utf-8')

    class _LeakyCodex:
        async def status(self):
            return {'enabled': True, 'state': 'ready', 'plan': 'pro'}

        async def invoke_governed(self, *_a, **_kw):
            return {'text': f'ok {_fake_google_api_key()} user@example.com', 'usage': {}}

    pool = ModelPoolService(pool_dir, codex_service=_LeakyCodex())
    routing = pool.load_routing()
    assert routing['default_model'] != '--yolo'
    assert routing['role_models'] == {'actor': 'gemini-3.5-flash'}
    assert routing['gemini_models'] == ['gemini-3.5-flash']
    assert routing['codex_models'] == ['gpt-6.2-sol']
    accepted = pool.accepted_models()
    assert '--yolo' not in accepted
    assert '-p' not in accepted
    assert 'bad model' not in accepted

    # Symlink routing.json ignored on load and rejected on save
    victim = tmp_path / 'routing-victim.json'
    victim.write_text('{"default_model":"gemini-3.8-flash"}', encoding='utf-8')
    sym_dir = tmp_path / 'sym-pool'
    sym_dir.mkdir()
    (sym_dir / 'routing.json').symlink_to(victim)
    sym_pool = ModelPoolService(sym_dir)
    assert sym_pool.load_routing()['default_model'] != 'gemini-3.8-flash'
    with pytest.raises(ValueError):
        sym_pool.save_routing({'default_model': 'gemini-3.5-flash'})

    # Codex test_provider() redacts reply_preview
    res = asyncio.run(pool.test_provider('codex', model='gpt-6.2-sol'))
    assert res['ok'] is True
    assert 'AIzaSy' not in res['reply_preview']
    assert 'example.com' not in res['reply_preview']
    assert '<redacted>' in res['reply_preview']


def test_longtail_factory_api_no_leak_in_timings_or_error_bodies(tmp_path: Path):
    timings: list[dict] = []
    secret = _fake_google_api_key()
    pool = ModelPoolService(tmp_path / 'pool')

    async def _fail_with_secret(*_a, **_kw):
        raise ValueError(f'internal boom {secret} /home/tcpuser01/secret.key')

    app = create_app(_fail_with_secret, model='gpt-6.2-sol', token='bridge-tok', observe=timings.append, pool=pool)
    client = TestClient(app)
    headers = {'Authorization': 'Bearer bridge-tok'}

    # Invalid model containing secret returns 400 without leaking secret to body or timings
    r_bad = client.post(
        '/v1/chat/completions',
        headers=headers,
        json={'model': f'gemini-3.5-flash {secret}', 'messages': [{'role': 'user', 'content': 'hi'}]},
    )
    assert r_bad.status_code == 400
    assert secret not in r_bad.text
    assert all(secret not in json.dumps(row) for row in timings)

    # Downstream ValueError returns 502 with symbolic code only (no exception text / path / secret)
    r_err = client.post(
        '/v1/chat/completions',
        headers=headers,
        json={'model': 'gemini-3.5-flash', 'messages': [{'role': 'user', 'content': 'hi'}]},
    )
    assert r_err.status_code == 502
    assert secret not in r_err.text
    assert '/home/tcpuser01' not in r_err.text
    assert 'internal boom' not in r_err.text
