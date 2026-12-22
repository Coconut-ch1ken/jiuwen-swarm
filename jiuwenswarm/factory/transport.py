"""Retry Factory model calls without replaying an agent turn or its tools."""
from __future__ import annotations

import asyncio
import math
import os

import httpx
import openai

TRANSIENT_TRANSPORT = 'transient_transport'


class TransientTransportError(RuntimeError):
    """A model call exhausted its transport retry budget."""


def _is_provider_wrapper_error(exc) -> bool:
    """Return True only for OpenJiuwen / OpenAI / httpx provider-adapter exceptions (not arbitrary app errors)."""
    mod = type(exc).__module__ or ''
    return mod.startswith(('openjiuwen', 'openai', 'httpx'))


def is_server_500_error(exc):
    """Return True when an exception chain carries an HTTP 500 server error (e.g. tool-call parse 500)."""
    seen = set()
    stack = [exc]
    while stack:
        cur = stack.pop()
        if cur is None or id(cur) in seen:
            continue
        seen.add(id(cur))
        if isinstance(cur, (openai.APIStatusError, httpx.HTTPStatusError)):
            response = getattr(cur, 'response', None)
            status = getattr(response, 'status_code', None) if response is not None else None
            if status is not None:
                if status == 500:
                    return True
                continue
        status_attr = getattr(cur, 'status_code', None)
        if status_attr is not None:
            if status_attr == 500:
                return True
            continue
        if _is_provider_wrapper_error(cur):
            msg = str(cur)
            if 'Error code: 500' in msg or 'Failed to parse tool call' in msg:
                return True
        if cur.__cause__ is not None:
            stack.append(cur.__cause__)
        if cur.__context__ is not None:
            stack.append(cur.__context__)
    return False


def is_transient_transport(exc):
    """Classify structured provider errors, including causes wrapped by openJiuwen."""
    if is_server_500_error(exc):
        return True
    while exc is not None:
        if isinstance(exc, (TimeoutError, ConnectionResetError, httpx.TimeoutException,
                            httpx.RemoteProtocolError, openai.APIConnectionError)):
            return True
        if isinstance(exc, (openai.APIStatusError, httpx.HTTPStatusError)):
            status = exc.response.status_code
            return status in {429, 502, 503, 504} or (
                isinstance(exc, openai.InternalServerError) and 500 <= status < 600)
        exc = exc.__cause__
    return False


async def retry_model_call(call, *, on_retry=None):
    try:
        retries = max(0, int(os.getenv('FACTORY_TRANSPORT_MAX_RETRIES', '4')))
    except ValueError:
        retries = 4
    try:
        delay = float(os.getenv('FACTORY_TRANSPORT_RETRY_BASE_SEC', '1.0'))
        if not math.isfinite(delay) or delay < 0:
            delay = 1.0
    except ValueError:
        delay = 1.0

    for attempt in range(retries + 1):
        try:
            return await call()
        except Exception as exc:
            if not is_transient_transport(exc):
                raise
            if attempt == retries:
                raise TransientTransportError(
                    f'Model bridge unavailable after {attempt + 1} call(s): {exc}') from exc
            if on_retry is not None:
                on_retry(attempt, exc)
            await asyncio.sleep(delay)
            delay *= 2
