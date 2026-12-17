# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""
Unit tests for A2A Client Service.

Tests the A2AClientService class in backend/management/services/agent/a2a/catalog.py.
"""
import pytest
import asyncio
from unittest.mock import MagicMock, AsyncMock, patch
import sys
from types import ModuleType


class TestA2AClientServiceExceptions:
    """Test class for A2A Client Service exceptions."""

    def test_base_exception_exists(self):
        """Test A2AClientServiceError exception exists."""
        from management.services.agent.a2a.catalog import A2AClientServiceError

        exc = A2AClientServiceError("Test error")
        assert str(exc) == "Test error"

    def test_agent_discovery_error_exists(self):
        """Test AgentDiscoveryError exception exists."""
        from management.services.agent.a2a.catalog import AgentDiscoveryError

        exc = AgentDiscoveryError("Discovery failed")
        assert str(exc) == "Discovery failed"

    def test_agent_call_error_exists(self):
        """Test AgentCallError exception exists."""
        from management.services.agent.a2a.catalog import AgentCallError

        exc = AgentCallError("Call failed")
        assert str(exc) == "Call failed"



class TestExtractAgentUrl:
    """Test class for _extract_agent_url method."""

    def test_extract_from_supported_interfaces_json_rpc(self):
        """Test extracting URL from supportedInterfaces with json-rpc."""
        from management.services.agent.a2a.catalog import A2AClientService

        service = A2AClientService()

        card = {
            "supportedInterfaces": [
                {"protocolBinding": "http-json-rpc", "url": "https://example.com/v1"},
                {"protocolBinding": "http+json", "url": "https://example.com/rest"}
            ]
        }

        result = service._extract_agent_url(card)
        assert result == "https://example.com/v1"

    def test_extract_from_endpoints(self):
        """Test extracting URL from endpoints dict."""
        from management.services.agent.a2a.catalog import A2AClientService

        service = A2AClientService()

        card = {
            "endpoints": {
                "http-streaming": "https://stream.example.com",
                "http-polling": "https://poll.example.com"
            }
        }

        result = service._extract_agent_url(card)
        assert result == "https://stream.example.com"

    def test_extract_from_provider(self):
        """Test extracting URL from provider dict."""
        from management.services.agent.a2a.catalog import A2AClientService

        service = A2AClientService()

        card = {
            "provider": {
                "organization": "Test Corp",
                "url": "https://provider.example.com"
            }
        }

        result = service._extract_agent_url(card)
        assert result == "https://provider.example.com"

    def test_extract_from_url_field(self):
        """Test extracting URL from url field."""
        from management.services.agent.a2a.catalog import A2AClientService

        service = A2AClientService()

        card = {
            "url": "https://agent.example.com/a2a"
        }

        result = service._extract_agent_url(card)
        assert result == "https://agent.example.com/a2a"

class TestFindUrlInInterfaces:
    """Test class for _find_url_in_interfaces method."""

    def test_skips_interfaces_without_url(self):
        """Test skips interfaces without URL."""
        from management.services.agent.a2a.catalog import A2AClientService

        service = A2AClientService()

        interfaces = [
            {"protocolBinding": "grpc"},
            {"protocolBinding": "http+json", "url": "https://rest.example.com"}
        ]

        result = service._find_url_in_interfaces(interfaces)
        assert result == "https://rest.example.com"


class TestFindUrlInEndpoints:
    """Test class for _find_url_in_endpoints method."""

    def test_returns_first_key_if_no_preference_match(self):
        """Test returns first key when no preference matches."""
        from management.services.agent.a2a.catalog import A2AClientService

        service = A2AClientService()

        endpoints = {
            "grpc": "https://grpc.example.com",
            "websocket": "https://ws.example.com"
        }

        result = service._find_url_in_endpoints(endpoints)
        assert result in ["https://grpc.example.com", "https://ws.example.com"]



class TestGetExternalAgent:
    """Test class for get_external_agent method."""

    def test_returns_none_when_not_found(self):
        """Test returns None when agent not found."""
        from management.services.agent.a2a.catalog import A2AClientService

        service = A2AClientService()

        with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
            mock_db.get_external_agent_by_id.return_value = None

            result = service.get_external_agent(external_agent_id=999, tenant_id="tenant-1")

            assert result is None


class TestListExternalAgents:
    """Test class for list_external_agents method."""

    def test_calls_db_without_filters(self):
        """Test calls database without filters."""
        from management.services.agent.a2a.catalog import A2AClientService

        service = A2AClientService()

        with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
            mock_db.list_external_agents.return_value = []

            service.list_external_agents(tenant_id="tenant-1")

            mock_db.list_external_agents.assert_called_once_with(
                tenant_id="tenant-1",
                source_type=None,
                is_available=None
            )


class TestUpdateAgentProtocol:
    """Test class for update_agent_protocol method."""

    def test_updates_protocol(self):
        """Test updating agent protocol."""
        from management.services.agent.a2a.catalog import A2AClientService

        service = A2AClientService()

        mock_result = {
            "id": 1,
            "name": "Test Agent",
            "protocol_type": "JSONRPC"
        }

        with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
            mock_db.update_external_agent_protocol.return_value = mock_result

            result = service.update_agent_protocol(
                external_agent_id=1,
                tenant_id="tenant-1",
                protocol_type="JSONRPC"
            )

            assert result == mock_result
            mock_db.update_external_agent_protocol.assert_called_once_with(
                external_agent_id=1,
                tenant_id="tenant-1",
                protocol_type="JSONRPC"
            )

    def test_returns_none_when_not_found(self):
        """Test returns None when agent not found."""
        from management.services.agent.a2a.catalog import A2AClientService

        service = A2AClientService()

        with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
            mock_db.update_external_agent_protocol.return_value = None

            result = service.update_agent_protocol(
                external_agent_id=999,
                tenant_id="tenant-1",
                protocol_type="JSONRPC"
            )

            assert result is None


class TestDeleteExternalAgent:
    """Test class for delete_external_agent method."""

    def test_returns_false_when_not_found(self):
        """Test returns False when agent not found."""
        from management.services.agent.a2a.catalog import A2AClientService

        service = A2AClientService()

        with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
            mock_db.delete_external_agent.return_value = False

            result = service.delete_external_agent(
                external_agent_id=999,
                tenant_id="tenant-1"
            )

            assert result is False


class TestDiscoverFromUrl:
    """Test class for discover_from_url async method."""

    @pytest.mark.asyncio
    async def test_discovers_agent_from_url(self):
        """Test discovering agent from URL without custom headers preserves existing headers."""
        from management.services.agent.a2a.catalog import (
            A2AClientService,
            AgentDiscoveryError
        )

        service = A2AClientService()

        mock_card = {
            "name": "Test-Agent",
            "description": "A test agent",
            "capabilities": {"streaming": True}
        }

        mock_result = {
            "id": 1,
            "name": "Test-Agent",
            "agent_url": "https://example.com"
        }

        with patch("management.services.agent.a2a.catalog.A2AHttpClient") as MockClient:
            mock_client = MockClient.return_value.__aenter__.return_value
            mock_client.get_json = AsyncMock(return_value=mock_card)

            with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
                mock_db.create_external_agent_from_url.return_value = mock_result

                result = await service.discover_from_url(
                    url="https://example.com/agent.json",
                    tenant_id="tenant-1",
                    user_id="user-1"
                )

                MockClient.assert_called_once_with(timeout=10.0, max_retries=1, ssl_verify=True)
                assert result == mock_result
                mock_db.create_external_agent_from_url.assert_called_once()
                # None means "preserve existing stored headers"; {} means "explicitly clear headers"
                assert mock_db.create_external_agent_from_url.call_args.kwargs["agent_card_headers"] is None

    @pytest.mark.asyncio
    async def test_forwards_custom_headers_when_discovering_agent_card(self):
        """Test custom request headers are forwarded only to the Agent Card request."""
        from management.services.agent.a2a.catalog import A2AClientService

        service = A2AClientService()
        custom_headers = {"Authorization": "Bearer secret", "X-Tenant-Key": "tenant-key"}
        mock_card = {"name": "Authenticated-Agent"}

        with patch("management.services.agent.a2a.catalog.A2AHttpClient") as MockClient:
            mock_client = MockClient.return_value.__aenter__.return_value
            mock_client.get_json = AsyncMock(return_value=mock_card)

            with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
                mock_db.create_external_agent_from_url.return_value = {"id": 1}

                await service.discover_from_url(
                    url="https://example.com/.well-known/agent-card.json",
                    tenant_id="tenant-1",
                    user_id="user-1",
                    custom_headers=custom_headers,
                )

        forwarded_headers = mock_client.get_json.call_args.kwargs["headers"]
        assert forwarded_headers["Authorization"] == "Bearer secret"
        assert forwarded_headers["X-Tenant-Key"] == "tenant-key"
        assert forwarded_headers["A2A-Version"] == "1.0"
        assert mock_db.create_external_agent_from_url.call_args.kwargs["agent_card_headers"] == custom_headers

    @pytest.mark.asyncio
    async def test_discovers_with_agent_id_field(self):
        """Test discovering agent with agent_id field in card."""
        from management.services.agent.a2a.catalog import A2AClientService

        service = A2AClientService()

        mock_card = {
            "agent_id": "agent-123",
            "name": "Test-Agent",
            "description": "A test agent"
        }

        mock_result = {"id": 1, "name": "Test-Agent"}

        with patch("management.services.agent.a2a.catalog.A2AHttpClient") as MockClient:
            mock_client = MockClient.return_value.__aenter__.return_value
            mock_client.get_json = AsyncMock(return_value=mock_card)

            with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
                mock_db.create_external_agent_from_url.return_value = mock_result

                await service.discover_from_url(
                    url="https://example.com/agent.json",
                    tenant_id="tenant-1",
                    user_id="user-1"
                )

                call_kwargs = mock_db.create_external_agent_from_url.call_args[1]
                assert "source_url" in call_kwargs

class TestDiscoverFromNacos:
    """Test class for discover_from_nacos async method."""

    @pytest.mark.asyncio
    async def test_raises_error_when_config_not_found(self):
        """Test raises error when Nacos config not found."""
        from management.services.agent.a2a.catalog import (
            A2AClientService,
            AgentDiscoveryError
        )

        service = A2AClientService()

        with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
            mock_db.get_nacos_config_by_id.return_value = None

            with pytest.raises(AgentDiscoveryError, match="not found"):
                await service.discover_from_nacos(
                    nacos_config_id="config-1",
                    agent_names=["agent-1"],
                    tenant_id="tenant-1",
                    user_id="user-1"
                )

    @pytest.mark.asyncio
    async def test_raises_error_when_config_inactive(self):
        """Test raises error when Nacos config is inactive."""
        from management.services.agent.a2a.catalog import (
            A2AClientService,
            AgentDiscoveryError
        )

        service = A2AClientService()

        with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
            mock_db.get_nacos_config_by_id.return_value = {
                "config_id": "config-1",
                "is_active": False
            }

            with pytest.raises(AgentDiscoveryError, match="not active"):
                await service.discover_from_nacos(
                    nacos_config_id="config-1",
                    agent_names=["agent-1"],
                    tenant_id="tenant-1",
                    user_id="user-1"
                )

    @pytest.mark.asyncio
    async def test_raises_error_when_all_discoveries_fail(self):
        """Test raises AgentDiscoveryError when all agent discoveries fail."""
        from management.services.agent.a2a.catalog import (
            A2AClientService,
            AgentDiscoveryError
        )

        service = A2AClientService()

        mock_nacos_config = {
            "config_id": "config-1",
            "is_active": True,
            "namespace_id": "public"
        }

        with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
            mock_db.get_nacos_config_by_id.return_value = mock_nacos_config
            mock_db.update_nacos_config_last_scan.return_value = None

            with patch.object(
                service, "_discover_single_from_nacos"
            ) as mock_discover:
                mock_discover.side_effect = Exception("Connection failed")

                with pytest.raises(AgentDiscoveryError) as exc_info:
                    await service.discover_from_nacos(
                        nacos_config_id="config-1",
                        agent_names=["agent-1"],
                        tenant_id="tenant-1",
                        user_id="user-1"
                    )

                error_msg = str(exc_info.value)
                assert "All agent discoveries failed" in error_msg
                assert "Connection failed" in error_msg

class TestDiscoverSingleFromNacos:
    """Test class for _discover_single_from_nacos async method.

    Note: NacosClient is lazily imported, so tests mock the entire method.
    """

    @pytest.mark.asyncio
    async def test_returns_none_when_nacos_client_import_fails(self):
        """Test returns None when NacosClient import fails."""
        from management.services.agent.a2a.catalog import A2AClientService

        service = A2AClientService()

        mock_nacos_config = {
            "config_id": "config-1",
            "nacos_addr": "http://nacos:8848",
            "nacos_username": "nacos",
            "nacos_password": "nacos"
        }

        # Mock the import to fail
        with patch("builtins.__import__", side_effect=ImportError("Module not found")):
            result = await service._discover_single_from_nacos(
                nacos_config=mock_nacos_config,
                agent_name="test-agent",
                namespace="public",
                tenant_id="tenant-1",
                user_id="user-1"
            )

            assert result is None

    @pytest.mark.asyncio
    async def test_calls_nacos_client_with_correct_params(self):
        """Test that Nacos client is initialized and called with correct parameters."""
        from management.services.agent.a2a.catalog import A2AClientService

        service = A2AClientService()

        mock_nacos_config = {
            "config_id": "config-1",
            "nacos_addr": "http://nacos:8848",
            "nacos_username": "testuser",
            "nacos_password": "testpass"
        }

        mock_agent_info = {
            "agent_url": "https://example.com/agent",
            "metadata": {"a2a_card_url": "https://example.com/agent.json"}
        }

        mock_card = {
            "name": "Test Agent",
            "description": "A test agent",
            "supportedInterfaces": [
                {"protocolBinding": "http-json-rpc", "url": "https://agent.example.com/v1"}
            ],
            "capabilities": {"streaming": True}
        }

        mock_client = AsyncMock()
        mock_client.query_a2a_agent = AsyncMock(return_value=mock_agent_info)
        mock_client.close = AsyncMock()

        mock_nacos_module = MagicMock()
        mock_nacos_module.NacosClient.return_value = mock_client

        with patch.dict(sys.modules, {"management.services.agent.a2a.nacos": mock_nacos_module}):
            with patch("management.services.agent.a2a.catalog.A2AHttpClient") as MockClient:
                mock_http = MockClient.return_value.__aenter__.return_value
                mock_http.get_json = AsyncMock(return_value=mock_card)

                with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
                    mock_db.create_external_agent_from_nacos.return_value = {
                        "id": 1,
                        "name": "Test Agent"
                    }

                    result = await service._discover_single_from_nacos(
                        nacos_config=mock_nacos_config,
                        agent_name="test-agent",
                        namespace="public",
                        tenant_id="tenant-1",
                        user_id="user-1"
                    )

                    assert result is not None
                    assert mock_db.create_external_agent_from_nacos.call_args.kwargs["streaming"] is True
                    MockClient.assert_called_once_with(timeout=10.0, max_retries=1)
                    # Verify NacosClient was instantiated with correct params
                    mock_nacos_module.NacosClient.assert_called_once_with(
                        "http://nacos:8848", "testuser", "testpass"
                    )

    @pytest.mark.asyncio
    async def test_handles_missing_instance_gracefully(self):
        """Test handles case when service instance is not found."""
        from management.services.agent.a2a.catalog import A2AClientService

        service = A2AClientService()

        mock_nacos_config = {
            "config_id": "config-1",
            "nacos_addr": "http://nacos:8848"
        }

        mock_client = AsyncMock()
        mock_client.query_a2a_agent = AsyncMock(return_value=None)
        mock_client.close = AsyncMock()

        mock_nacos_module = MagicMock()
        mock_nacos_module.NacosClient.return_value = mock_client

        with patch.dict(sys.modules, {"management.services.agent.a2a.nacos": mock_nacos_module}):
            result = await service._discover_single_from_nacos(
                nacos_config=mock_nacos_config,
                agent_name="test-agent",
                namespace="public",
                tenant_id="tenant-1",
                user_id="user-1"
            )

            assert result is None


class TestRefreshAgentCard:
    """Test class for refresh_agent_card async method."""

    @pytest.mark.asyncio
    async def test_raises_error_when_agent_not_found(self):
        """Test raises error when agent not found."""
        from management.services.agent.a2a.catalog import (
            A2AClientService,
            AgentDiscoveryError
        )

        service = A2AClientService()

        with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
            mock_db.get_external_agent_by_id.return_value = None

            with pytest.raises(AgentDiscoveryError, match="not found"):
                await service.refresh_agent_card(
                    external_agent_id=999,
                    tenant_id="tenant-1",
                    user_id="user-1"
                )

    @pytest.mark.asyncio
    async def test_refreshes_agent_card(self):
        """Test refreshing agent card."""
        from management.services.agent.a2a.catalog import A2AClientService

        service = A2AClientService()

        mock_agent = {
            "id": 1,
            "name": "Old-Name",
            "source_url": "https://example.com/agent.json",
            "agent_card_headers": {"Authorization": "Bearer stored-card-token"},
        }

        mock_card = {
            "name": "New-Name",
            "description": "Updated description"
        }

        mock_result = {
            "id": 1,
            "name": "New-Name",
            "description": "Updated description"
        }

        with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
            mock_db.get_external_agent_by_id.return_value = mock_agent
            mock_db.refresh_external_agent_cache.return_value = mock_result

            with patch("management.services.agent.a2a.catalog.A2AHttpClient") as MockClient:
                mock_client = MockClient.return_value.__aenter__.return_value
                mock_client.get_json = AsyncMock(return_value=mock_card)

                result = await service.refresh_agent_card(
                    external_agent_id=1,
                    tenant_id="tenant-1",
                    user_id="user-1"
                )

                assert result == mock_result
                headers = mock_client.get_json.call_args.kwargs["headers"]
                assert headers["Authorization"] == "Bearer stored-card-token"
                assert headers["A2A-Version"] == "1.0"

    @pytest.mark.asyncio
    async def test_preserves_selected_protocol_when_card_default_changes(self):
        """Test refreshing does not overwrite the user's protocol selection."""
        from management.services.agent.a2a.catalog import A2AClientService

        service = A2AClientService()
        agent = {
            "id": 1,
            "agent_url": "https://example.com/rest",
            "source_url": "https://example.com/agent-card.json",
            "protocol_type": "HTTP+JSON",
        }
        card = {
            "name": "Test-Agent",
            "description": "Updated endpoint",
            "url": "https://example.com/rpc",
            "supportedInterfaces": [
                {"protocolBinding": "http-json-rpc", "url": "https://example.com/rpc"},
                {"protocolBinding": "httprest", "url": "https://example.com/rest", "capabilities": {"streaming": True}},
            ],
        }
        refreshed_agent = {"id": 1, "agent_url": "https://example.com/rest"}

        with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
            mock_db.get_external_agent_by_id.return_value = agent
            mock_db.refresh_external_agent_cache.return_value = refreshed_agent
            with patch("management.services.agent.a2a.catalog.A2AHttpClient") as MockClient:
                mock_client = MockClient.return_value.__aenter__.return_value
                mock_client.get_json = AsyncMock(return_value=card)

                result = await service.refresh_agent_card(1, "tenant-1", "user-1")

        assert result == refreshed_agent
        refresh_kwargs = mock_db.refresh_external_agent_cache.call_args.kwargs
        assert refresh_kwargs["new_supported_interfaces"] == card["supportedInterfaces"]
        assert "new_protocol_type" not in refresh_kwargs
        assert refresh_kwargs["new_streaming"] is True

    @pytest.mark.asyncio
    async def test_preserves_endpoint_when_card_has_no_protocol_interfaces(self):
        """Test refreshing does not use the Card root URL without a matching interface."""
        from management.services.agent.a2a.catalog import A2AClientService

        service = A2AClientService()
        agent = {
            "id": 1,
            "agent_url": "https://example.com/old",
            "source_url": "https://example.com/agent-card.json",
            "protocol_type": "JSONRPC",
        }
        card = {
            "name": "Test-Agent",
            "description": "Updated endpoint",
            "url": "https://example.com/new",
            "supportedInterfaces": [],
        }
        refreshed_agent = {"id": 1, "agent_url": "https://example.com/old"}

        with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
            mock_db.get_external_agent_by_id.return_value = agent
            mock_db.refresh_external_agent_cache.return_value = refreshed_agent
            with patch("management.services.agent.a2a.catalog.A2AHttpClient") as MockClient:
                mock_client = MockClient.return_value.__aenter__.return_value
                mock_client.get_json = AsyncMock(return_value=card)

                result = await service.refresh_agent_card(1, "tenant-1", "user-1")

        assert result == refreshed_agent
        mock_db.refresh_external_agent_cache.assert_called_once_with(
            external_agent_id=1,
            tenant_id="tenant-1",
            user_id="user-1",
            new_raw_card=card,
            new_agent_url=None,
            new_name="Test-Agent",
            new_description="Updated endpoint",
            new_supported_interfaces=[],
            new_streaming=None,
            new_security_schemes={},
            new_security_requirements=[],
        )


