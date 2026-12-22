"""Retry Factory model calls without replaying an agent turn or its tools."""
from __future__ import annotations

import asyncio
import math
import os
import re

import httpx
import openai

TRANSIENT_TRANSPORT = 'transient_transport'


class TransientTransportError(RuntimeError):
    """A model call exhausted its transport retry budget."""


MALFORMED_TOOL_CALL = 'malformed_tool_call'


class MalformedToolCallError(TransientTransportError):
    """The provider rejected generated tool arguments after bounded retries."""


def _causes(exc):
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        yield exc
        exc = exc.__cause__


def _server_error(exc):
    """Return (HTTP 500, tool argument parse failure), preferring the actual response over quoted errors."""
    status = fallback = None
    parse_failure = False
    for error in _causes(exc):
        if status is None:
            response = getattr(error, 'response', None)
            status = getattr(response, 'status_code', None) or getattr(error, 'status_code', None)
            if status is not None and status != 500:
                return False, False
        text = str(error).lower()
        if 'failed to parse tool call arguments as json' in text:
            parse_failure = True
        # OpenJiuwen can preserve the provider message without a response or chained cause.
        if fallback is None and re.match(r'(?:\[\d+\]|internalservererror:|error code:)', text):
            fallback = re.search(r'\berror code:\s*(\d{3})\b', text)
    if status is None and parse_failure and fallback:
        status = int(fallback[1])
    return status == 500, status == 500 and parse_failure


def is_tool_parse_error(exc):
    return _server_error(exc)[1]


def is_server_500_error(exc):
    return _server_error(exc)[0]


def is_transient_transport(exc):
    """Classify structured provider errors, including causes wrapped by openJiuwen."""
    for exc in _causes(exc):
        if isinstance(exc, (TimeoutError, ConnectionResetError, httpx.TimeoutException,
                            httpx.RemoteProtocolError, openai.APIConnectionError)):
            return True
        if isinstance(exc, (openai.APIStatusError, httpx.HTTPStatusError)):
            status = exc.response.status_code
            return status in {429, 502, 503, 504} or (
                isinstance(exc, openai.InternalServerError) and 500 <= status < 600)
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
