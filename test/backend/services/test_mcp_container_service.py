# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""
Unit tests for mcp_container_service.py
Tests the MCPContainerManager class with comprehensive coverage
"""

import asyncio
import hashlib
import json
import sys
import os
import tempfile
import types
import importlib.machinery
from contextlib import aclosing
from dataclasses import replace
from threading import Event
from unittest.mock import patch, MagicMock, AsyncMock
import pytest

# Add path for correct imports
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../../backend"))
boto3_module = types.ModuleType("boto3")
boto3_module.client = MagicMock()
boto3_module.resource = MagicMock()
boto3_module.__spec__ = importlib.machinery.ModuleSpec("boto3", loader=None)
sys.modules['boto3'] = boto3_module

# Apply critical patches before importing any modules
patch('botocore.client.BaseClient._make_api_call', return_value={}).start()

# Patch storage factory and MinIO config validation
storage_client_mock = MagicMock()
minio_mock = MagicMock()
minio_mock._ensure_bucket_exists = MagicMock()
minio_mock.client = MagicMock()
patch('nexent.storage.storage_client_factory.create_storage_client_from_config',
      return_value=storage_client_mock).start()
patch('nexent.storage.minio_config.MinIOStorageConfig.validate',
      lambda self: None).start()
patch('infrastructure.object_storage.client.MinioClient', return_value=minio_mock).start()
patch('infrastructure.object_storage.client.MinioClient', return_value=minio_mock).start()
patch('infrastructure.object_storage.client.minio_client', minio_mock).start()
patch('elasticsearch.Elasticsearch', return_value=MagicMock()).start()

from contracts.errors.exceptions import MCPContainerError, MCPConnectionError, McpValidationError
from management.services.mcp.containers import MCPContainerManager
from nexent.container import ContainerError, ContainerConnectionError
from nexent.core.concurrency import LanePolicy, ThreadManager


@pytest.fixture
async def owned_log_thread_manager(monkeypatch):
    manager = ThreadManager('mcp-log-test', {
        'control-io': LanePolicy('control-io', 1, 2),
        'background-service': LanePolicy('background-service', 1, 2, cancel_grace_seconds=3),
    })
    manager.start()
    executions = []
    start_service = manager.start_service

    def capture_start(execution_id):
        execution = start_service(execution_id)
        executions.append(execution)
        return execution

    monkeypatch.setattr(manager, 'start_service', capture_start)
    try:
        yield manager, executions
    finally:
        assert not (await manager.shutdown(timeout=5)).stuck_execution_ids


class CloseControlledLogStream:
    """Leave one read in progress until close, then return a late chunk."""

    def __init__(self, first_chunk=None, *, error_on_close=False):
        self.loop = asyncio.get_running_loop()
        self.first_chunk = first_chunk
        self.error_on_close = error_on_close
        self.waiting = asyncio.Event()
        self.closed = Event()
        self.close_count = 0
        self.read_past_cancel = False

    def __iter__(self):
        if self.first_chunk is not None:
            yield self.first_chunk
        self.loop.call_soon_threadsafe(self.waiting.set)
        if not self.closed.wait(5):
            raise TimeoutError('Test log stream was not closed')
        if self.error_on_close:
            raise OSError('Log read interrupted by close')
        yield b'Late log chunk\n'
        self.read_past_cancel = True

    def close(self):
        self.close_count += 1
        self.closed.set()


def assert_log_worker_stopped(manager, execution, *, cancelled=True):
    if cancelled:
        assert execution.cancel_event.is_set()
    assert execution.future.done()
    thread = execution.thread_ref()
    if thread is not None:
        thread.join(timeout=2)
        assert not thread.is_alive()
    assert manager.snapshot().active_count == 0


def configure_log_stream(mock_manager, monkeypatch, kubernetes, stream):
    monkeypatch.setattr("management.services.mcp.containers.IS_DEPLOYED_BY_KUBERNETES", kubernetes)
    if kubernetes:
        mock_manager.client._resolve_pod_name.return_value = "test-pod"
        mock_manager.client.get_container_logs.return_value = "Initial log\n"
        mock_manager.client.core_v1.read_namespaced_pod_log.return_value = stream
    else:
        mock_container = mock_manager.client.client.containers.get.return_value
        mock_container.logs.side_effect = [b"Initial log\n", stream]


# ---------------------------------------------------------------------------
# Test MCPContainerManager.__init__
# ---------------------------------------------------------------------------


class TestMCPContainerManagerInit:
    """Test MCPContainerManager initialization"""

    @patch('management.services.mcp.containers.create_container_client_from_config')
    @patch('management.services.mcp.containers.DockerContainerConfig')
    @patch('management.services.mcp.containers.IS_DEPLOYED_BY_KUBERNETES', False)
    def test_init_success(self, mock_config_class, mock_create_client):
        """Test successful initialization"""
        mock_config = MagicMock()
        mock_config_class.return_value = mock_config

        mock_client = MagicMock()
        mock_create_client.return_value = mock_client

        manager = MCPContainerManager(
            docker_socket_path="/var/run/docker.sock")

        assert manager.client == mock_client
        mock_config_class.assert_called_once_with(
            docker_socket_path="/var/run/docker.sock"
        )
        mock_create_client.assert_called_once_with(mock_config)

    @patch('management.services.mcp.containers.create_container_client_from_config')
    @patch('management.services.mcp.containers.KubernetesContainerConfig')
    @patch('management.services.mcp.containers.IS_DEPLOYED_BY_KUBERNETES', True)
    @patch('management.services.mcp.containers.KUBERNETES_NAMESPACE', 'test-namespace')
    def test_init_kubernetes_mode_container_error(self, mock_k8s_config_class, mock_create_client):
        """Test initialization failure in Kubernetes mode"""
        mock_config = MagicMock()
        mock_k8s_config_class.return_value = mock_config

        mock_create_client.side_effect = ContainerError(
            "Cannot connect to Kubernetes")

        with pytest.raises(MCPContainerError, match="Cannot connect to Kubernetes"):
            MCPContainerManager()


# ---------------------------------------------------------------------------
# Test start_mcp_container
# ---------------------------------------------------------------------------


class TestStartMCPContainer:
    """Test start_mcp_container method"""

    @pytest.fixture
    def mock_manager(self):
        """Create MCPContainerManager instance with mocked client"""
        with patch('management.services.mcp.containers.create_container_client_from_config'), \
                patch('management.services.mcp.containers.DockerContainerConfig'):
            manager = MCPContainerManager()
            manager.client = MagicMock()
            return manager

    @pytest.mark.asyncio
    async def test_start_mcp_container_container_error(self, mock_manager):
        """Test starting container when ContainerError occurs"""
        mock_manager.client.start_container = AsyncMock(
            side_effect=ContainerError("Container startup failed"))

        with pytest.raises(MCPContainerError, match="Container startup failed"):
            await mock_manager.start_mcp_container(
                service_name="test-service",
                tenant_id="tenant123",
                user_id="user12345",
                full_command=["npx", "-y", "test-mcp"]
            )

    @pytest.mark.asyncio
    async def test_start_mcp_container_connection_error(self, mock_manager):
        """Test starting container when ContainerConnectionError occurs"""
        mock_manager.client.start_container = AsyncMock(
            side_effect=ContainerConnectionError("Connection failed"))

        with pytest.raises(MCPConnectionError, match="MCP connection failed"):
            await mock_manager.start_mcp_container(
                service_name="test-service",
                tenant_id="tenant123",
                user_id="user12345",
                full_command=["npx", "-y", "test-mcp"]
            )

    @pytest.mark.asyncio
    async def test_start_mcp_container_can_skip_readiness(self, mock_manager):
        """Explicitly disabling readiness is forwarded to the SDK client."""
        mock_manager.client.start_container = AsyncMock(return_value={
            "container_id": "container-123",
            "service_url": "http://localhost:5020/mcp",
            "host_port": "5020",
            "status": "started",
        })

        await mock_manager.start_mcp_container(
            service_name="test-service", tenant_id="tenant123", user_id="user12345",
            full_command=None, wait_for_ready=False,
        )

        mock_manager.client.start_container.assert_called_once_with(
            service_name="test-service", tenant_id="tenant123", user_id="user12345",
            full_command=None, env_vars=None, host_port=None, image=None,
            wait_for_ready=False,
        )


# ---------------------------------------------------------------------------
# Test stop_mcp_container
# ---------------------------------------------------------------------------


class TestStopMCPContainer:
    """Test stop_mcp_container method"""

    @pytest.fixture
    def mock_manager(self):
        """Create MCPContainerManager instance with mocked client"""
        with patch('management.services.mcp.containers.create_container_client_from_config'), \
                patch('management.services.mcp.containers.DockerContainerConfig'):
            manager = MCPContainerManager()
            manager.client = MagicMock()
            return manager

    @pytest.mark.asyncio
    async def test_stop_mcp_container_success(self, mock_manager):
        """Test successful stopping and removal of MCP container"""
        mock_manager.client.stop_container = AsyncMock(return_value=True)
        mock_manager.client.remove_container = AsyncMock(return_value=True)

        result = await mock_manager.stop_mcp_container("container-123")

        assert result is True
        mock_manager.client.stop_container.assert_called_once_with(
            "container-123")
        mock_manager.client.remove_container.assert_called_once_with(
            "container-123")

    @pytest.mark.asyncio
    async def test_stop_mcp_container_stop_not_found(self, mock_manager):
        """Test stopping non-existent container"""
        mock_manager.client.stop_container = AsyncMock(return_value=False)

        result = await mock_manager.stop_mcp_container("non-existent")

        assert result is False
        mock_manager.client.stop_container.assert_called_once_with(
            "non-existent")
        mock_manager.client.remove_container.assert_not_called()

    @pytest.mark.asyncio
    async def test_stop_mcp_container_stop_error(self, mock_manager):
        """Test stopping container when ContainerError occurs during stop"""
        mock_manager.client.stop_container = AsyncMock(
            side_effect=ContainerError("Stop failed"))

        with pytest.raises(MCPContainerError, match="Failed to stop container"):
            await mock_manager.stop_mcp_container("container-123")

        mock_manager.client.stop_container.assert_called_once_with(
            "container-123")
        mock_manager.client.remove_container.assert_not_called()

    @pytest.mark.asyncio
    async def test_stop_mcp_container_remove_error(self, mock_manager):
        """Test removing container when ContainerError occurs during remove"""
        mock_manager.client.stop_container = AsyncMock(return_value=True)
        mock_manager.client.remove_container = AsyncMock(
            side_effect=ContainerError("Remove failed"))

        with pytest.raises(MCPContainerError, match="Failed to stop container"):
            await mock_manager.stop_mcp_container("container-123")

        mock_manager.client.stop_container.assert_called_once_with(
            "container-123")
        mock_manager.client.remove_container.assert_called_once_with(
            "container-123")


# ---------------------------------------------------------------------------
# Test list_mcp_containers
# ---------------------------------------------------------------------------


class TestListMCPContainers:
    """Test list_mcp_containers method"""

    @pytest.fixture
    def mock_manager(self):
        """Create MCPContainerManager instance with mocked client"""
        with patch('management.services.mcp.containers.create_container_client_from_config'), \
                patch('management.services.mcp.containers.DockerContainerConfig'):
            manager = MCPContainerManager()
            manager.client = MagicMock()
            return manager

    def test_list_mcp_containers_success(self, mock_manager):
        """Test successful listing of MCP containers"""
        mock_manager.client.list_containers.return_value = [
            {
                "container_id": "container-1",
                "name": "service1-user1234",
                "status": "running",
                "service_url": "http://localhost:5020/mcp",
                "host_port": "5020"
            },
            {
                "container_id": "container-2",
                "name": "service2-user1234",
                "status": "running",
                "service_url": "http://localhost:5021/mcp",
                "host_port": "5021"
            }
        ]

        result = mock_manager.list_mcp_containers(tenant_id="tenant123")

        assert len(result) == 2
        assert result[0]["container_id"] == "container-1"
        assert result[0]["mcp_url"] == "http://localhost:5020/mcp"
        assert result[1]["container_id"] == "container-2"
        assert result[1]["mcp_url"] == "http://localhost:5021/mcp"
        mock_manager.client.list_containers.assert_called_once_with(
            tenant_id="tenant123")

    def test_list_mcp_containers_exception(self, mock_manager):
        """Test listing containers when exception occurs"""
        mock_manager.client.list_containers.side_effect = Exception(
            "Connection error")

        result = mock_manager.list_mcp_containers(tenant_id="tenant123")

        assert result == []

# ---------------------------------------------------------------------------
# Test get_container_logs
# ---------------------------------------------------------------------------


class TestGetContainerLogs:
    """Test get_container_logs method"""

    @pytest.fixture
    def mock_manager(self):
        """Create MCPContainerManager instance with mocked client"""
        with patch('management.services.mcp.containers.create_container_client_from_config'), \
                patch('management.services.mcp.containers.DockerContainerConfig'):
            manager = MCPContainerManager()
            manager.client = MagicMock()
            return manager

    def test_get_container_logs_success(self, mock_manager):
        """Test successful retrieval of container logs"""
        mock_manager.client.get_container_logs.return_value = "Log line 1\nLog line 2\nLog line 3"

        logs = mock_manager.get_container_logs("container-123", tail=100)

        assert logs == "Log line 1\nLog line 2\nLog line 3"
        mock_manager.client.get_container_logs.assert_called_once_with(
            "container-123", tail=100)

    def test_get_container_logs_exception(self, mock_manager):
        """Test getting container logs when exception occurs"""
        mock_manager.client.get_container_logs.side_effect = Exception(
            "Connection error")

        logs = mock_manager.get_container_logs("container-123")

        assert "Error retrieving logs" in logs


# ---------------------------------------------------------------------------
# Test stream_container_logs
# ---------------------------------------------------------------------------


class TestStreamContainerLogs:
    """Test stream_container_logs method"""

    @pytest.fixture
    def mock_manager(self):
        """Create MCPContainerManager instance with mocked client"""
        with patch('management.services.mcp.containers.create_container_client_from_config'), \
                patch('management.services.mcp.containers.DockerContainerConfig'):
            manager = MCPContainerManager()
            manager.client = MagicMock()
            manager.client.client = MagicMock()
            return manager

    @pytest.mark.asyncio
    async def test_stream_container_logs_empty_initial_logs(self, mock_manager):
        """Test streaming when initial logs are empty"""
        mock_container = MagicMock()
        mock_manager.client.client.containers.get.return_value = mock_container

        # Mock empty initial logs
        mock_container.logs.return_value = b""

        logs = []
        async for log_line in mock_manager.stream_container_logs(
            "container-123", tail=100, follow=False
        ):
            logs.append(log_line)

        assert len(logs) == 0

    @pytest.mark.asyncio
    async def test_stream_container_logs_filters_empty_lines(self, mock_manager):
        """Test that empty lines are filtered out"""
        mock_container = MagicMock()
        mock_manager.client.client.containers.get.return_value = mock_container

        # Mock logs with empty lines
        initial_logs_bytes = b"Log line 1\n\nLog line 2\n   \nLog line 3\n"
        mock_container.logs.return_value = initial_logs_bytes

        logs = []
        async for log_line in mock_manager.stream_container_logs(
            "container-123", tail=100, follow=False
        ):
            logs.append(log_line)

        assert len(logs) == 3
        assert "Log line 1" in logs
        assert "Log line 2" in logs
        assert "Log line 3" in logs

    @pytest.mark.asyncio
    async def test_stream_container_logs_container_not_found(self, mock_manager):
        """Test streaming logs when container is not found"""
        from docker.errors import NotFound

        mock_manager.client.client.containers.get.side_effect = NotFound(
            "Container not found", response=None, explanation="Container does not exist"
        )

        logs = []
        async for log_line in mock_manager.stream_container_logs(
            "non-existent", tail=100, follow=False
        ):
            logs.append(log_line)

        # Should yield error message
        assert len(logs) == 1
        assert "Error retrieving logs" in logs[0]

        # Exception should be caught at line 318, None put in queue at line 320-321

        # Exception should be caught at line 318, None put in queue at line 320-321

    @pytest.mark.asyncio
    async def test_stream_container_logs_follow_filters_empty_lines(self, mock_manager):
        """Test that empty lines are filtered in follow stream (covers lines 337-339)"""
        import asyncio

        mock_container = MagicMock()
        mock_manager.client.client.containers.get.return_value = mock_container

        # Mock initial logs with empty lines
        initial_logs_bytes = b"Initial log\n"
        mock_container.logs.return_value = initial_logs_bytes

        # Mock follow stream with empty lines
        follow_chunks = [
            b"Valid log 1\n\n   \nValid log 2\n",
        ]
        follow_stream = iter(follow_chunks)

        call_count = [0]

        def logs_side_effect(*args, **kwargs):
            call_count[0] += 1
            if call_count[0] == 1:
                return initial_logs_bytes
            elif call_count[0] == 2:
                return follow_stream
            else:
                return iter([])

        mock_container.logs.side_effect = logs_side_effect

        logs = []
        async for log_line in mock_manager.stream_container_logs(
            "container-123", tail=100, follow=True
        ):
            logs.append(log_line)
            await asyncio.sleep(0.1)
            if len(logs) >= 5:  # Safety limit
                break

        # Should filter out empty lines
        assert len(logs) >= 1
        # All logs should be non-empty
        for log in logs:
            assert log.strip() != ""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("kubernetes", [False, True], ids=["docker", "kubernetes"])
    async def test_stream_container_logs_follow_stop_flag(
        self, mock_manager, owned_log_thread_manager, monkeypatch, kubernetes,
    ):
        """Closing after the first follow log closes and stops the pending producer."""
        manager, executions = owned_log_thread_manager
        mock_manager.thread_manager = manager
        stream = CloseControlledLogStream(b"Log chunk 1\n")
        configure_log_stream(mock_manager, monkeypatch, kubernetes, stream)

        async with aclosing(mock_manager.stream_container_logs("container-123", tail=100)) as logs:
            assert await asyncio.wait_for(anext(logs), 3) == "Initial log"
            assert await asyncio.wait_for(anext(logs), 3) == "Log chunk 1"
            await asyncio.wait_for(stream.waiting.wait(), 3)

        assert stream.close_count == 1
        assert not stream.read_past_cancel
        assert len(executions) == 1
        assert_log_worker_stopped(manager, executions[0])

    @pytest.mark.asyncio
    @pytest.mark.parametrize("kubernetes", [False, True], ids=["docker", "kubernetes"])
    @pytest.mark.parametrize("error_on_close", [False, True], ids=["late-chunk", "interrupted-read"])
    async def test_stream_container_logs_follow_stop_flag_during_iteration(
        self, mock_manager, owned_log_thread_manager, monkeypatch, kubernetes, error_on_close, caplog,
    ):
        """Cancelling a blocked consumer discards a chunk returned during close."""
        manager, executions = owned_log_thread_manager
        mock_manager.thread_manager = manager
        stream = CloseControlledLogStream(error_on_close=error_on_close)
        configure_log_stream(mock_manager, monkeypatch, kubernetes, stream)

        async with aclosing(mock_manager.stream_container_logs("container-123", tail=100)) as logs:
            assert await asyncio.wait_for(anext(logs), 3) == "Initial log"
            pending = asyncio.create_task(anext(logs))
            try:
                await asyncio.wait_for(stream.waiting.wait(), 3)
                pending.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await pending
            finally:
                if not pending.done():
                    pending.cancel()
                    await asyncio.gather(pending, return_exceptions=True)

        assert stream.close_count == 1
        assert not stream.read_past_cancel
        assert not any("log stream thread" in record.message for record in caplog.records)
        assert len(executions) == 1
        assert_log_worker_stopped(manager, executions[0])

    @pytest.mark.asyncio
    @pytest.mark.parametrize("kubernetes", [False, True], ids=["docker", "kubernetes"])
    async def test_stream_container_logs_cancelled_before_follow_stream_opens(
        self, mock_manager, owned_log_thread_manager, monkeypatch, kubernetes,
    ):
        """A stream returned after cancellation is closed before its first read."""
        monkeypatch.setattr("management.services.mcp.containers.IS_DEPLOYED_BY_KUBERNETES", kubernetes)
        manager, executions = owned_log_thread_manager
        mock_manager.thread_manager = manager
        loop = asyncio.get_running_loop()
        open_started = asyncio.Event()
        allow_open = Event()
        late_stream = MagicMock()
        late_stream.__iter__.return_value = iter([b"Late log\n"])

        def open_follow_stream(*args, **kwargs):
            loop.call_soon_threadsafe(open_started.set)
            if not allow_open.wait(5):
                raise TimeoutError("Test did not cancel before opening the stream")
            return late_stream

        register = manager.register_service

        def register_with_open_gate(spec, worker):
            def close_then_allow_open():
                try:
                    spec.close_hook()
                finally:
                    allow_open.set()

            return register(replace(spec, close_hook=close_then_allow_open), worker)

        monkeypatch.setattr(manager, "register_service", register_with_open_gate)
        if kubernetes:
            mock_manager.client._resolve_pod_name.return_value = "test-pod"
            mock_manager.client.get_container_logs.return_value = "Initial log\n"
            mock_manager.client.core_v1.read_namespaced_pod_log.side_effect = open_follow_stream
        else:
            mock_container = mock_manager.client.client.containers.get.return_value

            def logs_side_effect(**kwargs):
                return open_follow_stream() if kwargs.get("follow") else b"Initial log\n"

            mock_container.logs.side_effect = logs_side_effect

        async with aclosing(mock_manager.stream_container_logs("container-123", tail=100)) as logs:
            assert await asyncio.wait_for(anext(logs), 3) == "Initial log"
            pending = asyncio.create_task(anext(logs))
            try:
                await asyncio.wait_for(open_started.wait(), 3)
                pending.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await pending
            finally:
                if not pending.done():
                    pending.cancel()
                    await asyncio.gather(pending, return_exceptions=True)

        late_stream.__iter__.assert_not_called()
        late_stream.close.assert_called_once_with()
        assert len(executions) == 1
        assert_log_worker_stopped(manager, executions[0])

    @pytest.mark.asyncio
    @pytest.mark.parametrize("kubernetes", [False, True], ids=["docker", "kubernetes"])
    @pytest.mark.parametrize("read_error", [False, True], ids=["eof", "read-error"])
    async def test_stream_container_logs_follow_releases_stream_after_completion(
        self, mock_manager, owned_log_thread_manager, monkeypatch, kubernetes, read_error, caplog,
    ):
        """Completion and read failures both release the stream and unblock the consumer."""
        manager, executions = owned_log_thread_manager
        mock_manager.thread_manager = manager
        stream = MagicMock()
        stream.__iter__.return_value = iter([b"Follow log\n"])
        if read_error:
            stream.__iter__.side_effect = OSError("Log read failed")
            stream.close.side_effect = OSError("Log close failed")
        configure_log_stream(mock_manager, monkeypatch, kubernetes, stream)

        async def collect():
            return [line async for line in mock_manager.stream_container_logs("container-123")]

        assert await asyncio.wait_for(collect(), 3) == (["Initial log"] if read_error else ["Initial log", "Follow log"])
        stream.close.assert_called_once_with()
        assert ("Log read failed" in caplog.text) is read_error
        assert ("Failed to close container log stream" in caplog.text) is read_error
        assert len(executions) == 1
        assert_log_worker_stopped(manager, executions[0], cancelled=False)


# ---------------------------------------------------------------------------
# Test stream_container_logs (Kubernetes Mode)
# ---------------------------------------------------------------------------


class TestStreamContainerLogsKubernetes:
    """Test stream_container_logs method in Kubernetes mode"""

    @pytest.fixture(autouse=True)
    def setup_k8s_patches(self):
        """Setup patches for Kubernetes mode - runs for each test"""
        self._patches = [
            patch('management.services.mcp.containers.IS_DEPLOYED_BY_KUBERNETES', True),
            patch('management.services.mcp.containers.KUBERNETES_NAMESPACE', 'test-namespace'),
        ]
        for p in self._patches:
            p.start()
        yield
        for p in self._patches:
            p.stop()

    @pytest.fixture
    def mock_manager_k8s(self):
        """Create MCPContainerManager instance with mocked Kubernetes client"""
        with patch('management.services.mcp.containers.create_container_client_from_config'), \
                patch('management.services.mcp.containers.KubernetesContainerConfig'):
            manager = MCPContainerManager()
            manager.client = MagicMock()
            manager.client.core_v1 = MagicMock()
            yield manager

    @pytest.mark.asyncio
    async def test_stream_container_logs_k8s_pod_not_found(self, mock_manager_k8s):
        """Test streaming logs when Kubernetes pod is not found"""
        mock_manager_k8s.client._resolve_pod_name.return_value = None

        logs = []
        async for log_line in mock_manager_k8s.stream_container_logs(
            "non-existent-uid", tail=100, follow=False
        ):
            logs.append(log_line)

        # Should yield no logs when pod is not found
        assert len(logs) == 0
        mock_manager_k8s.client._resolve_pod_name.assert_called_once_with("non-existent-uid")

    @pytest.mark.asyncio
    async def test_stream_container_logs_k8s_filters_empty_lines(self, mock_manager_k8s):
        """Test that empty lines are filtered out in Kubernetes mode"""
        mock_manager_k8s.client._resolve_pod_name.return_value = "test-pod"

        # Mock initial logs with empty lines
        mock_manager_k8s.client.get_container_logs.return_value = "Log 1\n\nLog 2\n   \nLog 3\n"

        logs = []
        async for log_line in mock_manager_k8s.stream_container_logs(
            "container-uid-123", tail=100, follow=False
        ):
            logs.append(log_line)

        assert len(logs) == 3
        assert "Log 1" in logs
        assert "Log 2" in logs
        assert "Log 3" in logs

    @pytest.mark.asyncio
    async def test_stream_container_logs_k8s_with_follow(self, mock_manager_k8s):
        """Test streaming Kubernetes container logs with follow=True"""
        import asyncio

        mock_manager_k8s.client._resolve_pod_name.return_value = "test-pod"
        mock_manager_k8s.client.get_container_logs.return_value = "Initial K8s log\n"

        # Mock Kubernetes log stream
        mock_manager_k8s.client.core_v1.read_namespaced_pod_log.return_value = iter([
            b"New K8s log 1\n",
            b"New K8s log 2\n",
        ])

        logs = []
        async for log_line in mock_manager_k8s.stream_container_logs(
            "container-uid-123", tail=100, follow=True
        ):
            logs.append(log_line)
            if len(logs) >= 3:
                break
            await asyncio.sleep(0.1)

        assert len(logs) >= 1
        assert "Initial K8s log" in logs[0]

        # Should handle decode errors gracefully

    @pytest.mark.asyncio
    async def test_stream_container_logs_k8s_stop_flag(self, mock_manager_k8s):
        """Test stop_flag stops Kubernetes log stream"""
        import asyncio
        import time

        mock_manager_k8s.client._resolve_pod_name.return_value = "test-pod"
        mock_manager_k8s.client.get_container_logs.return_value = "Initial\n"

        # Mock slow stream to allow stop_flag to be set
        def slow_stream():
            for i in range(5):
                yield f"Log {i}\n".encode()
                time.sleep(0.05)

        mock_manager_k8s.client.core_v1.read_namespaced_pod_log.return_value = slow_stream()

        logs = []
        async for log_line in mock_manager_k8s.stream_container_logs(
            "container-uid-123", tail=100, follow=True
        ):
            logs.append(log_line)
            if len(logs) >= 2:
                break
            await asyncio.sleep(0.05)

        await asyncio.sleep(0.2)

        assert len(logs) >= 1

    @pytest.mark.asyncio
    async def test_stream_container_logs_k8s_outer_exception(self, mock_manager_k8s):
        """Test outer exception handler in Kubernetes stream_container_logs (lines 426-428)"""
        mock_manager_k8s.client._resolve_pod_name.side_effect = Exception(
            "Unexpected error in K8s mode")

        logs = []
        async for log_line in mock_manager_k8s.stream_container_logs(
            "container-uid-123", tail=100, follow=False
        ):
            logs.append(log_line)

        # Should yield error message from outer exception handler
        assert len(logs) == 1
        assert "Error retrieving logs" in logs[0]

    @pytest.mark.asyncio
    async def test_stream_container_logs_k8s_read_pod_log_params(self, mock_manager_k8s):
        """Test that read_namespaced_pod_log is called with correct parameters"""
        import asyncio

        mock_manager_k8s.client._resolve_pod_name.return_value = "test-pod"
        mock_manager_k8s.client.get_container_logs.return_value = ""

        # Mock stream that ends immediately
        mock_manager_k8s.client.core_v1.read_namespaced_pod_log.return_value = iter([])

        logs = []
        async for log_line in mock_manager_k8s.stream_container_logs(
            "container-uid-123", tail=100, follow=True
        ):
            logs.append(log_line)
            await asyncio.sleep(0.1)
            if len(logs) >= 2:
                break

        # Verify read_namespaced_pod_log was called with correct parameters
        mock_manager_k8s.client.core_v1.read_namespaced_pod_log.assert_called_once()
        call_kwargs = mock_manager_k8s.client.core_v1.read_namespaced_pod_log.call_args[1]
        assert call_kwargs['name'] == 'test-pod'
        assert call_kwargs['namespace'] == 'test-namespace'
        assert call_kwargs['container'] == 'mcp-server'
        assert call_kwargs['follow'] is True
        assert call_kwargs['timestamps'] is False
        assert call_kwargs['_preload_content'] is False
        assert call_kwargs['tail_lines'] == 0


# ---------------------------------------------------------------------------
# Test load_image_from_tar_file
# ---------------------------------------------------------------------------


class TestLoadImageFromTarFile:
    """Test load_image_from_tar_file method"""

    @pytest.fixture
    def mock_manager(self):
        """Create MCPContainerManager instance with mocked client"""
        with patch('management.services.mcp.containers.create_container_client_from_config'), \
                patch('management.services.mcp.containers.DockerContainerConfig'):
            manager = MCPContainerManager()
            manager.client = MagicMock()
            return manager

    @pytest.mark.asyncio
    async def test_kubernetes_starts_with_approved_archive(self, mock_manager, monkeypatch, tmp_path):
        archive = tmp_path / "image.tar"
        archive.write_bytes(b"approved image archive")
        approved_image = "registry.example.com/mcp/echo:v1"
        monkeypatch.setattr("management.services.mcp.containers.IS_DEPLOYED_BY_KUBERNETES", True)
        monkeypatch.setattr(
            "management.services.mcp.containers.NEXENT_MCP_KUBERNETES_PRELOADED_IMAGES",
            json.dumps({hashlib.sha256(archive.read_bytes()).hexdigest(): approved_image}),
            raising=False,
        )
        mock_manager.start_mcp_container = AsyncMock()

        await mock_manager.start_mcp_container_from_tar(str(archive), "echo", "tenant", "user")

        assert mock_manager.start_mcp_container.await_args.kwargs["image"] == approved_image
        mock_manager.client.client.images.load.assert_not_called()

    @pytest.mark.parametrize(
        ("approved_archives", "message"),
        [
            ("{}", "Kubernetes MCP image upload requires"),
            ("{", "must be a JSON object"),
            ("[]", "must be a JSON object"),
            (json.dumps({"a" * 64: "registry.example.com/mcp/echo:v1"}), "archive is not approved"),
        ],
    )
    @pytest.mark.asyncio
    async def test_kubernetes_rejects_unapproved_archive(
        self, mock_manager, monkeypatch, tmp_path, approved_archives, message,
    ):
        archive = tmp_path / "image.tar"
        archive.write_bytes(b"unapproved image archive")
        monkeypatch.setattr("management.services.mcp.containers.IS_DEPLOYED_BY_KUBERNETES", True)
        monkeypatch.setattr(
            "management.services.mcp.containers.NEXENT_MCP_KUBERNETES_PRELOADED_IMAGES",
            approved_archives,
            raising=False,
        )
        mock_manager.start_mcp_container = AsyncMock()

        with pytest.raises(McpValidationError, match=message):
            await mock_manager.start_mcp_container_from_tar(str(archive), "echo", "tenant", "user")

        mock_manager.start_mcp_container.assert_not_awaited()
        mock_manager.client.client.images.load.assert_not_called()

    @pytest.mark.asyncio
    async def test_load_image_from_tar_file_success_without_tags(self, mock_manager):
        """Test successful loading of image without tags"""
        # Create a temporary file
        with tempfile.NamedTemporaryFile(delete=False, suffix='.tar') as temp_file:
            temp_file.write(b"fake tar content")
            temp_file_path = temp_file.name

        try:
            mock_image = MagicMock()
            mock_image.tags = []
            mock_image.id = "sha256:1234567890abcdef"

            mock_manager.client.client.images.load.return_value = [mock_image]

            result = await mock_manager.load_image_from_tar_file(temp_file_path)

            assert result == "sha256:1234567890abcdef"
            mock_manager.client.client.images.load.assert_called_once()
        finally:
            # Clean up
            try:
                os.unlink(temp_file_path)
            except Exception:
                pass

    @pytest.mark.asyncio
    async def test_load_image_from_tar_file_empty_images(self, mock_manager):
        """Test loading when no images are found in tar file (covers lines 69-70)"""
        # Create a temporary file
        with tempfile.NamedTemporaryFile(delete=False, suffix='.tar') as temp_file:
            temp_file.write(b"fake tar content")
            temp_file_path = temp_file.name

        try:
            mock_manager.client.client.images.load.return_value = []

            with pytest.raises(MCPContainerError, match="No images found in tar file"):
                await mock_manager.load_image_from_tar_file(temp_file_path)
        finally:
            # Clean up
            try:
                os.unlink(temp_file_path)
            except Exception:
                pass

    @pytest.mark.asyncio
    async def test_load_image_from_tar_file_exception(self, mock_manager):
        """Test loading when exception occurs (covers lines 80-82)"""
        # Create a temporary file
        with tempfile.NamedTemporaryFile(delete=False, suffix='.tar') as temp_file:
            temp_file.write(b"fake tar content")
            temp_file_path = temp_file.name

        try:
            mock_manager.client.client.images.load.side_effect = Exception(
                "File not found")

            with pytest.raises(MCPContainerError, match="Failed to load image from tar file: File not found"):
                await mock_manager.load_image_from_tar_file(temp_file_path)
        finally:
            # Clean up
            try:
                os.unlink(temp_file_path)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Test start_mcp_container_from_tar
# ---------------------------------------------------------------------------


class TestStartMCPContainerFromTar:
    """Test start_mcp_container_from_tar method"""

    @pytest.fixture
    def mock_manager(self):
        """Create MCPContainerManager instance with mocked client"""
        with patch('management.services.mcp.containers.create_container_client_from_config'), \
                patch('management.services.mcp.containers.DockerContainerConfig'):
            manager = MCPContainerManager()
            manager.client = MagicMock()
            return manager

    @pytest.mark.asyncio
    async def test_start_mcp_container_from_tar_forwards_explicit_readiness_opt_out(self, mock_manager):
        mock_manager.load_image_from_tar_file = AsyncMock(return_value="loaded-image:latest")
        mock_manager.start_mcp_container = AsyncMock(return_value={
            "container_id": "container-123", "mcp_url": "http://localhost:5020/mcp",
            "host_port": "5020", "status": "started",
        })

        await mock_manager.start_mcp_container_from_tar(
            tar_file_path="/path/to/image.tar", service_name="test-service",
            tenant_id="tenant123", user_id="user12345", wait_for_ready=False,
        )

        assert mock_manager.start_mcp_container.call_args.kwargs["wait_for_ready"] is False

    @pytest.mark.asyncio
    async def test_start_mcp_container_from_tar_start_container_error(self, mock_manager):
        """Test starting container when start_mcp_container fails (covers lines 178-181)"""
        # Mock load_image_from_tar_file to succeed
        mock_manager.load_image_from_tar_file = AsyncMock(
            return_value="loaded-image:latest")

        # Mock start_mcp_container to raise error
        mock_manager.start_mcp_container = AsyncMock(
            side_effect=MCPContainerError("Container startup failed"))

        with pytest.raises(MCPContainerError, match="Failed to start container from tar file: Container startup failed"):
            await mock_manager.start_mcp_container_from_tar(
                tar_file_path="/path/to/image.tar",
                service_name="test-service",
                tenant_id="tenant123",
                user_id="user12345"
            )


if __name__ == "__main__":
    pytest.main([__file__])
