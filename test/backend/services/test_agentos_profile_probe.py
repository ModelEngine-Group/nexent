# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Profile probes run in Runtime and retain tenant and cancellation boundaries."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from management.services.model import probe as profile_probe, profiles
from nexent.core.model_service.profiles.configuration import build_outlet_draft
from nexent.core.model_service.profiles.configuration_inputs import ModelProfilePreviewRequest


@pytest.fixture
def profile():
    return build_outlet_draft(ModelProfilePreviewRequest(request_model_id="fixture-model",
        provider_info={"base_url": "https://provider.invalid/v1"}), "tenant")[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("tenant", ["tenant", "foreign"])
async def test_management_probe_checks_actor_tenant(monkeypatch, profile, tenant):
    probe = AsyncMock(return_value={"ok": True, "error": None})
    monkeypatch.setattr(profile_probe, "probe_model_profile", probe)
    headers = {"X-Workspace": "workspace"}
    if tenant != "tenant":
        with pytest.raises(ValueError, match="tenant"):
            await profiles.probe_model_profile(profile, "private-probe-key", user_id="owner", tenant_id=tenant)
        probe.assert_not_awaited()
    else:
        assert await profiles.probe_model_profile(profile, "private-probe-key", http_headers=headers,
            user_id="owner", tenant_id=tenant) == {"ok": True, "error": None}
        probe.assert_awaited_once_with(profile, "private-probe-key", http_headers=headers,
                                       user_id="owner", tenant_id="tenant")


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["disconnect", "caller_cancel", "checker_error"])
async def test_management_probe_reaps_provider_task_on_all_cancellation_paths(monkeypatch, profile, failure):
    started, closed = asyncio.Event(), asyncio.Event()

    async def blocked(*args, **kwargs):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            closed.set()

    async def disconnected():
        if failure == "checker_error":
            raise RuntimeError("disconnect checker failed")
        return failure == "disconnect" and started.is_set()

    monkeypatch.setattr(profile_probe, "probe_model_profile", blocked)
    task = asyncio.create_task(profiles._probe_with_disconnect(profile, "key", {}, disconnected, user_id="owner"))
    await asyncio.wait_for(started.wait(), 1)
    if failure == "caller_cancel":
        task.cancel()
    with pytest.raises(RuntimeError if failure == "checker_error" else asyncio.CancelledError):
        await asyncio.wait_for(task, 1)
    assert closed.is_set()
