"""Governed Gemini CLI text-only completions provider for the Software Factory model pool."""
from __future__ import annotations

from .service import GeminiSubscriptionService, default_gemini_root, get_gemini_service
from .transport import (
    DEFAULT_GEMINI_MODELS,
    GEMINI_AUTH_HOSTS,
    GeminiCliError,
    GeminiCliTransport,
    classify_gemini_failure,
    find_gemini_binary,
    parse_gemini_json_output,
    safe_gemini_auth_url,
    write_text_only_settings,
)

__all__ = [
    'DEFAULT_GEMINI_MODELS',
    'GEMINI_AUTH_HOSTS',
    'GeminiCliError',
    'GeminiCliTransport',
    'GeminiSubscriptionService',
    'classify_gemini_failure',
    'default_gemini_root',
    'find_gemini_binary',
    'get_gemini_service',
    'parse_gemini_json_output',
    'safe_gemini_auth_url',
    'write_text_only_settings',
]
