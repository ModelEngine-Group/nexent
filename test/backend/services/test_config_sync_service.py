# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import sys
import types
import importlib
from unittest.mock import patch, MagicMock, call

import pytest

# Patch boto3 and other dependencies before importing anything from backend
boto3_module = types.ModuleType("boto3")
boto3_module.__spec__ = importlib.machinery.ModuleSpec("boto3", loader=None)
boto3_module.client = MagicMock()
sys.modules["boto3"] = boto3_module

# Apply critical patches before importing any modules
# This prevents real AWS/MinIO/Elasticsearch calls during import
patch('botocore.client.BaseClient._make_api_call', return_value={}).start()

# Patch storage factory and MinIO config validation to avoid errors during initialization
# These patches must be started before any imports that use MinioClient
storage_client_mock = MagicMock()
minio_client_mock = MagicMock()
minio_client_mock._ensure_bucket_exists = MagicMock()
minio_client_mock.client = MagicMock()

# Mock the entire MinIOStorageConfig class to avoid validation
minio_config_mock = MagicMock()
minio_config_mock.validate = MagicMock()

if 'consts' in sys.modules and not hasattr(sys.modules['consts'], '__path__'):
    sys.modules.pop('consts', None)

database_client_module = types.ModuleType('infrastructure.rdb.client')
database_client_module.MinioClient = MagicMock()
database_client_module.minio_client = minio_client_mock
database_client_module.as_dict = MagicMock(side_effect=lambda value: value)
database_client_module.db_client = MagicMock()
database_client_module.db_client.clean_string_values = MagicMock(side_effect=lambda value: value)
database_client_module.get_db_session = MagicMock()
sys.modules['infrastructure.rdb.client'] = database_client_module
sys.modules["infrastructure.object_storage.client"] = sys.modules["infrastructure.rdb.client"]
from test.common.database_stubs import install_serialization_stub
install_serialization_stub(sys.modules["infrastructure.rdb.client"])
from test.common.database_stubs import install_serialization_stub
install_serialization_stub(sys.modules["infrastructure.rdb.client"])
database_package = importlib.import_module('management.db')
setattr(database_package, 'client', database_client_module)
database_model_management_module = types.ModuleType('infrastructure.rdb.model_records')
database_model_management_module.get_model_by_model_id = MagicMock()
database_model_management_module.get_model_id_by_display_name = MagicMock()
database_model_management_module.get_model_records = MagicMock(return_value=[])
sys.modules['infrastructure.rdb.model_records'] = database_model_management_module
backend_database_client_module = sys.modules.get('infrastructure.rdb.client')
if backend_database_client_module is not None and not hasattr(backend_database_client_module, 'minio_client'):
    backend_database_client_module.minio_client = minio_client_mock

patch('nexent.storage.storage_client_factory.create_storage_client_from_config',
      return_value=storage_client_mock).start()
patch('nexent.storage.minio_config.MinIOStorageConfig',
      return_value=minio_config_mock).start()
patch('infrastructure.object_storage.client.MinioClient',
      return_value=minio_client_mock).start()
patch('infrastructure.object_storage.client.MinioClient', return_value=minio_client_mock).start()
patch('infrastructure.object_storage.client.minio_client', minio_client_mock, create=True).start()
patch('elasticsearch.Elasticsearch', return_value=MagicMock()).start()

# Import backend modules after all patches are applied
# Use additional context manager to ensure MinioClient is properly mocked during import
with patch('infrastructure.object_storage.client.MinioClient', return_value=minio_client_mock), \
        patch('nexent.storage.minio_config.MinIOStorageConfig', return_value=minio_config_mock):
    from management.services.configuration.tenant.service import (
        handle_model_config,
        save_config_impl,
        load_config_impl,
        build_models_config,
        build_app_config,
        build_model_config,
        get_model_id_for_config,
    )


