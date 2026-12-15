# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Unit tests for k8s_client.py
Tests the KubernetesContainerClient class with comprehensive coverage
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock, Mock, patch
import pytest
from kubernetes.client.exceptions import ApiException

from nexent.container.k8s_client import (
    KubernetesContainerClient,
    ContainerError,
    ContainerConnectionError,
    _sanitize_k8s_name,
)
from nexent.container.k8s_config import KubernetesContainerConfig


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_k8s_config():
    """Create a mock Kubernetes configuration"""
    config = KubernetesContainerConfig(
        namespace="test-namespace",
        kubeconfig_path=None,
        in_cluster=False,
        service_port=5020,
    )
    return config


@pytest.fixture
def mock_core_v1_api():
    """Create a mock CoreV1Api"""
    api = MagicMock()
    api.list_namespaced_pod.return_value = MagicMock(items=[])
    return api


@pytest.fixture
def mock_apps_v1_api():
    """Create a mock AppsV1Api"""
    api = MagicMock()
    return api


@pytest.fixture
def k8s_container_client(mock_k8s_config, mock_core_v1_api, mock_apps_v1_api):
    """Create KubernetesContainerClient instance with mocked API"""
    with patch("nexent.container.k8s_client.client.CoreV1Api", return_value=mock_core_v1_api), \
         patch("nexent.container.k8s_client.client.AppsV1Api", return_value=mock_apps_v1_api), \
         patch("nexent.container.k8s_client.kubernetes.config.load_kube_config"):
        client = KubernetesContainerClient(mock_k8s_config)
        client.core_v1 = mock_core_v1_api
        client.apps_v1 = mock_apps_v1_api
        return client


@pytest.fixture
def mock_pod():
    """Create a mock Kubernetes Pod"""
    pod = MagicMock()
    pod.metadata = MagicMock()
    pod.metadata.uid = "test-pod-uid-12345"
    pod.metadata.name = "mcp-test-service-tenant12-user1234"
    pod.metadata.labels = {
        "app": "nexent-mcp",
        "component": "test-service",
        "tenant": "tenant12",
        "user": "user1234",
    }
    pod.metadata.creation_timestamp = MagicMock()
    pod.metadata.creation_timestamp.isoformat.return_value = "2024-01-01T00:00:00Z"
    pod.status = MagicMock()
    pod.status.phase = "Running"
    pod.status.container_statuses = [
        MagicMock(ready=True),
    ]
    pod.spec = MagicMock()
    container = MagicMock()
    container.ports = [MagicMock(container_port=5020)]
    container.image = "node:22-alpine"
    container.env = [
        MagicMock(name="PORT", value="5020"),
    ]
    pod.spec.containers = [container]
    return pod


# ---------------------------------------------------------------------------
# Test _sanitize_k8s_name
# ---------------------------------------------------------------------------



# ---------------------------------------------------------------------------
# Test KubernetesContainerClient.__init__
# ---------------------------------------------------------------------------


class TestKubernetesContainerClientInit:
    """Test KubernetesContainerClient initialization"""

    def test_init_with_in_cluster(self):
        """Test initialization with in_cluster config"""
        config = KubernetesContainerConfig(
            namespace="test-namespace",
            in_cluster=True,
            service_port=5020,
        )
        mock_core_v1 = MagicMock()
        mock_apps_v1 = MagicMock()

        with patch("nexent.container.k8s_client.client.CoreV1Api", return_value=mock_core_v1), \
             patch("nexent.container.k8s_client.client.AppsV1Api", return_value=mock_apps_v1), \
             patch("nexent.container.k8s_client.kubernetes.config.load_incluster_config"):
            client = KubernetesContainerClient(config)
            assert client.core_v1 == mock_core_v1
            assert client.apps_v1 == mock_apps_v1
            mock_core_v1.list_namespaced_pod.assert_called_once_with(namespace="test-namespace", limit=1)

    def test_init_with_kubeconfig_path(self):
        """Test initialization with kubeconfig_path"""
        config = KubernetesContainerConfig(
            namespace="test-namespace",
            kubeconfig_path={"clusters": [], "contexts": [], "users": []},
            service_port=5020,
        )
        mock_core_v1 = MagicMock()
        mock_apps_v1 = MagicMock()

        with patch("nexent.container.k8s_client.client.CoreV1Api", return_value=mock_core_v1), \
             patch("nexent.container.k8s_client.client.AppsV1Api", return_value=mock_apps_v1), \
             patch("nexent.container.k8s_client.kubernetes.config.load_kube_config_from_dict"):
            client = KubernetesContainerClient(config)
            assert client.core_v1 == mock_core_v1
            assert client.apps_v1 == mock_apps_v1

    def test_init_connection_failure(self):
        """Test initialization failure when Kubernetes connection fails"""
        config = KubernetesContainerConfig(
            namespace="test-namespace",
            service_port=5020,
        )
        # Create mock API instance with failing method
        mock_core_v1 = MagicMock()
        mock_core_v1.list_namespaced_pod.side_effect = Exception("Connection failed")

        with patch("nexent.container.k8s_client.client.CoreV1Api", return_value=mock_core_v1), \
             patch("nexent.container.k8s_client.client.AppsV1Api"), \
             patch("nexent.container.k8s_client.kubernetes.config.load_kube_config"):
            with pytest.raises(ContainerError, match="Cannot connect to Kubernetes"):
                KubernetesContainerClient(config)


