# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""
MCP Container Service - Wrapper around SDK container management

This module provides a compatibility layer for the existing MCPContainerManager
interface while using the standardized SDK container management module.
"""

import asyncio
import hashlib
import json
import logging
from threading import Lock
from typing import Dict, List, Optional, AsyncGenerator

from contracts.constants.environment import (
    IS_DEPLOYED_BY_KUBERNETES,
    KUBERNETES_NAMESPACE,
    NEXENT_MCP_KUBERNETES_PRELOADED_IMAGES,
)
from contracts.errors.exceptions import MCPConnectionError, MCPContainerError, McpValidationError
from nexent.container import (
    DockerContainerConfig,
    KubernetesContainerConfig,
    create_container_client_from_config,
    ContainerError,
    ContainerConnectionError,
)
from nexent.core.concurrency import ManagedTaskSpec, ManagedThreadSpec
from management.thread_management import config_thread_manager

logger = logging.getLogger("mcp_container_service")


def _resolve_kubernetes_mcp_image(tar_file_path: str) -> str:
    """Resolve an uploaded archive to an image approved by the cluster administrator."""
    config_name = "NEXENT_MCP_KUBERNETES_PRELOADED_IMAGES"
    try:
        approved_images = json.loads(NEXENT_MCP_KUBERNETES_PRELOADED_IMAGES)
    except json.JSONDecodeError as exc:
        raise McpValidationError(f"{config_name} must be a JSON object mapping archive hashes to images") from exc
    if not isinstance(approved_images, dict):
        raise McpValidationError(f"{config_name} must be a JSON object mapping archive hashes to images")
    if not approved_images:
        raise McpValidationError(
            f"Kubernetes MCP image upload requires an administrator to configure {config_name}"
        )

    with open(tar_file_path, "rb") as archive:
        archive_hash = hashlib.file_digest(archive, "sha256").hexdigest()

    image = approved_images.get(archive_hash)
    if not isinstance(image, str) or not image.strip():
        raise McpValidationError(
            f"The uploaded archive is not approved for Kubernetes MCP deployment. Ask an administrator to check "
            f"{config_name} and upload the exact archive they approved."
        )
    return image.strip()


class MCPContainerManager:
    """
    Manage MCP service containers using SDK container management

    This class maintains backward compatibility with the existing interface
    while delegating to the SDK's standardized container management module.
    """

    def __init__(self, docker_socket_path: Optional[str] = None, thread_manager=None):
        """
        Initialize container manager using SDK

        Args:
            docker_socket_path: Path to Docker socket. If None, uses platform default.
                For container access, mount docker socket: -v /var/run/docker.sock:/var/run/docker.sock
                Only used when running in Docker mode.
        """
        self.thread_manager = thread_manager or config_thread_manager
        if getattr(getattr(self.thread_manager, "state", None), "value", None) == "created":
            self.thread_manager.start()
        try:
            if IS_DEPLOYED_BY_KUBERNETES:
                logger.info("Initializing Kubernetes container client")
                config = KubernetesContainerConfig(
                    namespace=KUBERNETES_NAMESPACE,
                    in_cluster=True,
                )
            else:
                logger.info("Initializing Docker container client")
                config = DockerContainerConfig(
                    docker_socket_path=docker_socket_path
                )
            self.client = create_container_client_from_config(config)
            logger.info(
                f"MCPContainerManager initialized using SDK container module (type: {'kubernetes' if IS_DEPLOYED_BY_KUBERNETES else 'docker'})")
        except ContainerError as e:
            logger.error(f"Failed to initialize container manager: {e}")
            raise MCPContainerError(f"Cannot connect to container runtime: {e}")

    async def load_image_from_tar_file(self, tar_file_path: str) -> str:
        """
        Resolve an approved Kubernetes image or load the archive into Docker.

        Args:
            tar_file_path: Path to the tar file containing the Docker image

        Returns:
            Image reference to start

        Raises:
            MCPContainerError: If Docker image loading fails
            McpValidationError: If the archive is unavailable for Kubernetes deployment
        """
        if IS_DEPLOYED_BY_KUBERNETES:
            return await self.thread_manager.run(
                "control-io",
                ManagedTaskSpec(task_name="resolve-kubernetes-mcp-image", owner="config"),
                _resolve_kubernetes_mcp_image,
                tar_file_path,
            )

        try:
            # Load image from tar file
            with open(tar_file_path, 'rb') as tar_file:
                images = self.client.client.images.load(tar_file.read())

            if not images:
                raise MCPContainerError("No images found in tar file")

            # Get the first loaded image
            loaded_image = images[0]
            image_name = loaded_image.tags[0] if loaded_image.tags else str(
                loaded_image.id)

        except Exception as e:
            logger.error(f"Failed to load image from tar file: {e}")
            raise MCPContainerError(f"Failed to load image from tar file: {e}")
        logger.info(f"Successfully loaded image: {image_name}")
        return image_name

    async def start_mcp_container(
        self,
        service_name: str,
        tenant_id: str,
        user_id: str,
        env_vars: Optional[Dict[str, str]] = None,
        host_port: Optional[int] = None,
        image: Optional[str] = None,
        full_command: Optional[List[str]] = None,
        wait_for_ready: bool = True,
    ) -> Dict[str, str]:
        """
        Start MCP container and return access URL

        Args:
            service_name: Name of the MCP service
            tenant_id: Tenant ID for isolation
            user_id: User ID for isolation
            env_vars: Optional environment variables (may contain authorization_token)

        Returns:
            Dictionary with container_id, mcp_url, host_port, and status

        Raises:
            MCPContainerError: If container startup fails
        """
        try:
            start_kwargs = {
                "service_name": service_name,
                "tenant_id": tenant_id,
                "user_id": user_id,
                "full_command": full_command,
                "env_vars": env_vars,
                "host_port": host_port,
                "image": image,
            }
            # The SDK defaults to waiting for readiness. Omit the default
            # keyword to preserve compatibility with older client adapters.
            if not wait_for_ready:
                start_kwargs["wait_for_ready"] = False

            result = await self.client.start_container(
                **start_kwargs,
            )
            # Map SDK response to existing interface (mcp_url instead of service_url)
            return {
                "container_id": result["container_id"],
                # Map service_url to mcp_url for compatibility
                "mcp_url": result["service_url"],
                "host_port": result["host_port"],
                "status": result["status"],
                "container_name": result.get("container_name"),
            }
        except ContainerError as e:
            logger.error(f"Failed to start MCP container: {e}")
            raise MCPContainerError(f"Container startup failed: {e}")
        except ContainerConnectionError as e:
            logger.error(f"MCP connection error: {e}")
            raise MCPConnectionError(f"MCP connection failed: {e}")

    async def start_mcp_container_from_tar(
        self,
        tar_file_path: str,
        service_name: str,
        tenant_id: str,
        user_id: str,
        env_vars: Optional[Dict[str, str]] = None,
        host_port: Optional[int] = None,
        full_command: Optional[List[str]] = None,
        wait_for_ready: bool = True,
    ) -> Dict[str, str]:
        """
        Load image from tar file and start MCP container

        Args:
            tar_file_path: Path to the tar file containing the Docker image
            service_name: Name of the MCP service
            tenant_id: Tenant ID for isolation
            user_id: User ID for isolation
            env_vars: Optional environment variables (may contain authorization_token)
            host_port: Optional host port to bind
            full_command: Optional command to run in container

        Returns:
            Dictionary with container_id, mcp_url, host_port, and status

        Raises:
            MCPContainerError: If container startup fails
        """
        try:
            image_name = await self.load_image_from_tar_file(tar_file_path)

            # Keep the default readiness behavior implicit for older adapters.
            start_kwargs = {
                "service_name": service_name,
                "tenant_id": tenant_id,
                "user_id": user_id,
                "env_vars": env_vars,
                "host_port": host_port,
                "image": image_name,
                "full_command": full_command,
            }
            if not wait_for_ready:
                start_kwargs["wait_for_ready"] = False

            return await self.start_mcp_container(
                **start_kwargs,
            )

        except McpValidationError:
            raise
        except Exception as e:
            logger.error(f"Failed to start MCP container from tar file: {e}")
            raise MCPContainerError(
                f"Failed to start container from tar file: {e}")

    async def stop_mcp_container(self, container_id: str) -> bool:
        """
        Stop and remove MCP container

        Args:
            container_id: Container ID or name

        Returns:
            True if container was stopped and removed successfully

        Raises:
            MCPContainerError: If container stop or removal fails
        """
        try:
            # First stop the container
            stop_result = await self.client.stop_container(container_id)
            if not stop_result:
                return False

            # Then remove the container
            remove_result = await self.client.remove_container(container_id)
            return remove_result
        except ContainerError as e:
            logger.error(f"Failed to stop or remove container: {e}")
            raise MCPContainerError(f"Failed to stop container: {e}")

    def list_mcp_containers(self, tenant_id: Optional[str] = None) -> List[Dict[str, any]]:
        """
        List all MCP containers, optionally filtered by tenant

        Args:
            tenant_id: Optional tenant ID to filter containers

        Returns:
            List of container information dictionaries
        """
        try:
            containers = self.client.list_containers(tenant_id=tenant_id)
            # Map SDK response to existing interface (mcp_url instead of service_url)
            result = []
            for container in containers:
                result.append(
                    {
                        "container_id": container["container_id"],
                        "name": container["name"],
                        "status": container["status"],
                        "mcp_url": container.get(
                            "service_url"
                        ),  # Map service_url to mcp_url for compatibility
                        "host_port": container.get("host_port"),
                    }
                )
            return result
        except Exception as e:
            logger.error(f"Failed to list MCP containers: {e}")
            return []

    def get_container_logs(self, container_id: str, tail: int = 100) -> str:
        """
        Get container logs

        Args:
            container_id: Container ID or name
            tail: Number of log lines to retrieve

        Returns:
            Container logs as string
        """
        try:
            return self.client.get_container_logs(container_id, tail=tail)
        except Exception as e:
            logger.error(f"Failed to get container logs: {e}")
            return f"Error retrieving logs: {e}"

    async def stream_container_logs(
        self, container_id: str, tail: int = 100, follow: bool = True
    ) -> AsyncGenerator[str, None]:
        """
        Stream container logs in real-time

        Args:
            container_id: Container ID or name
            tail: Number of log lines to retrieve initially
            follow: Whether to follow logs (stream new logs as they appear)

        Yields:
            Log lines as strings
        """
        stream_holder = {}
        stream_lock = Lock()

        def _close_stream():
            # The producer and cancellation callback may both try to release the stream.
            with stream_lock:
                stream = stream_holder.pop("stream", None)
            close = getattr(stream, "close", None)
            if callable(close):
                try:
                    close()
                except Exception as error:
                    logger.warning("Failed to close container log stream: %s", type(error).__name__)

        try:
            if IS_DEPLOYED_BY_KUBERNETES:
                # Kubernetes mode: use SDK's read_namespaced_pod_log with follow
                namespace = KUBERNETES_NAMESPACE
                # Resolve container_id (UID) to actual Pod name
                pod_name = self.client._resolve_pod_name(container_id)
                if not pod_name:
                    logger.warning(f"Pod {container_id} not found")
                    return

                # First, get initial logs
                initial_logs = self.client.get_container_logs(container_id, tail=tail)
                if initial_logs:
                    for line in initial_logs.splitlines():
                        if line.strip():
                            yield line

                if follow:
                    # Use Kubernetes log API with follow=True in background thread
                    # (same pattern as Docker)
                    loop = asyncio.get_event_loop()
                    log_queue = asyncio.Queue()

                    def _stream_logs_sync(cancel_event):
                        """Run blocking Kubernetes log stream in thread"""
                        try:
                            # Kubernetes log API with follow=True returns a generator
                            log_stream = self.client.core_v1.read_namespaced_pod_log(
                                name=pod_name,
                                namespace=namespace,
                                container="mcp-server",
                                follow=True,
                                timestamps=False,
                                _preload_content=False,
                                tail_lines=0,  # Only new logs after initial batch
                            )
                            with stream_lock:
                                stream_holder["stream"] = log_stream
                            # Cancellation may have run its close hook while opening the stream.
                            if cancel_event.is_set():
                                return
                            for log_line in log_stream:
                                if cancel_event.is_set():
                                    break
                                # Kubernetes API returns bytes, decode to string
                                if isinstance(log_line, bytes):
                                    log_line = log_line.decode("utf-8", errors="replace")
                                # Strip trailing newline (Kubernetes API adds \n per line)
                                if log_line.strip():
                                    asyncio.run_coroutine_threadsafe(
                                        log_queue.put(log_line.rstrip("\n")), loop
                                    )
                        except Exception as e:
                            if not cancel_event.is_set():
                                logger.error(f"Error in Kubernetes log stream thread: {e}")
                        finally:
                            _close_stream()
                            asyncio.run_coroutine_threadsafe(
                                log_queue.put(None), loop
                            )

                    execution = self.thread_manager.register_service(
                        ManagedThreadSpec(
                            task_name="kubernetes-mcp-log-stream",
                            owner="config",
                            lane="background-service",
                            close_hook=_close_stream,
                        ),
                        _stream_logs_sync,
                    )
                    self.thread_manager.start_service(execution.execution_id)

                    # Process log lines from queue
                    try:
                        while True:
                            log_line = await log_queue.get()
                            if log_line is None:  # End of stream signal
                                break
                            if log_line.strip():
                                yield log_line
                    finally:
                        self.thread_manager.cancel(
                            execution.execution_id,
                            reason="Kubernetes log consumer closed",
                            wait_timeout=5,
                        )
            else:
                # Docker mode: use native Docker API for streaming
                container = self.client.client.containers.get(container_id)
                loop = asyncio.get_running_loop()

                # First, get initial logs in a thread pool to avoid blocking
                initial_logs = await self.thread_manager.run(
                    "control-io",
                    ManagedTaskSpec(
                        task_name="docker-mcp-initial-logs",
                        owner="config",
                    ),
                    lambda: container.logs(
                        tail=tail, stdout=True, stderr=True, timestamps=False
                    )
                )
                if initial_logs:
                    decoded = initial_logs.decode("utf-8", errors="replace")
                    for line in decoded.splitlines():
                        if line.strip():  # Only yield non-empty lines
                            yield line

                # Then, if follow is True, stream new logs
                if follow:
                    # Create a queue to pass log chunks from thread to async generator
                    log_queue = asyncio.Queue()

                    def _stream_logs_sync(cancel_event):
                        """Run blocking log stream in thread"""
                        try:
                            log_stream = container.logs(
                                stdout=True,
                                stderr=True,
                                follow=True,
                                stream=True,
                                timestamps=False,
                                tail=0,  # Only new logs
                            )
                            with stream_lock:
                                stream_holder["stream"] = log_stream
                            # Cancellation may have run its close hook while opening the stream.
                            if cancel_event.is_set():
                                return
                            for log_chunk in log_stream:
                                if cancel_event.is_set():
                                    break
                                # Put chunks in queue (will be processed in async context)
                                asyncio.run_coroutine_threadsafe(
                                    log_queue.put(log_chunk), loop
                                )
                        except Exception as e:
                            if not cancel_event.is_set():
                                logger.error(f"Error in log stream thread: {e}")
                        finally:
                            _close_stream()
                            asyncio.run_coroutine_threadsafe(
                                log_queue.put(None), loop
                            )

                    execution = self.thread_manager.register_service(
                        ManagedThreadSpec(
                            task_name="docker-mcp-log-stream",
                            owner="config",
                            lane="background-service",
                            close_hook=_close_stream,
                        ),
                        _stream_logs_sync,
                    )
                    self.thread_manager.start_service(execution.execution_id)

                    # Process log chunks from queue
                    try:
                        while True:
                            log_chunk = await log_queue.get()
                            if log_chunk is None:  # End of stream signal
                                break
                            decoded = log_chunk.decode("utf-8", errors="replace")
                            # Split by newlines and yield each line
                            for line in decoded.splitlines():
                                if line.strip():  # Only yield non-empty lines
                                    yield line
                    finally:
                        self.thread_manager.cancel(
                            execution.execution_id,
                            reason="Docker log consumer closed",
                            wait_timeout=5,
                        )
        except Exception as e:
            logger.error(f"Failed to stream container logs: {e}")
            yield f"Error retrieving logs: {e}"