@pytest.fixture
def service_mocks():
    """Create mocks for service layer dependencies"""
    with patch('management.services.configuration.tenant.service.tenant_config_manager') as mock_tenant_config_manager, \
            patch('management.services.configuration.tenant.service.get_env_key') as mock_get_env_key, \
            patch('management.services.configuration.tenant.service.safe_value') as mock_safe_value, \
            patch('management.services.configuration.tenant.service.get_model_records') as mock_get_model_records, \
            patch('management.services.configuration.tenant.service.get_model_id_by_display_name') as mock_get_model_id, \
            patch('management.services.configuration.tenant.service.get_model_name_from_config') as mock_get_model_name, \
            patch('management.services.configuration.tenant.service.logger') as mock_logger:

        mock_get_model_records.return_value = []
        yield {
            'tenant_config_manager': mock_tenant_config_manager,
            'get_env_key': mock_get_env_key,
            'safe_value': mock_safe_value,
            'get_model_records': mock_get_model_records,
            'get_model_id': mock_get_model_id,
            'get_model_name': mock_get_model_name,
            'logger': mock_logger
        }


class TestHandleModelConfig:
    """Test cases for handle_model_config function"""

    def test_handle_model_config_zero_sets(self, service_mocks):
        """Test handle_model_config when model_id is 0 and config exists (delete then set)"""
        # Setup
        tenant_id = "test_tenant_id"
        user_id = "test_user_id"
        config_key = "LLM_ID"
        model_id = 0
        tenant_config_dict = {"LLM_ID": "123"}

        # Execute
        handle_model_config(tenant_id, user_id, config_key,
                            model_id, tenant_config_dict)

        # Assert
        service_mocks['tenant_config_manager'].delete_single_config.assert_called_once_with(
            tenant_id, config_key)
        service_mocks['tenant_config_manager'].set_single_config.assert_called_once_with(
            user_id, tenant_id, config_key, model_id
        )

    def test_handle_model_config_update_same_value(self, service_mocks):
        """Test handle_model_config when model_id is same as existing"""
        # Setup
        tenant_id = "test_tenant_id"
        user_id = "test_user_id"
        config_key = "LLM_ID"
        model_id = 123
        tenant_config_dict = {"LLM_ID": "123"}

        # Execute
        handle_model_config(tenant_id, user_id, config_key,
                            model_id, tenant_config_dict)

        # Assert
        service_mocks['tenant_config_manager'].update_single_config.assert_called_once_with(
            tenant_id, config_key)
        service_mocks['tenant_config_manager'].delete_single_config.assert_not_called()
        service_mocks['tenant_config_manager'].set_single_config.assert_not_called()

    def test_handle_model_config_none_model_id(self, service_mocks):
        """Test handle_model_config when model_id is None"""
        # Setup
        tenant_id = "test_tenant_id"
        user_id = "test_user_id"
        config_key = "LLM_ID"
        model_id = None
        tenant_config_dict = {"LLM_ID": "123"}

        # Execute
        handle_model_config(tenant_id, user_id, config_key,
                            model_id, tenant_config_dict)

        # Assert
        service_mocks['tenant_config_manager'].delete_single_config.assert_called_once_with(
            tenant_id, config_key)
        service_mocks['tenant_config_manager'].set_single_config.assert_not_called()

