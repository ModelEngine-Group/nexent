# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Failed protocol responses keep their full diagnostics in the interface log files."""

import gzip
import logging
from logging.config import DictConfigurator
from time import monotonic
from unittest.mock import MagicMock

import httpx
import pytest
from redis.exceptions import ResponseError

from backend.http import logging as service_logging
from contracts.agentos import (
    AgentMemoryStored,
    AgentOperation,
    ManagementOperation,
    RunSpecModel,
    WorkbenchDebugSkillLookup,
)
from contracts.constants import environment
from contracts.errors.exceptions import RuntimeUpstreamError
from infrastructure.agentos_client import AgentOSClient
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.redis.kv import RedisKeyValueConfig, RedisKeyValueStore
from nexent.storage.errors import OutcomeUnknown, Unavailable
from nexent.storage.models import TTL, OperationContext, Revision, StorageScope, TTLMode
from runtime.agentos import prepared_agent_creator, prepared_memory, prepared_workbench
from runtime.agentos.prepared_automation import _proposal_response

_ERROR_TEXT = "upstream failure\n" + "原始错误正文\n" * 500 + "end of original error"


@pytest.fixture
def interface_logs(tmp_path, monkeypatch):
    log_root = tmp_path / "logs" / "logs"
    monkeypatch.setattr(service_logging, "LOG_DIR", log_root)
    config = service_logging.get_uvicorn_logging_config(
        categories=["runtime", "model_call"], interface_error_service="runtime",
    )
    assert config["root"]["handlers"] == ["console", "file_runtime"]
    configurator = DictConfigurator(config)
    plain = configurator.config["formatters"]["plain"]
    configurator.config["formatters"]["plain"] = configurator.configure_formatter(plain)
    handlers = []
    for category in ("agentos", "storageInterface"):
        name = f"interface_errors.{category}"
        logger = logging.getLogger(name)
        logger_config = config["loggers"][name]
        handler_name, = logger_config["handlers"]
        handler = configurator.configure_handler(configurator.config["handlers"][handler_name])
        handlers.append(handler)
        monkeypatch.setattr(logger, "handlers", [handler])
        monkeypatch.setattr(logger, "level", getattr(logging, logger_config["level"]))
        monkeypatch.setattr(logger, "propagate", logger_config["propagate"])
    yield log_root / "error"
    for handler in handlers:
        handler.close()


@pytest.fixture
def agentos_client(monkeypatch):
    monkeypatch.setattr(environment, "JWT_SECRET", "local-agentos-error-test-secret")

    def create(handler):
        return AgentOSClient(
            "http://runtime.test",
            lambda **kwargs: httpx.AsyncClient(transport=httpx.MockTransport(handler), **kwargs),
        )

    return create


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [200, 302, 503])
async def test_json_response_logging_follows_http_status(agentos_client, interface_logs, status):
    content = b"{}" if status == 200 else _ERROR_TEXT.encode()
    client = agentos_client(lambda request: httpx.Response(status, content=content))
    call = client._post_json(AgentOperation.RECOVERY_STATUS, RunSpecModel(), "owner", "tenant")
    log = interface_logs / "agentos" / "nexent_runtime.log"
    if status == 200:
        assert await call == {}
        assert not log.exists()
        return

    with pytest.raises(RuntimeUpstreamError) as caught:
        await call
    assert caught.value.status_code == status
    assert caught.value.content == content
    contents = log.read_text(encoding="utf-8")
    assert f"status={status}" in contents
    assert AgentOperation.RECOVERY_STATUS.value in contents
    assert _ERROR_TEXT in contents
    assert "Stack (most recent call last):" in contents
    assert "in _post_json" in contents
    assert not (interface_logs / "storageInterface" / "nexent_runtime.log").exists()


class ErrorStream(httpx.AsyncByteStream):
    def __init__(self, chunks):
        self.chunks = chunks
        self.closed = False

    async def __aiter__(self):
        for chunk in self.chunks:
            yield chunk

    async def aclose(self):
        self.closed = True


@pytest.mark.asyncio
async def test_stream_error_logged_before_consumption_and_replayed_unchanged(agentos_client, interface_logs):
    wire_body = gzip.compress(_ERROR_TEXT.encode())
    stream = ErrorStream([wire_body[:20], wire_body[20:]])
    client = agentos_client(lambda request: httpx.Response(
        422, stream=stream, headers={"content-encoding": "gzip", "content-type": "text/plain; charset=utf-8"},
    ))
    response = await client._open_stream(AgentOperation.RUN_EPHEMERAL, RunSpecModel(), "owner", "tenant")
    contents = (interface_logs / "agentos" / "nexent_runtime.log").read_text(encoding="utf-8")
    assert "status=422" in contents and "in _open_stream" in contents
    assert _ERROR_TEXT in contents
    assert stream.closed
    assert response.status_code == 422
    assert response.headers["content-encoding"] == "gzip"
    assert [chunk async for chunk in response.body_iterator] == stream.chunks
    await response.background()


