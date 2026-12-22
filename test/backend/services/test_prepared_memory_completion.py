# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from infrastructure.memory.extraction import FaMemoryExtractor
from infrastructure.rdb import conversation_memory_completion as queue
from runtime.agentos import memory_completion as completion
from test.common.memory_trace import memory_trace

JOB = queue.MemoryJob("a" * 32, queue.FINAL_ANSWER, 7, "b" * 32, 1, None)
SOURCE = queue.MemorySource("tenant-a", "user-a", 42, 81, "final answer", "original query", 1)


@pytest.fixture
def worker(monkeypatch):
    async def inline(_name, fn, *args, lane, owner, **kwargs):
        return fn(*args, **kwargs)

    read = Mock(return_value=SOURCE)
    enabled = Mock(return_value=True)
    settle = Mock(return_value=True)
    checkpoint = Mock(return_value=True)
    extractor = SimpleNamespace(select_items=AsyncMock(return_value=["memo", "memo"]), store_item=AsyncMock(),
                                model_client=None, shorten_items=AsyncMock(return_value=[]))
    monkeypatch.setattr(completion, "run_blocking", inline)
    monkeypatch.setattr(queue, "read_source", read)
    monkeypatch.setattr(queue, "settle", settle)
    monkeypatch.setattr(queue, "checkpoint", checkpoint)
    monkeypatch.setattr(completion, "automatic_memory_allowed", enabled)
    monkeypatch.setattr(completion, "build_memory_service_for_fa_extraction", Mock())
    monkeypatch.setattr(completion, "FaMemoryExtractor", Mock(return_value=extractor))
    monkeypatch.setattr(completion, "read_memory_model_id", Mock(return_value=11))
    return SimpleNamespace(read=read, enabled=enabled, settle=settle, checkpoint=checkpoint, extractor=extractor)


@pytest.mark.asyncio
async def test_lease_loss_before_checkpoint_prevents_store(worker):
    worker.checkpoint.return_value = False
    await completion.process_memory_job(JOB)
    worker.extractor.store_item.assert_not_awaited()


@pytest.mark.asyncio
async def test_resumed_selection_skips_inference_and_requests_retry_on_failed_write(worker):
    job = replace(JOB, selected_items=["memo"], attempts=2)
    worker.extractor.store_item.side_effect = RuntimeError("offline")
    await completion.process_memory_job(job)
    worker.extractor.select_items.assert_not_awaited()
    worker.extractor.store_item.assert_awaited_once_with("memo")
    worker.settle.assert_called_once_with(job, retry=True)


@pytest.mark.asyncio
async def test_turn_ingest_uses_committed_unit_ids_without_final_answer(worker, monkeypatch):
    job = replace(JOB, job_type=queue.TURN_COMPLETED)
    read = Mock(return_value=[
        {"unit_id": 11, "unit_index": 0, "unit_type": "tool", "unit_content": "tool content"},
        {"unit_id": 12, "unit_index": 1, "unit_type": "final_answer", "unit_content": "final answer"},
    ])
    ingest = AsyncMock(return_value=[])
    monkeypatch.setattr(completion, "get_units_by_message", read)
    monkeypatch.setattr(completion, "ingestion_service",
                        lambda: SimpleNamespace(send_ingest_all_enabled=ingest))
    await completion.process_memory_job(job)

    read.assert_called_once_with(81)
    ingest.assert_awaited_once()
    args = ingest.await_args.kwargs
    assert (args["tenant_id"], args["user_id"], args["agent_id"], args["conversation_id"], args["event_id"]) == (
        "tenant-a", "user-a", "7", "42", "81",
    )
    unit, = args["units"]
    assert (unit.event_id, unit.unit_content) == ("11", "tool content")
    worker.settle.assert_called_once_with(job, retry=False)


@pytest.mark.asyncio
@pytest.mark.parametrize("job_type", [queue.FINAL_ANSWER, queue.TURN_COMPLETED])
async def test_configuration_read_failure_retries_instead_of_finishing(worker, monkeypatch, job_type):
    error = RuntimeError("configuration database unavailable")
    worker.enabled.side_effect = error
    ingest = AsyncMock()
    monkeypatch.setattr(completion, "_ingest_turn", ingest)
    job = replace(JOB, job_type=job_type)
    await completion.process_memory_job(job)
    worker.extractor.select_items.assert_not_awaited()
    ingest.assert_not_awaited()
    worker.settle.assert_called_once_with(job, retry=True)
    # A recovered configuration must make the same persisted work eligible again.
    worker.enabled.side_effect = None
    worker.settle.reset_mock()
    retried = replace(job, attempts=2)
    await completion.process_memory_job(retried)
    worker.settle.assert_called_once_with(retried, retry=False)
    assert worker.extractor.store_item.await_count == int(job_type == queue.FINAL_ANSWER)
    assert ingest.await_count == int(job_type == queue.TURN_COMPLETED)


