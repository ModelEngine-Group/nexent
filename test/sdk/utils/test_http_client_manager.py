# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Tests for HTTP Client Manager module.

This module tests the HttpClientManager class including:
- Singleton pattern implementation
- HTTP client creation and caching
- Context manager support (new feature)
- Client lifecycle management
- Statistics and configuration retrieval
"""
import pytest
from unittest.mock import patch, MagicMock


def _reset_singleton():
    """Reset the singleton state for test isolation."""
    import sys
    from nexent.utils.http_client_manager import HttpClientManager

    # Get the module for updating the global http_client_manager reference
    module = sys.modules.get("nexent.utils.http_client_manager")

    # Get the existing instance before resetting
    instance = HttpClientManager._instance
    if instance is not None:
        # Close all clients properly before clearing
        for client in list(instance._clients.values()):
            try:
                client.close()
            except Exception:
                pass
        for client in list(instance._async_clients.values()):
            try:
                # Use close() for async clients in sync context
                if hasattr(client, 'close'):
                    client.close()
            except Exception:
                pass
        # Clear the instance's internal state
        instance._clients.clear()
        instance._async_clients.clear()
        instance._configs.clear()
        # Reset instance-level initialized flag
        instance._initialized = False
    # Reset class-level singleton variables
    HttpClientManager._instance = None

    # Update the module-level http_client_manager to point to a fresh instance
    # This ensures tests get a completely new singleton state
    if module is not None:
        # Force module reload to get a fresh singleton
        fresh_manager = HttpClientManager()
        module.http_client_manager = fresh_manager


class TestHttpClientManagerSingleton:
    """Test singleton pattern implementation."""

    def test_singleton_returns_same_instance(self):
        """Test that HttpClientManager returns the same instance."""
        _reset_singleton()
        from nexent.utils.http_client_manager import HttpClientManager

        manager1 = HttpClientManager()
        manager2 = HttpClientManager()

        assert manager1 is manager2

class TestHttpClientManagerSyncClient:
    """Test synchronous HTTP client management."""

    def test_get_sync_client_returns_cached_client(self):
        """Test that get_sync_client returns the same client for same config."""
        _reset_singleton()
        from nexent.utils.http_client_manager import http_client_manager

        client1 = http_client_manager.get_sync_client(
            base_url="https://api.example.com",
            timeout=30.0,
            verify_ssl=True
        )
        client2 = http_client_manager.get_sync_client(
            base_url="https://api.example.com",
            timeout=30.0,
            verify_ssl=True
        )

        assert client1 is client2
        # Only one client despite 2 calls
        assert http_client_manager.get_stats()["sync_clients_count"] == 1

class TestHttpClientManagerAsyncClient:
    """Test asynchronous HTTP client management."""

    def test_get_async_client_returns_cached_client(self):
        """Test that get_async_client returns the same client for same config."""
        _reset_singleton()
        from nexent.utils.http_client_manager import http_client_manager

        client1 = http_client_manager.get_async_client(
            base_url="https://api.example.com",
            timeout=30.0,
            verify_ssl=True
        )
        client2 = http_client_manager.get_async_client(
            base_url="https://api.example.com",
            timeout=30.0,
            verify_ssl=True
        )

        assert client1 is client2
        # Only one client despite 2 calls
        assert http_client_manager.get_stats()["async_clients_count"] == 1


class TestHttpClientManagerContextManager:
    """Test context manager support (new feature)."""

        # Exit context - clients should be closed
        # The context manager's __exit__ calls shutdown()

    def test_context_manager_multiple_clients_closed(self):
        """Test that all clients are closed when exiting context."""
        _reset_singleton()
        from nexent.utils.http_client_manager import http_client_manager

        with http_client_manager as manager:
            client1 = manager.get_sync_client(
                base_url="https://api1.example.com",
                timeout=30.0,
                verify_ssl=True
            )
            client2 = manager.get_sync_client(
                base_url="https://api2.example.com",
                timeout=30.0,
                verify_ssl=True
            )

            # Both clients should be cached
            stats = manager.get_stats()
            assert stats["sync_clients_count"] == 2

        # After exiting context, all clients should be closed
        stats = http_client_manager.get_stats()
        assert stats["sync_clients_count"] == 0



class TestHttpClientManagerAsyncShutdown:
    """Test async shutdown functionality."""

    @pytest.mark.asyncio
    async def test_shutdown_async_closes_all_clients(self):
        """Test that shutdown_async() closes both sync and async clients."""
        _reset_singleton()
        from nexent.utils.http_client_manager import http_client_manager

        # Create both sync and async clients
        # Note: get_async_client() is synchronous, returns AsyncClient directly
        http_client_manager.get_sync_client(
            base_url="https://api.example.com",
            timeout=30.0,
            verify_ssl=True
        )
        http_client_manager.get_async_client(
            base_url="https://api.example.com",
            timeout=30.0,
            verify_ssl=True
        )

        # Verify clients exist
        stats_before = http_client_manager.get_stats()
        assert stats_before["sync_clients_count"] == 1
        assert stats_before["async_clients_count"] == 1

        # Async shutdown
        await http_client_manager.shutdown_async()

        # Verify all clients are closed
        stats_after = http_client_manager.get_stats()
        assert stats_after["sync_clients_count"] == 0
        assert stats_after["async_clients_count"] == 0


class TestHttpClientManagerCloseClient:
    """Test individual client close functionality."""

    def test_close_client_returns_false_when_not_found(self):
        """Test that close_client returns False when client doesn't exist."""
        _reset_singleton()
        from nexent.utils.http_client_manager import http_client_manager

        result = http_client_manager.close_client(
            base_url="https://nonexistent.example.com",
            timeout=30.0,
            verify_ssl=True
        )

        assert result is False

    def test_close_client_removes_client_from_registry(self):
        """Test that close_client removes the client from registry."""
        _reset_singleton()
        from nexent.utils.http_client_manager import http_client_manager

        http_client_manager.get_sync_client(
            base_url="https://api.example.com",
            timeout=30.0,
            verify_ssl=True
        )

        http_client_manager.close_client(
            base_url="https://api.example.com",
            timeout=30.0,
            verify_ssl=True
        )

        assert http_client_manager.get_stats()["sync_clients_count"] == 0

    @pytest.mark.asyncio
    async def test_close_async_client(self):
        """Test async client close functionality."""
        _reset_singleton()
        from nexent.utils.http_client_manager import http_client_manager

        # get_async_client() is synchronous, returns AsyncClient directly
        http_client_manager.get_async_client(
            base_url="https://api.example.com",
            timeout=30.0,
            verify_ssl=True
        )

        result = await http_client_manager.close_async_client(
            base_url="https://api.example.com",
            timeout=30.0,
            verify_ssl=True
        )

        assert result is True



class TestHttpClientManagerGetConfig:
    """Test configuration retrieval functionality."""

    def test_get_client_config_returns_config(self):
        """Test that get_client_config returns the correct configuration."""
        _reset_singleton()
        from nexent.utils.http_client_manager import http_client_manager

        http_client_manager.get_sync_client(
            base_url="https://api.example.com",
            timeout=60.0,
            verify_ssl=True
        )

        config = http_client_manager.get_client_config(
            base_url="https://api.example.com",
            timeout=60.0,
            verify_ssl=True
        )

        assert config is not None
        assert config.base_url == "https://api.example.com"
        assert config.timeout == 60.0
        assert config.verify_ssl is True
