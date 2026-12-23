# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
from __future__ import annotations

import httpx
import pytest
from fastapi.encoders import jsonable_encoder

from contracts.constants.environment import RUNTIME_THREAD_SHUTDOWN_GRACE_SECONDS
from contracts.constants.constants import CONFIG_SERVICE_NAME, NORTHBOUND_SERVICE_NAME
from nexent.core.concurrency import ManagerState, get_default_thread_manager
from management.services.system import recovery as startup_recovery_service
from infrastructure.redis.run_state import runtime_state_service
from management.thread_management import config_thread_manager


@pytest.mark.asyncio
@pytest.mark.case_id('REL-AUTO-BCE0AAF43667C67B')
@pytest.mark.stage('D5')
async def test_northbound_lifespan_start_snapshot_and_graceful_shutdown(monkeypatch):
    from management.api.northbound import application as northbound_base_app

    assert config_thread_manager.state is ManagerState.CREATED

    recover_calls = []
    cleanup_calls = []

    def fake_recover_northbound_tasks():
        recover_calls.append(1)
        return {'a2a_tasks': 0}

    async def fake_schedule_interrupted_upload_cleanup(service_name, *, thread_manager):
        assert thread_manager is config_thread_manager
        cleanup_calls.append(service_name)

    monkeypatch.setattr(
        startup_recovery_service,
        'recover_northbound_tasks',
        fake_recover_northbound_tasks,
    )
    monkeypatch.setattr(
        startup_recovery_service,
        'schedule_interrupted_upload_cleanup',
        fake_schedule_interrupted_upload_cleanup,
    )

    real_shutdown = config_thread_manager.shutdown
    shutdown_kwargs = []

    async def spy_shutdown(**kwargs):
        shutdown_kwargs.append(kwargs)
        return await real_shutdown(**kwargs)

    monkeypatch.setattr(config_thread_manager, 'shutdown', spy_shutdown)

    async with northbound_base_app.northbound_lifespan(None):
        assert config_thread_manager.state is ManagerState.RUNNING
        assert get_default_thread_manager() is config_thread_manager
        assert runtime_state_service._thread_manager is config_thread_manager

        assert recover_calls == [1]
        assert cleanup_calls == [CONFIG_SERVICE_NAME, NORTHBOUND_SERVICE_NAME]

        expected_snapshot = config_thread_manager.snapshot()
        transport = httpx.ASGITransport(app=northbound_base_app.northbound_app)
        async with httpx.AsyncClient(transport=transport, base_url='http://testserver') as client:
            response = await client.get('/internal/thread-capacity')

        assert response.status_code == 200
        actual = response.json()
        expected = jsonable_encoder(expected_snapshot)
        # The live execution ages continue advancing between the two snapshots.
        for actual_run, expected_run in zip(actual["executions"], expected["executions"], strict=True):
            assert actual_run.pop("age_seconds") >= expected_run.pop("age_seconds") >= 0
        assert actual == expected

    assert config_thread_manager.state is not ManagerState.RUNNING
    assert get_default_thread_manager() is not config_thread_manager
    assert len(shutdown_kwargs) == 1
    assert shutdown_kwargs[0].get('timeout') == RUNTIME_THREAD_SHUTDOWN_GRACE_SECONDS

    assert runtime_state_service._thread_manager is None
