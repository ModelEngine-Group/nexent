# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Signed model checks from Management through the Runtime ASGI router."""

import asyncio
import json
from socket import gaierror
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import sqlalchemy as sa
import websockets
from fastapi import FastAPI, HTTPException
from sqlalchemy.orm import sessionmaker
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosedError, InvalidStatus
from websockets.frames import Close
from websockets.http11 import Response

from agentos.errors import RuntimeServiceUnavailableError, RuntimeUpstreamError
from agentos.identity import ServicePrincipal
from agentos.model_probe import ConnectionProbe, ProfileProbe, SealedProbe
from contracts.constants import environment
from contracts.model.administration import ModelProbe
from infrastructure.rdb import model_records
from management.api.model import management
from management.services.model import health, probe, profiles, runtime_api
from nexent.core.model_service.profiles.configuration import build_outlet_draft
from nexent.core.model_service.profiles.configuration_inputs import ModelProfilePreviewRequest
from nexent.core.models.ali_stt_model import AliSTTModel
from nexent.core.models.ali_tts_model import AliTTSModel
from nexent.core.models.volc_tts_model import VolcTTSConfig, VolcTTSModel
from permission.authorization import dependencies
from runtime.agentos.middleware import AgentOSMiddleware
from runtime.agentos.routers.model import create_model_router
from runtime.model import health as providers
from runtime.model import probe as execution
from web.agentos_client import AgentOSClient


@pytest.fixture
def client(mocker):
    mocker.patch.object(environment, "JWT_SECRET", "synthetic-agentos-signing-key-for-probes")
    app = FastAPI(root_path="/api")
    app.add_middleware(AgentOSMiddleware)
    app.include_router(create_model_router(mocker.Mock()))
    api = AgentOSClient("http://runtime", lambda **kw: httpx.AsyncClient(transport=httpx.ASGITransport(app), **kw))
    mocker.patch.object(runtime_api, "_model_client", return_value=api)
    return api


@pytest.fixture
def draft():
    return build_outlet_draft(ModelProfilePreviewRequest(request_model_id="test-model",
        provider_info={"base_url": "https://provider.invalid/v1"}), "tenant")[0]


@pytest.mark.asyncio
async def test_profile_is_encrypted_and_scoped(client, draft, mocker):
    sender = mocker.patch.object(execution, "probe_model_profile", return_value={"ok": True, "error": None})
    bodies = []
    request = client._request

    def capture(*args):
        url, body, headers = request(*args)
        bodies.append(body)
        return url, body, headers

    mocker.patch.object(client, "_request", side_effect=capture)
    headers = {"X-Key": "private-header"}
    result = await profiles.probe_model_profile(draft, "private-key", http_headers=headers, user_id="owner")
    assert result == {"ok": True, "error": None}
    sender.assert_awaited_once_with(draft, "private-key", http_headers=headers)
    body, = bodies
    assert not any(value in body for value in (b"private-key", b"private-header", b"provider.invalid"))
    check = ProfileProbe(profile=draft.model_dump(mode="json"), key="private-key", http_headers=headers)
    with pytest.raises(RuntimeUpstreamError) as error:
        await client.probe_model(check, "owner", "another")
    assert error.value.status_code == 403
    assert sender.await_count == 1


@pytest.mark.parametrize("user, tenant", [("foreign", "tenant"), ("owner", "foreign")])
def test_envelope_cannot_move_between_actors(client, user, tenant):
    actor = ServicePrincipal("owner", "tenant")
    check = ConnectionProbe(model_name="a", model_type="tts", model_base_url="https://voice.invalid",
                            model_api_key="key", access_token="token")
    sealed = SealedProbe.seal(check, actor, environment.JWT_SECRET)
    with pytest.raises(ValueError):
        sealed.open(ServicePrincipal(user, tenant), environment.JWT_SECRET)
    with pytest.raises(ValueError):
        SealedProbe(token="invalid").open(actor, environment.JWT_SECRET)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["embedding", "multi_embedding"])
