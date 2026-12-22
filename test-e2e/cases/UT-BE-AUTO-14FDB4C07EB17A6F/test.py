# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Check explicit knowledge model configuration without constructing an adapter."""

from unittest.mock import Mock

import pytest
from management.services.knowledge_base import common


@pytest.mark.case_id("UT-BE-AUTO-14FDB4C07EB17A6F")
@pytest.mark.stage("D1")
def test_embedding_model_status(monkeypatch):
    knowledge = Mock(return_value={"index_name": "kb", "embedding_model_id": 7})
    model = Mock(return_value={"model_id": 7, "model_type": "embedding", "api_key": "private"})
    monkeypatch.setattr(common, "get_knowledge_record", knowledge)
    monkeypatch.setattr(common, "get_model_by_model_id", model)
    result = common.embedding_model_status("kb", "tenant")
    assert result["status"] == "configured" and result["model_info"]["model_id"] == 7
    assert "api_key" not in result["model_info"]
    model.assert_called_once_with(7, "tenant")
    model.return_value = None
    assert common.embedding_model_status("kb", "tenant")["needs_config"]
    model.reset_mock()
    knowledge.return_value = {"index_name": "kb"}
    assert common.embedding_model_status("kb", "tenant")["needs_config"]
    knowledge.return_value = None
    assert common.embedding_model_status("kb", "tenant") is None
    model.assert_not_called()
