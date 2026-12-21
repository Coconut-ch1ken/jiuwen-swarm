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


MALFORMED_TOOL_CALL = 'malformed_tool_call'


class MalformedToolCallError(TransientTransportError):
    """The provider rejected generated tool arguments after bounded retries."""


def is_tool_parse_error(exc):
    """OpenJiuwen sometimes retains only the provider message."""
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        text = str(exc).lower()
        if ('failed to parse tool call arguments as json' in text and
                (getattr(exc, 'status_code', None) == 500 or 'error code: 500' in text)):
            return True
        exc = exc.__cause__
    return False


def is_server_500_error(exc):
    """Return True when an exception chain carries an HTTP 500 server error (e.g. tool-call parse 500)."""
    if is_tool_parse_error(exc):
        return True
    seen = set()
    cur = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, (openai.APIStatusError, httpx.HTTPStatusError)):
            response = getattr(cur, 'response', None)
            if response is not None and getattr(response, 'status_code', None) == 500:
                return True
        if getattr(cur, 'status_code', None) == 500:
            return True
        cur = cur.__cause__
    return False


def is_transient_transport(exc):
    """Classify structured provider errors, including causes wrapped by openJiuwen."""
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
            parse_error = is_tool_parse_error(exc)
            if not parse_error and not is_transient_transport(exc):
                raise
            if attempt == retries:
                if parse_error:
                    raise MalformedToolCallError(
                        f'Invalid tool-call JSON after {attempt + 1} call(s)') from exc
                raise TransientTransportError(
                    f'Model bridge unavailable after {attempt + 1} call(s): {exc}') from exc
            if on_retry is not None:
                on_retry(attempt, exc)
            await asyncio.sleep(delay)
            delay *= 2
