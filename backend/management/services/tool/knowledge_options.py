# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Discover knowledge resources using the authenticated editor's saved draft connection."""

from contracts.errors.exceptions import ValidationError
from management.services.agent.authorization import require_agent_draft_edit
from management.services.knowledge_base.providers.dify import fetch_dify_datasets_impl
from management.services.knowledge_base.providers.idata import fetch_idata_datasets_impl, fetch_idata_knowledge_spaces_impl
from management.services.skill.shared_tool import saved_knowledge_connection


def list_knowledge_options(request, tenant_id, user_id):
    require_agent_draft_edit(agent_id=request.agent_id, tenant_id=tenant_id, user_id=user_id)
    params = saved_knowledge_connection(request, tenant_id)
    endpoint, key = params["server_url"].rstrip("/"), params["api_key"]
    if request.provider == "dify_search":
        if request.kind != "datasets":
            raise ValidationError("Dify has no knowledge spaces")
        data = fetch_dify_datasets_impl(endpoint, key)
    elif request.kind == "spaces":
        spaces = fetch_idata_knowledge_spaces_impl(endpoint, key, params["user_id"])
        return [{"id": space["id"], "name": space["name"]} for space in spaces]
    else:
        if not request.knowledge_space_id:
            raise ValidationError("Select an iData knowledge space")
        data = fetch_idata_datasets_impl(endpoint, key, params["user_id"], request.knowledge_space_id)
    options = []
    for item in data["indices_info"]:
        # The picker disables empty datasets. Expose counts without forwarding provider metadata.
        stats = item.get("stats", {}).get("base_info", {})
        counts = {key: stats[key] for key in ("doc_count", "chunk_count") if key in stats}
        options.append({"id": item["name"], "name": item.get("display_name") or item["name"], **counts})
    return options
