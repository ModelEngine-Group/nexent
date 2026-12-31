# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Keep preparation diagnostics in server logs without changing public errors."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException

from agentos.identity import ServicePrincipal
from agentos.protocol import CompatibilityConversationRun
from runtime.agentos.conversation import first_turn


@pytest.mark.asyncio
@pytest.mark.parametrize('http_error', [True, False])
async def test_failed_preparation_logs_original_exception_chain(monkeypatch, caplog, http_error):
    cause = ValueError('Invalid embedding dimensions')
    failure = HTTPException(422, detail='Agent resources could not be prepared for AgentOS') if http_error else cause
    if http_error:
        failure.__cause__ = cause
    prepare = AsyncMock(side_effect=failure)
    fail = Mock(return_value=False)
    admit = AsyncMock()

    async def io(_name, fn, *args):
        return fn(*args)

    monkeypatch.setattr(first_turn, '_stage_claimed', prepare)
    monkeypatch.setattr(first_turn, 'fail_queued_turn', fail)
    monkeypatch.setattr(first_turn, 'admit_staged_conversation', admit)
    monkeypatch.setattr(first_turn, '_io', io)
    job = SimpleNamespace(
        payload=CompatibilityConversationRun(request={'query': 'hello', 'agent_id': 9}),
        actor=ServicePrincipal('user', 'tenant'), reference=SimpleNamespace(run_id='a' * 32),
    )

    await first_turn._prepare_job(job)

    record, = [item for item in caplog.records if item.name == first_turn.__name__]
    assert record.exc_info[1] is failure
    assert 'run_id=' + 'a' * 32 in record.getMessage()
    assert 'Invalid embedding dimensions' in caplog.text
    if http_error:
        assert 'status=422' in record.getMessage()
        assert failure.detail in caplog.text
    fail.assert_called_once_with(job, None)
    admit.assert_not_awaited()