# ---------------------------------------------------------------------------
# Test _generate_pod_name
# ---------------------------------------------------------------------------


class TestGeneratePodName:
    """Test _generate_pod_name method"""

    def test_generate_pod_name_none_user(self, k8s_container_client):
        """Test pod name generation with None user_id"""
        with patch("nexent.container.k8s_client.uuid.uuid4") as mock_uuid:
            mock_uuid.return_value.hex = "a1b2c3d4"
            name = k8s_container_client._generate_pod_name(
                "test-service", "tenant123", None)
            assert name == "mcp-test-service-tenant12-unknown-a1b2c3d4"


# ---------------------------------------------------------------------------
# Test _get_labels
# ---------------------------------------------------------------------------



# ---------------------------------------------------------------------------
# Test _find_free_port
# ---------------------------------------------------------------------------


class TestFindFreePort:
    """Test _find_free_port method"""

    def test_find_free_port_second_attempt(self, k8s_container_client):
        """Test finding free port on second attempt"""
        with patch("socket.socket") as mock_socket_class:
            mock_socket = MagicMock()
            mock_socket.__enter__ = Mock(return_value=mock_socket)
            mock_socket.__exit__ = Mock(return_value=False)
            # First port is in use (0), second is free (1)
            mock_socket.connect_ex.side_effect = [0, 1]
            mock_socket_class.return_value = mock_socket

            port = k8s_container_client._find_free_port(start_port=5020, max_attempts=10)
            assert port == 5021

    def test_find_free_port_no_available_port(self, k8s_container_client):
        """Test failure when no port is available"""
        with patch("socket.socket") as mock_socket_class:
            mock_socket = MagicMock()
            mock_socket.__enter__ = Mock(return_value=mock_socket)
            mock_socket.__exit__ = Mock(return_value=False)
            mock_socket.connect_ex.return_value = 0  # All ports in use
            mock_socket_class.return_value = mock_socket

            with pytest.raises(ContainerError, match="No available port found"):
                k8s_container_client._find_free_port(start_port=5020, max_attempts=5)

# ---------------------------------------------------------------------------
# Test _get_pod_port_from_env
# ---------------------------------------------------------------------------



# ---------------------------------------------------------------------------
# Test _get_service_url
# ---------------------------------------------------------------------------



# ---------------------------------------------------------------------------
# Test _create_pod_service
# ---------------------------------------------------------------------------



# ---------------------------------------------------------------------------
# Test start_container
# ---------------------------------------------------------------------------