class TestCallAgent:
    """Test class for call_agent async method."""

    @pytest.mark.asyncio
    async def test_forwards_security_credentials_by_declared_location(self):
        """Test required credentials are sent as header, query, and cookie values."""
        from management.services.agent.a2a.catalog import A2AClientService

        service = A2AClientService()
        agent = {
            "id": 1,
            "agent_url": "https://example.com/a2a",
            "protocol_type": "JSONRPC",
            "is_available": True,
            "security_schemes": {
                "authorizationAuth": {"apiKeySecurityScheme": {"location": "header", "name": "Authorization"}},
                "queryAuth": {"apiKeySecurityScheme": {"location": "query", "name": "api_key"}},
                "cookieAuth": {"apiKeySecurityScheme": {"location": "cookie", "name": "session"}},
            },
            "security_requirements": [{"schemes": {
                "authorizationAuth": {}, "queryAuth": {}, "cookieAuth": {}
            }}],
            "security_credentials": {
                "authorizationAuth": "Bearer call-token",
                "queryAuth": "query-token",
                "cookieAuth": "cookie-token",
            },
        }
        with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
            mock_db.get_external_agent_by_id.return_value = agent
            with patch("management.services.agent.a2a.catalog.A2AHttpClient") as MockClient:
                mock_client = MockClient.return_value.__aenter__.return_value
                mock_client.post_json = AsyncMock(return_value={"result": {}})
                await service.call_agent(1, "tenant-1", {"role": "user", "parts": []})

        args = mock_client.post_json.call_args
        assert args.args[2]["Authorization"] == "Bearer call-token"
        assert args.kwargs["params"] == {"api_key": "query-token"}
        assert args.kwargs["cookies"] == {"session": "cookie-token"}

    @pytest.mark.asyncio
    async def test_forwards_http_bearer_security_credential_as_authorization_header(self):
        """Test an HTTP Bearer scheme maps its credential to the Authorization header."""
        from management.services.agent.a2a.catalog import A2AClientService

        service = A2AClientService()
        agent = {
            "id": 1,
            "agent_url": "https://example.com/a2a",
            "protocol_type": "JSONRPC",
            "is_available": True,
            "security_schemes": {
                "jwtAuth": {
                    "httpAuthSecurityScheme": {"scheme": "bearer", "bearerFormat": "JWT"},
                },
            },
            "security_requirements": [{"schemes": {"jwtAuth": {}}}],
            "security_credentials": {"jwtAuth": "eyJhbGciOiJIUzI1NiJ9"},
        }

        with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
            mock_db.get_external_agent_by_id.return_value = agent
            with patch("management.services.agent.a2a.catalog.A2AHttpClient") as MockClient:
                mock_client = MockClient.return_value.__aenter__.return_value
                mock_client.post_json = AsyncMock(return_value={"result": {}})

                await service.call_agent(1, "tenant-1", {"role": "user", "parts": []})

        headers = mock_client.post_json.call_args.args[2]
        assert headers["Authorization"] == "Bearer eyJhbGciOiJIUzI1NiJ9"

    def test_forwards_http_basic_security_credential_as_authorization_header(self):
        """Test an HTTP Basic scheme maps its credential to the Authorization header."""
        from management.services.agent.a2a.catalog import A2AClientService

        service = A2AClientService()
        agent = {
            "security_schemes": {"basicAuth": {"httpAuthSecurityScheme": {"scheme": "Basic"}}},
            "security_requirements": [{"schemes": {"basicAuth": {}}}],
            "security_credentials": {"basicAuth": "dXNlcjpwYXNz"},
        }

        headers, params, cookies = service._build_security_request_parts(agent)

        assert headers == {"Authorization": "Basic dXNlcjpwYXNz"}
        assert params == {}
        assert cookies == {}

    def test_rejects_http_auth_scheme_without_scheme_value(self):
        """Test an HTTP authentication scheme without a scheme value is rejected."""
        from management.services.agent.a2a.catalog import A2AClientService, AgentCallError

        service = A2AClientService()
        agent = {
            "security_schemes": {"invalidAuth": {"httpAuthSecurityScheme": {}}},
            "security_requirements": [{"schemes": {"invalidAuth": {}}}],
            "security_credentials": {"invalidAuth": "credential"},
        }

        with pytest.raises(AgentCallError, match="do not satisfy"):
            service._build_security_request_parts(agent)

    def test_uses_selected_security_requirement_instead_of_fallback(self):
        """Test the selected requirement is used even when another one is also satisfied."""
        from management.services.agent.a2a.catalog import A2AClientService

        service = A2AClientService()
        agent = {
            "security_schemes": {
                "appKey": {"apiKeySecurityScheme": {"location": "header", "name": "X-App-Key"}},
                "bearer": {"httpAuthSecurityScheme": {"scheme": "Bearer"}},
                "id": {"apiKeySecurityScheme": {"location": "header", "name": "X-Id"}},
            },
            "security_requirements": [
                {"schemes": {"appKey": {}, "id": {}}},
                {"schemes": {"bearer": {}, "id": {}}},
            ],
            "selected_security_requirement_index": 1,
            "security_credentials": {"appKey": "app-token", "bearer": "jwt-token", "id": "agent-id"},
        }

        headers, params, cookies = service._build_security_request_parts(agent)

        assert headers == {"Authorization": "Bearer jwt-token", "X-Id": "agent-id"}
        assert params == {}
        assert cookies == {}

    @pytest.mark.asyncio
    async def test_rejects_unsatisfied_security_requirements(self):
        """Test calls fail before the external request when credentials are missing."""
        from management.services.agent.a2a.catalog import A2AClientService, AgentCallError

        service = A2AClientService()
        agent = {
            "id": 1,
            "agent_url": "https://example.com/a2a",
            "protocol_type": "JSONRPC",
            "is_available": True,
            "security_schemes": {
                "apiKey": {"apiKeySecurityScheme": {"location": "header", "name": "X-API-Key"}}
            },
            "security_requirements": [{"schemes": {"apiKey": {}}}],
            "selected_security_requirement_index": 0,
            "security_credentials": {},
        }
        with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
            mock_db.get_external_agent_by_id.return_value = agent
            with patch("management.services.agent.a2a.catalog.A2AHttpClient") as MockClient:
                mock_client = MockClient.return_value.__aenter__.return_value
                mock_client.post_json = AsyncMock(return_value={"result": {}})
                with pytest.raises(AgentCallError, match="do not satisfy"):
                    await service.call_agent(1, "tenant-1", {"role": "user", "parts": []})
                mock_client.post_json.assert_not_called()

    @pytest.mark.asyncio
    async def test_raises_error_when_agent_not_found(self):
        """Test raises error when agent not found."""
        from management.services.agent.a2a.catalog import (
            A2AClientService,
            AgentCallError
        )

        service = A2AClientService()

        with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
            mock_db.get_external_agent_by_id.return_value = None

            with pytest.raises(AgentCallError, match="not found"):
                await service.call_agent(
                    external_agent_id=999,
                    tenant_id="tenant-1",
                    message={"text": "test"}
                )

    @pytest.mark.asyncio
    async def test_raises_error_when_agent_unavailable(self):
        """Test raises error when agent is unavailable."""
        from management.services.agent.a2a.catalog import (
            A2AClientService,
            AgentCallError
        )

        service = A2AClientService()

        mock_agent = {
            "id": 1,
            "name": "Test Agent",
            "agent_url": "https://example.com",
            "is_available": False
        }

        with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
            mock_db.get_external_agent_by_id.return_value = mock_agent

            with pytest.raises(AgentCallError, match="not available"):
                await service.call_agent(
                    external_agent_id=1,
                    tenant_id="tenant-1",
                    message={"text": "test"}
                )

    @pytest.mark.asyncio
    async def test_builds_http_json_payload(self):
        """Test builds HTTP+JSON payload for non-JSONRPC protocol."""
        from management.services.agent.a2a.catalog import A2AClientService
        from contracts.constants.constants import PROTOCOL_HTTP_JSON

        service = A2AClientService()

        mock_agent = {
            "id": 1,
            "name": "Test Agent",
            "agent_url": "https://example.com/a2a",
            "protocol_type": PROTOCOL_HTTP_JSON,
            "is_available": True
        }

        mock_response = {"status": "success"}

        with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
            mock_db.get_external_agent_by_id.return_value = mock_agent

            with patch("management.services.agent.a2a.catalog.A2AHttpClient") as MockClient:
                mock_client = MockClient.return_value.__aenter__.return_value
                mock_client.post_json = AsyncMock(return_value=mock_response)
                MockClient.return_value.__aexit__ = AsyncMock()

                result = await service.call_agent(
                    external_agent_id=1,
                    tenant_id="tenant-1",
                    message={"text": "test message"}
                )

                assert result["status"] == "success"

    @pytest.mark.asyncio
    async def test_raises_error_on_agent_error_response(self):
        """Test raises AgentCallError on agent error response."""
        from management.services.agent.a2a.catalog import (
            A2AClientService,
            AgentCallError
        )
        from contracts.constants.constants import PROTOCOL_JSONRPC

        service = A2AClientService()

        mock_agent = {
            "id": 1,
            "name": "Test Agent",
            "agent_url": "https://example.com/a2a",
            "protocol_type": PROTOCOL_JSONRPC,
            "is_available": True
        }

        mock_response = {
            "jsonrpc": "2.0",
            "id": 1,
            "error": {"code": -32600, "message": "Invalid Request"}
        }

        with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
            mock_db.get_external_agent_by_id.return_value = mock_agent

            with patch("management.services.agent.a2a.catalog.A2AHttpClient") as MockClient:
                mock_client = MockClient.return_value.__aenter__.return_value
                mock_client.post_json = AsyncMock(return_value=mock_response)
                MockClient.return_value.__aexit__ = AsyncMock()

                with pytest.raises(AgentCallError) as exc_info:
                    await service.call_agent(
                        external_agent_id=1,
                        tenant_id="tenant-1",
                        message={"text": "test"}
                    )

                error_msg = str(exc_info.value)
                assert "Agent error" in error_msg
                assert "Invalid Request" in error_msg

    @pytest.mark.asyncio
    async def test_raises_authentication_error_on_unauthorized_response(self):
        """Test unauthorized responses explain that configured credentials failed."""
        from management.services.agent.a2a.catalog import A2AClientService, AgentCallError
        from management.services.agent.a2a.http_client import A2AHttpStatusError

        service = A2AClientService()
        mock_agent = {
            "id": 1,
            "name": "Test Agent",
            "agent_url": "https://example.com/a2a",
            "is_available": True,
        }

        with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
            mock_db.get_external_agent_by_id.return_value = mock_agent
            with patch("management.services.agent.a2a.catalog.A2AHttpClient") as MockClient:
                mock_client = MockClient.return_value.__aenter__.return_value
                mock_client.post_json = AsyncMock(
                    side_effect=A2AHttpStatusError("POST", "https://example.com/a2a", 401)
                )
                MockClient.return_value.__aexit__ = AsyncMock(return_value=False)

                with pytest.raises(AgentCallError, match="authentication failed.*HTTP 401"):
                    await service.call_agent(
                        external_agent_id=1,
                        tenant_id="tenant-1",
                        message={"text": "test"},
                    )

    @pytest.mark.asyncio
    async def test_raises_error_on_client_error(self):
        """Test raises AgentCallError on client error."""
        from management.services.agent.a2a.catalog import (
            A2AClientService,
            AgentCallError
        )
        import aiohttp

        service = A2AClientService()

        mock_agent = {
            "id": 1,
            "name": "Test Agent",
            "agent_url": "https://example.com/a2a",
            "is_available": True
        }

        async def mock_post_json(*args, **kwargs):
            raise aiohttp.ClientError("Connection refused")

        with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
            mock_db.get_external_agent_by_id.return_value = mock_agent

            with patch("management.services.agent.a2a.catalog.A2AHttpClient") as MockClient:
                mock_client = MockClient.return_value.__aenter__.return_value
                mock_client.post_json = mock_post_json

                with pytest.raises(AgentCallError) as exc_info:
                    await service.call_agent(
                        external_agent_id=1,
                        tenant_id="tenant-1",
                        message={"text": "test"}
                    )

                error_msg = str(exc_info.value)
                assert "Call failed" in error_msg
                assert "Connection refused" in error_msg

