# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
from test.common.contract_stubs import install_business_constant_stubs
import unittest
import json
import os
import sys
from unittest.mock import MagicMock, patch
from http import HTTPStatus

# Add backend path to sys.path
current_dir = os.path.dirname(os.path.abspath(__file__))
backend_dir = os.path.abspath(os.path.join(current_dir, "../../../backend"))
sys.path.insert(0, backend_dir)

# Mock all external dependencies before any imports
database_client_mock = MagicMock()
database_client_mock.MinioClient = MagicMock()
database_client_mock.get_db_session = MagicMock()
database_client_mock.db_client = MagicMock()
sys.modules['infrastructure.rdb.client'] = database_client_mock
sys.modules["infrastructure.object_storage.client"] = sys.modules["infrastructure.rdb.client"]
from test.common.database_stubs import install_serialization_stub
install_serialization_stub(sys.modules["infrastructure.rdb.client"])
from test.common.database_stubs import install_serialization_stub
install_serialization_stub(sys.modules["infrastructure.rdb.client"])

botocore_client_mock = MagicMock()
sys.modules['botocore.client'] = botocore_client_mock

sys.modules['management.db.configuration.tenant'] = MagicMock()

# Create mock functions
mock_get_current_user_id = MagicMock()
mock_get_selected_knowledge_list = MagicMock()
mock_update_selected_knowledge = MagicMock()

# Create mocked service modules
services_mock = MagicMock()
services_mock.get_selected_knowledge_list = mock_get_selected_knowledge_list
services_mock.update_selected_knowledge = mock_update_selected_knowledge

auth_mock = MagicMock()
auth_mock.get_current_user_id = mock_get_current_user_id

const_mock = MagicMock()
const_mock.DEPLOYMENT_VERSION = 'test_version'
const_mock.APP_VERSION = 'v1.2.3'
const_mock.ENABLE_AIDP_KNOWLEDGE = False
const_mock.ENABLE_AGENT_WORKBENCH = False
const_mock.ENABLE_INVITATION = True
const_mock.HIDE_HOME_PAGE = False
const_mock.NEXENT_AGENT_CORE = 'jiuwen'

sys.modules['services.tenant_config_service'] = services_mock
sys.modules['management.services.permission.identity.session'] = auth_mock
sys.modules['contracts.constants.environment'] = const_mock
install_business_constant_stubs(const_mock)

# Now import FastAPI components and the router
from fastapi import FastAPI
from fastapi.testclient import TestClient
from management.api.configuration.tenant_config import router

# Import the module to directly replace functions
from management.api.configuration import tenant_config as tenant_app

class TestTenantConfigApp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """Set up test client and mocks"""
        # Create FastAPI app and test client
        cls.app = FastAPI()
        cls.app.include_router(router)
        cls.client = TestClient(cls.app)

        # Store references to mocks for easy access
        cls.mock_get_user_id = mock_get_current_user_id
        cls.mock_get_knowledge_list = mock_get_selected_knowledge_list
        cls.mock_update_knowledge = mock_update_selected_knowledge

        # Replace functions in the imported module directly
        tenant_app.get_current_user_id = cls.mock_get_user_id
        tenant_app.get_selected_knowledge_list = cls.mock_get_knowledge_list
        tenant_app.update_selected_knowledge = cls.mock_update_knowledge
        snapshot = MagicMock()
        snapshot.get.side_effect = lambda key: {
            "HIDE_HOME_PAGE": False,
        }[key]
        tenant_app.get_config_snapshot = lambda: snapshot

        # Set up default mock returns
        cls.mock_get_user_id.return_value = ("test_user", "test_tenant")
        cls.mock_get_knowledge_list.return_value = [
            {
                "index_name": "kb1",
                "embedding_model_name": "embedding-model-1",
                "knowledge_sources": ["source1", "source2"]
            },
            {
                "index_name": "kb2",
                "embedding_model_name": "embedding-model-2",
                "knowledge_sources": ["source3"]
            }
        ]
        cls.mock_update_knowledge.return_value = True

    def setUp(self):
        """Reset mocks before each test"""
        # Reset all mocks to default state
        self.mock_get_user_id.reset_mock()
        self.mock_get_knowledge_list.reset_mock()
        self.mock_update_knowledge.reset_mock()

        # Clear any side effects
        self.mock_get_user_id.side_effect = None
        self.mock_get_knowledge_list.side_effect = None
        self.mock_update_knowledge.side_effect = None

        # Set up default returns
        self.mock_get_user_id.return_value = ("test_user", "test_tenant")
        self.mock_get_knowledge_list.return_value = [
            {
                "index_name": "kb1",
                "embedding_model_name": "embedding-model-1",
                "knowledge_sources": ["source1", "source2"]
            },
            {
                "index_name": "kb2",
                "embedding_model_name": "embedding-model-2",
                "knowledge_sources": ["source3"]
            }
        ]
        self.mock_update_knowledge.return_value = True

    def test_get_deployment_version_success(self):
        """Test successful retrieval of deployment version"""
        response = self.client.get("/tenant_config/deployment_version")

        self.assertEqual(response.status_code, HTTPStatus.OK)
        data = response.json()
        self.assertEqual(data["status"], "success")
        self.assertIn("deployment_version", data)
        self.assertIn("app_version", data)
        self.assertIn("enable_aidp_knowledge", data)
        self.assertIs(data["enable_agent_workbench"], False)
        self.assertIs(data["hide_home_page"], False)
        self.assertIs(data["enable_invitation"], True)
        self.assertEqual(data["agent_core"], "jiuwen")
        self.assertEqual(len(data.keys()), 8)

    def test_hide_home_page_reads_changed_snapshot(self):
        values = {"HIDE_HOME_PAGE": False}
        snapshot = MagicMock()
        snapshot.get.side_effect = lambda key: values[key]

        with patch.object(
            tenant_app,
            "get_config_snapshot",
            lambda: snapshot,
        ):
            first = self.client.get("/tenant_config/deployment_version")
            values["HIDE_HOME_PAGE"] = True
            second = self.client.get("/tenant_config/deployment_version")

        self.assertIs(first.json()["hide_home_page"], False)
        self.assertIs(second.json()["hide_home_page"], True)


if __name__ == '__main__':
    unittest.main()
