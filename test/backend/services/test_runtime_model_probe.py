# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Signed model checks from Management through the Runtime ASGI router."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from agentos.errors import RuntimeServiceUnavailableError, RuntimeUpstreamError
from agentos.identity import ServicePrincipal
from agentos.model_probe import ConnectionProbe, ProfileProbe, SealedProbe
from contracts.constants import environment
from management.services.model import health, probe, profiles, runtime_api
from nexent.core.model_service.profiles.configuration import build_outlet_draft
from nexent.core.model_service.profiles.configuration_inputs import ModelProfilePreviewRequest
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