class TestCallAgentStreaming:
    """Test class for call_agent_streaming async method."""

    @pytest.mark.asyncio
    async def test_forwards_http_bearer_security_credential_for_streaming(self):
        """Test streaming calls send HTTP Bearer credentials in the Authorization header."""
        from management.services.agent.a2a.catalog import A2AClientService

        service = A2AClientService()
        agent = {
            "id": 1,
            "agent_url": "https://example.com/a2a",
            "protocol_type": "JSONRPC",
            "is_available": True,
            "security_schemes": {
                "jwtAuth": {
                    "httpAuthSecurityScheme": {"scheme": "bearer", "bearerFormat": "jwt"},
                },
            },
            "security_requirements": [{"schemes": {"jwtAuth": {}}}],
            "security_credentials": {"jwtAuth": "eyJhbGciOiJIUzI1NiJ9"},
        }

        async def mock_stream(*args, **kwargs):
            yield {"done": True}

        with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
            mock_db.get_external_agent_by_id.return_value = agent
            with patch("management.services.agent.a2a.catalog.A2AHttpClient") as MockClient:
                mock_client = MockClient.return_value.__aenter__.return_value
                mock_client.post_stream = MagicMock(side_effect=mock_stream)

                events = [
                    event async for event in service.call_agent_streaming(
                        1, "tenant-1", {"role": "user", "parts": []}
                    )
                ]

        assert events == [{"done": True}]
        assert mock_client.post_stream.call_args.args[2]["Authorization"] == "Bearer eyJhbGciOiJIUzI1NiJ9"

    @pytest.mark.asyncio
    async def test_raises_error_when_agent_not_found(self):
        """Test raises error when agent not found."""
        from management.services.agent.a2a.catalog import (
            A2AClientService,
            AgentCallError
        )

        service = A2AClientService()

        with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
            mock_db.get_external_agent_by_id.return_value = None

            with pytest.raises(AgentCallError, match="not found"):
                # Must consume the async generator
                result_gen = service.call_agent_streaming(
                    external_agent_id=999,
                    tenant_id="tenant-1",
                    message={"text": "test"}
                )
                async for _ in result_gen:
                    pass

    @pytest.mark.asyncio
    async def test_raises_error_when_agent_unavailable(self):
        """Test raises error when agent is unavailable."""
        from management.services.agent.a2a.catalog import (
            A2AClientService,
            AgentCallError
        )

        service = A2AClientService()

        mock_agent = {
            "id": 1,
            "name": "Test Agent",
            "agent_url": "https://example.com",
            "is_available": False
        }

        with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
            mock_db.get_external_agent_by_id.return_value = mock_agent

            with pytest.raises(AgentCallError, match="not available"):
                result_gen = service.call_agent_streaming(
                    external_agent_id=1,
                    tenant_id="tenant-1",
                    message={"text": "test"}
                )
                async for _ in result_gen:
                    pass

    @pytest.mark.asyncio
    async def test_raises_error_on_client_error(self):
        """Test raises AgentCallError on client error during streaming."""
        from management.services.agent.a2a.catalog import (
            A2AClientService,
            AgentCallError
        )
        import aiohttp

        service = A2AClientService()

        mock_agent = {
            "id": 1,
            "name": "Test Agent",
            "agent_url": "https://example.com/a2a",
            "is_available": True
        }

        async def mock_stream(*args, **kwargs):
            raise aiohttp.ClientError("Stream failed")
            yield  # Make this an async generator

        with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
            mock_db.get_external_agent_by_id.return_value = mock_agent

            with patch("management.services.agent.a2a.catalog.A2AHttpClient") as MockClient:
                mock_client = MockClient.return_value.__aenter__.return_value
                mock_client.post_stream = mock_stream

                with pytest.raises(AgentCallError) as exc_info:
                    result_gen = service.call_agent_streaming(
                        external_agent_id=1,
                        tenant_id="tenant-1",
                        message={"text": "test"}
                    )
                    async for _ in result_gen:
                        pass

                error_msg = str(exc_info.value)
                assert "Streaming call failed" in error_msg
                assert "Stream failed" in error_msg

    @pytest.mark.asyncio
    async def test_uses_default_protocol_for_streaming(self):
        """Test uses JSON-RPC as default protocol for streaming."""
        from management.services.agent.a2a.catalog import A2AClientService

        service = A2AClientService()

        mock_agent = {
            "id": 1,
            "name": "Test Agent",
            "agent_url": "https://example.com/a2a",
            "protocol_type": None,
            "is_available": True
        }

        async def mock_stream(*args, **kwargs):
            yield {"done": True}

        with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
            mock_db.get_external_agent_by_id.return_value = mock_agent

            with patch("management.services.agent.a2a.catalog.A2AHttpClient") as MockClient:
                mock_client = MockClient.return_value.__aenter__.return_value
                mock_client.post_stream = mock_stream

                result_gen = service.call_agent_streaming(
                    external_agent_id=1,
                    tenant_id="tenant-1",
                    message={"text": "test"}
                )
                events = []
                async for event in result_gen:
                    events.append(event)

                # Verify post_stream was called and yielded results
                assert len(events) == 1


