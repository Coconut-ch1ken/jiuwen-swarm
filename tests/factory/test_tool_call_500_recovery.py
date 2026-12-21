"""Regression tests for #508: HTTP 500 tool-call parse recovery and file-path-first artifact publishing."""
from __future__ import annotations

from unittest.mock import patch

import httpx
import openai
import pytest

from jiuwenswarm.factory import deep_agent_runtime, transport


def _make_internal_server_error(status_code: int = 500, body: str = 'Failed to parse tool call') -> openai.InternalServerError:
    request = httpx.Request('POST', 'http://127.0.0.1:18769/v1/chat/completions')
    response = httpx.Response(status_code, request=request, text=body)
    return openai.InternalServerError(body, response=response, body={'error': {'message': body}})


def test_is_server_500_error_detects_wrapped_internal_server_error():
    err = _make_internal_server_error(500)
    wrapped = RuntimeError('openjiuwen wrapper')
    wrapped.__cause__ = err
    assert transport.is_server_500_error(err) is True
    assert transport.is_server_500_error(wrapped) is True
    assert transport.is_server_500_error(_make_internal_server_error(503)) is False
    assert transport.is_server_500_error(TimeoutError('timed out')) is False


@pytest.mark.asyncio
async def test_transport_retry_model_injects_recovery_hint_once_on_http_500(monkeypatch):
    monkeypatch.setenv('FACTORY_TRANSPORT_RETRY_BASE_SEC', '0')
    monkeypatch.setenv('FACTORY_TRANSPORT_MAX_RETRIES', '3')

    seen_calls: list[tuple[list[dict], float | None]] = []

    async def fake_super_invoke(self, messages, **kwargs):
        seen_calls.append((list(messages), kwargs.get('temperature')))
        if len(seen_calls) <= 2:
            raise _make_internal_server_error(500, 'Failed to parse tool call')
        return {'content': 'recovered'}

    original_messages = [{'role': 'user', 'content': 'inspect the engine'}]
    model = deep_agent_runtime._TransportRetryModel.__new__(deep_agent_runtime._TransportRetryModel)

    with patch.object(deep_agent_runtime.Model, 'invoke', fake_super_invoke):
        result = await model.invoke(original_messages, temperature=0.0)

    assert result == {'content': 'recovered'}
    assert len(seen_calls) == 3
    # Caller's original list is never mutated.
    assert len(original_messages) == 1
    # First call has no recovery hint; retries 2 and 3 have exactly one recovery hint and temperature >= 0.2.
    assert len(seen_calls[0][0]) == 1
    assert seen_calls[0][1] == 0.0
    assert len(seen_calls[1][0]) == 2
    assert 'FactoryToolCallRecovery' in seen_calls[1][0][-1]['content']
    assert 'type="artifact"' in seen_calls[1][0][-1]['content']
    assert seen_calls[1][1] == 0.2
    # Recovery hint is injected only once across multiple 500 retries.
    assert len(seen_calls[2][0]) == 2


@pytest.mark.asyncio
async def test_transport_retry_model_does_not_inject_hint_on_503_or_timeout(monkeypatch):
    monkeypatch.setenv('FACTORY_TRANSPORT_RETRY_BASE_SEC', '0')
    monkeypatch.setenv('FACTORY_TRANSPORT_MAX_RETRIES', '2')

    seen_calls: list[list[dict]] = []

    async def fake_super_invoke(self, messages, **kwargs):
        seen_calls.append(list(messages))
        if len(seen_calls) == 1:
            raise TimeoutError('transient timeout')
        return {'content': 'ok'}

    model = deep_agent_runtime._TransportRetryModel.__new__(deep_agent_runtime._TransportRetryModel)
    with patch.object(deep_agent_runtime.Model, 'invoke', fake_super_invoke):
        result = await model.invoke([{'role': 'user', 'content': 'hi'}])

    assert result == {'content': 'ok'}
    assert len(seen_calls) == 2
    assert len(seen_calls[1]) == 1


@pytest.mark.asyncio
async def test_wrapped_parse_failure_has_bounded_retries_and_safe_diagnostic(monkeypatch):
    monkeypatch.setenv('FACTORY_TRANSPORT_RETRY_BASE_SEC', '0')
    monkeypatch.setenv('FACTORY_TRANSPORT_MAX_RETRIES', '4')
    calls = []

    async def fail(self, messages, **kwargs):
        calls.append(list(messages))
        raise RuntimeError('[181001] InternalServerError: Error code: 500 - '
                           'Failed to parse tool call arguments as JSON: private argument')

    model = deep_agent_runtime._TransportRetryModel.__new__(deep_agent_runtime._TransportRetryModel)
    with patch.object(deep_agent_runtime.Model, 'invoke', fail):
        with pytest.raises(transport.MalformedToolCallError) as error:
            await model.invoke([{'role': 'user', 'content': 'Inspect'}])
    assert str(error.value) == 'Invalid tool-call JSON after 5 call(s)'
    assert [len(messages) for messages in calls] == [1, 2, 2, 2, 2]
    assert 'Without a file writer' in calls[-1][-1]['content']
    assert not transport.is_tool_parse_error(RuntimeError('Error code: 500 - unavailable'))