class TestStartContainer:
    """Test start_container method"""

    @pytest.mark.asyncio
    async def test_start_container_existing_running(self):
        """Test starting container when existing pod is already running"""
        # Create mock API first
        mock_core_v1 = MagicMock()
        mock_apps_v1 = MagicMock()

        # Create pod with matching name (pod_name is generated with uuid)
        with patch("nexent.container.k8s_client.uuid.uuid4") as mock_uuid:
            mock_uuid.return_value.hex = "a1b2c3d4"
            generated_pod_name = "mcp-test-service-tenant12-user1234-a1b2c3d4"
            mock_pod = MagicMock()
            mock_pod.metadata = MagicMock()
            mock_pod.metadata.uid = "test-pod-uid-12345"
            mock_pod.metadata.name = generated_pod_name
            mock_pod.status = MagicMock()
            mock_pod.status.phase = "Running"
            mock_pod.status.container_statuses = [MagicMock(ready=True)]
            mock_core_v1.read_namespaced_pod.return_value = mock_pod

            config = KubernetesContainerConfig(
                namespace="test-namespace",
                service_port=5020,
            )

            with patch("nexent.container.k8s_client.client.CoreV1Api", return_value=mock_core_v1), \
                 patch("nexent.container.k8s_client.client.AppsV1Api", return_value=mock_apps_v1), \
                 patch("nexent.container.k8s_client.kubernetes.config.load_kube_config"):
                client = KubernetesContainerClient(config)
                client.core_v1 = mock_core_v1
                client.apps_v1 = mock_apps_v1

                result = await client.start_container(
                    service_name="test-service",
                    tenant_id="tenant123",
                    user_id="user12345",
                    full_command=["npx", "-y", "test-mcp"],
                )

                assert result["status"] == "existing"
                assert result["container_id"] == "test-pod-uid-12345"
                assert result["service_url"] == f"http://{generated_pod_name}:5020/mcp"
                mock_core_v1.read_namespaced_pod.assert_called_once()

    @pytest.mark.asyncio
    async def test_start_container_existing_not_running(self, k8s_container_client, mock_pod):
        """Test starting container when existing pod is not running"""
        mock_pod.status.phase = "Pending"
        k8s_container_client.core_v1.read_namespaced_pod.return_value = mock_pod

        # Mock the new pod that will be created
        new_pod = MagicMock()
        new_pod.metadata.uid = "new-pod-uid"
        new_pod.metadata.name = "mcp-test-service-tenant12-user12"

        with patch.object(k8s_container_client, "_wait_for_pod_ready", new_callable=AsyncMock, return_value=new_pod), \
             patch.object(k8s_container_client, "_find_free_port", return_value=5020), \
             patch.object(k8s_container_client, "_create_pod_service", return_value=MagicMock()), \
             patch.object(k8s_container_client, "_wait_for_service_ready", new_callable=AsyncMock), \
             patch("asyncio.sleep", new_callable=AsyncMock):
            result = await k8s_container_client.start_container(
                service_name="test-service",
                tenant_id="tenant123",
                user_id="user12345",
                full_command=["npx", "-y", "test-mcp"],
            )

            k8s_container_client.core_v1.delete_namespaced_pod.assert_called_once()
            assert result["status"] == "started"

    @pytest.mark.asyncio
    async def test_start_container_api_exception_non_404(self, k8s_container_client):
        """Test starting container when API exception is non-404"""
        k8s_container_client.core_v1.read_namespaced_pod.side_effect = ApiException(status=500)

        with pytest.raises(ContainerError, match="Failed to check existing pod"):
            await k8s_container_client.start_container(
                service_name="test-service",
                tenant_id="tenant123",
                user_id="user12345",
                full_command=["npx", "-y", "test-mcp"],
            )

    @pytest.mark.asyncio
    async def test_start_container_with_env_vars(self, k8s_container_client):
        """Test starting container with environment variables"""
        k8s_container_client.core_v1.read_namespaced_pod.side_effect = ApiException(status=404)

        new_pod = MagicMock()
        new_pod.metadata.uid = "new-pod-uid"
        new_pod.metadata.name = "mcp-test-service-tenant12-user12"

        with patch.object(k8s_container_client, "_wait_for_pod_ready", new_callable=AsyncMock, return_value=new_pod), \
             patch.object(k8s_container_client, "_find_free_port", return_value=5020), \
             patch.object(k8s_container_client, "_create_pod_service", return_value=MagicMock()), \
             patch.object(k8s_container_client, "_wait_for_service_ready", new_callable=AsyncMock), \
             patch("asyncio.sleep", new_callable=AsyncMock):
            env_vars = {"CUSTOM_VAR": "value", "ANOTHER_VAR": "another_value"}
            await k8s_container_client.start_container(
                service_name="test-service",
                tenant_id="tenant123",
                user_id="user12345",
                full_command=["npx", "-y", "test-mcp"],
                env_vars=env_vars,
            )

            call_args = k8s_container_client.core_v1.create_namespaced_pod.call_args
            assert call_args is not None
            env_names = [e.name for e in call_args.kwargs["body"].spec.containers[0].env]
            assert "PORT" in env_names
            assert "TRANSPORT" in env_names
            assert "NODE_ENV" in env_names
            assert "CUSTOM_VAR" in env_names
            assert "ANOTHER_VAR" in env_names

    @pytest.mark.asyncio
    async def test_start_container_custom_image(self, k8s_container_client):
        """Test starting container with custom image"""
        k8s_container_client.core_v1.read_namespaced_pod.side_effect = ApiException(status=404)

        new_pod = MagicMock()
        new_pod.metadata.uid = "new-pod-uid"
        new_pod.metadata.name = "mcp-test-service-tenant12-user12"

        with patch.object(k8s_container_client, "_wait_for_pod_ready", new_callable=AsyncMock, return_value=new_pod), \
             patch.object(k8s_container_client, "_find_free_port", return_value=5020), \
             patch.object(k8s_container_client, "_create_pod_service", return_value=MagicMock()), \
             patch.object(k8s_container_client, "_wait_for_service_ready", new_callable=AsyncMock), \
             patch("asyncio.sleep", new_callable=AsyncMock):
            await k8s_container_client.start_container(
                service_name="test-service",
                tenant_id="tenant123",
                user_id="user12345",
                full_command=["python", "script.py"],
                image="python:3.11-alpine",
            )

            call_args = k8s_container_client.core_v1.create_namespaced_pod.call_args
            assert call_args.kwargs["body"].spec.containers[0].image == "python:3.11-alpine"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("failure_stage", ["pod-readiness", "service-create", "after-service-create"])
    async def test_failed_start_rolls_back_created_resources(self, k8s_container_client, mock_pod, failure_stage):
        api = k8s_container_client.core_v1
        api.read_namespaced_pod.side_effect = ApiException(status=404)
        api.create_namespaced_pod.return_value = mock_pod
        api.create_namespaced_service.return_value.metadata.uid = "service-uid"
        failure = ContainerError("startup did not complete")
        with (
            patch.object(k8s_container_client, "_wait_for_pod_ready", AsyncMock(return_value=mock_pod)) as wait_pod,
            patch.object(k8s_container_client, "_wait_for_service_ready", AsyncMock()) as wait_service,
        ):
            if failure_stage == "pod-readiness":
                wait_pod.side_effect = failure
            elif failure_stage == "service-create":
                failure = ApiException(status=409, reason="Service already exists")
                api.create_namespaced_service.side_effect = failure
            else:
                wait_service.side_effect = failure
                api.delete_namespaced_service.side_effect = ApiException(status=503)

            with pytest.raises(ContainerError, match="Pod startup failed") as error:
                await k8s_container_client.start_container(
                    "test-service", "tenant123", "user12345", host_port=5020,
                )

        api.delete_namespaced_pod.assert_called_once()
        assert api.delete_namespaced_pod.call_args.kwargs["body"].preconditions.uid == mock_pod.metadata.uid
        pod_name = api.create_namespaced_pod.call_args.kwargs["body"].metadata.name
        assert api.delete_namespaced_pod.call_args.kwargs["name"] == pod_name
        if failure_stage == "after-service-create":
            api.delete_namespaced_service.assert_called_once()
            assert api.delete_namespaced_service.call_args.kwargs["body"].preconditions.uid == "service-uid"
        else:
            api.delete_namespaced_service.assert_not_called()
        assert error.value.__cause__ is failure

    @pytest.mark.asyncio
    async def test_cancelled_start_rolls_back_created_pod(self, k8s_container_client, mock_pod):
        api = k8s_container_client.core_v1
        api.read_namespaced_pod.side_effect = ApiException(status=404)
        api.create_namespaced_pod.return_value = mock_pod
        with patch.object(k8s_container_client, "_wait_for_pod_ready", side_effect=asyncio.CancelledError):
            with pytest.raises(asyncio.CancelledError):
                await k8s_container_client.start_container(
                    "test-service", "tenant123", "user12345", host_port=5020,
                )

        api.delete_namespaced_pod.assert_called_once()
        api.delete_namespaced_service.assert_not_called()

    @pytest.mark.asyncio
    async def test_start_container_generic_exception_on_create(self, k8s_container_client):
        """Test starting container when generic exception occurs during pod creation"""
        k8s_container_client.core_v1.read_namespaced_pod.side_effect = ApiException(status=404)
        k8s_container_client.core_v1.create_namespaced_pod.side_effect = Exception("Unexpected error")

        with patch.object(k8s_container_client, "_find_free_port", return_value=5020):
            with pytest.raises(ContainerError, match="Pod startup failed"):
                await k8s_container_client.start_container(
                    service_name="test-service",
                    tenant_id="tenant123",
                    user_id="user12345",
                    full_command=["npx", "-y", "test-mcp"],
                )

    @pytest.mark.asyncio
    async def test_start_container_service_health_check_fails(self, k8s_container_client):
        """Test starting container when service health check fails"""
        k8s_container_client.core_v1.read_namespaced_pod.side_effect = ApiException(status=404)

        new_pod = MagicMock()
        new_pod.metadata.uid = "new-pod-uid"
        new_pod.metadata.name = "mcp-test-service-tenant12-user12"

        with patch.object(k8s_container_client, "_wait_for_pod_ready", new_callable=AsyncMock, return_value=new_pod), \
             patch.object(k8s_container_client, "_find_free_port", return_value=5020), \
             patch.object(k8s_container_client, "_create_pod_service", return_value=MagicMock()), \
             patch.object(k8s_container_client, "_wait_for_service_ready",
                          new_callable=AsyncMock, side_effect=ContainerConnectionError("Service not ready")), \
             patch("asyncio.sleep", new_callable=AsyncMock):
            # Should not raise, just log warning
            result = await k8s_container_client.start_container(
                service_name="test-service",
                tenant_id="tenant123",
                user_id="user12345",
                full_command=["npx", "-y", "test-mcp"],
            )

            assert result["status"] == "started"

    @pytest.mark.asyncio
    async def test_start_container_without_readiness_wait(self, k8s_container_client, mock_pod):
        """Skipping readiness creates the service without polling pod/service state."""
        k8s_container_client.core_v1.read_namespaced_pod.side_effect = ApiException(status=404)
        k8s_container_client.core_v1.create_namespaced_pod.return_value = mock_pod
        with patch.object(k8s_container_client, "_find_free_port", return_value=5020), \
             patch.object(k8s_container_client, "_create_pod_service", return_value=MagicMock()), \
             patch.object(k8s_container_client, "_wait_for_pod_ready", new_callable=AsyncMock) as mock_pod_wait, \
             patch.object(k8s_container_client, "_wait_for_service_ready", new_callable=AsyncMock) as mock_service_wait:
            result = await k8s_container_client.start_container(
                service_name="test-service", tenant_id="tenant123", user_id="user12345",
                full_command=["npx", "-y", "test-mcp"], wait_for_ready=False,
            )

        assert result["status"] == "started"
        assert result["container_id"] == mock_pod.metadata.uid
        mock_pod_wait.assert_not_awaited()
        mock_service_wait.assert_not_awaited()


