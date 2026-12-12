# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit proof for operations lifecycle, launcher and startup configuration."""

import json
import os
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient

from ops import lifespan
from ops.api.application import create_app
from ops.lifespan import ops_lifespan
from backend.http import ops_service

BACKEND = Path(__file__).resolve().parents[3] / 'backend'


def test_health_follows_application_lifetime(monkeypatch):
    monkeypatch.setattr(lifespan.config, 'MONITORING_PROVIDER', 'otlp')
    monkeypatch.setattr(lifespan.config, 'LOCAL_FILE_MONITORING_ENABLED', False)
    monkeypatch.setattr(lifespan.config, 'TRAJECTORY_READ_ENABLED', False)
    app = create_app()
    client = TestClient(app)
    assert client.get('/health/live').json() == {'status': 'alive'}
    before = client.get('/health/ready')
    assert before.status_code == 503
    assert before.json() == {'status': 'not_ready'}

    with client:
        manager = app.state.thread_manager
        assert manager.service_name == 'ops'
        assert manager.state.value == 'running'
        assert client.get('/health/live').status_code == 200
        assert client.get('/health/ready').status_code == 200
        assert client.get('/health/ready').json() == {'status': 'ready'}
        assert set(client.get('/openapi.json').json()['paths']) == {
            '/system_configurations', '/system_configurations/recommendations',
            '/system_configurations/resource_denylist',
            '/ops/authorization', '/ops/resources', '/ops/scope',
            '/trajectory/imports', '/trajectory/imports/{import_id}',
        }
        assert client.get('/ops/authorization').status_code == 401
        assert client.get('/docs').status_code == 200

    assert app.state.ready is False
    assert manager.state.value in {'closed', 'closed_with_stuck'}
    assert client.get('/health/ready').status_code == 503


@pytest.mark.asyncio
async def test_exceptional_shutdown_clears_readiness():
    app = create_app()
    with pytest.raises(RuntimeError, match='owned task failed'):
        async with ops_lifespan(app):
            assert app.state.ready is True
            raise RuntimeError('owned task failed')
    assert app.state.ready is False


@pytest.mark.asyncio
async def test_trajectory_and_monitoring_share_ops_readiness(monkeypatch):
    app = create_app()
    manager = Mock(shutdown=AsyncMock())
    workers = Mock(stop=AsyncMock())
    events = []

    @asynccontextmanager
    async def monitoring(application):
        assert application.state.ready is False
        events.append("monitoring started")
        try:
            yield
        finally:
            assert application.state.ready is False
            events.append("monitoring stopped")

    monkeypatch.setattr(lifespan.config, "TRAJECTORY_READ_ENABLED", True)
    monkeypatch.setattr(lifespan.config, "OPS_MONITORING_ENABLED", True)
    monkeypatch.setattr(lifespan, "create_thread_manager", lambda: manager)
    monkeypatch.setattr(lifespan, "create_trajectory_workers", lambda: workers)
    monkeypatch.setattr("ops.monitoring.runtime.ops_monitoring_lifespan", monitoring)
    dispose = Mock()
    monkeypatch.setattr(lifespan.configuration_database, "dispose", dispose)

    async with ops_lifespan(app):
        assert app.state.ready is True
        assert app.state.thread_manager is manager
        manager.start.assert_called_once()
        workers.start.assert_called_once_with(manager)
        assert events == ["monitoring started"]
    workers.stop.assert_awaited_once_with(manager)
    manager.shutdown.assert_awaited_once()
    dispose.assert_called_once()
    assert events == ["monitoring started", "monitoring stopped"]


def test_app_instances_do_not_share_readiness():
    first, second = create_app(), create_app()
    with TestClient(first):
        assert first.state.ready is True
        assert second.state.ready is False


def test_launcher_uses_operations_settings(mocker):
    run = mocker.patch('backend.http.ops_service.uvicorn.run')
    mocker.patch('backend.http.ops_service.OPS_PORT', 12345)
    config = {'version': 1}
    build_config = mocker.patch('backend.http.ops_service.get_uvicorn_logging_config', return_value=config)
    ops_service.main()
    build_config.assert_called_once_with(categories=['ops'])
    run.assert_called_once_with(ops_service.app, host='0.0.0.0', port=12345, log_config=config)


def config_process(overrides):
    """Read real centralized settings without inherited business configuration."""
    environment = {
        key: value for key, value in os.environ.items()
        if key.upper() in {
            'SYSTEMROOT', 'WINDIR', 'PATH', 'TEMP', 'TMP', 'COMSPEC',
            'USERPROFILE', 'HOMEDRIVE', 'HOMEPATH', 'HOME',
        }
    }
    environment.update(PYTHON_DOTENV_DISABLED='1', **overrides)
    return subprocess.run(
        [sys.executable, '-c',
         'import json; from contracts.constants.environment import OPS_PORT, LOG_LEVEL; '
         'print(json.dumps([OPS_PORT, LOG_LEVEL]))'],
        cwd=BACKEND, env=environment, capture_output=True, text=True, timeout=20,
    )


@pytest.mark.parametrize(('overrides', 'expected'), [
    ({}, [5016, 'INFO']),
    ({'OPS_PORT': '1', 'LOG_LEVEL': 'DEBUG'}, [1, 'DEBUG']),
    ({'OPS_PORT': '65535'}, [65535, 'INFO']),
])
def test_configuration_defaults_overrides_and_port_boundaries(overrides, expected):
    result = config_process(overrides)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == expected


@pytest.mark.parametrize(('overrides', 'setting'), [
    ({'OPS_PORT': '0'}, 'OPS_PORT'),
    ({'OPS_PORT': '-1'}, 'OPS_PORT'),
    ({'OPS_PORT': '65536'}, 'OPS_PORT'),
    ({'OPS_PORT': 'bad'}, 'OPS_PORT'),
])
def test_invalid_configuration_fails_with_setting_name(overrides, setting):
    result = config_process(overrides)
    assert result.returncode != 0
    assert 'ValueError' in result.stderr
    assert setting in result.stderr


def test_operations_import_does_not_initialize_business_monitoring():
    result = subprocess.run(
        [sys.executable, "-c", "import sys; import ops.api.application; "
         "assert 'infrastructure.trace.bootstrap' not in sys.modules; "
         "assert 'backend.http.server.app_factory' not in sys.modules"],
        cwd=BACKEND, capture_output=True, text=True, timeout=30,
        env={**os.environ, "PYTHONPATH": os.pathsep.join([
            str(BACKEND.parent / "sdk"),
            str(BACKEND.parent),
            os.environ.get("PYTHONPATH", ""),
        ])},
    )
    assert result.returncode == 0, result.stderr
