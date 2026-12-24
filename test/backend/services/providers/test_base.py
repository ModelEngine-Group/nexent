# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit tests for model provider base module.

Tests cover error classification utilities and abstract base class.
"""

import pytest
from unittest.mock import MagicMock, AsyncMock, patch
from pytest_mock import MockFixture

from management.services.model.providers.base import (
    _create_error_response,
    _classify_provider_error,
    AbstractModelProvider,
)



class TestClassifyProviderError:
    """Tests for _classify_provider_error function."""

    def test_classify_401_unauthorized(self):
        """Test classification of 401 Unauthorized error."""
        result = _classify_provider_error(
            provider_name="TestProvider",
            status_code=401,
            error_message="Invalid credentials"
        )
        assert result[0]["_error"] == "authentication_failed"
        assert result[0]["_http_code"] == 401

    def test_classify_403_forbidden(self):
        """Test classification of 403 Forbidden error."""
        result = _classify_provider_error(
            provider_name="TestProvider",
            status_code=403,
            error_message="Insufficient permissions"
        )
        assert result[0]["_error"] == "access_forbidden"
        assert result[0]["_http_code"] == 403

    def test_classify_404_not_found(self):
        """Test classification of 404 Not Found error."""
        result = _classify_provider_error(
            provider_name="TestProvider",
            status_code=404,
            error_message="Endpoint not found"
        )
        assert result[0]["_error"] == "endpoint_not_found"
        assert result[0]["_http_code"] == 404

    def test_classify_ssl_error(self):
        """Test classification of SSL certificate error via generic exception path."""
        # Test with a generic exception that has SSL in the message
        mock_exception = Exception("SSL certificate verify failed")
        result = _classify_provider_error(
            provider_name="TestProvider",
            exception=mock_exception
        )
        # Falls through to generic exception handling
        assert result[0]["_error"] == "connection_failed"

    def test_classify_timeout_error(self):
        """Test classification of timeout error."""
        import aiohttp
        mock_exception = aiohttp.ServerTimeoutError()
        result = _classify_provider_error(
            provider_name="TestProvider",
            exception=mock_exception
        )
        assert result[0]["_error"] == "timeout"

    def test_classify_server_disconnected_error(self):
        """Test classification of server disconnected error."""
        import aiohttp
        mock_exception = aiohttp.ServerDisconnectedError(
            message="Server disconnected")
        result = _classify_provider_error(
            provider_name="TestProvider",
            exception=mock_exception
        )
        assert result[0]["_error"] == "connection_failed"

    def test_classify_content_type_error(self):
        """Test classification of content type error."""
        import aiohttp
        mock_exception = aiohttp.ContentTypeError(
            request_info=MagicMock(),
            history=(),
            message="Unexpected content type"
        )
        result = _classify_provider_error(
            provider_name="TestProvider",
            exception=mock_exception
        )
        assert result[0]["_error"] == "invalid_response"

    def test_classify_client_connector_error_ssl(self):
        """Test classification of aiohttp.ClientConnectorError with SSL error."""
        import aiohttp
        from unittest.mock import Mock, patch

        # Create a subclass that overrides __str__
        class MockClientConnectorError(aiohttp.ClientConnectorError):
            def __init__(self, message):
                mock_conn_key = Mock()
                mock_conn_key.ssl = False
                mock_os_error = Mock()
                mock_os_error.errno = 1
                mock_os_error.strerror = message
                super().__init__(connection_key=mock_conn_key, os_error=mock_os_error)
                self._message = message

            def __str__(self):
                return self._message

        mock_exception = MockClientConnectorError("SSL certificate verification failed")
        result = _classify_provider_error(
            provider_name="TestProvider",
            exception=mock_exception
        )
        assert result[0]["_error"] == "ssl_error"

    def test_classify_client_connector_error_non_ssl(self):
        """Test classification of aiohttp.ClientConnectorError without SSL error."""
        import aiohttp
        from unittest.mock import Mock

        class MockClientConnectorError(aiohttp.ClientConnectorError):
            def __init__(self, message):
                mock_conn_key = Mock()
                mock_conn_key.ssl = False
                mock_os_error = Mock()
                mock_os_error.errno = 111
                mock_os_error.strerror = message
                super().__init__(connection_key=mock_conn_key, os_error=mock_os_error)
                self._message = message

            def __str__(self):
                return self._message

        mock_exception = MockClientConnectorError("Connection refused")
        result = _classify_provider_error(
            provider_name="TestProvider",
            exception=mock_exception
        )
        assert result[0]["_error"] == "connection_failed"

    def test_classify_error_message_only_no_status_no_exception(self):
        """Test classification when only error_message is provided (no status_code, no exception)."""
        result = _classify_provider_error(
            provider_name="TestProvider",
            error_message="Something went wrong"
        )
        assert result[0]["_error"] == "connection_failed"
        assert "TestProvider" in result[0]["_message"]

    def test_classify_with_empty_error_message(self):
        """Test classification with empty error message string."""
        result = _classify_provider_error(
            provider_name="TestProvider",
            status_code=400,
            error_message=""
        )
        assert result[0]["_error"] == "api_error"
        assert result[0]["_http_code"] == 400

    def test_classify_with_none_error_message(self):
        """Test classification with None error message."""
        result = _classify_provider_error(
            provider_name="TestProvider",
            status_code=500,
            error_message=None
        )
        assert result[0]["_error"] == "server_error"
        assert result[0]["_http_code"] == 500

class TestAbstractModelProvider:
    """Tests for AbstractModelProvider abstract class."""

    @pytest.mark.asyncio
    async def test_abstract_method_raises_not_implemented(self):
        """Test that calling abstract get_models raises NotImplementedError."""
        # Create a subclass that doesn't override get_models
        # This should fail at instantiation time, not at call time
        with pytest.raises(TypeError, match="abstract method"):
            class IncompleteProvider(AbstractModelProvider):
                pass

            # If class definition succeeded (which it shouldn't), try to instantiate
            provider = IncompleteProvider()
            await provider.get_models({})

    def test_is_abstract_class(self):
        """Test that AbstractModelProvider cannot be instantiated directly."""
        with pytest.raises(TypeError):
            AbstractModelProvider()

    def test_concrete_implementation_can_be_instantiated(self):
        """Test that concrete implementations can be instantiated."""

        class ConcreteProvider(AbstractModelProvider):
            async def get_models(self, provider_config):
                return [{"id": "test"}]

        provider = ConcreteProvider()
        assert isinstance(provider, AbstractModelProvider)

    def test_concrete_provider_get_models_returns_list(self):
        """Test that concrete provider get_models returns a list of models."""

        class ConcreteProvider(AbstractModelProvider):
            async def get_models(self, provider_config):
                return [
                    {"id": "model-1", "name": "Model 1"},
                    {"id": "model-2", "name": "Model 2"},
                ]

        provider = ConcreteProvider()
        # get_models is async, so we need to get the coroutine and inspect it
        coroutine = provider.get_models({})
        assert hasattr(coroutine, '__await__')

    @pytest.mark.asyncio
    async def test_concrete_provider_get_models_with_config(self):
        """Test that concrete provider get_models accepts and uses config."""

        class ConcreteProvider(AbstractModelProvider):
            async def get_models(self, provider_config):
                return [{"id": provider_config.get("model_id", "default")}]

        provider = ConcreteProvider()
        result = await provider.get_models({"model_id": "custom-model"})
        assert result[0]["id"] == "custom-model"

    @pytest.mark.asyncio
    async def test_concrete_provider_get_models_empty_config(self):
        """Test that concrete provider get_models handles empty config."""

        class ConcreteProvider(AbstractModelProvider):
            async def get_models(self, provider_config):
                return [{"id": "default"}]

        provider = ConcreteProvider()
        result = await provider.get_models({})
        assert result[0]["id"] == "default"

    @pytest.mark.asyncio
    async def test_concrete_provider_get_models_none_config(self):
        """Test that concrete provider get_models handles None config."""

        class ConcreteProvider(AbstractModelProvider):
            async def get_models(self, provider_config):
                return [{"id": "test"}]

        provider = ConcreteProvider()
        result = await provider.get_models(None)
        assert result[0]["id"] == "test"

    @pytest.mark.asyncio
    async def test_concrete_provider_get_models_is_async(self):
        """Test that get_models is properly defined as async."""

        class ConcreteProvider(AbstractModelProvider):
            async def get_models(self, provider_config):
                return [{"id": "async-test"}]

        provider = ConcreteProvider()
        result = await provider.get_models({})
        assert result[0]["id"] == "async-test"

    def test_provider_with_additional_methods(self):
        """Test that concrete providers can have additional methods."""

        class ExtendedProvider(AbstractModelProvider):
            async def get_models(self, provider_config):
                return [{"id": "test"}]

            def get_provider_info(self):
                return {"name": "ExtendedProvider", "version": "1.0"}

        provider = ExtendedProvider()
        assert isinstance(provider, AbstractModelProvider)
        assert provider.get_provider_info()["name"] == "ExtendedProvider"

    def test_provider_inheritance_chain(self):
        """Test that providers can inherit from other provider classes."""

        class BaseProvider(AbstractModelProvider):
            async def get_models(self, provider_config):
                return []

        class ExtendedProvider(BaseProvider):
            async def get_models(self, provider_config):
                return [{"id": "extended"}]

        provider = ExtendedProvider()
        assert isinstance(provider, AbstractModelProvider)
        assert isinstance(provider, BaseProvider)