# ---------------------------------------------------------------------------
# Test _wait_for_pod_ready
# ---------------------------------------------------------------------------


class TestWaitForPodReady:
    """Test _wait_for_pod_ready method"""

    @pytest.mark.asyncio
    async def test_wait_for_pod_ready_timeout(self, k8s_container_client):
        """Test waiting for pod ready when timeout occurs"""
        mock_pod = MagicMock()
        mock_pod.status.phase = "Pending"
        mock_pod.status.container_statuses = []
        k8s_container_client.core_v1.read_namespaced_pod.return_value = mock_pod

        with patch("asyncio.sleep", new_callable=AsyncMock):
            with pytest.raises(ContainerError, match="did not become ready within"):
                await k8s_container_client._wait_for_pod_ready(
                    "test-pod", "test-namespace", timeout=2)

    @pytest.mark.asyncio
    async def test_wait_for_pod_ready_404_then_success(self, k8s_container_client, mock_pod):
        """Test waiting for pod ready when pod is not found then found"""
        mock_pod.status.phase = "Running"
        mock_pod.status.container_statuses = [MagicMock(ready=True)]

        # First two calls return 404, then return the pod
        k8s_container_client.core_v1.read_namespaced_pod.side_effect = [
            ApiException(status=404),
            ApiException(status=404),
            mock_pod,
        ]

        with patch("asyncio.sleep", new_callable=AsyncMock):
            result = await k8s_container_client._wait_for_pod_ready("test-pod", "test-namespace")

            assert result == mock_pod

    @pytest.mark.asyncio
    async def test_wait_for_pod_ready_api_exception_non_404(self, k8s_container_client):
        """Test waiting for pod ready when API exception is non-404"""
        k8s_container_client.core_v1.read_namespaced_pod.side_effect = ApiException(status=500)

        with patch("asyncio.sleep", new_callable=AsyncMock):
            with pytest.raises(ContainerError, match="Failed to wait for pod"):
                await k8s_container_client._wait_for_pod_ready("test-pod", "test-namespace")

    @pytest.mark.asyncio
    async def test_wait_for_pod_ready_container_not_ready(self, k8s_container_client, mock_pod):
        """Test waiting for pod ready when container is not ready"""
        mock_pod.status.phase = "Running"
        mock_pod.status.container_statuses = [MagicMock(ready=False)]
        k8s_container_client.core_v1.read_namespaced_pod.return_value = mock_pod

        with patch("asyncio.sleep", new_callable=AsyncMock):
            with pytest.raises(ContainerError, match="did not become ready within"):
                await k8s_container_client._wait_for_pod_ready(
                    "test-pod", "test-namespace", timeout=2)