class TestSaveConfigImpl:
    """Test cases for save_config_impl function"""

    @pytest.mark.asyncio
    async def test_save_config_impl_success(self, service_mocks):
        """Test successful configuration saving"""
        # Setup
        config = MagicMock()
        config_dict = {
            "app": {
                "name": "Test App",
                "description": "Test Description"
            },
            "models": {
                "llm": {
                    "modelName": "gpt-4",
                    "displayName": "GPT-4",
                    "apiConfig": {
                        "apiKey": "test-api-key",
                        "baseUrl": "https://api.openai.com"
                    }
                },
                "embedding": {
                    "modelName": "text-embedding-ada-002",
                    "displayName": "Ada Embeddings",
                    "dimension": 1536
                }
            }
        }
        config.model_dump.return_value = config_dict

        tenant_id = "test_tenant_id"
        user_id = "test_user_id"

        # Mock tenant config
        service_mocks['tenant_config_manager'].load_config.return_value = {
            "APP_NAME": "Old App Name"
        }

        # Mock get_env_key
        service_mocks['get_env_key'].side_effect = lambda key: key.upper()

        # Mock safe_value
        service_mocks['safe_value'].side_effect = lambda value: str(
            value) if value is not None else ""

        # Mock get_model_id_by_display_name
        service_mocks['get_model_id'].side_effect = [
            "llm-model-id", "embedding-model-id"]

        # Execute
        result = await save_config_impl(config, tenant_id, user_id)

        # Assert
        # save_config_impl returns None, JSONResponse is created in the endpoint
        assert result is None

        # Verify tenant_config_manager calls
        service_mocks['tenant_config_manager'].load_config.assert_called_once_with(
            tenant_id)

        # Verify logger
        service_mocks['logger'].info.assert_called_once_with(
            "Configuration saved successfully")

    @pytest.mark.asyncio
    async def test_save_config_impl_passes_model_type_to_lookup(self, service_mocks):
        config = MagicMock()
        config.model_dump.return_value = {
            "app": {},
            "models": {
                "embedding": {
                    "modelName": "text-embedding-ada-002",
                    "displayName": "Ada Embeddings",
                    "apiConfig": {"apiKey": "k", "baseUrl": "https://api"}
                }
            }
        }

        service_mocks['tenant_config_manager'].load_config.return_value = {}
        service_mocks['get_env_key'].side_effect = lambda key: key.upper()
        service_mocks['safe_value'].side_effect = lambda value: str(value) if value is not None else ""
        service_mocks['get_model_records'].return_value = [{"model_id": 123}]

        await save_config_impl(config, "tenant-id", "user-id")

        service_mocks['get_model_records'].assert_called_once_with(
            {"display_name": "Ada Embeddings", "model_type": "embedding"},
            "tenant-id"
        )

    @pytest.mark.asyncio
    async def test_save_config_impl_non_model_config(self, service_mocks):
        """Test saving configuration with empty model config"""
        # Setup
        config = MagicMock()
        config_dict = {
            "app": {
                "name": ""
            },
            "models": {
                "llm": None,
                "embedding": {}
            }
        }
        config.model_dump.return_value = config_dict

        tenant_id = "test_tenant_id"
        user_id = "test_user_id"

        # Mock tenant config
        service_mocks['tenant_config_manager'].load_config.return_value = {
            "NAME": "Test APP"
        }

        # Mock get_env_key
        service_mocks['get_env_key'].side_effect = lambda key: key.upper()

        # Mock safe_value
        service_mocks['safe_value'].side_effect = lambda value: str(
            value) if value is not None else ""

        # Execute
        result = await save_config_impl(config, tenant_id, user_id)

        # Assert
        assert result is None

        # Verify that no model config handling was done for None model
        service_mocks['get_model_id'].assert_not_called()

    @pytest.mark.asyncio
    async def test_save_config_impl_model_dump_exception(self, service_mocks):
        """Test save_config_impl when config.model_dump() raises exception"""
        # Setup
        config = MagicMock()
        config.model_dump.side_effect = Exception("Serialization failed")

        tenant_id = "test_tenant_id"
        user_id = "test_user_id"

        # Execute and assert exception is raised
        with pytest.raises(Exception) as exc_info:
            await save_config_impl(config, tenant_id, user_id)

        assert "Serialization failed" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_save_config_impl_load_config_exception(self, service_mocks):
        """Test save_config_impl when load_config raises exception"""
        # Setup
        config = MagicMock()
        config_dict = {"app": {"name": "Test App"}}
        config.model_dump.return_value = config_dict

        tenant_id = "test_tenant_id"
        user_id = "test_user_id"

        # Mock load_config to raise exception
        service_mocks['tenant_config_manager'].load_config.side_effect = Exception(
            "Database connection failed")

        # Execute and assert exception is raised
        with pytest.raises(Exception) as exc_info:
            await save_config_impl(config, tenant_id, user_id)

        assert "Database connection failed" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_save_config_impl_get_model_id_exception(self, service_mocks):
        """Test save_config_impl when get_model_id_by_display_name raises exception"""
        # Setup
        config = MagicMock()
        config_dict = {
            "app": {"name": "Test App"},
            "models": {
                "llm": {
                    "modelName": "gpt-4",
                    "displayName": "GPT-4"
                }
            }
        }
        config.model_dump.return_value = config_dict

        tenant_id = "test_tenant_id"
        user_id = "test_user_id"

        # Mock tenant config
        service_mocks['tenant_config_manager'].load_config.return_value = {}

        # Mock get_env_key
        service_mocks['get_env_key'].side_effect = lambda key: key.upper()

        # Mock safe_value
        service_mocks['safe_value'].side_effect = lambda value: str(
            value) if value is not None else ""

        # Mock get_model_id_by_display_name to raise exception
        service_mocks['get_model_id'].side_effect = Exception(
            "Model not found")

        # Execute and assert exception is raised
        with pytest.raises(Exception) as exc_info:
            await save_config_impl(config, tenant_id, user_id)

        assert "Model not found" in str(exc_info.value)