async def test_dimension_uses_runtime_and_preserves_candidate_order(client, mocker, kind):
    adapter = mocker.patch.object(execution, "_embedding_dimension_check", side_effect=[0, 0, 768])
    result = await probe.resolve_embedding_base_url(
        {"model_type": kind, "model_name": "vec", "base_url": "https://host/v1",
         "api_key": "key", "timeout_seconds": 7, "extra_params": {"flag": True}},
        user_id="owner", tenant_id="tenant",
    )
    assert result == ("https://host/v1", 768)
    assert [(c.kwargs["model_base_url"], c.kwargs["ssl_verify"]) for c in adapter.await_args_list] == [
        ("https://host/v1/embeddings", True), ("https://host/v1/embeddings", False), ("https://host/v1", True)]
    assert adapter.await_args.kwargs["timeout_seconds"] == 7
    assert adapter.await_args.kwargs["extra_params"] == {"flag": True}


@pytest.mark.asyncio
@pytest.mark.parametrize("persist, ok", [(True, True), (True, False), (False, True), (False, False)])
async def test_saved_probe_status_and_inventory_isolation(client, mocker, persist, ok):
    row = {"model_id": 3, "model_type": "vlm", "model_name": "vision", "model_repo": "vendor",
           "base_url": "https://host", "api_key": "key", "ssl_verify": False, "temperature": 0.3}
    mocker.patch.object(health, "get_model_by_display_name", return_value=row)
    update = mocker.patch.object(health, "update_model_record")
    check = mocker.patch.object(execution, "_perform_connectivity_check", return_value=ok)
    result = await health.check_model_connectivity("Vision", "tenant", user_id="owner", persist_status=persist)
    assert result["connectivity"] is ok
    assert check.await_count == 1 and check.await_args.kwargs["temperature"] == 0.3
    if persist:
        assert check.await_args.kwargs["model_name"] == "vendor/vision"
        assert [c.args[1]["connect_status"] for c in update.call_args_list] == [
            "detecting", "available" if ok else "unavailable"]
        assert update.call_args.kwargs["tenant_id"] == "tenant"
    else:
        update.assert_not_called()


@pytest.mark.asyncio
async def test_draft_uses_tenant_identity_and_streamed_profile(client, mocker):
    stream = mocker.patch.object(execution, "probe_model_profile", return_value={"ok": True, "error": None})
    result = await health.verify_model_config_connectivity(
        {"model_type": "llm", "model_name": "test", "base_url": "https://host/v1", "api_key": "key"},
        user_id="owner", tenant_id="tenant",
    )
    assert result == {"connectivity": True, "model_name": "test"}
    assert stream.await_args.args[0].identity.tenant_id == "tenant"


@pytest.mark.asyncio
async def test_provider_failure_redacted_and_does_not_retry_transport(client, mocker, caplog):
    check = mocker.patch.object(execution, "_perform_connectivity_check", side_effect=RuntimeError("private-key"))
    with pytest.raises(RuntimeUpstreamError) as error:
        await health.verify_model_config_connectivity(
            {"model_type": "tts", "model_name": "voice", "base_url": "https://host", "api_key": "private-key"},
            user_id="owner", tenant_id="tenant",
        )
    assert error.value.status_code == 502 and check.await_count == 1
    assert "private-key" not in caplog.text and b"private-key" not in error.value.content


@pytest.mark.asyncio
async def test_timeout_cancels_provider(client, mocker):
    closed = asyncio.Event()

    async def blocked(**kwargs):
        try:
            await asyncio.Future()
        finally:
            closed.set()

    mocker.patch.object(execution, "_perform_connectivity_check", side_effect=blocked)
    mocker.patch.object(execution, "PROBE_TIMEOUT_SECONDS", 0.02)
    with pytest.raises(RuntimeUpstreamError) as error:
        await client.probe_model(ConnectionProbe(model_name="a", model_type="stt",
            model_base_url="https://host", model_api_key="key"), "owner", "tenant")
    assert error.value.status_code == 504 and closed.is_set()


@pytest.mark.asyncio
@pytest.mark.parametrize("present", [True, False])
async def test_catalog_precedes_image_generation(mocker, present):
    response = httpx.Response(200, request=httpx.Request("GET", "https://host/v1/models"),
                              json={"data": [{"id": "image"}] if present else []})
    http = mocker.patch.object(providers.httpx, "AsyncClient")
    get = AsyncMock(return_value=response)
    http.return_value.__aenter__.return_value = SimpleNamespace(get=get)
    generate = mocker.patch.object(providers, "_image_generation_connectivity_check", return_value=True)
    assert await providers._perform_connectivity_check(
        "image", "vlm2", "https://host/v1/images/generations", "key", model_factory="dashscope")
    get.assert_awaited_once_with("https://host/v1/models", headers={"Authorization": "Bearer key"})
    assert generate.await_count == int(not present)