# ---------------------------------------------------------------------------
# Test _wait_for_service_ready
# ---------------------------------------------------------------------------


class TestWaitForServiceReady:
    """Test _wait_for_service_ready method"""

    @pytest.mark.asyncio
    async def test_wait_for_service_ready_success_sse(self, k8s_container_client):
        """Test waiting for service ready successfully with /sse endpoint"""
        mock_client = MagicMock()
        mock_client.is_connected.return_value = True
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)

        with patch("nexent.container.k8s_client.Client", return_value=mock_client):
            await k8s_container_client._wait_for_service_ready("http://localhost:5020/sse")

    @pytest.mark.asyncio
    async def test_wait_for_service_ready_success_other_url(self, k8s_container_client):
        """Test waiting for service ready with non-standard URL"""
        mock_client = MagicMock()
        mock_client.is_connected.return_value = True
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)

        with patch("nexent.container.k8s_client.Client", return_value=mock_client):
            await k8s_container_client._wait_for_service_ready("http://localhost:5020/custom")

    @pytest.mark.asyncio
    async def test_wait_for_service_ready_max_retries_exceeded(self, k8s_container_client):
        """Test waiting for service ready when max retries exceeded"""
        mock_client = MagicMock()
        mock_client.is_connected.return_value = False
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)

        with patch("nexent.container.k8s_client.Client", return_value=mock_client), \
             patch("asyncio.sleep", new_callable=AsyncMock):
            with pytest.raises(ContainerConnectionError, match="Service not ready after"):
                await k8s_container_client._wait_for_service_ready(
                    "http://localhost:5020/mcp", max_retries=3, retry_delay=0.1)

    @pytest.mark.asyncio
    async def test_wait_for_service_ready_exception(self, k8s_container_client):
        """Test waiting for service ready when exception occurs"""
        mock_client = MagicMock()
        mock_client.__aenter__ = AsyncMock(side_effect=Exception("Connection error"))
        mock_client.__aexit__ = AsyncMock(return_value=False)

        with patch("nexent.container.k8s_client.Client", return_value=mock_client), \
             patch("asyncio.sleep", new_callable=AsyncMock):
            with pytest.raises(ContainerConnectionError):
                await k8s_container_client._wait_for_service_ready(
                    "http://localhost:5020/mcp", max_retries=3, retry_delay=0.1)

