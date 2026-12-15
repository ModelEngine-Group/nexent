# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Test LLM integration for knowledge base summarization
"""

import pytest
import sys
import os
import types
from unittest.mock import patch, MagicMock

# Add backend to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..', 'backend'))

# Mock infrastructure.rdb.client and MinioClient before any imports to avoid MinIO initialization
class _MinioClient:
    pass

if "infrastructure.rdb.client" not in sys.modules:
    database_client_mod = types.ModuleType("infrastructure.rdb.client")
    database_client_mod.MinioClient = _MinioClient
    sys.modules["infrastructure.rdb.client"] = database_client_mod
    sys.modules["infrastructure.object_storage.client"] = sys.modules["infrastructure.rdb.client"]
    from test.common.database_stubs import install_serialization_stub
    install_serialization_stub(sys.modules["infrastructure.rdb.client"])
    from test.common.database_stubs import install_serialization_stub
    install_serialization_stub(sys.modules["infrastructure.rdb.client"])

# Mock infrastructure.rdb.client as well
if "infrastructure.rdb.client" not in sys.modules:
    backend_db_client_mod = types.ModuleType("infrastructure.rdb.client")
    backend_db_client_mod.MinioClient = _MinioClient
    sys.modules["infrastructure.rdb.client"] = backend_db_client_mod
    sys.modules["infrastructure.object_storage.client"] = sys.modules["infrastructure.rdb.client"]
    from test.common.database_stubs import install_serialization_stub
    install_serialization_stub(sys.modules["infrastructure.rdb.client"])

# Ensure database module exists as a package (needs __path__ attribute)
if "database" not in sys.modules:
    database_mod = types.ModuleType("database")
    database_mod.__path__ = []  # Make it a package
    sys.modules["database"] = database_mod

# Mock management.db.model.repository module to avoid MinIO initialization
if "management.db.model.repository" not in sys.modules:
    model_mgmt_db_mod = types.ModuleType("management.db.model.repository")
    model_mgmt_db_mod.get_model_by_model_id = MagicMock(return_value=None)
    sys.modules["management.db.model.repository"] = model_mgmt_db_mod
    setattr(sys.modules["database"], "model_management_db", model_mgmt_db_mod)

# Mock management.db.configuration.tenant to avoid import errors
if "management.db.configuration.tenant" not in sys.modules:
    tenant_config_db_mod = types.ModuleType("management.db.configuration.tenant")
    # Mock all functions that config_utils imports
    tenant_config_db_mod.delete_config_by_tenant_config_id = MagicMock()
    tenant_config_db_mod.get_all_configs_by_tenant_id = MagicMock()
    tenant_config_db_mod.get_configs_by_tenant_id_and_keys = MagicMock(return_value={})
    tenant_config_db_mod.get_single_config_info = MagicMock()
    tenant_config_db_mod.insert_config = MagicMock()
    tenant_config_db_mod.update_config_by_tenant_config_id_and_data = MagicMock()
    sys.modules["management.db.configuration.tenant"] = tenant_config_db_mod
    setattr(sys.modules["database"], "tenant_config_db", tenant_config_db_mod)

from management.services.knowledge_base.summary import summarize_document, summarize_cluster


class TestLLMIntegration:
    """Test LLM integration functionality"""
    
    def test_summarize_document_without_llm(self):
        """Test document summarization without LLM (fallback mode)"""
        content = "This is a test document with some content about machine learning and AI."
        filename = "test_doc.txt"
        
        result = summarize_document(content, filename, language="zh", max_words=50)
        
        # Should return placeholder when no model_id/tenant_id provided
        assert "[Document Summary: test_doc.txt]" in result
        assert "max 50 words" in result
        assert "Content:" in result
    
    def test_summarize_cluster_without_llm(self):
        """Test cluster summarization without LLM (fallback mode)"""
        document_summaries = [
            "Document 1 is about machine learning algorithms.",
            "Document 2 discusses neural networks and deep learning.",
            "Document 3 covers AI applications in healthcare."
        ]
        
        result = summarize_cluster(document_summaries, language="zh", max_words=100)
        
        # Should return placeholder when no model_id/tenant_id provided
        assert "[Cluster Summary]" in result
        assert "max 100 words" in result
        assert "Based on 3 documents" in result
