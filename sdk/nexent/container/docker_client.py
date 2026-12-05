# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Docker container client implementation
"""

import asyncio
import logging
import socket
import uuid
from pathlib import Path
from typing import Dict, List, Optional, Any

import docker
from docker.errors import APIError, DockerException, NotFound

from nexent.utils.docker_logging import bounded_docker_log_config

from .container_client_base import ContainerClient, ContainerConfig
from .docker_config import DockerContainerConfig

Client = None
StreamableHttpTransport = None
SSETransport = None


def _ensure_fastmcp_imports() -> tuple[type, type, type]:
    global Client, StreamableHttpTransport, SSETransport

    if Client is None:
        from fastmcp import Client as FastMCPClient

        Client = FastMCPClient

    if StreamableHttpTransport is None or SSETransport is None:
        from fastmcp.client.transports import (
            StreamableHttpTransport as FastMCPStreamableHttpTransport,
            SSETransport as FastMCPSSETransport,
        )

        StreamableHttpTransport = FastMCPStreamableHttpTransport
        SSETransport = FastMCPSSETransport

    return Client, StreamableHttpTransport, SSETransport

logger = logging.getLogger("nexent.container.docker")


class ContainerError(Exception):
    """Raised when container operation fails"""

    pass


class ContainerConnectionError(Exception):
    """Raised when container connection fails"""

    pass


class DockerContainerClient(ContainerClient):
    """Docker container client implementation"""

    DEFAULT_NETWORK_NAME = "nexent_network"

    def __init__(self, config: DockerContainerConfig):
        """
        Initialize Docker client

        Args:
            config: Docker container configuration

        Raises:
            ContainerError: If Docker connection fails
        """
        config.validate()
        base_url = config.base_url

        try:
            self.client = docker.DockerClient(base_url=base_url)
            # Test connection
            self.client.ping()
            logger.info(
                f"Docker client initialized successfully with base_url={base_url}")
        except DockerException as e:
            logger.error(f"Failed to connect to Docker socket: {e}")
            raise ContainerError(f"Cannot connect to Docker: {e}")
        except Exception as e:
            logger.error(f"Failed to initialize Docker client: {e}")
            raise ContainerError(f"Cannot connect to Docker: {e}")

    @staticmethod
    def _is_running_in_docker() -> bool:
        """
        Check if the current process is running inside a Docker container

        Returns:
            True if running in Docker container, False otherwise
        """
        # Check for /.dockerenv file (most reliable indicator)
        if Path("/.dockerenv").exists():
            return True

        # Check /proc/self/cgroup for Docker (Linux only)
        try:
            cgroup_path = Path("/proc/self/cgroup")
            if cgroup_path.exists():
                content = cgroup_path.read_text()
                if "docker" in content or "containerd" in content:
                    return True
        except Exception:
            pass

        return False

    @staticmethod
    def _get_service_host(service_name: str) -> str:
        """
        Get the appropriate host for service URLs based on running environment

        Returns:
            Service name if running in Docker container (container-to-container DNS),
            'localhost' if running in local development environment
        """
        if DockerContainerClient._is_running_in_docker():
            return service_name
        return "localhost"

    def _ensure_network(self, network_name: str) -> None:
        """Ensure the Docker network exists (create it if missing)."""
        try:
            self.client.networks.get(network_name)
        except NotFound:
            try:
                self.client.networks.create(network_name)
                logger.info(f"Created Docker network: {network_name}")
            except APIError as e:
                # Handle race where another process created it.
                try:
                    self.client.networks.get(network_name)
                except Exception as inner:
                    raise ContainerError(
                        f"Failed to create or get Docker network '{network_name}': {e}"
                    ) from inner
        except APIError as e:
            raise ContainerError(
                f"Failed to get Docker network '{network_name}': {e}")

    @staticmethod
    def _get_container_service_port(container: Any) -> Optional[str]:
        """
        Get the service port for a container.

        - In Docker-to-Docker mode (no published ports required), prefer PORT from env.
        - Otherwise fall back to published host port if available.
        """
        try:
            # Prefer PORT from environment if present.
            env_list = container.attrs.get("Config", {}).get("Env", []) or []
            for item in env_list:
                if isinstance(item, str) and item.startswith("PORT="):
                    return item.split("=", 1)[1]
        except Exception:
            pass

        # Fall back to published host port mapping
        try:
            ports = container.attrs.get(
                "NetworkSettings", {}).get("Ports", {}) or {}
            for _, host_mappings in ports.items():
                if host_mappings and len(host_mappings) > 0:
                    host_port = host_mappings[0].get("HostPort")
                    if host_port:
                        return str(host_port)
        except Exception:
            pass

        return None

    def _detect_container_port(self, image_name: str, default_port: int) -> int:
        """Detect the container-internal port the MCP server listens on.

        Uploaded MCP images often hardcode a listening port in their
        CMD/ENTRYPOINT (e.g. ``--port 3033``) which differs from the host port
        we publish. Detecting it lets us map host:<host_port> ->
        container:<container_port>.

        Args:
            image_name: Docker image name/tag
            default_port: Fallback port when nothing can be detected

        Returns:
            The container-internal port the MCP server is expected to listen on
        """
        try:
            image_obj = self.client.images.get(image_name)
            config = image_obj.attrs.get("Config", {}) or {}
            cmd_parts = [
                *(config.get("Entrypoint") or []),
                *(config.get("Cmd") or []),
            ]
            for i, part in enumerate(cmd_parts):
                if part in ("--port", "-p"):
                    if i + 1 < len(cmd_parts):
                        try:
                            return int(cmd_parts[i + 1])
                        except (TypeError, ValueError):
                            pass
                elif isinstance(part, str) and part.startswith("--port="):
                    try:
                        return int(part.split("=", 1)[1])
                    except (TypeError, ValueError):
                        pass
            for env_item in config.get("Env") or []:
                if isinstance(env_item, str) and env_item.startswith("PORT="):
                    try:
                        return int(env_item.split("=", 1)[1])
                    except (TypeError, ValueError):
                        pass
        except Exception as e:
            logger.warning(
                f"Failed to detect container port for {image_name}: {e}")
        return default_port

    def find_free_port(self, start_port: int = 5020, max_attempts: int = 100) -> int:
        """
        Find an available port on host

        Args:
            start_port: Starting port number to check
            max_attempts: Maximum number of ports to check

        Returns:
            Available port number

        Raises:
            ContainerError: If no available port found
        """
        for i in range(max_attempts):
            port = start_port + i
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.settimeout(1)
                result = s.connect_ex(("localhost", port))
                if result != 0:
                    logger.debug(f"Found free port: {port}")
                    return port
        raise ContainerError(
            f"No available port found in range {start_port}-{start_port + max_attempts}"
        )

    def _generate_container_name(self, service_name: str, tenant_id: str, user_id: str) -> str:
        """Generate unique container name with service, tenant, and user segments."""
        # Sanitize service name for container name (only alphanumeric and hyphens)
        safe_name = "".join(c if c.isalnum() or c ==
                            "-" else "-" for c in service_name)
        tenant_part = (tenant_id or "")[:8]
        user_part = (user_id or "")[:8]
        uuid_part = uuid.uuid4().hex[:8]
        return f"mcp-{safe_name}-{tenant_part}-{user_part}-{uuid_part}"

    async def start_container(
        self,
        service_name: str,
        tenant_id: str,
        user_id: str,
        full_command: Optional[List[str]] = None,
        env_vars: Optional[Dict[str, str]] = None,
        host_port: Optional[int] = None,
        image: Optional[str] = None,
        wait_for_ready: bool = True,
    ) -> Dict[str, Any]:
        """
        Start container and return access URL

        Args:
            service_name: Name of the service
            tenant_id: Tenant ID for isolation
            user_id: User ID for isolation
            full_command: Optional complete command list to run inside container (must start an HTTP endpoint).
                         If None, uses the image's default CMD/ENTRYPOINT.
            env_vars: Optional environment variables
            wait_for_ready: Whether to wait for the MCP endpoint health check
                before returning the created container.

        Returns:
            Dictionary with container_id, service_url, host_port, and status

        Raises:
            ContainerError: If container startup fails
        """
        container_name = self._generate_container_name(
            service_name, tenant_id, user_id)
        self._ensure_network(self.DEFAULT_NETWORK_NAME)

        # Check if container already exists
        try:
            existing = self.client.containers.get(container_name)
            if existing.status == "running":
                if DockerContainerClient._is_running_in_docker():
                    service_port = self._get_container_service_port(existing) or (
                        str(host_port) if host_port is not None else None
                    )
                else:
                    # Local mode: prefer published host port mapping over internal PORT env.
                    service_port = None
                    ports = existing.attrs.get(
                        "NetworkSettings", {}).get("Ports", {}) or {}
                    for _, host_mappings in ports.items():
                        if host_mappings and len(host_mappings) > 0:
                            mapped = host_mappings[0].get("HostPort")
                            if mapped:
                                service_port = str(mapped)
                                break
                    if service_port is None and host_port is not None:
                        service_port = str(host_port)
                if service_port:
                    host = self._get_service_host(container_name)
                    service_url = f"http://{host}:{service_port}/mcp"
                    logger.info(
                        f"Using existing container {container_name} on port {service_port}"
                    )
                    return {
                        "container_id": existing.id,
                        "service_url": service_url,
                        "host_port": service_port,
                        "status": "existing",
                        "container_name": container_name,
                    }
            # Remove existing stopped container
            logger.info(
                f"Removing existing stopped container {container_name}")
            existing.remove(force=True)
        except NotFound:
            pass
        except Exception as e:
            logger.warning(f"Error checking existing container: {e}")

        # Find free port
        if host_port is None:
            if DockerContainerClient._is_running_in_docker():
                # Inside Docker we do not need to publish host ports; use a stable default.
                host_port = 5020
            else:
                try:
                    host_port = self.find_free_port()
                except ContainerError as e:
                    logger.error(f"Failed to find free port: {e}")
                    raise

        # Extract authorization_token from env_vars if present (for health check)
        authorization_token = None
        if env_vars:
            authorization_token = env_vars.get("authorization_token")

        # Determine image name
        command0 = full_command[0] if full_command else ""
        if image is not None:
            image_name = image
        elif command0 in ["npx", "node", "npm"]:
            image_name = "node:22-alpine"
        else:
            image_name = "alpine:latest"

        # The container-internal port the MCP server listens on may differ from
        # the host port (e.g. an uploaded image hardcoding --port 3033). Detect
        # it so host:<host_port> maps to container:<container_port> and the
        # health check / PORT env target the port the server actually binds.
        container_port = self._detect_container_port(image_name, host_port)

        # Prepare environment variables. PORT must equal the container-internal
        # port (not the host port) so servers that read PORT env listen on the
        # same port the health check connects to.
        container_env = {
            "PORT": str(container_port),
            "TRANSPORT": "streamable-http",
            "NODE_ENV": "production",
        }
        if env_vars:
            container_env.update(env_vars)
        full_command_to_run = full_command

        container_config = {
            "image": image_name,
            "name": container_name,
            "environment": container_env,
            "network": self.DEFAULT_NETWORK_NAME,
            "restart_policy": {"Name": "unless-stopped"},
            "log_config": bounded_docker_log_config(),
            "detach": True,
            "remove": False,
            "stdin_open": True,  # Keep stdin open for stdio-based services
            "tty": False,
        }

        # Only set command if full_command is provided
        if full_command_to_run:
            container_config["command"] = full_command_to_run

        # Only publish ports when running locally; inside Docker network DNS is used.
        if not DockerContainerClient._is_running_in_docker():
            container_config["ports"] = {f"{container_port}/tcp": host_port}

        # Tracked so a later failure can still remove it (_cleanup_failed_container).
        container = None
        try:
            if full_command_to_run:
                logger.info(
                    f"Starting container {container_name} with command: {full_command_to_run}")
            else:
                logger.info(
                    f"Starting container {container_name} with default image CMD/ENTRYPOINT")
            container = self.client.containers.run(**container_config)

            host = self._get_service_host(container_name)
            # Use the detected internal port so the URL points at the port the
            # MCP server actually listens on (e.g. --port 3033 in the image),
            # not the random host_port that nothing is bound to in Docker mode.
            service_url = f"http://{host}:{container_port}/mcp"
            if wait_for_ready:
                # Wait a bit for container to start before probing the endpoint.
                await asyncio.sleep(2)
                try:
                    await self._wait_for_service_ready(
                        service_url,
                        max_retries=30,
                        authorization_token=authorization_token,
                    )
                except ContainerConnectionError:
                    # If health check fails, log but don't fail immediately
                    logger.warning(
                        f"Service health check failed for {service_url}, but container is running"
                    )
                    # Check if container is still running
                    try:
                        container.reload()
                        if container.status != "running":
                            raise ContainerError(
                                f"Container {container_name} stopped unexpectedly")
                    except NotFound:
                        raise ContainerError(
                            f"Container {container_name} not found after start")

            logger.info(
                f"Container {container_name} started successfully on port {host_port}")
            return {
                "container_id": container.id,
                "service_url": service_url,
                "host_port": str(host_port),
                "status": "started",
                "container_name": container_name,
            }
        except APIError as e:
            logger.error(f"Docker API error starting container: {e}")
            self._cleanup_failed_container(container, container_name)
            raise ContainerError(f"Container startup failed: {e}")
        except Exception as e:
            logger.error(f"Failed to start container: {e}")
            self._cleanup_failed_container(container, container_name)
            raise ContainerError(f"Container startup failed: {e}")

    def _cleanup_failed_container(self, container, container_name: str) -> None:
        """
        Best-effort removal of a container created by a start_container
        attempt that failed after creation. Without this, a container that
        was created and started (restart_policy unless-stopped) but then
        failed its readiness check is never removed on any of the raise
        paths above, so it keeps occupying the name and auto-restarting.

        Args:
            container: The docker SDK container handle, or None if
                containers.run() itself never succeeded (nothing to clean up).
            container_name: Used for logging only.
        """
        if container is None:
            return
        try:
            container.remove(force=True)
        except NotFound:
            pass
        except Exception as cleanup_error:
            logger.warning(
                f"Failed to clean up container {container_name} after a failed start: {cleanup_error}"
            )

    async def _wait_for_service_ready(
        self, url: str, max_retries: int = 30, retry_delay: int = 5, authorization_token: Optional[str] = None
    ):
        """
        Wait for service to be ready by checking connection

        Args:
            url: Service URL
            max_retries: Maximum number of retry attempts
            retry_delay: Delay between retries in seconds
            authorization_token: Optional authorization token for MCP server

        Raises:
            ContainerConnectionError: If service is not ready after max retries
        """
        client_cls, streamable_http_transport_cls, sse_transport_cls = _ensure_fastmcp_imports()

        for i in range(max_retries):
            try:
                # Select transport based on URL ending and set headers
                url_stripped = url.strip()
                headers = {"Authorization": authorization_token} if authorization_token else {}

                if url_stripped.endswith("/sse"):
                    transport = sse_transport_cls(
                        url=url_stripped,
                        headers=headers
                    )
                elif url_stripped.endswith("/mcp"):
                    transport = streamable_http_transport_cls(
                        url=url_stripped,
                        headers=headers
                    )
                else:
                    # Default to StreamableHttpTransport for unrecognized formats
                    transport = streamable_http_transport_cls(
                        url=url_stripped,
                        headers=headers
                    )

                client = client_cls(transport=transport)
                async with client:
                    if client.is_connected():
                        logger.info(f"Service ready at {url}")
                        return
                    # If not connected, treat as failure
                    if i < max_retries - 1:
                        logger.debug(
                            f"Service not ready yet (attempt {i+1}/{max_retries}): not connected")
                        await asyncio.sleep(retry_delay)
                    else:
                        logger.error(
                            f"Service not ready after {max_retries} attempts: not connected")
                        raise ContainerConnectionError(
                            f"Service not ready after {max_retries * retry_delay} seconds: not connected"
                        )
            except BaseException as e:
                if i < max_retries - 1:
                    logger.debug(
                        f"Service not ready yet (attempt {i+1}/{max_retries}): {e}")
                    await asyncio.sleep(retry_delay)
                else:
                    logger.error(
                        f"Service not ready after {max_retries} attempts: {e}", exc_info=True
                    )
                    raise ContainerConnectionError(
                        f"Service not ready after {max_retries * retry_delay} seconds: {e}"
                    )

    async def stop_container(self, container_id: str) -> bool:
        """
        Stop container

        Args:
            container_id: Container ID or name

        Returns:
            True if container was stopped successfully, False if not found

        Raises:
            ContainerError: If container stop fails
        """
        try:
            container = self.client.containers.get(container_id)
            logger.info(
                f"Stopping container {container.name} ({container.id})")
            container.stop(timeout=10)
            logger.info(f"Container {container.name} stopped")
            return True
        except NotFound:
            logger.warning(f"Container {container_id} not found")
            return False
        except APIError as e:
            logger.error(f"Failed to stop container {container_id}: {e}")
            raise ContainerError(f"Failed to stop container: {e}")
        except Exception as e:
            logger.error(
                f"Unexpected error stopping container {container_id}: {e}")
            raise ContainerError(f"Failed to stop container: {e}")

    async def remove_container(self, container_id: str) -> bool:
        """
        Remove container

        Args:
            container_id: Container ID or name

        Returns:
            True if container was removed successfully, False if not found

        Raises:
            ContainerError: If container removal fails
        """
        try:
            container = self.client.containers.get(container_id)
            logger.info(
                f"Removing container {container.name} ({container.id})")
            container.remove()
            logger.info(f"Container {container.name} removed")
            return True
        except NotFound:
            logger.warning(f"Container {container_id} not found")
            return False
        except APIError as e:
            logger.error(f"Failed to remove container {container_id}: {e}")
            raise ContainerError(f"Failed to remove container: {e}")
        except Exception as e:
            logger.error(
                f"Unexpected error removing container {container_id}: {e}")
            raise ContainerError(f"Failed to remove container: {e}")

    def list_containers(
        self, tenant_id: Optional[str] = None, service_name: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """
        List all containers, optionally filtered by tenant or service

        Args:
            tenant_id: Optional tenant ID to filter containers
            service_name: Optional service name to filter containers

        Returns:
            List of container information dictionaries
        """
        try:
            containers = self.client.containers.list(
                all=True, filters={"name": "mcp-"})
            result = []
            for container in containers:
                # Filter by tenant_id if provided
                if tenant_id and tenant_id[:8] not in container.name:
                    continue

                # Filter by service_name if provided
                if service_name:
                    safe_name = "".join(
                        c if c.isalnum() or c == "-" else "-" for c in service_name
                    )
                    if safe_name not in container.name:
                        continue

                ports = container.attrs.get(
                    "NetworkSettings", {}).get("Ports", {})
                host_port = None
                for port_mappings in ports.values():
                    if port_mappings and len(port_mappings) > 0:
                        host_port = port_mappings[0].get("HostPort")
                        if host_port:
                            break

                service_port = None
                if DockerContainerClient._is_running_in_docker():
                    service_port = self._get_container_service_port(container)
                else:
                    service_port = host_port

                host = self._get_service_host(container.name)
                result.append(
                    {
                        "container_id": container.id,
                        "name": container.name,
                        "status": container.status,
                        "service_url": (
                            f"http://{host}:{service_port}/mcp" if service_port else None
                        ),
                        "host_port": service_port,
                    }
                )
            return result
        except Exception as e:
            logger.error(f"Failed to list containers: {e}")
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
            container = self.client.containers.get(container_id)
            logs = container.logs(tail=tail, stdout=True, stderr=True)
            return logs.decode("utf-8", errors="replace")
        except NotFound:
            logger.warning(f"Container {container_id} not found")
            return ""
        except Exception as e:
            logger.error(f"Failed to get container logs: {e}")
            return f"Error retrieving logs: {e}"

    def get_container_status(self, container_id: str) -> Optional[Dict[str, Any]]:
        """
        Get container status information

        Args:
            container_id: Container ID or name

        Returns:
            Dictionary with container status information, or None if not found
        """
        try:
            container = self.client.containers.get(container_id)
            ports = container.attrs.get("NetworkSettings", {}).get("Ports", {})
            host_port = None
            for port_mappings in ports.values():
                if port_mappings and len(port_mappings) > 0:
                    host_port = port_mappings[0].get("HostPort")
                    if host_port:
                        break

            service_port = None
            if DockerContainerClient._is_running_in_docker():
                service_port = self._get_container_service_port(container)
            else:
                service_port = host_port

            host = self._get_service_host(container.name)
            return {
                "container_id": container.id,
                "name": container.name,
                "status": container.status,
                "service_url": (
                    f"http://{host}:{service_port}/mcp" if service_port else None
                ),
                "host_port": service_port,
                "created": container.attrs.get("Created"),
                "image": container.attrs.get("Config", {}).get("Image"),
            }
        except NotFound:
            return None
        except Exception as e:
            logger.error(f"Failed to get container status: {e}")
            return None