@pytest.mark.asyncio
@pytest.mark.parametrize("job_type", [queue.FINAL_ANSWER, queue.TURN_COMPLETED])
@pytest.mark.parametrize("executed_version", [0, 1])
@pytest.mark.parametrize("executed_enabled", [False, True])
async def test_later_publication_does_not_replace_executed_memory_policy(
    worker, monkeypatch, executed_version, executed_enabled, job_type,
):
    source = SimpleNamespace(**{**vars(SOURCE), "agent_version_no": executed_version})
    worker.read.return_value = source
    worker.enabled.side_effect = lambda _tenant, _user, _id, version: (
        executed_enabled if version == executed_version else not executed_enabled
    )
    ingest = AsyncMock()
    monkeypatch.setattr(completion, "_ingest_turn", ingest)
    job = replace(JOB, job_type=job_type)
    await completion.process_memory_job(job)
    worker.enabled.assert_called_once_with("tenant-a", "user-a", 7, executed_version)
    assert worker.extractor.store_item.await_count == int(executed_enabled and job_type == queue.FINAL_ANSWER)
    assert ingest.await_count == int(executed_enabled and job_type == queue.TURN_COMPLETED)
    worker.settle.assert_called_once_with(job, retry=False)


@pytest.mark.asyncio
@pytest.mark.parametrize("version", [0, 1])
async def test_fa_facade_forwards_executed_version_to_backend(monkeypatch, version):
    from contracts.agentos import AgentMemoryReceipt
    from infrastructure.agentos_identity import ServicePrincipal

    store = AsyncMock(return_value=AgentMemoryReceipt(memory_id=19, event="ADD"))
    deliver = AsyncMock()
    monkeypatch.setattr(completion, "get_memory_store_service", lambda: SimpleNamespace(store=store))
    monkeypatch.setattr(completion, "notify_memory_stored", deliver)
    time = "2026-12-31T23:50:00+08:00" if version else None
    service = completion.build_memory_service_for_fa_extraction(agent_version_no=version, source_turn_time=time)

    result = await service.store_memory(
        content="memo", tenant_id="tenant", user_id="user", agent_id="7", conversation_id="42",
    )

    assert result.memory_id == "19"
    payload, actor = store.await_args.args
    assert (payload.agent_id, payload.agent_version_no, payload.content) == (7, version, "memo")
    assert (payload.source_turn_time.isoformat() if payload.source_turn_time else None) == time
    assert actor == ServicePrincipal("user", "tenant")
    assert deliver.await_args.args[0].agent_version_no == version


@pytest.mark.asyncio
async def test_extraction_uses_the_original_turn_clock(worker):
    time = "2026-12-31T23:50:00+08:00"
    worker.read.return_value = replace(SOURCE, turn_time=time)

    await completion.process_memory_job(JOB)

    worker.extractor.select_items.assert_awaited_once_with(
        "final answer", "original query", turn_time=time, shorten=False,
    )
    model = SimpleNamespace(chat=AsyncMock(return_value="<memory-item>Listened to “Tomorrow” yesterday</memory-item>"))
    extractor = FaMemoryExtractor(
        tenant_id="tenant", user_id="user", agent_id="7", conversation_id="42", model_client=model,
    )
    assert await extractor.select_items("You listened to the song.", "I listened to “Tomorrow” yesterday.", turn_time=time) == [
        "Listened to “Tomorrow” yesterday",
    ]
    prompt = model.chat.await_args.args[0][1]["content"]
    assert time in prompt and "2026-12-30" not in prompt


@pytest.mark.asyncio
async def test_extraction_preserves_relative_dates_in_chinese():
    model = SimpleNamespace(chat=AsyncMock(return_value="<memory-item>考虑下个月出游</memory-item>"))
    extractor = FaMemoryExtractor(
        tenant_id="tenant", user_id="user", agent_id="7", conversation_id="42", model_client=model,
    )
    anchor = "2026-12-31T23:50:00+08:00"
    assert await extractor.select_items("考虑下个月出游", "我在考虑下个月出游", turn_time=anchor) == [
        "考虑下个月出游",
    ]
    assert await extractor.select_items("考虑下个月出游", "提醒一下之前的计划", turn_time=anchor) == [
        "考虑下个月出游",
    ]


