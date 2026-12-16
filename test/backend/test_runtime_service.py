# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import os
import sys
import asyncio
import logging
import runpy
import types
from unittest.mock import patch, MagicMock, AsyncMock, call

import pytest

# Dynamically determine the backend path - MUST BE FIRST
current_dir = os.path.dirname(os.path.abspath(__file__))
backend_dir = os.path.abspath(os.path.join(current_dir, "../../backend"))
sys.path.insert(0, backend_dir)

# Patch environment variables before any imports that might use them
# Environment variables are now configured in conftest.py

# Mock boto3 and dotenv before importing the module under test
boto3_mock = MagicMock()
minio_client_mock = MagicMock()
sys.modules['boto3'] = boto3_mock
sys.modules['dotenv'] = MagicMock(load_dotenv=MagicMock())

# Mock nexent modules before importing modules that use them
nexent_mock = MagicMock()
sys.modules['nexent'] = nexent_mock
sys.modules['nexent.core'] = MagicMock()
sys.modules['nexent.core.models.embedding_model'] = MagicMock()
sys.modules['nexent.core.nlp'] = MagicMock()
sys.modules['nexent.core.nlp.tokenizer'] = MagicMock()

# Stub nexent.core.models.* required by attachment_utils and file_management_service
nexent_core_models_pkg = types.ModuleType("nexent.core.models")
nexent_core_models_pkg.__path__ = []  # Mark as package for submodule imports
sys.modules["nexent.core.models"] = nexent_core_models_pkg

openai_long_ctx_mod = types.ModuleType(
    "nexent.core.models.openai_long_context_model"
)


class OpenAILongContextModel:
    def __init__(self, *args, **kwargs):
        pass


openai_long_ctx_mod.OpenAILongContextModel = OpenAILongContextModel
sys.modules[
    "nexent.core.models.openai_long_context_model"
] = openai_long_ctx_mod
nexent_core_models_pkg.OpenAILongContextModel = OpenAILongContextModel

openai_vlm_mod = types.ModuleType("nexent.core.models.openai_vlm")


class OpenAIVLModel:
    def __init__(self, *args, **kwargs):
        pass


openai_vlm_mod.OpenAIVLModel = OpenAIVLModel
sys.modules["nexent.core.models.openai_vlm"] = openai_vlm_mod
nexent_core_models_pkg.OpenAIVLModel = OpenAIVLModel

# Create stub vector database modules to satisfy imports
vector_db_module = types.ModuleType("nexent.vector_database")
vector_db_module.__path__ = []  # Mark as package
vector_db_base_module = types.ModuleType("nexent.vector_database.base")

class MockVectorDatabaseCore:
    def __init__(self, *args, **kwargs):
        pass

vector_db_base_module.VectorDatabaseCore = MockVectorDatabaseCore

vector_db_es_module = types.ModuleType("nexent.vector_database.elasticsearch_core")

class MockElasticSearchCore:
    def __init__(self, *args, **kwargs):
        pass

vector_db_es_module.ElasticSearchCore = MockElasticSearchCore

sys.modules['nexent.vector_database'] = vector_db_module
sys.modules['nexent.vector_database.base'] = vector_db_base_module
sys.modules['nexent.vector_database.elasticsearch_core'] = vector_db_es_module
setattr(vector_db_module, "base", vector_db_base_module)
setattr(vector_db_module, "elasticsearch_core", vector_db_es_module)

sys.modules['nexent.core.agents'] = MagicMock()
sys.modules['nexent.core.agents.contracts.config'] = MagicMock()
sys.modules['nexent.storage.storage_client_factory'] = MagicMock()

# Patch storage factory and MinIO config validation to avoid errors during initialization
# These patches must be started before any imports that use MinioClient
storage_client_mock = MagicMock()
patch('nexent.storage.storage_client_factory.create_storage_client_from_config', return_value=storage_client_mock).start()
patch('nexent.storage.minio_config.MinIOStorageConfig.validate', lambda self: None).start()
patch('infrastructure.object_storage.client.MinioClient', return_value=minio_client_mock).start()

# Pre-inject a stubbed base_app to avoid import side effects
backend_pkg = types.ModuleType("backend")
apps_pkg = types.ModuleType("backend.apps")
base_app_mod = types.ModuleType("backend.apps.base_app")
base_app_mod.app = MagicMock()

# Stub logging_utils so runtime_service can import get_uvicorn_logging_config
# (it was migrated from configure_logging to dictConfig)
logging_utils_mod = types.ModuleType("infrastructure.web.logging")
logging_utils_mod.configure_logging = MagicMock()
logging_utils_mod.configure_elasticsearch_logging = MagicMock()
logging_utils_mod.get_uvicorn_logging_config = MagicMock(
    return_value={"version": 1, "disable_existing_loggers": False, "formatters": {}, "handlers": {}, "root": {"level": "INFO", "handlers": []}}
)
utils_mod = types.ModuleType("utils")
utils_mod.logging_utils = logging_utils_mod

# Install stubs into sys.modules
sys.modules.setdefault("backend", backend_pkg)
sys.modules["backend.apps"] = apps_pkg
sys.modules["backend.apps.base_app"] = base_app_mod
sys.modules.setdefault("utils", utils_mod)
sys.modules["infrastructure.web.logging"] = logging_utils_mod

# Also stub non-namespaced imports used by the application
apps_pkg_flat = types.ModuleType("apps")
base_app_mod_flat = types.ModuleType("runtime.api.application")
base_app_mod_flat.app = MagicMock()
sys.modules["apps"] = apps_pkg_flat
sys.modules["runtime.api.application"] = base_app_mod_flat
setattr(apps_pkg_flat, "runtime_app", base_app_mod_flat)

# Wire package attributes
setattr(backend_pkg, "apps", apps_pkg)
setattr(apps_pkg, "runtime_app", base_app_mod)


class TestMainServiceModuleIntegration:
    """Integration tests for runtime_service module dependencies"""

    RUNTIME_LOGGING_CONFIG = {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {},
        "handlers": {},
        "root": {"level": "INFO", "handlers": []},
    }

    def test_logging_configuration_wires_model_calls_and_interface_errors(self):
        """Both logging call sites must enable model and interface diagnostics.

        Model-layer loggers are routed to nexent_model_call.log only when the
        service passes categories=["runtime", "model_call"]; dropping it would
        silently send model I/O records nowhere. Covers the import-time
        dictConfig and the uvicorn.run log_config.
        """
        root = logging.getLogger()
        saved_handlers = list(root.handlers)
        saved_level = root.level
        expected_call = call(categories=["runtime", "model_call"], interface_error_service="runtime")
        try:
            with patch(
                'infrastructure.web.logging.get_uvicorn_logging_config',
                return_value=self.RUNTIME_LOGGING_CONFIG,
            ) as mock_get_config, patch(
                'infrastructure.web.logging.configure_elasticsearch_logging'
            ) as mock_configure_es, patch('uvicorn.run') as mock_uvicorn_run:
                runpy.run_module("runtime.launcher", run_name="__main__")
        finally:
            # The executed module reconfigures the root logger; restore it so
            # this test does not leak logging state into the rest of the suite.
            root.handlers[:] = saved_handlers
            root.setLevel(saved_level)

        assert mock_get_config.call_args_list == [expected_call, expected_call]
        mock_configure_es.assert_called_once_with()
        assert mock_uvicorn_run.call_args.kwargs["log_config"] is self.RUNTIME_LOGGING_CONFIG


if __name__ == '__main__':
    pytest.main()