def _handshake_failure(status, expected):
    return pytest.param(
        lambda: InvalidStatus(Response(status, "private provider detail", Headers())),
        expected, id=f"handshake-{status}",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["stt", "tts"])
@pytest.mark.parametrize("factory", ["dashscope", "volc"])
@pytest.mark.parametrize("failure, expected", [
    (TimeoutError, 504),
    (ConnectionResetError, 502),
    pytest.param(lambda: gaierror("provider DNS lookup failed"), 502, id="dns-failure"),
    _handshake_failure(401, 200),
    _handshake_failure(403, 200),
    _handshake_failure(408, 504),
    _handshake_failure(429, 502),
    _handshake_failure(500, 502),
    _handshake_failure(503, 502),
    _handshake_failure(504, 504),
    pytest.param(lambda: ConnectionClosedError(None, None), 502, id="disconnected"),
    pytest.param(lambda: ConnectionClosedError(Close(1008, "bad credentials"), None), 200, id="rejected"),
])
async def test_saved_voice_transport_preserves_status(client, mocker, kind, factory, failure, expected):
    row = dict(model_id=3, model_name="speech", model_type=kind, model_factory=factory,
               model_appid="app", access_token="token", api_key="key", base_url="wss://voice.invalid",
               connect_status="available")
    mocker.patch.object(health, "get_model_by_display_name", return_value=row)
    update = mocker.patch.object(health, "update_model_record")
    connect = mocker.patch.object(websockets, "connect", side_effect=failure())
    actor = SimpleNamespace(user_id="owner", tenant_id="tenant")
    if expected == 200:
        response = await management.check_model_health("speech", kind, current_user=actor)
        assert response.status_code == 200
        assert json.loads(response.body)["data"]["connectivity"] is False
    else:
        with pytest.raises(HTTPException) as error:
            await management.check_model_health("speech", kind, current_user=actor)
        assert error.value.status_code == expected
        assert "private provider detail" not in error.value.detail
    connect.assert_called_once()
    assert [call.args[1] for call in update.call_args_list] == [
        {"connect_status": "detecting"},
        {"connect_status": "unavailable" if expected == 200 else "available"},
    ]


@pytest.fixture
def saved_voice_model(tmp_path, mocker, kind):
    source = model_records.ModelRecord.__table__
    engine = sa.create_engine(
        sa.URL.create("sqlite", database=str(tmp_path / "voice.db")),
        execution_options={"schema_translate_map": {source.schema: None}},
    )
    # Use portable column types for SQLite while exercising the real model queries and writes.
    table = sa.Table(source.name, sa.MetaData(), *(sa.Column(c.name, c.type.as_generic()) for c in source.c))
    try:
        table.create(engine)
        with engine.begin() as conn:
            conn.execute(table.insert().values(
                model_id=3, tenant_id="tenant", delete_flag="N", display_name="speech", model_type=kind,
                model_name="speech", model_factory="dashscope", base_url="wss://voice.invalid",
                api_key="fake", connect_status="available", ssl_verify=True,
            ))
        sessions = sessionmaker(engine)
        mocker.patch.object(model_records, "get_db_session", side_effect=lambda db_session=None: sessions.begin())
        yield mocker.patch.object(health, "update_model_record", wraps=health.update_model_record)
    finally:
        engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind, adapter", [("stt", AliSTTModel), ("tts", AliTTSModel)])
@pytest.mark.parametrize("failure_at, timeout_type", [
    ("adapter", httpx.ReadTimeout),
    ("recv", httpx.ReadTimeout),
    ("recv", TimeoutError),
])
async def test_saved_voice_read_timeout_restores_persisted_status(
    client, mocker, saved_voice_model, kind, adapter, failure_at, timeout_type,
):
    timeout = timeout_type("private provider detail")
    if failure_at == "adapter":
        read = mocker.patch.object(adapter, "check_connectivity", side_effect=timeout)
    else:
        started = {"type": "session.created"} if kind == "stt" else {"header": {"event": "task-started"}}
        socket = AsyncMock()
        socket.recv.side_effect = [json.dumps(started), timeout]
        mocker.patch.object(websockets, "connect").return_value.__aenter__.return_value = socket
        read = socket.recv

    app = FastAPI()
    app.include_router(management.router)
    app.dependency_overrides[dependencies.authenticate] = lambda: SimpleNamespace(
        user_id="owner", tenant_id="tenant", effective_roles=["ADMIN"],
    )
    mocker.patch.object(dependencies, "has_permission", return_value=True)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://management") as api:
        response = await api.post("/model/healthcheck", params={"display_name": "speech", "model_type": kind})
    assert read.await_count == (1 if failure_at == "adapter" else 2)
    assert response.status_code == 504
    assert "private provider detail" not in response.text
    assert [call.args[1]["connect_status"] for call in saved_voice_model.call_args_list] == ["detecting", "available"]
    saved = model_records.get_model_by_display_name("speech", "tenant", kind)
    assert saved["connect_status"] == "available" and saved["ssl_verify"] is True


