# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""BE-UT-012: verify full title lifecycle, ancestry and request isolation."""

import asyncio
from types import SimpleNamespace

import httpx
import pytest
from opentelemetry import trace
from opentelemetry.trace import StatusCode


def assert_child(child, parent):
    assert child.context.trace_id == parent.context.trace_id
    assert child.parent.span_id == parent.context.span_id
    assert parent.start_time <= child.start_time <= child.end_time <= parent.end_time


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/conversation/generate_title", "/nb/v1/generate_title"])
async def test_http_title_lifecycle(runtime, path):
    """BE-UT-012-01: entry, preparation, model and persistence share one trace."""
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=runtime.app()), base_url="http://test") as client:
        response = await client.post(path, params={"conversation_id": 42, "question": "hello"})
    assert response.json() == {"code": 0, "message": "success", "data": "Title: hello"}
    spans = {span.name: span for span in runtime.exporter.get_finished_spans()}
    http = spans[f"POST {path}"]
    operation = spans["conversation.generate_title"]
    assert_child(operation, http)
    for name in ("title.prepare", "model.generate", "title.persist"):
        assert_child(spans[name], operation)
    assert operation.attributes["openinference.span.kind"] == "CHAIN"
    assert operation.attributes["langfuse.trace.name"] == "生成会话标题"
    assert operation.attributes["session.id"] == "42"
    assert operation.attributes["input.value"] == "hello"
    assert operation.attributes["output.value"] == "Title: hello"
    runtime.save.assert_called_once_with(42, "Title: hello", "test-user", expected_snapshot={
        "conversation_title": "New Conversation", "title_version": 0,
    })
    assert not trace.get_current_span().get_span_context().is_valid


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["prepare", "invoke", "save"])
async def test_errors_remain_in_request_trace(runtime, stage):
    """BE-UT-012-02: failures before/after the model retain operation context."""
    getattr(runtime, stage).side_effect = ValueError("controlled title failure")
    transport = httpx.ASGITransport(app=runtime.app(), raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post("/conversation/generate_title")
    assert response.status_code == 500
    spans = {span.name: span for span in runtime.exporter.get_finished_spans()}
    operation = spans["conversation.generate_title"]
    assert_child(operation, spans["POST /conversation/generate_title"])
    assert operation.status.status_code == StatusCode.ERROR
    assert "controlled title failure" in operation.status.description
    assert "output.value" not in operation.attributes
    if stage == "prepare":
        runtime.invoke.assert_not_called()
    if stage != "save":
        runtime.save.assert_not_called()
    assert not trace.get_current_span().get_span_context().is_valid


@pytest.mark.asyncio
async def test_disabled_monitoring_preserves_behavior(runtime):
    """BE-UT-012-04: telemetry never becomes a requirement for title generation."""
    runtime.manager._config.enable_telemetry = False
    runtime.prepare.side_effect = None
    runtime.prepare.return_value = SimpleNamespace(system="Title", user="hello")
    runtime.invoke.side_effect = None
    runtime.invoke.return_value = "A title"
    runtime.save.side_effect = None
    title = await runtime.service.generate_conversation_title_service(1, "hello", "user", "tenant")
    assert title == "A title"
    runtime.save.assert_called_once_with(1, "A title", "user", expected_snapshot={
        "conversation_title": "New Conversation", "title_version": 0,
    })
    assert runtime.exporter.get_finished_spans() == ()


@pytest.mark.asyncio
async def test_cancelled_title_does_not_persist_late_result(runtime):
    """BE-UT-012-05: cancellation closes the service span and prevents a write."""
    started, release = asyncio.Event(), asyncio.Event()

    async def slow_model(**request):
        started.set()
        await release.wait()
        return await runtime.model(**request)

    runtime.invoke.side_effect = slow_model
    task = asyncio.create_task(runtime.service.generate_conversation_title_service(1, "hello", "user", "tenant"))
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        release.set()
    runtime.save.assert_not_called()
    operations = [span for span in runtime.exporter.get_finished_spans() if span.name == "conversation.generate_title"]
    assert len(operations) == 1
    assert not trace.get_current_span().get_span_context().is_valid