# ---------------------------------------------------------------------------
# Test stop_container
# ---------------------------------------------------------------------------


class TestStopContainer:
    """Test stop_container method"""

    @pytest.mark.asyncio
    async def test_stop_container_not_found_by_name(self, k8s_container_client):
        """Test stopping container when pod is not found by name but found by UID"""
        # First call (by name) returns 404
        k8s_container_client.core_v1.read_namespaced_pod.side_effect = ApiException(status=404)

        # List returns a pod with matching UID
        mock_pod = MagicMock()
        mock_pod.metadata.uid = "test-pod"
        mock_pod.metadata.name = "mcp-real-pod-name"
        k8s_container_client.core_v1.list_namespaced_pod.return_value = MagicMock(items=[mock_pod])

        # Mock wait for deletion
        k8s_container_client.core_v1.delete_namespaced_pod.return_value = None

        # After deletion check - first finds pod, then 404
        k8s_container_client.core_v1.read_namespaced_pod.side_effect = [
            ApiException(status=404),  # First check for name (404)
            ApiException(status=404),  # After deletion, 404
        ]

        result = await k8s_container_client.stop_container("test-pod")

        assert result is True

    @pytest.mark.asyncio
    async def test_stop_container_not_found_at_all(self, k8s_container_client):
        """Test stopping container that doesn't exist at all"""
        k8s_container_client.core_v1.read_namespaced_pod.side_effect = ApiException(status=404)
        k8s_container_client.core_v1.list_namespaced_pod.return_value = MagicMock(items=[])

        result = await k8s_container_client.stop_container("non-existent-pod")

        assert result is False

    @pytest.mark.asyncio
    async def test_stop_container_api_exception_non_404_on_read(self, k8s_container_client):
        """Test stopping container when API exception is non-404 on read"""
        k8s_container_client.core_v1.read_namespaced_pod.side_effect = ApiException(status=500)

        with pytest.raises(ContainerError, match="Failed to stop pod"):
            await k8s_container_client.stop_container("test-pod")

    @pytest.mark.asyncio
    async def test_stop_container_generic_exception(self, k8s_container_client):
        """Test stopping container when generic exception occurs"""
        mock_pod = MagicMock()
        mock_pod.metadata.name = "test-pod"
        k8s_container_client.core_v1.read_namespaced_pod.return_value = mock_pod
        k8s_container_client.core_v1.delete_namespaced_pod.side_effect = Exception("Unexpected error")

        with pytest.raises(ContainerError, match="Failed to stop pod"):
            await k8s_container_client.stop_container("test-pod")

    @pytest.mark.asyncio
    async def test_stop_container_wait_timeout(self, k8s_container_client):
        """Test stopping container when wait for deletion times out"""
        mock_pod = MagicMock()
        mock_pod.metadata.name = "test-pod"
        # Always return the pod (never 404), simulating timeout scenario
        k8s_container_client.core_v1.read_namespaced_pod.return_value = mock_pod

        # Mock asyncio.sleep to be fast
        with patch("nexent.container.k8s_client.asyncio.sleep", new_callable=AsyncMock):
            result = await k8s_container_client.stop_container("test-pod")

        # Should return True even if pod is not fully deleted after timeout
        assert result is True

    @pytest.mark.asyncio
    async def test_stop_container_service_delete_non_404_exception(self, k8s_container_client):
        """Test stopping container when service delete fails with non-404"""
        mock_pod = MagicMock()
        mock_pod.metadata.name = "test-pod"
        k8s_container_client.core_v1.read_namespaced_pod.return_value = mock_pod

        # Mock the wait for deletion
        k8s_container_client.core_v1.read_namespaced_pod.side_effect = [
            mock_pod,  # First call finds pod
            ApiException(status=404),  # After deletion, returns 404
        ]

        # Mock service deletion - non-404 error
        k8s_container_client.core_v1.delete_namespaced_service.side_effect = ApiException(status=500)

        result = await k8s_container_client.stop_container("test-pod")

        # Should still return True (just log warning)
        assert result is True


# ---------------------------------------------------------------------------
# Test remove_container
# ---------------------------------------------------------------------------


class TestRemoveContainer:
    """Test remove_container method"""

    @pytest.mark.asyncio
    async def test_remove_container_always_returns_true(self, k8s_container_client):
        """Test remove_container always returns True (same as stop in k8s)"""
        result = await k8s_container_client.remove_container("test-container-id")
        assert result is True