@pytest.mark.asyncio
async def test_failed_voice_probe_restores_normal_sdk_behavior(client, mocker):
    actor = ServicePrincipal("owner", "tenant")
    check = ConnectionProbe(model_name="speech", model_type="tts", model_factory="volc",
                            model_base_url="wss://voice.invalid", model_api_key=None,
                            model_appid="app", access_token="token")
    connect = mocker.patch.object(websockets, "connect", side_effect=TimeoutError)
    envelope = SealedProbe.seal(check, actor, environment.JWT_SECRET)
    with pytest.raises(execution.ModelAccessError) as error:
        await execution.execute_probe(envelope, actor)
    assert error.value.status == 504

    # Stay in the same task so leaked probe state would affect the next SDK call.
    config = VolcTTSConfig(appid="app", token="token", speed_ratio=1.0, ws_url=check.model_base_url)
    model = VolcTTSModel(config)
    assert await model.check_connectivity() is False
    assert connect.call_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("kind, model, messages", [
    ("stt", "speech", [{"type": "session.created"}]),
    ("tts", "cosyvoice", [{"header": {"event": "task-started"}}]),
    ("tts", "qwen-tts", [{"type": "session.created"}, {"type": "response.created"}]),
])
async def test_voice_read_timeout_after_handshake(client, mocker, kind, model, messages):
    socket = AsyncMock()
    socket.recv.side_effect = [*(json.dumps(msg) for msg in messages), TimeoutError("private detail")]
    connect = mocker.patch.object(websockets, "connect")
    connect.return_value.__aenter__.return_value = socket
    update = mocker.patch.object(health, "update_model_record")
    request = ModelProbe(model_name=model, model_type=kind, base_url="wss://voice.invalid", api_key="fake")
    actor = SimpleNamespace(user_id="owner", tenant_id="tenant")
    with pytest.raises(HTTPException) as error:
        await management.check_temporary_model_health(request, current_user=actor)
    assert error.value.status_code == 504
    assert "private detail" not in error.value.detail
    assert socket.recv.await_count == len(messages) + 1
    connect.assert_called_once()
    update.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [RuntimeServiceUnavailableError, asyncio.CancelledError])
async def test_interrupted_check_restores_previous_status(mocker, failure):
    row = {"model_id": 3, "model_type": "vlm", "model_name": "vision", "connect_status": "available"}
    mocker.patch.object(health, "get_model_by_display_name", return_value=row)
    update = mocker.patch.object(health, "update_model_record")
    check = mocker.patch.object(probe, "submit_probe", side_effect=failure("interrupted"))
    with pytest.raises(failure):
        await health.check_model_connectivity("Vision", "tenant", user_id="owner")
    assert check.await_count == 1
    assert [c.args[1] for c in update.call_args_list] == [
        {"connect_status": "detecting"}, {"connect_status": "available"}]


@pytest.mark.asyncio
@pytest.mark.parametrize("second", [True, False])
async def test_only_successful_fallback_changes_saved_tls_setting(mocker, second):
    row = {"model_id": 3, "model_type": "vlm", "model_name": "vision", "ssl_verify": True}
    mocker.patch.object(health, "get_model_by_display_name", return_value=row)
    update = mocker.patch.object(health, "update_model_record")
    check = mocker.patch.object(probe, "submit_probe", side_effect=[
        SimpleNamespace(ok=False, error=None), SimpleNamespace(ok=second, error=None)])
    result = await health.check_model_connectivity("Vision", "tenant", user_id="owner")
    assert result["connectivity"] is second
    assert [call.args[0].ssl_verify for call in check.await_args_list] == [True, False]
    changes = update.call_args.args[1]
    assert changes == ({"connect_status": "available", "ssl_verify": False} if second
                       else {"connect_status": "unavailable"})
