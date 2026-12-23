"""Bounded, text-only subprocess transport for the official Gemini CLI (`@google/gemini-cli`).

Design invariants:
1. Gemini CLI is strictly a completions stand-in, NEVER an agent runtime:
   - An isolated ``GEMINI_CLI_HOME`` holds a locked-down ``.gemini/settings.json``
     with all built-in tools and MCP servers disabled (``coreTools: []`` and
     explicit ``excludeTools``).
   - Every invocation runs in a fresh, empty temporary working directory that is
     removed immediately after completion.
   - Any reported native tool invocation inside CLI stats is rejected with
     ``GeminiCliError('TOOLS_UNAVAILABLE')``.
2. Prompts are piped over ``stdin`` (never argv) so large Factory prompts
   (100 KiB+) never hit OS ``ARG_MAX`` limits.
3. No credentials, API keys, or raw stderr dumps cross the error boundary; only
   stable error codes and bounded diagnostic classes are raised.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
import time
from urllib.parse import parse_qs, urlsplit

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None  # type: ignore[assignment]


DEFAULT_GEMINI_MODELS: tuple[str, ...] = (
    'gemini-3.1-pro-preview',
    'gemini-3-pro-preview',
    'gemini-3.8-flash',
    'gemini-3.5-flash',
    'gemini-3-flash-preview',
    'gemini-3.5-flash-lite',
    'gemini-3.1-flash-lite',
    'auto-gemini-3',
    'gemini-2.5-pro',
)
GEMINI_AUTH_HOSTS: frozenset[str] = frozenset({'accounts.google.com', 'oauth2.googleapis.com'})
MAX_AUTH_URL_LENGTH = 2048
_MODEL_ID_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}\Z', re.ASCII)
_ANSI_ESCAPE_RE = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07')
_UNTRUSTED_BIN_ROOTS: tuple[Path, ...] = (Path('/tmp'), Path('/var/tmp'), Path('/dev/shm'))
_OAUTH_LOCK_TIMEOUT_S = 5.0

_EXCLUDED_BUILTIN_TOOLS: tuple[str, ...] = (
    'run_shell_command',
    'ShellTool',
    'read_file',
    'ReadFileTool',
    'read_many_files',
    'ReadManyFilesTool',
    'write_file',
    'WriteFileTool',
    'replace',
    'EditTool',
    'list_directory',
    'LSTool',
    'glob',
    'GlobTool',
    'search_file_content',
    'GrepTool',
    'web_fetch',
    'WebFetchTool',
    'google_web_search',
    'GoogleSearchTool',
    'save_memory',
    'MemoryTool',
)

_ALLOWED_ENV_KEYS: frozenset[str] = frozenset({
    'PATH',
    'SYSTEMROOT',
    'WINDIR',
    'TEMP',
    'TMP',
    'TMPDIR',
    'LANG',
    'LC_ALL',
    'PATHEXT',
    'COMSPEC',
    'SSL_CERT_FILE',
    'SSL_CERT_DIR',
    'NODE_EXTRA_CA_CERTS',
    'HTTP_PROXY',
    'HTTPS_PROXY',
    'NO_PROXY',
    'http_proxy',
    'https_proxy',
    'no_proxy',
})

_VERTEX_ENV_KEYS: frozenset[str] = frozenset({
    'GOOGLE_CLOUD_PROJECT',
    'GOOGLE_CLOUD_LOCATION',
    'GOOGLE_APPLICATION_CREDENTIALS',
    'GOOGLE_GENAI_USE_VERTEXAI',
})

_URL_RE = re.compile(r'https://[^\s"\'<>)\]]+')


class GeminiCliError(RuntimeError):
    """Stable, credential-free error code emitted by the Gemini CLI transport."""

    def __init__(self, code: str, *, diagnostic_class: str = ''):
        super().__init__(code)
        self.code = code
        self.diagnostic_class = diagnostic_class


def oauth_enabled() -> bool:
    """Gate for Gemini CLI Google OAuth flows (enabled by default; set FACTORY_GEMINI_ALLOW_OAUTH=0 to opt out)."""
    raw = os.environ.get('FACTORY_GEMINI_ALLOW_OAUTH')
    if raw is None or not raw.strip():
        return True
    return raw.strip().lower() not in {'0', 'false', 'no', 'off'}


def validate_model_id(model: object) -> str:
    """Validate a model identifier before passing it to CLI argv or routing config."""
    if not isinstance(model, str) or not _MODEL_ID_RE.fullmatch(model):
        raise ValueError('Invalid model identifier.')
    return model


def ensure_private_dir(path: Path, mode: int = 0o700) -> Path:
    """Create a private directory (rejecting symlinks) and enforce mode ignoring umask."""
    if path.is_symlink():
        raise GeminiCliError('UNSAFE_PATH', diagnostic_class='symlink_rejected')
    path.mkdir(parents=True, exist_ok=True, mode=mode)
    if path.is_symlink():
        raise GeminiCliError('UNSAFE_PATH', diagnostic_class='symlink_rejected')
    try:
        os.chmod(path, mode)
    except OSError:
        pass
    return path


def write_private_file_atomic(
    target: Path,
    content: bytes | str,
    *,
    file_mode: int = 0o600,
    dir_mode: int = 0o700,
) -> Path:
    """Atomically write a private file via O_CREAT|O_EXCL, 0600 mode, 0700 parent, rejecting symlinks."""
    if target.is_symlink():
        raise GeminiCliError('UNSAFE_PATH', diagnostic_class='symlink_rejected')
    ensure_private_dir(target.parent, mode=dir_mode)
    if target.is_symlink():
        raise GeminiCliError('UNSAFE_PATH', diagnostic_class='symlink_rejected')
    raw = content.encode('utf-8') if isinstance(content, str) else content
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, 'O_NOFOLLOW'):
        flags |= os.O_NOFOLLOW
    tmp_path: Path | None = None
    fd: int | None = None
    for _ in range(16):
        candidate = target.parent / f'.{target.name}.{secrets.token_hex(8)}.tmp'
        try:
            fd = os.open(str(candidate), flags, file_mode)
            tmp_path = candidate
            break
        except FileExistsError:
            continue
    if tmp_path is None or fd is None:
        raise OSError('Could not allocate unique temporary filename.')
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.chmod(tmp_path, file_mode)
        except OSError:
            pass
        if target.is_symlink():
            raise GeminiCliError('UNSAFE_PATH', diagnostic_class='symlink_rejected')
        os.replace(tmp_path, target)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
    return target


def terminate_process_group(proc: subprocess.Popen | asyncio.subprocess.Process | None) -> None:
    """Kill a spawned process and its process group cleanly so relaunch children exit."""
    if proc is None:
        return
    if os.name == 'posix':
        pid = getattr(proc, 'pid', None)
        if isinstance(pid, int) and pid > 0:
            try:
                os.killpg(pid, signal.SIGKILL)
                return
            except ProcessLookupError:
                return
            except (PermissionError, OSError):
                pass
    try:
        proc.kill()
    except (ProcessLookupError, OSError):
        pass


def safe_oauth_url(
    url: object,
    allowed_hosts: frozenset[str],
    *,
    path_prefixes: dict[str, str] | None = None,
) -> str | None:
    """Allow only bounded HTTPS OAuth URLs on an exact host allowlist."""
    if not isinstance(url, str):
        return None
    stripped = url.strip()
    if not stripped or len(stripped) > MAX_AUTH_URL_LENGTH:
        return None
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F or ch.isspace() or ch == '\\' for ch in stripped):
        return None
    parsed = urlsplit(stripped)
    host = (parsed.hostname or '').lower()
    if parsed.scheme != 'https' or host not in allowed_hosts:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    if parsed.port not in (None, 443):
        return None
    if path_prefixes and host in path_prefixes:
        if not parsed.path.startswith(path_prefixes[host]):
            return None
    if '/../' in parsed.path or parsed.path.endswith('/..'):
        return None
    if parsed.query:
        for key, vals in parse_qs(parsed.query, keep_blank_values=False).items():
            if key.lower() in {'redirect_uri', 'continue', 'next', 'url', 'return_to'}:
                for val in vals:
                    low = val.strip().lower()
                    if low.startswith(('javascript:', 'data:', 'vbscript:', 'file:')):
                        return None
    return stripped


def safe_gemini_auth_url(url: object) -> str | None:
    """Allow only bounded HTTPS OAuth URLs on official Google authentication hosts."""
    return safe_oauth_url(
        url,
        GEMINI_AUTH_HOSTS,
        path_prefixes={'accounts.google.com': '/o/oauth2/'},
    )


def extract_safe_auth_url(text: str) -> str | None:
    """Scan CLI output for an official Google OAuth authorization URL."""
    cleaned_text = _ANSI_ESCAPE_RE.sub('', text or '')
    for match in _URL_RE.findall(cleaned_text):
        cleaned = match.rstrip('.,;:')
        url = safe_gemini_auth_url(cleaned)
        if url:
            return url
    return None


def _is_safe_executable(path: Path, *, reject_temp_dirs: bool) -> bool:
    try:
        resolved = path.resolve(strict=True)
        st = resolved.stat()
    except OSError:
        return False
    if not stat.S_ISREG(st.st_mode) or not os.access(resolved, os.X_OK):
        return False
    # Reject world-writable executables (and group-writable unless owned by caller's primary group).
    if st.st_mode & stat.S_IWOTH:
        return False
    if (st.st_mode & stat.S_IWGRP) and hasattr(os, 'getgid') and st.st_gid != os.getgid():
        return False
    if reject_temp_dirs:
        for root in _UNTRUSTED_BIN_ROOTS:
            try:
                resolved.relative_to(root.resolve())
                return False
            except ValueError:
                pass
    return True


def find_gemini_binary(explicit: str | None = None) -> str | None:
    """Locate the installed ``gemini`` CLI binary without executing it."""
    if explicit is not None and explicit.strip():
        path = Path(explicit.strip()).expanduser()
        return str(path) if _is_safe_executable(path, reject_temp_dirs=False) else None
    candidates: list[str] = []
    for raw in (
        os.environ.get('FACTORY_GEMINI_BIN'),
        os.environ.get('GEMINI_CLI_BIN'),
    ):
        if raw and raw.strip():
            candidates.append(raw.strip())
    found_on_path = shutil.which('gemini')
    if found_on_path:
        candidates.append(found_on_path)
    home = Path.home()
    for fallback in (
        home / '.local' / 'bin' / 'gemini',
        home / '.npm-global' / 'bin' / 'gemini',
        Path('/usr/local/bin/gemini'),
        Path('/opt/homebrew/bin/gemini'),
    ):
        candidates.append(str(fallback))

    for item in candidates:
        path = Path(item).expanduser()
        if _is_safe_executable(path, reject_temp_dirs=True):
            return str(path)
    return None


def write_text_only_settings(gemini_home: Path, *, auth_type: str = 'oauth-personal') -> Path:
    """Write a locked-down ``.gemini/settings.json`` disabling all native tools & MCP."""
    cfg_dir = ensure_private_dir(gemini_home / '.gemini', mode=0o700)
    settings_path = cfg_dir / 'settings.json'
    payload = {
        'coreTools': [],
        'excludeTools': list(_EXCLUDED_BUILTIN_TOOLS),
        'mcpServers': {},
        'security': {
            'auth': {
                'selectedType': auth_type,
            },
        },
        'tools': {
            'sandbox': False,
            'autoAccept': False,
            'core': [],
            'exclude': list(_EXCLUDED_BUILTIN_TOOLS),
        },
        'general': {
            'disableAutoUpdate': True,
            'previewFeatures': True,
        },
        'privacy': {
            'usageStatisticsEnabled': False,
        },
    }
    return write_private_file_atomic(
        settings_path,
        json.dumps(payload, indent=2),
        file_mode=0o600,
        dir_mode=0o700,
    )


def child_environment(
    gemini_home: Path,
    *,
    api_key: str | None = None,
    system_md_path: Path | None = None,
    no_browser: bool = True,
    interactive_login: bool = False,
    allow_vertex: bool = False,
    source=None,
) -> dict[str, str]:
    """Build a minimal, credential-isolated environment for a Gemini CLI child process."""
    src = os.environ if source is None else source
    allowed = _ALLOWED_ENV_KEYS | _VERTEX_ENV_KEYS if allow_vertex else _ALLOWED_ENV_KEYS
    env: dict[str, str] = {}
    for k, v in src.items():
        ku = k.upper()
        if not allow_vertex and (ku.startswith('GOOGLE_CLOUD_') or ku in _VERTEX_ENV_KEYS):
            continue
        if k in allowed or ku in allowed:
            env[k] = v
    resolved_home = str(gemini_home.resolve())
    env['HOME'] = resolved_home
    env['USERPROFILE'] = resolved_home
    env['GEMINI_CLI_HOME'] = resolved_home
    env['GEMINI_FORCE_FILE_STORAGE'] = 'true'
    env['XDG_CONFIG_HOME'] = resolved_home
    env['NO_COLOR'] = '1'
    env['TERM'] = 'xterm-256color' if interactive_login else 'dumb'
    env['NODE_OPTIONS'] = ''
    env['GEMINI_CLI_NO_RELAUNCH'] = 'true'
    if no_browser:
        env['NO_BROWSER'] = 'true'
    if api_key:
        env['GEMINI_API_KEY'] = api_key
        env.pop('GOOGLE_API_KEY', None)
    else:
        env.pop('GEMINI_API_KEY', None)
        env.pop('GOOGLE_API_KEY', None)
    if system_md_path is not None:
        env['GEMINI_SYSTEM_MD'] = str(system_md_path.resolve())
    else:
        env.pop('GEMINI_SYSTEM_MD', None)
    return env


def _extract_json_object(raw_stdout: str) -> dict:
    text = (raw_stdout or '').strip()
    if not text:
        raise GeminiCliError('INVALID_OUTPUT', diagnostic_class='empty_output')
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    # Gemini CLI occasionally emits status/banner lines before the final JSON object.
    decoder = json.JSONDecoder()
    last_obj = None
    idx = 0
    while idx < len(text):
        brace = text.find('{', idx)
        if brace < 0:
            break
        try:
            obj, end = decoder.raw_decode(text, brace)
            if isinstance(obj, dict):
                last_obj = obj
            idx = end
        except json.JSONDecodeError:
            idx = brace + 1
    if last_obj is None:
        raise GeminiCliError('INVALID_OUTPUT', diagnostic_class='non_json_output')
    return last_obj


def _extract_usage(payload: dict) -> dict[str, int]:
    usage: dict[str, int] = {}
    stats = payload.get('stats')
    if isinstance(stats, dict):
        # Guard against any native tool calls sneaking through.
        tools_stats = stats.get('tools')
        if isinstance(tools_stats, dict):
            total_calls = tools_stats.get('totalCalls')
            if isinstance(total_calls, int) and total_calls > 0:
                raise GeminiCliError('TOOLS_UNAVAILABLE', diagnostic_class='native_tools_invoked')
        models_stats = stats.get('models')
        if isinstance(models_stats, dict):
            prompt_sum = 0
            output_sum = 0
            cached_sum = 0
            saw_prompt = False
            saw_output = False
            saw_cached = False
            for row in models_stats.values():
                if not isinstance(row, dict):
                    continue
                toks = row.get('tokens')
                if not isinstance(toks, dict):
                    continue
                if isinstance(toks.get('prompt'), int) and toks['prompt'] >= 0:
                    prompt_sum += toks['prompt']
                    saw_prompt = True
                elif isinstance(toks.get('input'), int) and toks['input'] >= 0:
                    prompt_sum += toks['input']
                    saw_prompt = True
                if isinstance(toks.get('candidates'), int) and toks['candidates'] >= 0:
                    output_sum += toks['candidates']
                    saw_output = True
                elif isinstance(toks.get('output'), int) and toks['output'] >= 0:
                    output_sum += toks['output']
                    saw_output = True
                if isinstance(toks.get('cached'), int) and toks['cached'] >= 0:
                    cached_sum += toks['cached']
                    saw_cached = True
            if saw_prompt:
                usage['input_tokens'] = prompt_sum
            if saw_output:
                usage['output_tokens'] = output_sum
            if saw_cached:
                usage['cached_input_tokens'] = cached_sum
    elif isinstance(payload.get('usage'), dict):
        raw_u = payload['usage']
        if isinstance(raw_u.get('input_tokens'), int):
            usage['input_tokens'] = raw_u['input_tokens']
        if isinstance(raw_u.get('output_tokens'), int):
            usage['output_tokens'] = raw_u['output_tokens']
        if isinstance(raw_u.get('cached_input_tokens'), int):
            usage['cached_input_tokens'] = raw_u['cached_input_tokens']
    return usage


def parse_gemini_json_output(raw_stdout: str) -> dict:
    """Parse ``gemini --output-format json`` stdout into ``{text, usage}``."""
    payload = _extract_json_object(raw_stdout)
    if payload.get('error'):
        err_blob = json.dumps(payload['error'], ensure_ascii=False)
        raise classify_gemini_failure(1, err_blob, '')
    usage = _extract_usage(payload)
    text = payload.get('response')
    if not isinstance(text, str):
        text = payload.get('text')
    if not isinstance(text, str) and isinstance(payload.get('candidates'), list) and payload['candidates']:
        first = payload['candidates'][0]
        if isinstance(first, dict):
            parts = ((first.get('content') or {}).get('parts') or [])
            joined = ''.join(p.get('text', '') for p in parts if isinstance(p, dict) and isinstance(p.get('text'), str))
            text = joined
    if not isinstance(text, str) or not text.strip():
        raise GeminiCliError('INVALID_OUTPUT', diagnostic_class='empty_response')
    return {'text': text.strip(), 'usage': usage}


def classify_gemini_failure(returncode: int, stdout: str, stderr: str) -> GeminiCliError:
    """Map Gemini CLI failure output to stable, credential-free error codes."""
    combined = f'{stderr or ""}\n{stdout or ""}'.lower()
    if any(tok in combined for tok in (
        'resource_exhausted',
        'quota exceeded',
        'rate limit',
        'too many requests',
        'status 429',
        '429 ',
        'exceeded your current quota',
    )):
        return GeminiCliError('QUOTA_DEPLETED', diagnostic_class='model_bridge_quota_depleted')
    if any(tok in combined for tok in (
        'unauthenticated',
        'api key not valid',
        'invalid api key',
        'not logged in',
        'please login',
        'authentication required',
        'oauth',
        'credentials',
        'status 401',
        '401 ',
        '403 forbidden',
        'permission_denied',
    )):
        return GeminiCliError('AUTH_REQUIRED', diagnostic_class='auth_required')
    if any(tok in combined for tok in ('model not found', 'models/', 'not_found', 'unsupported model')):
        return GeminiCliError('MODEL_UNAVAILABLE', diagnostic_class='model_unavailable')
    if returncode == 127 or 'no such file or directory' in combined:
        return GeminiCliError('CLI_NOT_INSTALLED', diagnostic_class='cli_not_installed')
    return GeminiCliError('TURN_FAILED', diagnostic_class='gemini_turn_failed')


class GeminiCliTransport:
    """Stateless, process-isolated runner for ``gemini --output-format json``."""

    def __init__(self, gemini_home: Path, *, binary: str | None = None):
        self.gemini_home = gemini_home.resolve()
        self._explicit_binary = binary
        self._oauth_sync_lock = threading.Lock()

    def binary_path(self) -> str | None:
        return find_gemini_binary(self._explicit_binary)

    def binary_info(self) -> dict[str, object]:
        binary = self.binary_path()
        if not binary:
            return {'installed': False, 'binary_path': None, 'version': None}
        ver: str | None = None
        try:
            with tempfile.TemporaryDirectory(prefix='jiuwen-gemini-ver-') as tmp_dir:
                tmp_path = Path(tmp_dir)
                try:
                    os.chmod(tmp_path, 0o700)
                except OSError:
                    pass
                proc = subprocess.run(
                    [binary, '--version'],
                    capture_output=True,
                    text=True,
                    timeout=4,
                    check=False,
                    env=child_environment(tmp_path),
                )
            line = (proc.stdout or proc.stderr or '').strip().splitlines()
            if line:
                ver = line[0].strip()[:64]
        except (OSError, subprocess.SubprocessError):
            ver = None
        return {'installed': True, 'binary_path': binary, 'version': ver}

    def ensure_settings(self, *, auth_type: str = 'oauth-personal') -> Path:
        ensure_private_dir(self.gemini_home, mode=0o700)
        return write_text_only_settings(self.gemini_home, auth_type=auth_type)

    def _copy_oauth_creds_to_run_dir(self, run_dir: Path) -> bytes | None:
        src_dir = self.gemini_home / '.gemini'
        src_creds = src_dir / 'oauth_creds.json'
        if src_creds.is_symlink() or not src_creds.is_file():
            return None
        try:
            initial_bytes = src_creds.read_bytes()
        except OSError:
            return None
        write_private_file_atomic(
            run_dir / '.gemini' / 'oauth_creds.json',
            initial_bytes,
            file_mode=0o600,
            dir_mode=0o700,
        )
        return initial_bytes

    def _sync_oauth_creds_back(self, run_dir: Path, initial_bytes: bytes | None) -> None:
        turn_creds = run_dir / '.gemini' / 'oauth_creds.json'
        if turn_creds.is_symlink() or not turn_creds.is_file():
            return
        try:
            updated = turn_creds.read_bytes()
        except OSError:
            return
        if not updated or updated == initial_bytes:
            return
        try:
            parsed = json.loads(updated.decode('utf-8'))
        except (UnicodeDecodeError, ValueError):
            return
        if not isinstance(parsed, dict) or not (parsed.get('refresh_token') or parsed.get('access_token')):
            return
        cfg_dir = ensure_private_dir(self.gemini_home / '.gemini', mode=0o700)
        target = cfg_dir / 'oauth_creds.json'
        lock_path = cfg_dir / '.oauth_creds.lock'
        with self._oauth_sync_lock:
            if lock_path.is_symlink():
                raise GeminiCliError('UNSAFE_PATH', diagnostic_class='symlink_rejected')
            if fcntl is not None:
                flags = os.O_RDWR | os.O_CREAT
                if hasattr(os, 'O_NOFOLLOW'):
                    flags |= os.O_NOFOLLOW
                fd = os.open(str(lock_path), flags, 0o600)
                try:
                    if hasattr(os, 'fchmod'):
                        try:
                            os.fchmod(fd, 0o600)
                        except OSError:
                            pass
                    deadline = time.monotonic() + _OAUTH_LOCK_TIMEOUT_S
                    acquired = False
                    while True:
                        try:
                            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                            acquired = True
                            break
                        except BlockingIOError:
                            if time.monotonic() >= deadline:
                                break
                            time.sleep(0.02)
                    if not acquired:
                        raise GeminiCliError('LOCK_TIMEOUT', diagnostic_class='oauth_lock_timeout')
                    write_private_file_atomic(target, updated, file_mode=0o600, dir_mode=0o700)
                finally:
                    try:
                        fcntl.flock(fd, fcntl.LOCK_UN)
                    except OSError:
                        pass
                    os.close(fd)
            else:
                write_private_file_atomic(target, updated, file_mode=0o600, dir_mode=0o700)

    async def invoke_text(
        self,
        prompt: str,
        *,
        model: str,
        system: str = '',
        timeout_s: float = 180.0,
        api_key: str | None = None,
        allow_vertex: bool = False,
    ) -> dict:
        try:
            validated_model = validate_model_id(model)
        except ValueError as exc:
            raise GeminiCliError('INVALID_MODEL', diagnostic_class='invalid_model') from exc
        binary = self.binary_path()
        if not binary:
            raise GeminiCliError('CLI_NOT_INSTALLED', diagnostic_class='cli_not_installed')

        run_dir = Path(tempfile.mkdtemp(prefix='jiuwen-gemini-turn-'))
        try:
            os.chmod(run_dir, 0o700)
        except OSError:
            pass
        system_file: Path | None = None
        process: asyncio.subprocess.Process | None = None
        use_oauth = oauth_enabled() and not api_key
        initial_oauth_bytes: bytes | None = None
        try:
            write_text_only_settings(run_dir, auth_type='gemini-api-key' if api_key else 'oauth-personal')
            if use_oauth:
                initial_oauth_bytes = self._copy_oauth_creds_to_run_dir(run_dir)
            if system and system.strip():
                system_file = run_dir / 'SYSTEM.md'
                write_private_file_atomic(system_file, system.strip() + '\n', file_mode=0o600, dir_mode=0o700)
            stdin_payload = prompt

            env = child_environment(
                run_dir,
                api_key=api_key,
                system_md_path=system_file,
                no_browser=True,
                allow_vertex=allow_vertex,
            )
            cmd = [binary, f'--model={validated_model}', '--output-format', 'json']
            popen_kwargs: dict[str, object] = {}
            if os.name == 'posix':
                popen_kwargs['start_new_session'] = True
            try:
                process = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    cwd=str(run_dir),
                    env=env,
                    **popen_kwargs,
                )
            except OSError as exc:
                raise GeminiCliError('CLI_NOT_INSTALLED', diagnostic_class='cli_not_installed') from exc

            try:
                async with asyncio.timeout(max(1.0, float(timeout_s))):
                    raw_out, raw_err = await process.communicate(stdin_payload.encode('utf-8'))
            except TimeoutError as exc:
                raise GeminiCliError('RUNTIME_TIMEOUT', diagnostic_class='runtime_timeout') from exc

            if use_oauth:
                await asyncio.to_thread(self._sync_oauth_creds_back, run_dir, initial_oauth_bytes)

            stdout_text = raw_out.decode('utf-8', errors='replace')
            stderr_text = raw_err.decode('utf-8', errors='replace')
            if process.returncode != 0:
                raise classify_gemini_failure(process.returncode or 1, stdout_text, stderr_text)
            parsed = parse_gemini_json_output(stdout_text)
            return {
                'text': parsed['text'],
                'usage': parsed['usage'],
                'identity': {'effective': validated_model, 'provider': 'gemini'},
            }
        finally:
            try:
                if process is not None and process.returncode is None:
                    terminate_process_group(process)
                    try:
                        await asyncio.wait_for(process.wait(), timeout=3.0)
                    except (Exception, asyncio.CancelledError):
                        pass
            finally:
                shutil.rmtree(run_dir, ignore_errors=True)