@pytest.mark.asyncio
@pytest.mark.parametrize("preloaded", [False, True], ids=["invalid-gzip", "preloaded"])
async def test_rejected_stream_keeps_original_body_when_decoding_is_unavailable(
    agentos_client, interface_logs, preloaded,
):
    body = b"original reply\xff"
    upstream = (
        httpx.Response(502, content=body)
        if preloaded
        else httpx.Response(502, stream=ErrorStream([body]), headers={"content-encoding": "gzip"})
    )
    client = agentos_client(lambda request: upstream)
    response = await client._open_stream(AgentOperation.RUN_EPHEMERAL, RunSpecModel(), "owner", "tenant")
    assert response.status_code == 502
    assert [chunk async for chunk in response.body_iterator] == [body]
    contents = (interface_logs / "agentos" / "nexent_runtime.log").read_text(encoding="utf-8")
    assert "status=502" in contents
    assert r"original reply\xff" in contents


@pytest.mark.asyncio
async def test_successful_stream_stays_open_until_consumed(agentos_client, interface_logs):
    stream = ErrorStream([b"data: next\n\n"])
    client = agentos_client(lambda request: httpx.Response(200, stream=stream))
    response = await client._open_stream(AgentOperation.RUN_EPHEMERAL, RunSpecModel(), "owner", "tenant")
    assert not stream.closed
    assert not (interface_logs / "agentos" / "nexent_runtime.log").exists()
    assert [chunk async for chunk in response.body_iterator] == stream.chunks
    assert stream.closed


@pytest.mark.asyncio
async def test_error_body_read_failure_is_logged_and_forwarded(agentos_client, interface_logs):
    class InterruptedStream(ErrorStream):
        async def __aiter__(self):
            yield b"partial error body"
            raise httpx.ReadError("peer disconnected")

    stream = InterruptedStream([])
    client = agentos_client(lambda request: httpx.Response(502, stream=stream))
    response = await client._open_stream(AgentOperation.RUN_EPHEMERAL, RunSpecModel(), "owner", "tenant")
    assert response.status_code == 502
    assert await anext(response.body_iterator) == b"partial error body"
    with pytest.raises(httpx.ReadError, match="peer disconnected"):
        await anext(response.body_iterator)
    assert stream.closed
    contents = (interface_logs / "agentos" / "nexent_runtime.log").read_text(encoding="utf-8")
    assert "partial error body" in contents and "httpx.ReadError: peer disconnected" in contents


def test_management_callback_error_logs_full_response(interface_logs):
    request = httpx.Request("POST", "http://management.test")
    response = httpx.Response(409, content=_ERROR_TEXT.encode(), request=request)
    with pytest.raises(httpx.HTTPStatusError):
        _proposal_response(response)
    contents = (interface_logs / "agentos" / "nexent_runtime.log").read_text(encoding="utf-8")
    assert "status=409" in contents and "in _proposal_response" in contents
    assert _ERROR_TEXT in contents


@pytest.fixture
def callback_actor(monkeypatch):
    monkeypatch.setattr(environment, "JWT_SECRET", "local-callback-error-test-secret")
    monkeypatch.setattr(environment, "MANAGEMENT_AGENTOS_URL", "http://management.test")
    monkeypatch.setattr(prepared_agent_creator, "MANAGEMENT_AGENTOS_URL", "http://management.test")
    return ServicePrincipal("owner", "tenant")


def test_creator_callback_logs_before_wrapping_http_error(interface_logs, callback_actor, monkeypatch):
    def reject(request):
        assert request.url.path == f"/api{ManagementOperation.NL2AGENT_TOOL.value}"
        return httpx.Response(503, content=_ERROR_TEXT.encode())

    client = httpx.Client(transport=httpx.MockTransport(reject), trust_env=False)
    monkeypatch.setattr(prepared_agent_creator.httpx, "Client", lambda **kwargs: client)
    with pytest.raises(RuntimeError, match="request was rejected by Management") as caught:
        prepared_agent_creator._invoke_tool("a" * 32, callback_actor, "read_generation_context", 7)
    assert isinstance(caught.value.__cause__, httpx.HTTPStatusError)
    contents = (interface_logs / "agentos" / "nexent_runtime.log").read_text(encoding="utf-8")
    assert f"operation={ManagementOperation.NL2AGENT_TOOL.value} status=503" in contents
    assert _ERROR_TEXT in contents