# ---------------------------------------------------------------------------
# Test list_containers
# ---------------------------------------------------------------------------


class TestListContainers:
    """Test list_containers method"""

    def test_list_containers_with_tenant_filter(self, k8s_container_client, mock_pod):
        """Test listing containers with tenant filter"""
        k8s_container_client.core_v1.list_namespaced_pod.return_value = MagicMock(items=[mock_pod])

        result = k8s_container_client.list_containers(tenant_id="tenant12")

        assert len(result) == 1

    def test_list_containers_with_tenant_filter_no_match(self, k8s_container_client, mock_pod):
        """Test listing containers with tenant filter that doesn't match"""
        k8s_container_client.core_v1.list_namespaced_pod.return_value = MagicMock(items=[mock_pod])

        result = k8s_container_client.list_containers(tenant_id="different")

        assert len(result) == 0

    def test_list_containers_with_service_filter(self, k8s_container_client, mock_pod):
        """Test listing containers with service filter"""
        k8s_container_client.core_v1.list_namespaced_pod.return_value = MagicMock(items=[mock_pod])

        result = k8s_container_client.list_containers(service_name="test-service")

        assert len(result) == 1

    def test_list_containers_with_service_filter_no_match(self, k8s_container_client, mock_pod):
        """Test listing containers with service filter that doesn't match"""
        k8s_container_client.core_v1.list_namespaced_pod.return_value = MagicMock(items=[mock_pod])

        result = k8s_container_client.list_containers(service_name="other-service")

        assert len(result) == 0

    def test_list_containers_api_exception(self, k8s_container_client):
        """Test listing containers when API exception occurs"""
        k8s_container_client.core_v1.list_namespaced_pod.side_effect = ApiException(status=500)

        result = k8s_container_client.list_containers()

        assert result == []

    def test_list_containers_generic_exception(self, k8s_container_client):
        """Test listing containers when generic exception occurs"""
        k8s_container_client.core_v1.list_namespaced_pod.side_effect = Exception("Unexpected error")

        result = k8s_container_client.list_containers()

        assert result == []

# ---------------------------------------------------------------------------
# Test _resolve_pod_name
# ---------------------------------------------------------------------------


class TestResolvePodName:
    """Test _resolve_pod_name method"""

    def test_resolve_pod_name_by_uid(self, k8s_container_client):
        """Test resolving pod name by UID"""
        k8s_container_client.core_v1.read_namespaced_pod.side_effect = ApiException(status=404)

        mock_pod = MagicMock()
        mock_pod.metadata.uid = "test-uid"
        mock_pod.metadata.name = "test-pod"
        k8s_container_client.core_v1.list_namespaced_pod.return_value = MagicMock(items=[mock_pod])

        result = k8s_container_client._resolve_pod_name("test-uid")

        assert result == "test-pod"

    def test_resolve_pod_name_api_exception_non_404(self, k8s_container_client):
        """Test resolving pod name when API exception is non-404"""
        k8s_container_client.core_v1.read_namespaced_pod.side_effect = ApiException(status=500)

        result = k8s_container_client._resolve_pod_name("test-pod")

        assert result is None

    def test_resolve_pod_name_list_exception(self, k8s_container_client):
        """Test resolving pod name when list API fails"""
        k8s_container_client.core_v1.read_namespaced_pod.side_effect = ApiException(status=404)
        k8s_container_client.core_v1.list_namespaced_pod.side_effect = Exception("Unexpected error")

        result = k8s_container_client._resolve_pod_name("test-uid")

        assert result is None


# ---------------------------------------------------------------------------
# Test get_container_logs
# ---------------------------------------------------------------------------


class TestGetContainerLogs:
    """Test get_container_logs method"""

    def test_get_container_logs_success(self, k8s_container_client):
        """Test getting container logs successfully"""
        k8s_container_client.core_v1.read_namespaced_pod.return_value = MagicMock()
        k8s_container_client.core_v1.read_namespaced_pod_log.return_value = "Log line 1\nLog line 2"

        logs = k8s_container_client.get_container_logs("test-pod", tail=100)

        assert logs == "Log line 1\nLog line 2"
        k8s_container_client.core_v1.read_namespaced_pod_log.assert_called_once_with(
            name="test-pod",
            namespace="test-namespace",
            tail_lines=100,
            container="mcp-server",
        )

    def test_get_container_logs_not_found(self, k8s_container_client):
        """Test getting logs when pod not found"""
        k8s_container_client.core_v1.read_namespaced_pod.side_effect = ApiException(status=404)

        logs = k8s_container_client.get_container_logs("non-existent-pod")

        assert logs == ""

    def test_get_container_logs_404_exception(self, k8s_container_client):
        """Test getting logs when 404 exception occurs"""
        k8s_container_client.core_v1.read_namespaced_pod.return_value = MagicMock()
        k8s_container_client.core_v1.read_namespaced_pod_log.side_effect = ApiException(status=404)

        logs = k8s_container_client.get_container_logs("test-pod")

        assert logs == ""

    def test_get_container_logs_api_exception_non_404(self, k8s_container_client):
        """Test getting logs when API exception is non-404"""
        k8s_container_client.core_v1.read_namespaced_pod.return_value = MagicMock()
        k8s_container_client.core_v1.read_namespaced_pod_log.side_effect = ApiException(status=500)

        logs = k8s_container_client.get_container_logs("test-pod")

        assert "Error retrieving logs" in logs

    def test_get_container_logs_generic_exception(self, k8s_container_client):
        """Test getting logs when generic exception occurs"""
        k8s_container_client.core_v1.read_namespaced_pod.return_value = MagicMock()
        k8s_container_client.core_v1.read_namespaced_pod_log.side_effect = Exception("Unexpected error")

        logs = k8s_container_client.get_container_logs("test-pod")

        assert "Error retrieving logs" in logs