class TestLoadConfigImpl:
    """Test cases for load_config_impl function"""

    @pytest.mark.asyncio
    async def test_load_config_impl_english(self, service_mocks):
        """Test loading configuration with English language"""
        # Setup
        language = "en"
        tenant_id = "test_tenant_id"

        # Mock model configurations
        llm_config = {
            "display_name": "Test LLM",
            "api_key": "test-api-key",
            "base_url": "https://test-url.com"
        }
        service_mocks['tenant_config_manager'].get_model_config.side_effect = [
            llm_config,  # LLM_ID
            {},          # LLM_SECONDARY_ID
            {},          # EMBEDDING_ID
            {},          # MULTI_EMBEDDING_ID
            {},          # RERANK_ID
            {},          # VLM_ID
            {},          # STT_ID
            {}           # TTS_ID
        ]

        # Mock app configurations
        def mock_get_app_config(key, tenant_id=None):
            config_map = {
                "APP_NAME": "Custom App Name",
                "APP_DESCRIPTION": "Custom description",
                "TENANT_NAME": "Test Tenant",
                "DEFAULT_GROUP_ID": "default-group-123",
                "ICON_TYPE": "preset",
                "ICON_KEY": "keyboard",
                "AVATAR_URI": "avatar-uri",
                "CUSTOM_ICON_URL": "https://custom-icon.com",
                "DATAMATE_URL": "https://datamate.example.com"
            }
            return config_map.get(key)

        service_mocks['tenant_config_manager'].get_app_config.side_effect = mock_get_app_config

        # Mock model name conversion to return string values
        service_mocks['get_model_name'].side_effect = [
            "gpt-4",     # LLM_ID
            "",          # LLM_SECONDARY_ID
            "",          # EMBEDDING_ID
            "",          # MULTI_EMBEDDING_ID
            "",          # RERANK_ID
            "",          # VLM_ID
            "",          # STT_ID
            ""           # TTS_ID
        ]

        # Execute
        result = await load_config_impl(language, tenant_id)

        assert result["app"]["tenantName"] == "Test Tenant"
        assert result["app"]["defaultGroupId"] == "default-group-123"
        assert result["app"]["icon"]["type"] == "preset"
        assert result["app"]["icon"]["iconKey"] == "keyboard"
        assert result["app"]["icon"]["avatarUri"] == "avatar-uri"
        assert result["app"]["icon"]["customUrl"] == "https://custom-icon.com"
        assert result["models"]["llm"]["displayName"] == "Test LLM"

    @pytest.mark.asyncio
    async def test_load_config_impl_with_embedding_dimension(self, service_mocks):
        """Test loading configuration with embedding dimension"""
        # Setup
        language = "en"
        tenant_id = "test_tenant_id"

        # Mock model configurations with max_tokens and model_type
        embedding_config = {
            "max_tokens": 1536,
            "model_type": "embedding",
            "base_url": "http://test.com",
            "api_key": "test_key",
            "dimension": 1536
        }
        multi_embedding_config = {
            "max_tokens": 768,
            "model_type": "multi_embedding",
            "base_url": "http://test.com",
            "api_key": "test_key",
            "dimension": 768
        }

        service_mocks['tenant_config_manager'].get_model_config.side_effect = [
            {},          # LLM_ID
            embedding_config,  # EMBEDDING_ID
            multi_embedding_config,  # MULTI_EMBEDDING_ID
            {},          # RERANK_ID
            {},          # VLM_ID
            {},          # STT_ID
            {}           # TTS_ID
        ]

        # Mock app configurations
        service_mocks['tenant_config_manager'].get_app_config.return_value = None

        # Mock model name conversion to return string values
        service_mocks['get_model_name'].side_effect = [
            "",          # LLM_ID
            "text-embedding-ada-002",  # EMBEDDING_ID
            "text-embedding-3-small",  # MULTI_EMBEDDING_ID
            "",          # RERANK_ID
            "",          # VLM_ID
            "",          # STT_ID
            ""           # TTS_ID
        ]

        # Execute
        result = await load_config_impl(language, tenant_id)

        # Check app config
        assert result["app"]["tenantName"] == ""
        assert result["app"]["defaultGroupId"] == ""

        # Check dimension values
        assert result["models"]["embedding"]["dimension"] == 1536
        assert result["models"]["multiEmbedding"]["dimension"] == 768

    @pytest.mark.asyncio
    async def test_load_config_impl_exception(self, service_mocks):
        """Test loading configuration when build_app_config throws an exception"""
        # Setup
        language = "en"
        tenant_id = "test_tenant_id"

        # Mock build_app_config to raise an exception
        with patch('management.services.configuration.tenant.service.build_app_config') as mock_build_app_config:
            mock_build_app_config.side_effect = Exception(
                "Database connection failed")

            # Execute and assert that exception is raised
            with pytest.raises(Exception) as exc_info:
                await load_config_impl(language, tenant_id)

            # Verify the exception message
            assert f"Failed to load config for tenant {tenant_id}." in str(
                exc_info.value)

            # Verify that logger.error was called
            service_mocks['logger'].error.assert_called_once_with(
                f"Failed to load config for tenant {tenant_id}: Database connection failed"
            )

    def test_build_models_config_partial_success(self, service_mocks):
        """Test build_models_config with some successful and some failed configs"""
        # Setup
        tenant_id = "test_tenant_id"

        # Mock get_model_config to succeed for some configs and fail for others
        def side_effect(config_key, tenant_id=None):
            if config_key == "LLM_ID":
                return {
                    "display_name": "Test LLM",
                    "api_key": "test-api-key",
                    "base_url": "https://test-url.com"
                }
            elif config_key == "EMBEDDING_ID":
                raise Exception("Database timeout")
            else:
                return {}

        service_mocks['tenant_config_manager'].get_model_config.side_effect = side_effect

        # Mock model name conversion
        service_mocks['get_model_name'].side_effect = [
            "gpt-4",  # LLM_ID - successful
            "",  # LLM_SECONDARY_ID
            "",  # EMBEDDING_ID - will be empty due to exception
            "",  # MULTI_EMBEDDING_ID
            "",  # RERANK_ID
            "",  # VLM_ID
            "",  # STT_ID
            ""  # TTS_ID
        ]

        # Execute
        result = build_models_config(tenant_id)

        # Assert
        assert isinstance(result, dict)

        # Verify successful config
        assert result["llm"]["displayName"] == "Test LLM"
        assert result["llm"]["apiConfig"]["apiKey"] == ""
        assert result["llm"]["apiConfig"]["hasApiKey"] is True

        # Verify failed config was handled gracefully
        assert result["embedding"]["name"] == ""
        assert result["embedding"]["displayName"] == ""

        # Verify that logger.warning was called for the failed config
        service_mocks['logger'].warning.assert_called_with(
            "Failed to get config for EMBEDDING_ID: Database timeout"
        )

    def test_build_models_config_all_success(self, service_mocks):
        """Test build_models_config with all configurations successful"""
        # Setup
        tenant_id = "test_tenant_id"

        # Mock successful model configurations for all model types
        def side_effect(config_key, tenant_id=None):
            configs = {
                "LLM_ID": {
                    "display_name": "GPT-4",
                    "api_key": "test-key",
                    "base_url": "https://api.openai.com"
                },
                "LLM_SECONDARY_ID": {},
                "EMBEDDING_ID": {
                    "display_name": "Ada Embeddings",
                    "api_key": "test-key",
                    "base_url": "https://api.openai.com",
                    "max_tokens": 1536,
                    "model_type": "embedding"
                },
                "MULTI_EMBEDDING_ID": {},
                "RERANK_ID": {},
                "VLM_ID": {},
                "VLM2_ID": {},
                "VLM3_ID": {},
                "VLM4_ID": {},
                "STT_ID": {},
                "TTS_ID": {}
            }
            return configs.get(config_key, {})

        service_mocks['tenant_config_manager'].get_model_config.side_effect = side_effect

        # Execute
        result = build_models_config(tenant_id)

        # Assert
        assert isinstance(result, dict)
        assert len(result) == 10  # All model types should be present

        # Verify successful configs
        assert result["llm"]["displayName"] == "GPT-4"
        assert result["llm"]["apiConfig"]["apiKey"] == ""
        assert result["llm"]["apiConfig"]["hasApiKey"] is True

        # Verify no warnings were logged (all successful)
        service_mocks['logger'].warning.assert_not_called()

