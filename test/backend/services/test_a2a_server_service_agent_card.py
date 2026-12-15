# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""
Unit tests for A2A Server Service - Agent Card operations.

This module contains tests for:
- get_agent_card method
- _resolve_base_url, _resolve_agent_url methods
- _build_agent_card_base, _build_supported_interfaces, _build_skills_from_agent methods
"""
import pytest
from unittest.mock import MagicMock, patch


# Mock database modules before importing the service
import sys
_agent_db_mock = MagicMock()
sys.modules['management.db.agent.repository'] = _agent_db_mock
sys.modules['management.db.agent.repository'] = _agent_db_mock


class TestResolveBaseUrl:
    """Test class for _resolve_base_url method."""

    def test_uses_northbound_url(self):
        """Test uses NORTHBOUND_EXTERNAL_URL when use_northbound=True."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()

        with patch("management.services.agent.a2a.service.CONFIGURED_NORTHBOUND_EXTERNAL_URL", "https://api.example.com"):
            result = service._resolve_base_url(use_northbound=True, base_url="https://other.com")
            assert result == "https://api.example.com"

    def test_returns_empty_when_no_url(self):
        """Test returns empty string when no URL available."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()

        with patch("management.services.agent.a2a.service.CONFIGURED_NORTHBOUND_EXTERNAL_URL", ""):
            result = service._resolve_base_url(use_northbound=True, base_url=None)
            assert result == ""


class TestResolveAgentUrl:
    """Test class for _resolve_agent_url method."""

    def test_prefers_stored_url(self):
        """Test prefers stored URL over base."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()

        result = service._resolve_agent_url(
            stored_url="https://stored.com",
            effective_base="https://base.com"
        )
        assert result == "https://stored.com"

    def test_handles_empty_base(self):
        """Test handles empty base URL."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()

        result = service._resolve_agent_url(
            stored_url=None,
            effective_base=""
        )
        assert result == ""


class TestBuildAgentCardBase:
    """Test class for _build_agent_card_base method."""

class TestBuildSupportedInterfaces:
    """Test class for _build_supported_interfaces method."""

class TestBuildSkillsFromAgent:
    """Test class for _build_skills_from_agent method."""

class TestGetAgentCard:
    """Test class for get_agent_card method."""

    def test_raises_error_when_not_found(self):
        """Test raises error when endpoint not found."""
        from management.services.agent.a2a.service import (
            A2AServerService,
            EndpointNotFoundError
        )

        service = A2AServerService()

        with patch("management.services.agent.a2a.service.a2a_agent_db") as mock_db:
            mock_db.get_server_agent_by_endpoint.return_value = None

            with pytest.raises(EndpointNotFoundError) as exc_info:
                service.get_agent_card("nonexistent")

            assert "not found" in str(exc_info.value)

    def test_raises_error_when_disabled(self):
        """Test raises error when endpoint is disabled."""
        from management.services.agent.a2a.service import (
            A2AServerService,
            EndpointNotFoundError
        )

        service = A2AServerService()

        mock_agent = {
            "endpoint_id": "test-endpoint",
            "is_enabled": False
        }

        with patch("management.services.agent.a2a.service.a2a_agent_db") as mock_db:
            mock_db.get_server_agent_by_endpoint.return_value = mock_agent

            with pytest.raises(EndpointNotFoundError) as exc_info:
                service.get_agent_card("test-endpoint")

            assert "not enabled" in str(exc_info.value)

    @pytest.mark.parametrize(
        "configured,expected",
        [
            ("", "https://web.example:3000/team/web"),
            ("https://api.example.com/edge", "https://api.example.com/edge"),
        ],
    )
    def test_returns_agent_card(self, configured, expected):
        """Test returns valid agent card."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()

        mock_server_agent = {
            "endpoint_id": "test-endpoint",
            "agent_id": 1,
            "tenant_id": "tenant-1",
            "is_enabled": True,
            "name": "Test Agent",
            "description": "A test agent",
            "version": "1.0.0",
            "streaming": False
        }

        mock_agent_info = {
            "name": "Test Agent",
            "description": "A test agent"
        }

        with patch("management.services.agent.a2a.service.a2a_agent_db") as mock_db:
            mock_db.get_server_agent_by_endpoint.return_value = mock_server_agent
            mock_db.search_agent_info_by_agent_id.return_value = mock_agent_info

            with patch("management.services.agent.a2a.service.CONFIGURED_NORTHBOUND_EXTERNAL_URL", configured):
                result = service.get_agent_card("test-endpoint", base_url="https://web.example:3000/team/web")

                assert result["name"] == "Test Agent"
                assert result["capabilities"]["streaming"] is True
                assert result["provider"]["url"] == expected
                assert result["url"] == expected
                assert {row["protocolBinding"]: row["url"] for row in result["supportedInterfaces"]} == {
                    "JSONRPC": expected + "/nb/a2a/test-endpoint/v1",
                    "HTTP+JSON": expected + "/nb/a2a/test-endpoint",
                }
                bearer = result["securitySchemes"]["nexentApiKey"]["httpAuthSecurityScheme"]
                assert bearer["scheme"].lower() == "bearer"
                assert bearer["bearerFormat"] == "Nexent API Key"
                assert result["securityRequirements"] == [{"schemes": {"nexentApiKey": {"list": []}}}]


