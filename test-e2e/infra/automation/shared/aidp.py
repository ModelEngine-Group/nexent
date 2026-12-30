# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Build valid owned-KB requests from the active AIDP model catalog."""
from shared.asset_registry import AssetDependencyError
from shared.http import assert_status, client


async def create_payload(identity, name, *, description=None, **fields):
    """Resolve a catalog name, never a fixed model ID or a health-check gate."""
    async with client('config', token=identity.access_token) as api:
        response = await api.get('/aidp-mgmt/models', params={'service': 'embedding', 'app': 'KnowledgeBase'})
    assert_status(response, 200)
    names = sorted({row['model_name'] for row in response.json().get('models', [])
                    if isinstance(row, dict) and isinstance(row.get('model_name'), str) and row['model_name'].strip()})
    if not names:
        raise AssetDependencyError('models', 'aidp_embedding', detail='Active AIDP catalog has no embedding model')
    return {'name': name, 'description': name[:255] if description is None else description,
            'embedding_model': names[0], **fields}


async def managed_search_tool_id(identity) -> int:
    """Resolve the built-in AIDP retrieval tool in the caller's live catalog."""
    async with client("config", token=identity.access_token) as api:
        response = await api.get("/tool/list")
    assert_status(response, 200)
    matches = [
        row for row in response.json()
        if row.get("origin_name") == "aidp_search" and row.get("source") == "local"
        and row.get("is_available") is True
    ]
    if len(matches) != 1:
        raise AssetDependencyError("tools", "aidp_search", detail="Expected one available managed AIDP search tool")
    return int(matches[0]["tool_id"])
