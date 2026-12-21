"""Managed Gemini CLI auth, API-key storage, and governed text turns for the model pool."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import struct
import subprocess
import threading
import time
from urllib.parse import parse_qs, urlsplit
import uuid

try:
    import fcntl
    import pty
    import termios
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None  # type: ignore[assignment]
    pty = None  # type: ignore[assignment]
    termios = None  # type: ignore[assignment]

from .transport import (
    DEFAULT_GEMINI_MODELS,
    GeminiCliError,
    GeminiCliTransport,
    child_environment,
    extract_safe_auth_url,
)


def default_gemini_root() -> Path:
    explicit = (os.environ.get('FACTORY_GEMINI_PROFILE_DIR') or '').strip()
    if explicit:
        return Path(explicit).expanduser().resolve()
    return (Path.home() / '.jiuwenswarm' / 'gemini-subscription').resolve()


def _redact_api_key(key: str | None) -> str | None:
    if not key:
        return None
    s = key.strip()
    if len(s) <= 8:
        return '****'
    return f'{s[:4]}…{s[-4:]}'


def _configured_models() -> list[str]:
    raw = (os.environ.get('FACTORY_GEMINI_MODELS') or '').strip()
    if raw:
        items = [m.strip() for m in raw.split(',') if m.strip()]
        if items:
            return list(dict.fromkeys(items))
    return list(DEFAULT_GEMINI_MODELS)


def _read_oauth_hint(oauth_path: Path) -> str | None:
    if not oauth_path.is_file():
        return None
    try:
        data = json.loads(oauth_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return 'Google OAuth'
    if isinstance(data, dict):
        for field in ('active', 'email', 'account', 'user_email'):
            val = data.get(field)
            if isinstance(val, str) and '@' in val:
                local, _, domain = val.partition('@')
                masked = (local[:2] + '***') if len(local) > 2 else '***'
                return f'{masked}@{domain}'
        if data.get('refresh_token') or data.get('access_token'):
            return 'Google OAuth'
    return None


class GeminiSubscriptionService:
    """Owns Gemini CLI profile isolation, OAuth / API-key login, and governed turns."""

    def __init__(self, root: Path, *, transport: GeminiCliTransport | None = None):
        self.root = root.resolve()
        self.gemini_home = self.root / 'gemini-home'
        self.api_key_path = self.root / 'api_key.secret'
        self.transport = transport or GeminiCliTransport(self.gemini_home)
        self.login_id: str | None = None
        self.login_url: str | None = None
        self.login_error: str | None = None
        self._login_process: subprocess.Popen[bytes] | None = None
        self._login_pty_fd: int | None = None
        self.quota_status: str = 'unknown'
        self.last_error: str | None = None
        self._login_lock = threading.Lock()

    def _read_api_key(self) -> tuple[str | None, str]:
        if self.api_key_path.is_file():
            try:
                val = self.api_key_path.read_text(encoding='utf-8').strip()
                if val:
                    return val, 'profile_api_key'
            except OSError:
                pass
        env_key = (os.environ.get('GEMINI_API_KEY') or '').strip()
        if env_key:
            return env_key, 'env_api_key'
        return None, 'none'

    def _oauth_paths(self) -> list[Path]:
        paths = [
            self.gemini_home / '.gemini' / 'oauth_creds.json',
            self.gemini_home / '.gemini' / 'google_accounts.json',
        ]
        # Also detect an already signed-in operator host Gemini CLI if present.
        host_home = Path.home()
        if host_home.resolve() != self.gemini_home.resolve():
            paths.append(host_home / '.gemini' / 'oauth_creds.json')
        return paths

    def _detect_auth(self) -> dict[str, object]:
        api_key, key_source = self._read_api_key()
        if api_key:
            return {
                'auth_mode': 'api_key',
                'auth_source': key_source,
                'logged_in': True,
                'account_hint': f'API Key ({_redact_api_key(api_key)})',
                'key_hint': _redact_api_key(api_key),
            }
        if (os.environ.get('GOOGLE_GENAI_USE_VERTEXAI') or '').strip().lower() in {'1', 'true', 'yes'}:
            proj = (os.environ.get('GOOGLE_CLOUD_PROJECT') or '').strip()
            return {
                'auth_mode': 'vertex',
                'auth_source': 'env_vertex',
                'logged_in': bool(proj),
                'account_hint': f'Vertex AI ({proj})' if proj else 'Vertex AI',
                'key_hint': None,
            }
        for candidate in self._oauth_paths():
            hint = _read_oauth_hint(candidate)
            if hint:
                if hint == 'Google OAuth':
                    acct_hint = _read_oauth_hint(candidate.parent / 'google_accounts.json')
                    if acct_hint and '@' in acct_hint:
                        hint = acct_hint
                return {
                    'auth_mode': 'oauth',
                    'auth_source': 'profile_oauth' if str(candidate).startswith(str(self.gemini_home)) else 'host_oauth',
                    'logged_in': True,
                    'account_hint': hint,
                    'key_hint': None,
                }
        return {
            'auth_mode': 'none',
            'auth_source': 'none',
            'logged_in': False,
            'account_hint': None,
            'key_hint': None,
        }

    def _sync_host_oauth_if_needed(self) -> None:
        """If the host user signed into ~/.gemini/oauth_creds.json, mirror it into the isolated home."""
        target = self.gemini_home / '.gemini' / 'oauth_creds.json'
        if target.is_file():
            return
        host_creds = Path.home() / '.gemini' / 'oauth_creds.json'
        if host_creds.is_file() and host_creds.resolve() != target.resolve():
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                target.write_bytes(host_creds.read_bytes())
                os.chmod(target, 0o600)
            except OSError:
                pass

    def models_list(self) -> list[dict[str, object]]:
        return [
            {
                'id': model_id,
                'model_id': model_id,
                'provider': 'gemini',
                'display_name': model_id,
            }
            for model_id in _configured_models()
        ]

    async def status(self) -> dict[str, object]:
        bin_info = await asyncio.to_thread(self.transport.binary_info)
        auth = self._detect_auth()
        installed = bool(bin_info['installed'])
        signing_in = self.login_id is not None and (
            self._login_process is None or self._login_process.poll() is None
        )
        if not signing_in and self.login_id is not None:
            self.login_id = None
            self.login_url = None
        if not installed:
            state = 'cli_missing'
        elif auth['logged_in']:
            state = 'ready'
        elif signing_in:
            state = 'signing_in'
        else:
            state = 'signed_out'

        return {
            'provider': 'gemini',
            'display_name': 'Gemini CLI (Google)',
            'enabled': True,
            'installed': installed,
            'cli_version': bin_info['version'],
            'state': state,
            'auth_mode': auth['auth_mode'],
            'auth_source': auth['auth_source'],
            'logged_in': bool(auth['logged_in']),
            'account_hint': auth['account_hint'],
            'key_hint': auth['key_hint'],
            'login_attempt_id': self.login_id if signing_in else None,
            'auth_url': self.login_url if signing_in else None,
            'error': self.login_error or self.last_error,
            'quota_status': self.quota_status,
            'models': [m['id'] for m in self.models_list()],
        }

    async def set_api_key(self, api_key: str) -> dict[str, object]:
        cleaned = (api_key or '').strip()
        if not cleaned or any(ch.isspace() for ch in cleaned) or len(cleaned) < 10:
            raise GeminiCliError('INVALID_API_KEY', diagnostic_class='invalid_api_key')
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.api_key_path.with_suffix('.tmp')
        tmp.write_text(cleaned + '\n', encoding='utf-8')
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(self.api_key_path)
        self.login_error = None
        self.last_error = None
        self.quota_status = 'unknown'
        return await self.status()

    def _start_login_sync(self) -> tuple[str, str | None]:
        with self._login_lock:
            binary = self.transport.binary_path()
            if not binary:
                self.login_error = 'CLI_NOT_INSTALLED'
                raise GeminiCliError('CLI_NOT_INSTALLED', diagnostic_class='cli_not_installed')

            self._terminate_login_process_sync()
            self.transport.ensure_settings(auth_type='oauth-personal')
            attempt_id = f'gemini-login-{uuid.uuid4().hex[:12]}'
            self.login_id = attempt_id
            self.login_url = None
            self.login_error = None

            env = child_environment(
                self.gemini_home,
                api_key=None,
                no_browser=True,
                interactive_login=True,
            )
            master_fd: int | None = None
            slave_fd: int | None = None
            try:
                if pty is not None:
                    master_fd, slave_fd = pty.openpty()
                    if fcntl is not None and termios is not None:
                        try:
                            # Wide terminal prevents the OAuth URL from line-wrapping.
                            fcntl.ioctl(
                                slave_fd,
                                termios.TIOCSWINSZ,
                                struct.pack('HHHH', 40, 512, 0, 0),
                            )
                        except OSError:
                            pass
                    proc = subprocess.Popen(
                        [binary],
                        stdin=slave_fd,
                        stdout=slave_fd,
                        stderr=slave_fd,
                        cwd=str(self.gemini_home),
                        env=env,
                        close_fds=True,
                    )
                    os.close(slave_fd)
                    slave_fd = None
                    self._login_pty_fd = master_fd
                else:
                    proc = subprocess.Popen(
                        [binary],
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        cwd=str(self.gemini_home),
                        env=env,
                    )
            except OSError as exc:
                if slave_fd is not None:
                    try:
                        os.close(slave_fd)
                    except OSError:
                        pass
                if master_fd is not None:
                    try:
                        os.close(master_fd)
                    except OSError:
                        pass
                self._login_pty_fd = None
                self.login_id = None
                self.login_error = 'CLI_NOT_INSTALLED'
                raise GeminiCliError('CLI_NOT_INSTALLED', diagnostic_class='cli_not_installed') from exc

            self._login_process = proc
            captured: list[str] = []
            found = threading.Event()

            def _drain_fd(fd: int) -> None:
                try:
                    while True:
                        chunk = os.read(fd, 4096)
                        if not chunk:
                            break
                        if not found.is_set():
                            captured.append(chunk.decode('utf-8', errors='replace'))
                            url = extract_safe_auth_url(''.join(captured[-16:]))
                            if url:
                                self.login_url = url
                                found.set()
                except OSError:
                    pass

            if master_fd is not None:
                t = threading.Thread(target=_drain_fd, args=(master_fd,), daemon=True)
                t.start()
            else:
                for stream in (proc.stdout, proc.stderr):
                    if stream is not None:
                        t = threading.Thread(target=_drain_fd, args=(stream.fileno(),), daemon=True)
                        t.start()

            deadline = time.monotonic() + 12.0
            while time.monotonic() < deadline and not found.is_set() and proc.poll() is None:
                found.wait(timeout=0.1)

            if self.login_url is None:
                self._terminate_login_process_sync()
                self.login_id = None
                self.login_error = 'OAUTH_URL_NOT_AVAILABLE'

            return attempt_id, self.login_url

    async def login(self) -> dict[str, object]:
        """Start a headless Google OAuth flow via the Gemini CLI and return its auth URL."""
        attempt_id, auth_url = await asyncio.to_thread(self._start_login_sync)
        result = await self.status()
        if auth_url:
            result['auth_url'] = auth_url
            result['login_attempt_id'] = attempt_id
        return result

    def _complete_login_sync(self, code_or_url: str, login_attempt_id: str | None = None) -> None:
        with self._login_lock:
            raw = (code_or_url or '').strip()
            if not raw:
                raise GeminiCliError('INVALID_AUTH_CODE', diagnostic_class='invalid_auth_code')
            if login_attempt_id and self.login_id and login_attempt_id != self.login_id:
                raise GeminiCliError('LOGIN_ATTEMPT_MISMATCH', diagnostic_class='login_attempt_mismatch')
            code = raw
            if raw.startswith(('http://', 'https://')):
                qs = parse_qs(urlsplit(raw).query)
                extracted = (qs.get('code') or [''])[0].strip()
                if not extracted:
                    raise GeminiCliError('INVALID_AUTH_CODE', diagnostic_class='invalid_auth_code')
                code = extracted

            proc = self._login_process
            pty_fd = self._login_pty_fd
            if proc is None or proc.poll() is not None or (pty_fd is None and proc.stdin is None):
                raise GeminiCliError('NO_ACTIVE_LOGIN', diagnostic_class='no_active_login')

            try:
                if pty_fd is not None:
                    os.write(pty_fd, (code + '\r').encode('utf-8'))
                elif proc.stdin is not None:
                    proc.stdin.write((code + '\n').encode('utf-8'))
                    proc.stdin.flush()

                # Interactive Gemini CLI enters its REPL after OAuth succeeds rather than exiting,
                # so stop waiting as soon as credentials land on disk or the process exits.
                wait_deadline = time.monotonic() + 15.0
                while time.monotonic() < wait_deadline:
                    if self._detect_auth()['logged_in']:
                        break
                    if proc.poll() is not None:
                        break
                    time.sleep(0.15)
            except OSError:
                pass
            finally:
                self._terminate_login_process_sync()
                self.login_id = None
                self.login_url = None

            if self._detect_auth()['logged_in']:
                self.login_error = None
                self.last_error = None
            else:
                self.login_error = 'AUTH_REQUIRED'

    async def complete_login(self, code_or_url: str, login_attempt_id: str | None = None) -> dict[str, object]:
        """Feed a pasted Google OAuth authorization code (or callback URL) to the pending login CLI."""
        await asyncio.to_thread(self._complete_login_sync, code_or_url, login_attempt_id)
        return await self.status()

    async def cancel_login(self, login_attempt_id: str | None = None) -> dict[str, object]:
        def _cancel() -> None:
            with self._login_lock:
                if login_attempt_id and self.login_id and login_attempt_id != self.login_id:
                    raise GeminiCliError('LOGIN_ATTEMPT_MISMATCH', diagnostic_class='login_attempt_mismatch')
                self._terminate_login_process_sync()
                self.login_id = None
                self.login_url = None
                self.login_error = None

        await asyncio.to_thread(_cancel)
        return await self.status()

    async def logout(self) -> dict[str, object]:
        def _logout() -> None:
            with self._login_lock:
                self._terminate_login_process_sync()
                self.login_id = None
                self.login_url = None
                self.login_error = None
                self.last_error = None
                self.quota_status = 'unknown'
                for path in (
                    self.api_key_path,
                    self.gemini_home / '.gemini' / 'oauth_creds.json',
                    self.gemini_home / '.gemini' / 'google_accounts.json',
                ):
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        pass

        await asyncio.to_thread(_logout)
        return await self.status()

    def _terminate_login_process_sync(self) -> None:
        proc = self._login_process
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.wait(timeout=3.0)
            except Exception:
                pass
        self._login_process = None
        pty_fd = self._login_pty_fd
        self._login_pty_fd = None
        if pty_fd is not None:
            try:
                os.close(pty_fd)
            except OSError:
                pass

    async def invoke_governed(
        self,
        prompt: str,
        *,
        model: str | None = None,
        system: str = '',
        timeout_s: float = 180.0,
        deny_native_tools: bool = True,
    ) -> dict:
        del deny_native_tools  # Always enforced via locked-down settings.json and stats guard.
        chosen_model = (model or _configured_models()[0]).strip()
        auth = self._detect_auth()
        if not auth['logged_in']:
            self.last_error = 'AUTH_REQUIRED'
            raise GeminiCliError('AUTH_REQUIRED', diagnostic_class='auth_required')
        api_key, _ = self._read_api_key()
        if auth['auth_mode'] == 'oauth':
            self._sync_host_oauth_if_needed()
        try:
            reply = await self.transport.invoke_text(
                prompt,
                model=chosen_model,
                system=system,
                timeout_s=timeout_s,
                api_key=api_key,
            )
            self.quota_status = 'ok'
            self.last_error = None
            return reply
        except GeminiCliError as exc:
            self.last_error = exc.code
            if exc.code == 'QUOTA_DEPLETED':
                self.quota_status = 'depleted'
            raise

    async def test_connection(self, model: str | None = None, *, timeout_s: float = 15.0) -> dict[str, object]:
        """Run a fast, structured readiness probe returning HTTP-200-safe diagnostics."""
        chosen_model = (model or _configured_models()[0]).strip()
        started = time.monotonic()
        st = await self.status()
        if not st['installed']:
            return {
                'ok': False,
                'provider': 'gemini',
                'model': chosen_model,
                'latency_ms': round((time.monotonic() - started) * 1000),
                'auth_mode': st['auth_mode'],
                'error_code': 'CLI_NOT_INSTALLED',
                'detail': 'Gemini CLI (`gemini`) is not installed or not executable on PATH.',
                'remediation': 'Install `@google/gemini-cli` (`npm install -g @google/gemini-cli`) or set `FACTORY_GEMINI_BIN`.',
            }
        if not st['logged_in']:
            return {
                'ok': False,
                'provider': 'gemini',
                'model': chosen_model,
                'latency_ms': round((time.monotonic() - started) * 1000),
                'auth_mode': st['auth_mode'],
                'error_code': 'AUTH_REQUIRED',
                'detail': 'Gemini CLI is installed but not signed in.',
                'remediation': 'Sign in with Google OAuth or save a GEMINI_API_KEY in Cockpit Settings.',
            }
        try:
            reply = await self.invoke_governed(
                'Reply with the single word OK.',
                model=chosen_model,
                system='Respond with only the word OK.',
                timeout_s=timeout_s,
            )
            return {
                'ok': True,
                'provider': 'gemini',
                'model': chosen_model,
                'latency_ms': round((time.monotonic() - started) * 1000),
                'auth_mode': st['auth_mode'],
                'reply_preview': str(reply.get('text') or '')[:40],
                'usage': reply.get('usage') or {},
                'error_code': None,
                'detail': 'Gemini CLI text completions probe succeeded.',
                'remediation': None,
            }
        except GeminiCliError as exc:
            remedies = {
                'QUOTA_DEPLETED': 'Gemini quota exhausted (429). Switch default model to Codex CLI or replenish Google API quota.',
                'AUTH_REQUIRED': 'Gemini credentials rejected. Re-authenticate via Google OAuth or update GEMINI_API_KEY.',
                'MODEL_UNAVAILABLE': f'Model `{chosen_model}` is unavailable for this account. Try `gemini-2.5-flash` or `gemini-2.5-pro`.',
                'RUNTIME_TIMEOUT': 'Gemini CLI timed out before replying. Verify outbound access to Google APIs.',
                'TOOLS_UNAVAILABLE': 'Gemini CLI attempted to invoke a native tool despite text-only policy.',
            }
            return {
                'ok': False,
                'provider': 'gemini',
                'model': chosen_model,
                'latency_ms': round((time.monotonic() - started) * 1000),
                'auth_mode': st['auth_mode'],
                'error_code': exc.code,
                'detail': f'Gemini CLI probe failed ({exc.code}).',
                'remediation': remedies.get(exc.code, 'Inspect Gemini CLI installation and network access.'),
            }


_SINGLETON: GeminiSubscriptionService | None = None


def get_gemini_service(root: Path | None = None) -> GeminiSubscriptionService:
    global _SINGLETON
    if root is not None:
        return GeminiSubscriptionService(root)
    if _SINGLETON is None:
        _SINGLETON = GeminiSubscriptionService(default_gemini_root())
    return _SINGLETON
