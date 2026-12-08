# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from dataclasses import replace
from unittest.mock import AsyncMock, Mock

import pytest

from infrastructure.rdb.conversation_title_jobs import ClaimedTitle
from management.services.conversation import title_jobs


JOB = ClaimedTitle(42, "owner", "tenant", "zh", "设计一次对话恢复测试", 1, "lease")


@pytest.fixture
def title_worker(monkeypatch):
    model = AsyncMock(return_value="对话恢复测试")
    settle = Mock()
    monkeypatch.setattr(title_jobs, "call_llm_for_title", model)
    monkeypatch.setattr(title_jobs, "settle_conversation_title", settle)

    async def blocking(task, function, *args, lane, owner, **kwargs):
        return function(*args, **kwargs)

    monkeypatch.setattr(title_jobs, "run_blocking", blocking)
    return model, settle


@pytest.mark.asyncio
async def test_titles_use_the_persisted_first_message_and_actor(title_worker):
    model, settle = title_worker
    await title_jobs._generate_title(JOB)
    model.assert_awaited_once_with(JOB.question, JOB.tenant_id, JOB.language, user_id=JOB.user_id)
    settle.assert_called_once_with(JOB, title="对话恢复测试")


@pytest.mark.asyncio
async def test_temporary_model_error_keeps_the_job_for_retry(title_worker):
    model, settle = title_worker
    model.side_effect = TimeoutError()
    await title_jobs._generate_title(JOB)
    settle.assert_called_once_with(JOB, retry=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("attempt", [3, 4])
async def test_exhausted_or_expired_job_uses_the_first_message_as_fallback(title_worker, attempt):
    model, settle = title_worker
    model.return_value = "新对话"
    job = replace(JOB, attempt=attempt)
    await title_jobs._generate_title(job)
    assert model.await_count == (1 if attempt == 3 else 0)
    settle.assert_called_once_with(job, title=job.question)