# ---------------------------------------------------------------------------
# Test get_container_status
# ---------------------------------------------------------------------------


class TestGetContainerStatus:
    """Test get_container_status method"""

    def test_get_container_status_not_found_by_name(self, k8s_container_client):
        """Test getting container status when pod not found by name but found by UID"""
        mock_pod = MagicMock()
        mock_pod.metadata = MagicMock()
        mock_pod.metadata.uid = "test-pod-uid-12345"
        mock_pod.metadata.name = "mcp-test-service-tenant12-user1234"
        mock_pod.metadata.labels = {"app": "nexent-mcp"}
        mock_pod.metadata.creation_timestamp = MagicMock()
        mock_pod.metadata.creation_timestamp.isoformat.return_value = "2024-01-01T00:00:00Z"
        mock_pod.status = MagicMock()
        mock_pod.status.phase = "Running"
        mock_pod.spec = MagicMock()
        container = MagicMock()
        container.ports = [MagicMock(container_port=5020)]
        container.image = "node:22-alpine"
        container.env = [MagicMock(name="PORT", value="5020")]
        mock_pod.spec.containers = [container]

        # First call (read by name "test-uid") returns 404
        # Second call (read by name from found pod) returns mock_pod
        k8s_container_client.core_v1.read_namespaced_pod.side_effect = [
            ApiException(status=404),
            mock_pod,  # This is returned when searching by the found pod name
        ]
        # When searching by UID in list, return mock_pod with matching UID
        k8s_container_client.core_v1.list_namespaced_pod.return_value = MagicMock(items=[mock_pod])

        # Use the UID as container_id to match mock_pod.metadata.uid
        result = k8s_container_client.get_container_status("test-pod-uid-12345")

        assert result is not None
        assert result["container_id"] == "test-pod-uid-12345"

    def test_get_container_status_not_found_at_all(self, k8s_container_client):
        """Test getting container status when pod not found at all"""
        k8s_container_client.core_v1.read_namespaced_pod.side_effect = ApiException(status=404)
        k8s_container_client.core_v1.list_namespaced_pod.return_value = MagicMock(items=[])

        result = k8s_container_client.get_container_status("non-existent")

        assert result is None

    def test_get_container_status_api_exception_non_404(self, k8s_container_client):
        """Test getting container status when API exception is non-404"""
        k8s_container_client.core_v1.read_namespaced_pod.side_effect = ApiException(status=500)

        result = k8s_container_client.get_container_status("test-pod")

        assert result is None

    def test_get_container_status_generic_exception(self, k8s_container_client):
        """Test getting container status when generic exception occurs"""
        k8s_container_client.core_v1.read_namespaced_pod.side_effect = Exception("Unexpected error")

        result = k8s_container_client.get_container_status("test-pod")

        assert result is None

    def test_get_container_status_port_from_env(self, k8s_container_client):
        """Test getting container status when port is from env var"""
        mock_pod = MagicMock()
        mock_pod.metadata = MagicMock()
        mock_pod.metadata.uid = "test-pod-uid"
        mock_pod.metadata.name = "test-pod"
        mock_pod.metadata.creation_timestamp = MagicMock()
        mock_pod.metadata.creation_timestamp.isoformat.return_value = "2024-01-01T00:00:00Z"
        mock_pod.status = MagicMock()
        mock_pod.status.phase = "Running"
        mock_pod.spec = MagicMock()
        container = MagicMock()
        container.ports = [MagicMock(container_port=5020)]
        container.image = "node:22-alpine"
        # Use spec to ensure proper attribute behavior
        port_env = MagicMock(spec=['name', 'value'])
        port_env.name = "PORT"
        port_env.value = "5020"
        container.env = [port_env]
        mock_pod.spec.containers = [container]

        k8s_container_client.core_v1.read_namespaced_pod.return_value = mock_pod

        result = k8s_container_client.get_container_status("test-pod")

        assert result is not None
        assert result["host_port"] == "5020"
