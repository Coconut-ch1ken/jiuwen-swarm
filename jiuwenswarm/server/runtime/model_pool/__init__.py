"""Unified multi-provider CLI model pool (Codex CLI + Gemini CLI) for Software Factory."""
from __future__ import annotations

from .pool import (
    ALLOWED_OAUTH_HOSTS,
    DEFAULT_CODEX_MODELS,
    DEFAULT_ROUTING,
    ModelPoolService,
    default_pool_root,
    get_model_pool_service,
    infer_provider_for_model,
    is_known_pool_model,
    safe_provider_auth_url,
)

__all__ = [
    'ALLOWED_OAUTH_HOSTS',
    'DEFAULT_CODEX_MODELS',
    'DEFAULT_ROUTING',
    'ModelPoolService',
    'default_pool_root',
    'get_model_pool_service',
    'infer_provider_for_model',
    'is_known_pool_model',
    'safe_provider_auth_url',
]