class TestSingletonInstance:
    """Test class for singleton instance."""

    def test_singleton_exists(self):
        """Test that singleton instance exists."""
        from management.services.agent.a2a.catalog import a2a_client_service

        assert a2a_client_service is not None


class TestDiscoverFromUrlHashGeneration:
    """Additional tests for hash-based agent ID generation in discover_from_url."""

    @pytest.mark.asyncio
    async def test_generates_hash_based_agent_id_with_no_name(self):
        """Test generates hash-based agent_id when card has no ID fields and no name."""
        from management.services.agent.a2a.catalog import A2AClientService

        service = A2AClientService()

        mock_card = {
            "description": "A test agent with no name"
            # No agent_id, id, endpoint_id, or name
        }

        mock_result = {"id": 1, "name": "unknown-abc12345"}

        with patch("management.services.agent.a2a.catalog.A2AHttpClient") as MockClient:
            mock_client = MockClient.return_value.__aenter__.return_value
            mock_client.get_json = AsyncMock(return_value=mock_card)

            with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
                mock_db.create_external_agent_from_url.return_value = mock_result

                await service.discover_from_url(
                    url="https://example.com/agent.json",
                    tenant_id="tenant-1",
                    user_id="user-1"
                )

                call_kwargs = mock_db.create_external_agent_from_url.call_args[1]
                # Should generate a hash-based name like "unknown-xxxxx"
                assert call_kwargs["name"].startswith("unknown-")
                assert len(call_kwargs["name"]) >= 15  # "unknown-" plus 8-char hash


