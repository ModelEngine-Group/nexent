# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Own and release isolated ES indices on an explicitly supplied test service."""

from uuid import uuid4

import pytest
from elasticsearch import AsyncElasticsearch, Elasticsearch
from elastic_transport import TransportError

from model_controls.nl2agent_services import require_nl2agent_service
from shared.asset_registry import AssetDependencyError


@pytest.fixture
def owned_resource_es(monkeypatch):
    from management.services.conversation import nl2agent_resource_index as storage

    url = require_nl2agent_service("ES")
    prefix = "nl2agent-resources-test-" + uuid4().hex
    monkeypatch.setattr(storage, "INDEX_PREFIX", prefix)
    monkeypatch.setattr(storage, "create_client", lambda: Elasticsearch(url, max_retries=0))
    monkeypatch.setattr(storage, "create_async_client", lambda: AsyncElasticsearch(
        url, max_retries=0, connections_per_node=8))
    with Elasticsearch(url, max_retries=0, request_timeout=10) as client:
        try:
            version = client.info()["version"]["number"]
        except TransportError as exc:
            raise AssetDependencyError(
                "services", "nl2agent-es",
                detail="The Elasticsearch service configured by NEXENT_TEST_NL2AGENT_ES_URL did not respond.",
            ) from exc
        if not version.startswith("8."):
            raise AssetDependencyError(
                "services", "nl2agent-es", detail="NL2Agent tests require Elasticsearch 8.",
            )
        try:
            yield client, prefix
        finally:
            indices = list(client.indices.get(index=prefix + "-*", allow_no_indices=True))
            for name in indices:
                assert name.startswith(prefix + "-")
                client.indices.delete(index=name)
            assert not list(client.indices.get(index=prefix + "-*", allow_no_indices=True))