# =============================================================================
# Extended tests
# =============================================================================

class TestResolveBaseUrlEdgeCases:
    """Extended tests for _resolve_base_url edge cases."""

    def test_resolve_base_url_prefers_northbound_over_base_url(self):
        """Test _resolve_base_url prefers NORTHBOUND_EXTERNAL_URL over base_url."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()

        with patch("management.services.agent.a2a.service.CONFIGURED_NORTHBOUND_EXTERNAL_URL", "https://northbound.example.com"):
            result = service._resolve_base_url(
                use_northbound=True,
                base_url="https://base.example.com"
            )

            assert result == "https://northbound.example.com"

    def test_resolve_base_url_logs_warning_when_empty(self):
        """Test _resolve_base_url logs warning when no URL available."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()

        with patch("management.services.agent.a2a.service.CONFIGURED_NORTHBOUND_EXTERNAL_URL", ""):
            with patch("management.services.agent.a2a.service.logger") as mock_logger:
                result = service._resolve_base_url(
                    use_northbound=False,
                    base_url=None
                )

                assert result == ""
                mock_logger.warning.assert_called_once()


class TestResolveAgentUrlEdgeCases:
    """Extended tests for _resolve_agent_url edge cases."""

class TestBuildAgentCardBaseExtended:
    """Extended tests for _build_agent_card_base method."""

    def test_build_agent_card_base_includes_security_fields(self):
        """Test _build_agent_card_base includes security-related fields."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()

        result = service._build_agent_card_base(
            name="Test",
            description="Test",
            version="1.0",
            streaming=True,
            effective_base_url="https://api.example.com",
            supported_interfaces=[],
            agent_url="https://api.example.com",
            agent_info={}
        )

        assert result["securitySchemes"] == {
            "nexentApiKey": {
                "httpAuthSecurityScheme": {
                    "scheme": "Bearer",
                    "bearerFormat": "Nexent API Key",
                    "description": (
                        "Generate an API key in Personal Info on the Nexent instance hosting this agent. "
                        "Send it with each invocation as Authorization: Bearer <key>."
                    ),
                }
            }
        }
        assert result["securityRequirements"] == [{"schemes": {"nexentApiKey": {"list": []}}}]
        assert result["security"] == [{"nexentApiKey": []}]


class TestBuildSkillsFromAgentEdgeCases:
    """Extended tests for _build_skills_from_agent edge cases."""

class TestBuildSupportedInterfacesEdgeCases:
    """Extended tests for _build_supported_interfaces edge cases."""

class TestGetAgentCardWithBaseUrl:
    """Test class for get_agent_card with base_url parameter."""

    def test_get_agent_card_uses_base_url_when_northbound_disabled(self):
        """Test get_agent_card uses provided base_url when use_northbound=False."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()

        mock_server_agent = {
            "endpoint_id": "test-endpoint",
            "agent_id": 1,
            "tenant_id": "tenant-1",
            "is_enabled": True,
            "name": "Test Agent",
            "description": "A test agent",
            "version": "1.0.0",
            "streaming": True,
            "agent_url": None
        }

        mock_agent_info = {
            "name": "Local Agent",
            "description": "Local description"
        }

        with patch("management.services.agent.a2a.service.a2a_agent_db") as mock_db:
            mock_db.get_server_agent_by_endpoint.return_value = mock_server_agent
            mock_db.search_agent_info_by_agent_id.return_value = mock_agent_info

            result = service.get_agent_card(
                "test-endpoint",
                base_url="https://custom.example.com",
                use_northbound=False
            )

            assert result["name"] == "Test Agent"
            supported_ifaces = result.get("supportedInterfaces", [])
            if supported_ifaces:
                assert "/a2a/test-endpoint" in supported_ifaces[0]["url"]
                assert "/nb/a2a" not in supported_ifaces[0]["url"]