class TestDiscoverFromUrlExceptionHandling:
    """Additional tests for exception handling in discover_from_url."""

    @pytest.mark.asyncio
    async def test_logs_traceback_on_exception(self):
        """Test that exceptions are logged with full traceback."""
        from management.services.agent.a2a.catalog import A2AClientService, AgentDiscoveryError
        import traceback

        service = A2AClientService()

        with patch("management.services.agent.a2a.catalog.A2AHttpClient") as MockClient:
            mock_client = MockClient.return_value.__aenter__.return_value
            mock_client.get_json = AsyncMock(side_effect=RuntimeError("Test error"))

            with patch("management.services.agent.a2a.catalog.logger") as mock_logger:
                with pytest.raises(AgentDiscoveryError) as exc_info:
                    await service.discover_from_url(
                        url="https://example.com/agent.json",
                        tenant_id="tenant-1",
                        user_id="user-1"
                    )

                # Verify error was logged with traceback
                assert mock_logger.error.called
                error_call = mock_logger.error.call_args[0][0]
                assert "Agent discovery failed" in error_call
                assert "RuntimeError" in error_call
                assert "Test error" in error_call


class TestDiscoverFromNacosErrors:
    """Additional tests for discover_from_nacos error handling."""

    @pytest.mark.asyncio
    async def test_collects_errors_from_failed_discoveries(self):
        """Test that errors from individual agent discoveries are collected."""
        from management.services.agent.a2a.catalog import A2AClientService

        service = A2AClientService()

        mock_nacos_config = {
            "config_id": "config-1",
            "is_active": True,
            "namespace_id": "public"
        }

        with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
            mock_db.get_nacos_config_by_id.return_value = mock_nacos_config
            mock_db.update_nacos_config_last_scan.return_value = None

            with patch.object(service, "_discover_single_from_nacos") as mock_discover:
                # First succeeds, second fails, third succeeds
                mock_discover.side_effect = [
                    {"id": 1, "name": "Agent 1"},
                    Exception("Agent 2 failed"),
                    {"id": 3, "name": "Agent 3"}
                ]

                result = await service.discover_from_nacos(
                    nacos_config_id="config-1",
                    agent_names=["agent-1", "agent-2", "agent-3"],
                    tenant_id="tenant-1",
                    user_id="user-1"
                )

                assert len(result) == 2
                assert result[0]["name"] == "Agent 1"
                assert result[1]["name"] == "Agent 3"