class TestBuildAppConfig:
    """Test cases for build_app_config function"""

    def test_build_app_config_exception_handling(self, service_mocks):
        """Test build_app_config when get_app_config raises exception"""
        # Setup
        language = "en"
        tenant_id = "test_tenant_id"

        # Mock get_app_config to raise exception
        service_mocks['tenant_config_manager'].get_app_config.side_effect = Exception(
            "Database timeout")

        # Execute and assert exception is raised (since this function doesn't handle exceptions internally)
        with pytest.raises(Exception) as exc_info:
            build_app_config(language, tenant_id)

        assert "Database timeout" in str(exc_info.value)

class TestBuildModelConfig:
    """Test cases for build_model_config function"""

    def test_build_model_config_empty_config(self, service_mocks):
        """Test build_model_config with empty/None config"""
        # Test with None
        result = build_model_config(None)
        assert result == {
            "id": None,
            "name": "",
            "displayName": "",
            "apiConfig": {
                "apiKey": "",
                "hasApiKey": False,
                "modelUrl": ""
            }
        }

        # Test with empty dict
        result = build_model_config({})
        assert result == {
            "id": None,
            "name": "",
            "displayName": "",
            "apiConfig": {
                "apiKey": "",
                "hasApiKey": False,
                "modelUrl": ""
            }
        }

    def test_build_model_config_non_embedding_model(self, service_mocks):
        """Test build_model_config with non-embedding model config"""
        # Setup
        model_config = {
            "display_name": "GPT-4",
            "api_key": "test-api-key",
            "base_url": "https://api.openai.com",
            "model_type": "llm",
            "max_tokens": 4096
        }

        # Mock get_model_name_from_config
        service_mocks['get_model_name'].return_value = "gpt-4"

        # Execute
        result = build_model_config(model_config)

        # Assert
        assert result["name"] == "gpt-4"
        assert result["displayName"] == "GPT-4"
        assert result["apiConfig"]["apiKey"] == ""
        assert result["apiConfig"]["hasApiKey"] is True
        assert result["apiConfig"]["modelUrl"] == "https://api.openai.com"
        # Should not have dimension field for non-embedding models
        assert "dimension" not in result

    def test_build_model_config_embedding_model(self, service_mocks):
        """Test build_model_config with embedding model config"""
        # Setup
        model_config = {
            "display_name": "Ada Embeddings",
            "api_key": "test-api-key",
            "base_url": "https://api.openai.com",
            "model_type": "embedding",
            "max_tokens": 1536
        }

        # Mock get_model_name_from_config
        service_mocks['get_model_name'].return_value = "text-embedding-ada-002"

        # Execute
        result = build_model_config(model_config)

        # Assert
        assert result["name"] == "text-embedding-ada-002"
        assert result["displayName"] == "Ada Embeddings"
        assert result["apiConfig"]["apiKey"] == ""
        assert result["apiConfig"]["hasApiKey"] is True
        assert result["apiConfig"]["modelUrl"] == "https://api.openai.com"
        # Should have dimension field for embedding models
        assert result["dimension"] == 1536

    def test_build_model_config_multi_embedding_model(self, service_mocks):
        """Test build_model_config with multi_embedding model config"""
        # Setup
        model_config = {
            "display_name": "Multi Ada Embeddings",
            "api_key": "test-api-key",
            "base_url": "https://api.openai.com",
            "model_type": "multi_embedding",
            "max_tokens": 768
        }

        # Mock get_model_name_from_config
        service_mocks['get_model_name'].return_value = "text-embedding-3-small"

        # Execute
        result = build_model_config(model_config)

        # Assert
        assert result["name"] == "text-embedding-3-small"
        assert result["displayName"] == "Multi Ada Embeddings"
        assert result["apiConfig"]["apiKey"] == ""
        assert result["apiConfig"]["hasApiKey"] is True
        assert result["apiConfig"]["modelUrl"] == "https://api.openai.com"
        # Should have dimension field for multi_embedding models
        assert result["dimension"] == 768

    def test_build_model_config_embedding_without_max_tokens(self, service_mocks):
        """Test build_model_config with embedding model but no max_tokens"""
        # Setup
        model_config = {
            "display_name": "Test Embedding",
            "api_key": "test-key",
            "base_url": "https://test.com",
            "model_type": "embedding"
            # max_tokens is missing
        }

        # Mock get_model_name_from_config
        service_mocks['get_model_name'].return_value = "test-embedding"

        # Execute
        result = build_model_config(model_config)

        # Assert
        assert result["name"] == "test-embedding"
        assert result["displayName"] == "Test Embedding"
        assert result["apiConfig"]["apiKey"] == ""
        assert result["apiConfig"]["hasApiKey"] is True
        assert result["apiConfig"]["modelUrl"] == "https://test.com"
        # Should have dimension field with default value 0
        assert result["dimension"] == 0

    def test_build_model_config_model_type_partial_match(self, service_mocks):
        """Test build_model_config with model_type that partially contains 'embedding'"""
        # Setup
        model_config = {
            "display_name": "Test Model",
            "api_key": "test-key",
            "model_type": "some_embedding_type",  # Contains 'embedding'
            "max_tokens": 512
        }

        # Mock get_model_name_from_config
        service_mocks['get_model_name'].return_value = "test-model"

        # Execute
        result = build_model_config(model_config)

        # Assert
        assert result["name"] == "test-model"
        assert result["displayName"] == "Test Model"
        assert result["apiConfig"]["apiKey"] == ""
        assert result["apiConfig"]["hasApiKey"] is True
        # Should have dimension since model_type contains 'embedding'
        assert result["dimension"] == 512


