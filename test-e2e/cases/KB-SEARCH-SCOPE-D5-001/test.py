# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json

import pytest
from fastapi import HTTPException

from contracts.agentos import KnowledgeSearchBinding, ToolBinding
from infrastructure.agent_model_config import model_record_revision
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.knowledge_search import knowledge_search_revision
from nexent.core.agents.resources.tools import ToolResources
from runtime.agentos import prepared_knowledge


CASE_ID = "KB-SEARCH-SCOPE-D5-001"


@pytest.mark.case_id(CASE_ID)
@pytest.mark.stage("D5")
def test_prepared_scope_rechecks_tenant_and_revoked_permission(mocker):
    original = {
        "knowledge_id": 21, "index_name": "shared-index", "tenant_id": "tenant-a", "created_by": "owner",
        "group_ids": "7", "ingroup_permission": "READ_ONLY", "embedding_model_id": 8,
    }
    foreign = {**original, "tenant_id": "tenant-b", "knowledge_id": 42}
    model = {
        "model_id": 8, "model_type": "embedding", "model_name": "fixture-embedding",
        "tenant_id": "tenant-a", "delete_flag": "N", "update_time": "fixture-revision",
    }
    descriptor = KnowledgeSearchBinding(
        description={}, index_names=["shared-index", "unbound-index"], display_name_to_index={},
        allowed=[{"knowledge_id": 21, "index_name": "shared-index", "revision": knowledge_search_revision(original)}],
        embedding={"model_id": 8, "revision": model_record_revision(model)},
    )
    binding = ToolBinding(tool_id="knowledge_base_search", version="1", parameters=descriptor.model_dump())

    catalog = mocker.patch.object(
        prepared_knowledge, "read_knowledge_search_records",
        side_effect=lambda tenant, names: [original if tenant == "tenant-a" else foreign]
        if names == ["shared-index"] else [],
    )
    access = {"reader": [7]}
    mocker.patch.object(prepared_knowledge, "read_knowledge_search_actor", side_effect=lambda user, tenant: (
        {"tenant_id": tenant, "user_role": "USER"}, access.get(user, []),
    ))
    mocker.patch.object(prepared_knowledge, "get_model_by_model_id", return_value=model)
    mocker.patch.object(prepared_knowledge, "build_adapter_fresh")
    provider = mocker.patch.object(prepared_knowledge, "create_elasticsearch_core")
    search = provider.return_value.hybrid_search
    search.return_value = [{"index": "shared-index", "score": 1, "document": {"content": "authorized-result"}}]

    actor = ServicePrincipal("reader", "tenant-a")
    config = prepared_knowledge.materialize_knowledge_search([binding], actor)[binding.tool_id]
    resources = ToolResources()
    resources.observer = None
    tool = resources.create_local_tool(config)

    rejected = json.loads(tool(query="policy", index_names=["unbound-index"]))
    assert "search was not executed" in rejected["notice"]
    search.assert_not_called()
    allowed = json.loads(tool(query="policy", index_names=["shared-index"]))
    assert allowed["results"][0]["text"] == "authorized-result"
    assert search.call_args.kwargs["index_names"] == ["shared-index"]

    access["reader"] = []
    for candidate, status in [(actor, 403), (ServicePrincipal("reader", "tenant-b"), 404)]:
        with pytest.raises(HTTPException) as rejected:
            prepared_knowledge.materialize_knowledge_search([binding], candidate)
        assert rejected.value.status_code == status
    assert catalog.call_args.args == ("tenant-b", ["shared-index"])
    assert provider.call_count == search.call_count == 1
