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
import shutil
import subprocess
import tempfile
from urllib.parse import urlsplit


DEFAULT_GEMINI_MODELS: tuple[str, ...] = (
    'gemini-3.1-pro-preview',
    'gemini-3-pro-preview',
    'gemini-3.8-flash',
    'gemini-3.5-flash',
    'gemini-3-flash-preview',
    'auto-gemini-3',
    'gemini-2.5-pro',
    'gemini-2.5-flash',
)
GEMINI_AUTH_HOSTS: frozenset[str] = frozenset({'accounts.google.com', 'oauth2.googleapis.com'})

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
    'GOOGLE_CLOUD_PROJECT',
    'GOOGLE_CLOUD_LOCATION',
    'GOOGLE_APPLICATION_CREDENTIALS',
    'GOOGLE_GENAI_USE_VERTEXAI',
})

_URL_RE = re.compile(r'https://[^\s"\'<>)\]]+')
_ANSI_RE = re.compile(r'\x1b\[[0-9;?]*[a-zA-Z]|\x1b\][^\x07]*\x07')


class GeminiCliError(RuntimeError):
    """Stable, credential-free error code emitted by the Gemini CLI transport."""

    def __init__(self, code: str, *, diagnostic_class: str = ''):
        super().__init__(code)
        self.code = code
        self.diagnostic_class = diagnostic_class


def safe_gemini_auth_url(url: object) -> str | None:
    """Allow only HTTPS OAuth URLs on official Google authentication hosts."""
    if not isinstance(url, str) or not url:
        return None
    parsed = urlsplit(url.strip())
    if parsed.scheme != 'https' or (parsed.hostname or '').lower() not in GEMINI_AUTH_HOSTS:
        return None
    return url.strip()


def extract_safe_auth_url(text: str) -> str | None:
    """Scan CLI output (including PTY streams with ANSI escapes) for a Google OAuth URL."""
    cleaned_text = _ANSI_RE.sub('', text or '')
    for match in _URL_RE.findall(cleaned_text):
        cleaned = match.rstrip('.,;:')
        url = safe_gemini_auth_url(cleaned)
        if url:
            return url
    return None


def find_gemini_binary(explicit: str | None = None) -> str | None:
    """Locate the installed ``gemini`` CLI binary without executing it."""
    candidates: list[str] = []
    for raw in (
        explicit,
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
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    return None


def write_text_only_settings(gemini_home: Path, *, auth_type: str = 'oauth-personal') -> Path:
    """Write a locked-down ``.gemini/settings.json`` disabling all native tools & MCP."""
    cfg_dir = gemini_home / '.gemini'
    cfg_dir.mkdir(parents=True, exist_ok=True)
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
    tmp = settings_path.with_suffix('.tmp')
    tmp.write_text(json.dumps(payload, indent=2), encoding='utf-8')
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(settings_path)
    return settings_path


def child_environment(
    gemini_home: Path,
    *,
    api_key: str | None = None,
    system_md_path: Path | None = None,
    no_browser: bool = True,
    interactive_login: bool = False,
    source=None,
) -> dict[str, str]:
    """Build a minimal, credential-isolated environment for a Gemini CLI child process."""
    src = os.environ if source is None else source
    env = {k: v for k, v in src.items() if k in _ALLOWED_ENV_KEYS or k.upper() in _ALLOWED_ENV_KEYS}
    resolved_home = str(gemini_home.resolve())
    env['HOME'] = resolved_home
    env['USERPROFILE'] = resolved_home
    env['GEMINI_CLI_HOME'] = resolved_home
    env['GEMINI_FORCE_FILE_STORAGE'] = 'true'
    env['XDG_CONFIG_HOME'] = str((gemini_home / '.config').resolve())
    env['NO_COLOR'] = '1'
    env['TERM'] = 'xterm-256color' if interactive_login else 'dumb'
    env['NODE_OPTIONS'] = ''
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

    def binary_path(self) -> str | None:
        return find_gemini_binary(self._explicit_binary)

    def binary_info(self) -> dict[str, object]:
        binary = self.binary_path()
        if not binary:
            return {'installed': False, 'binary_path': None, 'version': None}
        ver: str | None = None
        try:
            proc = subprocess.run(
                [binary, '--version'],
                capture_output=True,
                text=True,
                timeout=4,
                check=False,
                env=child_environment(self.gemini_home),
            )
            line = (proc.stdout or proc.stderr or '').strip().splitlines()
            if line:
                ver = line[0].strip()[:64]
        except (OSError, subprocess.SubprocessError):
            ver = None
        return {'installed': True, 'binary_path': binary, 'version': ver}

    def ensure_settings(self, *, auth_type: str = 'oauth-personal') -> Path:
        self.gemini_home.mkdir(parents=True, exist_ok=True)
        return write_text_only_settings(self.gemini_home, auth_type=auth_type)

    async def invoke_text(
        self,
        prompt: str,
        *,
        model: str,
        system: str = '',
        timeout_s: float = 180.0,
        api_key: str | None = None,
    ) -> dict:
        binary = self.binary_path()
        if not binary:
            raise GeminiCliError('CLI_NOT_INSTALLED', diagnostic_class='cli_not_installed')
        self.ensure_settings(auth_type='gemini-api-key' if api_key else 'oauth-personal')

        run_dir = Path(tempfile.mkdtemp(prefix='jiuwen-gemini-turn-'))
        system_file: Path | None = None
        process: asyncio.subprocess.Process | None = None
        try:
            if system and system.strip():
                system_file = run_dir / 'SYSTEM.md'
                system_file.write_text(system.strip() + '\n', encoding='utf-8')
                stdin_payload = f'SYSTEM INSTRUCTIONS:\n{system.strip()}\n\nREQUEST:\n{prompt}'
            else:
                stdin_payload = prompt

            env = child_environment(
                self.gemini_home,
                api_key=api_key,
                system_md_path=system_file,
                no_browser=True,
            )
            cmd = [binary, '--model', model, '--output-format', 'json']
            try:
                process = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    cwd=str(run_dir),
                    env=env,
                )
            except OSError as exc:
                raise GeminiCliError('CLI_NOT_INSTALLED', diagnostic_class='cli_not_installed') from exc

            try:
                async with asyncio.timeout(max(1.0, float(timeout_s))):
                    raw_out, raw_err = await process.communicate(stdin_payload.encode('utf-8'))
            except TimeoutError as exc:
                raise GeminiCliError('RUNTIME_TIMEOUT', diagnostic_class='runtime_timeout') from exc

            stdout_text = raw_out.decode('utf-8', errors='replace')
            stderr_text = raw_err.decode('utf-8', errors='replace')
            if process.returncode != 0:
                raise classify_gemini_failure(process.returncode or 1, stdout_text, stderr_text)
            parsed = parse_gemini_json_output(stdout_text)
            return {
                'text': parsed['text'],
                'usage': parsed['usage'],
                'identity': {'effective': model, 'provider': 'gemini'},
            }
        finally:
            if process is not None and process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                try:
                    await process.wait()
                except Exception:
                    pass
            shutil.rmtree(run_dir, ignore_errors=True)