class TestAdditionalConfigSyncCoverage:
    """Cover lookup and application configuration persistence branches."""

    def test_get_model_id_for_config_returns_none_for_empty_display_name(
        self,
        service_mocks,
    ):
        assert get_model_id_for_config("embedding", "", "tenant-id") is None
        service_mocks["get_model_records"].assert_not_called()
        service_mocks["get_model_id"].assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("existing_value", "new_value", "expected_calls"),
        [
            (None, "created", [call("user-id", "tenant-id", "CUSTOM_URL", "created")]),
            ("unchanged", "unchanged", [call("tenant-id", "CUSTOM_URL")]),
            ("present", "", [call("tenant-id", "CUSTOM_URL")]),
            (
                "old",
                "replacement",
                [
                    call("tenant-id", "CUSTOM_URL"),
                    call("user-id", "tenant-id", "CUSTOM_URL", "replacement"),
                ],
            ),
        ],
    )
    async def test_save_config_impl_persists_app_configuration_changes(
        self,
        service_mocks,
        existing_value,
        new_value,
        expected_calls,
    ):
        config = MagicMock()
        config.model_dump.return_value = {
            "app": {"customUrl": new_value},
            "models": {},
        }
        service_mocks["get_env_key"].return_value = "CUSTOM_URL"
        service_mocks["safe_value"].side_effect = lambda value: value or ""
        service_mocks["tenant_config_manager"].load_config.return_value = (
            {} if existing_value is None else {"CUSTOM_URL": existing_value}
        )

        await save_config_impl(config, "tenant-id", "user-id")

        manager = service_mocks["tenant_config_manager"]
        if existing_value == new_value:
            manager.update_single_config.assert_has_calls(expected_calls)
            manager.delete_single_config.assert_not_called()
            manager.set_single_config.assert_not_called()
        elif existing_value == "":
            manager.delete_single_config.assert_has_calls(expected_calls)
            manager.update_single_config.assert_not_called()
            manager.set_single_config.assert_not_called()
        elif existing_value is None:
            manager.set_single_config.assert_has_calls(expected_calls)
            manager.delete_single_config.assert_not_called()
            manager.update_single_config.assert_not_called()
        else:
            manager.delete_single_config.assert_has_calls(expected_calls[:1])
            manager.set_single_config.assert_has_calls(expected_calls[1:])
            manager.update_single_config.assert_not_called()