class TestDiscoverSingleFromNacosDetailed:
    """Detailed tests for _discover_single_from_nacos method."""

    @pytest.mark.asyncio
    async def test_returns_none_when_no_agent_url_in_response(self):
        """Test returns None when query_a2a_agent returns data without agent_url."""
        from management.services.agent.a2a.catalog import A2AClientService

        service = A2AClientService()

        mock_nacos_config = {
            "config_id": "config-1",
            "nacos_addr": "http://nacos:8848"
        }

        # Agent info without agent_url
        mock_agent_info = {
            "metadata": {}  # No agent_url or url
        }

        mock_client = AsyncMock()
        mock_client.query_a2a_agent = AsyncMock(return_value=mock_agent_info)
        mock_client.close = AsyncMock()

        mock_nacos_module = MagicMock()
        mock_nacos_module.NacosClient.return_value = mock_client

        with patch.dict(sys.modules, {"management.services.agent.a2a.nacos": mock_nacos_module}):
            result = await service._discover_single_from_nacos(
                nacos_config=mock_nacos_config,
                agent_name="test-agent",
                namespace="public",
                tenant_id="tenant-1",
                user_id="user-1"
            )

            assert result is None

    @pytest.mark.asyncio
    async def test_uses_agent_url_from_nacos_response(self):
        """Test uses agent_url from Nacos query_a2a_agent response."""
        from management.services.agent.a2a.catalog import A2AClientService

        service = A2AClientService()

        mock_nacos_config = {
            "config_id": "config-1",
            "nacos_addr": "http://nacos:8848"
        }

        mock_agent_info = {
            "agent_url": "https://example.com/agent",
            "metadata": {"a2a_card_url": "https://example.com/agent.json"}
        }

        # Return a valid card with supportedInterfaces on first call
        mock_card = {
            "name": "Test Agent",
            "description": "Test Agent from Nacos",
            "supportedInterfaces": [
                {"protocolBinding": "http-json-rpc", "url": "https://example.com/v1"}
            ]
        }

        mock_client = AsyncMock()
        mock_client.query_a2a_agent = AsyncMock(return_value=mock_agent_info)
        mock_client.close = AsyncMock()

        mock_nacos_module = MagicMock()
        mock_nacos_module.NacosClient.return_value = mock_client

        with patch.dict(sys.modules, {"management.services.agent.a2a.nacos": mock_nacos_module}):
            with patch("management.services.agent.a2a.catalog.A2AHttpClient") as MockClient:
                mock_http = MockClient.return_value.__aenter__.return_value
                mock_http.get_json = AsyncMock(return_value=mock_card)

                with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
                    mock_db.create_external_agent_from_nacos.return_value = {"id": 1}

                    result = await service._discover_single_from_nacos(
                        nacos_config=mock_nacos_config,
                        agent_name="test-agent",
                        namespace="public",
                        tenant_id="tenant-1",
                        user_id="user-1"
                    )

                    assert result is not None
                    # Verify the agent card was fetched (URL is constructed from agent_url)
                    mock_http.get_json.assert_called()
                    # Check that query_a2a_agent was called
                    mock_client.query_a2a_agent.assert_called_once_with("test-agent", "public")

    @pytest.mark.asyncio
    async def test_handles_client_close_error(self):
        """Test handles errors during Nacos client close gracefully."""
        from management.services.agent.a2a.catalog import A2AClientService

        service = A2AClientService()

        mock_nacos_config = {
            "config_id": "config-1",
            "nacos_addr": "http://nacos:8848"
        }

        mock_agent_info = {
            "agent_url": "https://example.com/agent",
            "metadata": {"a2a_card_url": "https://example.com/agent.json"}
        }

        mock_card = {"name": "Test Agent"}

        mock_client = AsyncMock()
        mock_client.query_a2a_agent = AsyncMock(return_value=mock_agent_info)
        mock_client.close = AsyncMock(side_effect=Exception("Close failed"))

        mock_nacos_module = MagicMock()
        mock_nacos_module.NacosClient.return_value = mock_client

        with patch.dict(sys.modules, {"management.services.agent.a2a.nacos": mock_nacos_module}):
            with patch("management.services.agent.a2a.catalog.A2AHttpClient") as MockClient:
                mock_http = MockClient.return_value.__aenter__.return_value
                mock_http.get_json = AsyncMock(return_value=mock_card)

                with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
                    mock_db.create_external_agent_from_nacos.return_value = {"id": 1}

                    # Should not raise even if close fails
                    result = await service._discover_single_from_nacos(
                        nacos_config=mock_nacos_config,
                        agent_name="test-agent",
                        namespace="public",
                        tenant_id="tenant-1",
                        user_id="user-1"
                    )

                    assert result is not None