@pytest.mark.asyncio
async def test_memory_callback_logs_failed_notification(interface_logs, callback_actor, monkeypatch):
    def reject(request):
        assert request.url.path == f"/api{ManagementOperation.MEMORY_STORED.value}"
        return httpx.Response(503, content=_ERROR_TEXT.encode())

    client = httpx.AsyncClient(transport=httpx.MockTransport(reject), trust_env=False)
    monkeypatch.setattr(prepared_memory.httpx, "AsyncClient", lambda **kwargs: client)
    notice = AgentMemoryStored(memory_id=4, agent_id=7, conversation_id=9)
    await prepared_memory.notify_memory_stored(notice, callback_actor)
    contents = (interface_logs / "agentos" / "nexent_runtime.log").read_text(encoding="utf-8")
    assert f"operation={ManagementOperation.MEMORY_STORED.value} status=503" in contents
    assert _ERROR_TEXT in contents


def test_workbench_callback_logs_status_before_special_error_mapping(interface_logs, callback_actor, monkeypatch):
    def reject(request):
        assert request.url.path == f"/api{ManagementOperation.WORKBENCH_DEBUG_SKILL_MOUNTS.value}"
        return httpx.Response(409, content=_ERROR_TEXT.encode())

    client = httpx.Client(transport=httpx.MockTransport(reject), trust_env=False)
    monkeypatch.setattr(prepared_workbench.httpx, "Client", lambda **kwargs: client)
    lookup = WorkbenchDebugSkillLookup(run_id="a" * 32, agent_id=7, agent_version=2)
    with pytest.raises(prepared_workbench.HTTPException) as caught:
        prepared_workbench.fetch_workbench_skill_mounts(lookup, callback_actor)
    assert caught.value.status_code == 409
    assert caught.value.detail == {"code": "AGENTOS_SKILL_REVISION_MISMATCH"}
    contents = (interface_logs / "agentos" / "nexent_runtime.log").read_text(encoding="utf-8")
    assert f"operation={ManagementOperation.WORKBENCH_DEBUG_SKILL_MOUNTS.value} status=409" in contents
    assert _ERROR_TEXT in contents


@pytest.mark.parametrize("command, exception", [("hmget", Unavailable), ("eval", OutcomeUnknown)])
def test_redis_error_reply_logs_original_exception_without_changing_mapping(
    interface_logs, command, exception,
):
    factory = MagicMock()
    redis_client = factory.return_value.__enter__.return_value
    redis_command = getattr(redis_client, command)
    redis_command.side_effect = ResponseError(_ERROR_TEXT)
    store = RedisKeyValueStore(
        RedisKeyValueConfig("redis://fixture/0", "test"),
        StorageScope("runtime", "tenant", "actor", frozenset({"cache"})),
        namespace="cache", client_factory=factory,
    )
    context = OperationContext("operation-1", monotonic() + 5)
    with pytest.raises(exception) as caught:
        if command == "hmget":
            store.get("key", context=context)
        else:
            store.put("key", b"value", ttl=TTL(TTLMode.NO_EXPIRY), context=context)
    assert caught.value.operation_id == "operation-1"
    assert _ERROR_TEXT not in str(caught.value)
    redis_command.assert_called_once()
    contents = (interface_logs / "storageInterface" / "nexent_runtime.log").read_text(encoding="utf-8")
    assert f"command={command.upper()} operation_id=operation-1" in contents
    assert f"redis.exceptions.ResponseError: {_ERROR_TEXT}" in contents
    assert "Traceback (most recent call last):" in contents
    assert not (interface_logs / "agentos" / "nexent_runtime.log").exists()


def test_redis_revision_conflict_does_not_log_an_error(interface_logs):
    factory = MagicMock()
    redis_client = factory.return_value.__enter__.return_value
    redis_client.eval.return_value = [0, b"current"]
    store = RedisKeyValueStore(
        RedisKeyValueConfig("redis://fixture/0", "test"),
        StorageScope("runtime", "tenant", "actor", frozenset({"cache"})),
        namespace="cache", client_factory=factory,
    )
    receipt = store.compare_exchange(
        "key", Revision("stale"), b"value", ttl=TTL(TTLMode.PRESERVE),
        context=OperationContext("operation-1", monotonic() + 5),
    )
    assert not receipt.matched
    assert not (interface_logs / "storageInterface" / "nexent_runtime.log").exists()
