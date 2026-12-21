"""Governed Gemini CLI text-only completions provider for the Software Factory model pool."""
from __future__ import annotations

from .service import GeminiSubscriptionService, default_gemini_root, get_gemini_service
from .transport import (
    DEFAULT_GEMINI_MODELS,
    GEMINI_AUTH_HOSTS,
    MAX_AUTH_URL_LENGTH,
    GeminiCliError,
    GeminiCliTransport,
    classify_gemini_failure,
    ensure_private_dir,
    find_gemini_binary,
    oauth_enabled,
    parse_gemini_json_output,
    safe_gemini_auth_url,
    safe_oauth_url,
    terminate_process_group,
    validate_model_id,
    write_private_file_atomic,
    write_text_only_settings,
)

__all__ = [
    'DEFAULT_GEMINI_MODELS',
    'GEMINI_AUTH_HOSTS',
    'MAX_AUTH_URL_LENGTH',
    'GeminiCliError',
    'GeminiCliTransport',
    'GeminiSubscriptionService',
    'classify_gemini_failure',
    'default_gemini_root',
    'ensure_private_dir',
    'find_gemini_binary',
    'get_gemini_service',
    'oauth_enabled',
    'parse_gemini_json_output',
    'safe_gemini_auth_url',
    'safe_oauth_url',
    'terminate_process_group',
    'validate_model_id',
    'write_private_file_atomic',
    'write_text_only_settings',
]