class TestRefreshAgentCardErrors:
    """Additional tests for refresh_agent_card error handling."""

    @pytest.mark.asyncio
    async def test_updates_availability_on_client_error(self):
        """Test updates agent availability to False on ClientError."""
        from management.services.agent.a2a.catalog import (
            A2AClientService,
            AgentDiscoveryError
        )
        import aiohttp

        service = A2AClientService()

        mock_agent = {
            "id": 1,
            "name": "Test Agent",
            "source_url": "https://example.com/agent.json"
        }

        async def mock_get_json(*args, **kwargs):
            raise aiohttp.ClientError("Network error")

        with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
            mock_db.get_external_agent_by_id.return_value = mock_agent

            with patch("management.services.agent.a2a.catalog.A2AHttpClient") as MockClient:
                mock_client = MockClient.return_value.__aenter__.return_value
                mock_client.get_json = mock_get_json

                with pytest.raises(AgentDiscoveryError) as exc_info:
                    await service.refresh_agent_card(
                        external_agent_id=1,
                        tenant_id="tenant-1",
                        user_id="user-1"
                    )

                assert "Failed to refresh" in str(exc_info.value)

                # Verify availability was updated to False
                mock_db.update_agent_availability.assert_called_once_with(
                    external_agent_id=1,
                    tenant_id="tenant-1",
                    is_available=False,
                    check_result="ERROR"
                )

    @pytest.mark.asyncio
    async def test_raises_error_when_source_url_missing(self):
        """Test raises error when agent has no source URL."""
        from management.services.agent.a2a.catalog import (
            A2AClientService,
            AgentDiscoveryError
        )

        service = A2AClientService()

        mock_agent = {
            "id": 1,
            "name": "Test Agent"
            # No source_url
        }

        with patch("management.services.agent.a2a.catalog.a2a_agent_db") as mock_db:
            mock_db.get_external_agent_by_id.return_value = mock_agent

            with pytest.raises(AgentDiscoveryError, match="No source URL"):
                await service.refresh_agent_card(
                    external_agent_id=1,
                    tenant_id="tenant-1",
                    user_id="user-1"
                )




@pytest.mark.asyncio
async def test_url_discovery_timeout_propagates_without_database_write():
    from management.services.agent.a2a.catalog import A2AClientService

    with patch("management.services.agent.a2a.catalog.A2AHttpClient") as http, \
            patch("management.services.agent.a2a.catalog.a2a_agent_db") as db:
        http.return_value.__aenter__.return_value.get_json = AsyncMock(side_effect=asyncio.TimeoutError())
        with pytest.raises(asyncio.TimeoutError):
            await A2AClientService().discover_from_url("https://example.com/card", "tenant", "user")
        http.assert_called_once_with(timeout=10.0, max_retries=1, ssl_verify=True)
        db.create_external_agent_from_url.assert_not_called()