@pytest.mark.asyncio
async def test_missing_extraction_model_settles_without_inference_or_write(worker, monkeypatch, memory_trace):
    monkeypatch.setattr(completion, "read_memory_model_id", Mock(return_value=None))

    await completion.process_memory_job(JOB)

    worker.extractor.select_items.assert_not_awaited()
    worker.extractor.store_item.assert_not_awaited()
    worker.checkpoint.assert_not_called()
    worker.settle.assert_called_once_with(JOB, retry=False)
    span = memory_trace()["memory.completion.final_answer"]
    assert span.attributes["memory.outcome"] == "no_extraction_model"


@pytest.mark.asyncio
@pytest.mark.parametrize("retry_result", ["<memory-item>Compact fact</memory-item>", TimeoutError()])
async def test_extraction_retries_only_the_item_above_the_character_limit(retry_result):
    accepted = "记" * 1050
    oversized = "忆" * 1051
    model = SimpleNamespace(chat=AsyncMock(side_effect=[
        f"<memory-item>{accepted}</memory-item><memory-item>{oversized}</memory-item>",
        retry_result,
    ]))
    extractor = FaMemoryExtractor(
        tenant_id="tenant", user_id="user", agent_id="7", conversation_id="42", model_client=model,
    )

    items = await extractor.select_items("answer", "question")

    assert items == ([accepted] if isinstance(retry_result, Exception) else [accepted, "Compact fact"])
    original_prompt = model.chat.await_args_list[0].args[0][1]["content"]
    retry_prompt = model.chat.await_args_list[1].args[0][1]["content"]
    assert "1000" in original_prompt and "1000" in retry_prompt
    assert oversized in retry_prompt and accepted not in retry_prompt


@pytest.mark.asyncio
@pytest.mark.parametrize(("first_content", "later_content", "same_fact"), [
    ("I like walking", "I like walking", True),
    ("I plan to walk on 2026-12-19", "I plan to walk on 2026-12-19", True),
    ("I plan to walk on 2026-12-18", "I plan to walk on 2026-12-19", False),
])
async def test_fa_deduplication_uses_normalized_content(monkeypatch, first_content, later_content, same_fact):
    from contracts.agentos import AgentMemoryReceipt

    store = AsyncMock(return_value=AgentMemoryReceipt(memory_id=19, event="ADD"))
    monkeypatch.setattr(completion, "get_memory_store_service", lambda: SimpleNamespace(store=store))
    monkeypatch.setattr(completion, "notify_memory_stored", AsyncMock())
    for content, time in ((first_content, "2026-12-17T20:00:00+08:00"),
                          (later_content, "2026-12-18T20:00:00+08:00")):
        service = completion.build_memory_service_for_fa_extraction(
            agent_version_no=1, source_turn_time=time,
        )
        await service.store_memory(content=content, tenant_id="tenant", user_id="user",
                                   agent_id="7", conversation_id="42")
    first, later = [call.args[0] for call in store.await_args_list]
    assert (first.idempotency_key == later.idempotency_key) is same_fact
    assert first.source_turn_time != later.source_turn_time


@pytest.mark.asyncio
async def test_completion_saves_accepted_items_before_attempting_shortening(worker):
    oversized = "x" * 1051
    worker.extractor.select_items.return_value = ["accepted", oversized]

    async def shorten(items, *, deadline):
        assert items == [oversized]
        assert 0 < deadline - asyncio.get_running_loop().time() < 240
        worker.extractor.store_item.assert_awaited_once_with("accepted")
        worker.checkpoint.assert_called_once_with(JOB, ["accepted", oversized])
        return ["shortened"]

    worker.extractor.shorten_items.side_effect = shorten
    await completion.process_memory_job(JOB)

    assert [call.args[0] for call in worker.extractor.store_item.await_args_list] == ["accepted", "shortened"]
    worker.checkpoint.assert_called_with(JOB, ["accepted", "shortened"])
    worker.settle.assert_called_once_with(JOB, retry=False)


@pytest.mark.asyncio
async def test_shortening_uses_one_deadline_and_drops_unfinished_items():
    from time import monotonic

    async def slow(_):
        await asyncio.sleep(1)

    model = SimpleNamespace(chat=AsyncMock(side_effect=slow))
    extractor = FaMemoryExtractor(
        tenant_id="tenant", user_id="user", agent_id="7", conversation_id="42", model_client=model,
    )
    assert await extractor.shorten_items(["x" * 1051, "y" * 1051], deadline=monotonic() + 0.02) == []
    model.chat.assert_awaited_once()
