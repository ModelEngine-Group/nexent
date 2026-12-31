# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException

from agentos.errors import RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, RuntimeUpstreamError
from agentos.model_probe import ConnectionProbe
from contracts.model.administration import ModelProbe
from management.api.model import management
from management.services.model import health, probe
from nexent.core.models.voice_errors import STTConnectionException, TTSConnectionException
from runtime.model import probe as runtime_probe

ACTOR = SimpleNamespace(user_id="user", tenant_id="tenant")


@pytest.mark.asyncio
@pytest.mark.parametrize("kind, failure", [("stt", STTConnectionException), ("tts", TTSConnectionException)])
@pytest.mark.parametrize("connected", [True, False])
async def test_voice_probe_result(monkeypatch, kind, failure, connected):
    check = ConnectionProbe(model_name="speech", model_type=kind, model_base_url="https://example.org",
                            model_api_key=None, model_factory="volc", model_appid="app", access_token="token")
    call = AsyncMock(return_value=True, side_effect=None if connected else failure("sensitive detail"))
    monkeypatch.setattr("runtime.model.health.VoiceProvider.check_voice_connectivity", call)
    monkeypatch.setattr(runtime_probe, "set_monitoring_context", Mock())

    async def submit(check, **kwargs):
        return await runtime_probe.execute_probe(Mock(open=Mock(return_value=check)), ACTOR)

    monkeypatch.setattr(probe, "submit_probe", submit)
    result, fallback = await probe.check_endpoint(check, user_id="user", tenant_id="tenant")
    assert result.ok is connected
    assert "sensitive detail" not in repr(result)
    assert not fallback
    call.assert_awaited_once()
    config = call.await_args.kwargs["stt_config"]
    assert config["model_factory"] == "volc"
    assert config["model_appid"] == "app" and config["access_token"] == "token"
    if kind == "stt":
        assert config["model"] == "speech"


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["saved", "temporary", "manage"])
@pytest.mark.parametrize("failure, status", [
    (RuntimeServiceTimeoutError("private"), 504),
    (RuntimeServiceUnavailableError("private"), 503),
    (RuntimeUpstreamError(504, b"private", {}), 504),
    (RuntimeUpstreamError(500, b"private", {}), 502),
    (RuntimeError("private"), 500),
])
async def test_transport_failure(monkeypatch, route, failure, status):
    operation = "verify_model_config_connectivity" if route == "temporary" else "check_model_connectivity"
    monkeypatch.setattr(health, operation, AsyncMock(side_effect=failure))
    with pytest.raises(HTTPException) as error:
        if route == "manage":
            monkeypatch.setattr(management, "has_any_role", lambda *args: True)
            monkeypatch.setattr(management, "_require_manage_scope", Mock())
            request = SimpleNamespace(display_name="test", tenant_id=ACTOR.tenant_id, model_type="tts")
            admin = SimpleNamespace(**vars(ACTOR), effective_roles=["ADMIN"])
            await management.manage_check_model_health(request, current_user=admin)
        elif route == "saved":
            await management.check_model_health(display_name="test", model_type="tts", current_user=ACTOR)
        else:
            request = ModelProbe(model_name="test", model_type="tts", base_url="https://example.org")
            await management.check_temporary_model_health(request, current_user=ACTOR)
    assert error.value.status_code == status
    assert "private" not in error.value.detail