class TestGetAgentCardEdgeCases:
    """Test class for get_agent_card edge cases."""

    def test_get_agent_card_with_no_name_uses_fallback(self):
        """Test get_agent_card falls back to agent_info name when server_agent name is None."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()

        mock_server_agent = {
            "endpoint_id": "test-endpoint",
            "agent_id": 1,
            "tenant_id": "tenant-1",
            "is_enabled": True,
            "name": None,  # Name is None, should fallback to agent_info
            "description": None,
            "version": None,
            "streaming": False
        }

        mock_agent_info = {
            "name": "Fallback Agent Name",
            "description": "Fallback description"
        }

        with patch("management.services.agent.a2a.service.a2a_agent_db") as mock_db:
            mock_db.get_server_agent_by_endpoint.return_value = mock_server_agent

            # Mock the management.db.agent.repository module that is imported inside get_agent_card
            mock_agent_db_module = MagicMock()
            mock_agent_db_module.search_agent_info_by_agent_id.return_value = mock_agent_info
            with patch.dict("sys.modules", {"management.db.agent.repository": mock_agent_db_module}):
                with patch("management.services.agent.a2a.service.CONFIGURED_NORTHBOUND_EXTERNAL_URL", "https://api.example.com"):
                    result = service.get_agent_card("test-endpoint")

                    # Verify fallback to agent_info.name
                    assert result["name"] == "Fallback Agent Name"
                    assert result["description"] == "Fallback description"
                    mock_agent_db_module.search_agent_info_by_agent_id.assert_called_once()

    def test_get_agent_card_with_empty_supported_interfaces(self):
        """Test get_agent_card handles empty base_url case."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()

        mock_server_agent = {
            "endpoint_id": "test-endpoint",
            "agent_id": 1,
            "tenant_id": "tenant-1",
            "is_enabled": True,
            "name": "Test Agent",
            "description": "Test",
            "version": "1.0.0",
            "streaming": True,
            "agent_url": None
        }

        mock_agent_info = {
            "name": "Test Agent",
            "description": "Test"
        }

        with patch("management.services.agent.a2a.service.a2a_agent_db") as mock_db:
            mock_db.get_server_agent_by_endpoint.return_value = mock_server_agent
            mock_db.search_agent_info_by_agent_id.return_value = mock_agent_info

            with patch("management.services.agent.a2a.service.CONFIGURED_NORTHBOUND_EXTERNAL_URL", ""):
                result = service.get_agent_card(
                    "test-endpoint",
                    base_url=None,
                    use_northbound=True
                )

                assert result.get("supportedInterfaces", []) == []


class TestGetAgentCardWithCardOverrides:
    """Tests for get_agent_card with card_overrides."""

    def test_get_agent_card_applies_card_overrides(self):
        """Test get_agent_card applies card_overrides from server_agent."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()

        mock_server_agent = {
            "endpoint_id": "test-endpoint",
            "agent_id": 1,
            "tenant_id": "tenant-1",
            "is_enabled": True,
            "name": "Test Agent",
            "description": "Test",
            "version": "1.0.0",
            "streaming": True,
            "agent_url": None,
            "card_overrides": {
                "capabilities": {"streaming": False, "pushNotifications": False},
                "provider": {"organization": "Custom Org"},
                "securitySchemes": {},
                "securityRequirements": [],
                "security": [],
            }
        }

        mock_agent_info = {
            "name": "Test Agent",
            "description": "Test"
        }

        with patch("management.services.agent.a2a.service.a2a_agent_db") as mock_db:
            mock_db.get_server_agent_by_endpoint.return_value = mock_server_agent
            mock_db.search_agent_info_by_agent_id.return_value = mock_agent_info

            with patch("management.services.agent.a2a.service.CONFIGURED_NORTHBOUND_EXTERNAL_URL", "https://api.example.com"):
                result = service.get_agent_card("test-endpoint")

                assert result["capabilities"] == {"streaming": True, "pushNotifications": False}
                assert result["provider"]["organization"] == "Custom Org"
                assert result["securitySchemes"] == {}
                assert result["securityRequirements"] == []
                assert result["security"] == []

    @pytest.mark.parametrize("overrides", [
        {"securitySchemes": {"custom": {"apiKeySecurityScheme": {"location": "header", "name": "X-API-Key"}}},
         "securityRequirements": [{"schemes": {"custom": {"list": []}}}]},
        {"securitySchemes": {"custom": {"httpAuthSecurityScheme": {"scheme": "Basic"}}}},
        {"securitySchemes": {}},
        {"securityRequirements": []},
        {"security": []},
    ])
    def test_custom_authentication_keeps_only_declared_security_fields(self, mocker, overrides):
        from management.services.agent.a2a.service import A2AServerService

        mocker.patch("management.services.agent.a2a.service.a2a_agent_db.get_server_agent_by_endpoint",
                     return_value={"agent_id": 1, "tenant_id": "tenant-1", "is_enabled": True,
                                   "card_overrides": overrides})
        mocker.patch.object(_agent_db_mock, "search_agent_info_by_agent_id", return_value={"name": "test"})

        card = A2AServerService().get_agent_card("test-endpoint", base_url="https://example.test")
        security_fields = {"securitySchemes", "securityRequirements", "security"}
        assert {key: card[key] for key in security_fields if key in card} == overrides
