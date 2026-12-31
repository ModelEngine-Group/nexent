# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Run the official native search Tool against disposable Elasticsearch."""

import json
import os
from contextlib import contextmanager
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from elasticsearch import Elasticsearch
from elastic_transport import TransportError
from sqlalchemy import select

from contracts.constants import environment
from contracts.errors.exceptions import ResourceBindingError
from infrastructure.rdb.knowledge_search_records import KnowledgeRecord
from infrastructure.rdb.mcp_execution_records import ToolInstance
from infrastructure.rdb.model_record import ModelRecord
from infrastructure.rdb.skill_execution_records import SkillInstance
from model_controls.official_skill import (
    install_official_skill, official_skill_runtime, publish_official_agent, run_official_tool, save_official_skill,
)
from infrastructure.storage.knowledge import file_read
from infrastructure.vdb import native_knowledge
from management.api.knowledge_base.agentos_authorization import create_knowledge_authorization_router
from model_controls.runtime import serve_fixture
from runtime.knowledge_base import composition
from web.agentos_client import AgentOSClient
from shared.asset_registry import AssetDependencyError

CASE_ID = "SKILL-OFFICIAL-NATIVE-KB-D3-001"
TOOL = "knowledge_base_search"
QUERY = "benefits handbook"
LABELS = ("published", "draft", "workbench", "foreign")
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D3")]


def document_marker(label):
    return f"INDEX_RESULT_{label.upper()}"


@contextmanager
def local_knowledge_indices(monkeypatch, runtime):
    endpoint = os.environ.get("NEXENT_TEST_OFFICIAL_KB_ES_URL", "")
    if urlsplit(endpoint).hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise AssetDependencyError(
            "services", "official-kb-es", detail="Supply a disposable loopback Elasticsearch URL.",
        )

    prefix = f"official-kb-{uuid4().hex}"
    indices = {label: f"{prefix}-{label}" for label in LABELS}
    requests = []
    search = Elasticsearch.search

    def observe_search(client, *, index, body, **kwargs):
        assert index in indices.values()
        requests.append((index, body["size"]))
        return search(client, index=index, body=body, **kwargs)

    # Native search and Management authorization both read the case schema.
    # Their borrowed engine belongs to the fixture, not to either HTTP request.
    engine = runtime.storage["borrowed_engine"]
    monkeypatch.setattr(file_read, "record_engine", lambda context: engine)
    monkeypatch.setattr(native_knowledge, "record_engine", lambda context: engine)
    monkeypatch.setattr(Elasticsearch, "search", observe_search)
    monkeypatch.setattr(environment, "ES_HOST", endpoint)
    monkeypatch.setattr(environment, "ES_API_KEY", None)
    app = FastAPI(root_path="/api")
    app.include_router(create_knowledge_authorization_router())

    with Elasticsearch(endpoint, max_retries=0, request_timeout=10) as client:
        try:
            version = client.info()["version"]["number"]
        except TransportError as exc:
            raise AssetDependencyError("services", "official-kb-es", detail="Elasticsearch did not respond.") from exc
        if not version.startswith("8."):
            raise AssetDependencyError("services", "official-kb-es", detail="Elasticsearch 8 is required.")
        try:
            for label, name in indices.items():
                client.indices.create(index=name)
                for row in range(5):
                    client.index(index=name, id=str(row), document={
                        "title": f"{QUERY} {label} {row}",
                        "content": f"{QUERY} {document_marker(label)} {row}",
                        "filename": f"{label}-{row}.txt",
                        "path_or_url": f"https://fixture.invalid/{label}-{row}.txt",
                    })
                client.indices.refresh(index=name)
            with serve_fixture(app) as url:
                rpc = AgentOSClient(url, lambda **kwargs: httpx.AsyncClient(trust_env=False, **kwargs))
                monkeypatch.setattr(composition, "management_knowledge_client", lambda: rpc)
                yield indices, requests
        finally:
            for name in indices.values():
                client.options(ignore_status=404).indices.delete(index=name)
                assert not client.indices.exists(index=name)


def seed_knowledge_scope(runtime, indices):
    tenant, owner = runtime.storage["tenant"], runtime.storage["owner"]
    with runtime.storage["sessions"]() as db:
        embedding = db.scalars(select(ModelRecord).where(
            ModelRecord.tenant_id == tenant, ModelRecord.model_type == "embedding",
        )).one()
        embedding.embedding_dim = 2
        for label, name in indices.items():
            db.add(KnowledgeRecord(
                index_name=name, knowledge_name=f"Fixture {label}", embedding_model_id=embedding.model_id,
                knowledge_sources="elasticsearch",
                tenant_id=f"{tenant}-foreign" if label == "foreign" else tenant,
                ingroup_permission="PRIVATE", group_ids="[]", created_by=owner, updated_by=owner,
            ))


@pytest.mark.parametrize("core", ["smolagents", "jiuwen"])
def test_native_knowledge_scope_on_both_cores(monkeypatch, tmp_path, core, record_property):
    with (
        official_skill_runtime(monkeypatch, tmp_path, core) as runtime,
        local_knowledge_indices(monkeypatch, runtime) as (indices, searches),
    ):
        seed_knowledge_scope(runtime, indices)
        skill_id, tool_id = install_official_skill(runtime, "search-knowledge-base", TOOL)
        base = {"search_mode": "accurate", "rerank": False}

        with pytest.raises(ResourceBindingError, match="knowledge_scope_forbidden"):
            save_official_skill(runtime, skill_id, {**base, "index_names": [indices["foreign"]], "top_k": 2})
        with runtime.storage["sessions"]() as db:
            assert not db.scalars(select(ToolInstance).where(ToolInstance.tool_id == tool_id)).all()
            assert not db.scalars(select(SkillInstance).where(SkillInstance.skill_id == skill_id)).all()

        save_official_skill(runtime, skill_id, {**base, "index_names": [indices["published"]], "top_k": 2})
        version = publish_official_agent(runtime)
        save_official_skill(runtime, skill_id, {"index_names": [indices["draft"]], "top_k": 1})
        mount = {"skill_id": skill_id, "config_values": {**base, "index_names": [indices["workbench"]], "top_k": 3}}
        for label, limit, request in (
            ("published", 2, {"version_no": version}),
            ("workbench", 3, {"entrypoint": "workbench",
                              "workbench": {"mode": "generic_chat", "skill_mounts": [mount]}}),
        ):
            response, executed, wire = run_official_tool(
                runtime, TOOL, {"query": QUERY, "index_names": [f"Fixture {label}"]},
                document_marker(label), **request,
            )
            assert executed.agent_core == core
            registered, = [item for item in executed.tools if item.name == TOOL]
            assert registered.params["index_names"] == [indices[label]]
            assert registered.params["top_k"] == limit
            assert registered.params["search_mode"] == "accurate"
            model_input = json.dumps(wire)
            assert document_marker(label) in model_input
            assert sum(f"{document_marker(label)} {row}" in model_input for row in range(5)) == limit
            assert all(document_marker(other) not in model_input for other in LABELS if other != label)
            assert document_marker("foreign") not in response.text
            if label == "workbench":
                assert executed.origin == "SYSTEM" and '"type": "workbench_config_resolved"' in response.text

        with runtime.storage["sessions"]() as db:
            published = db.scalars(select(KnowledgeRecord).where(
                KnowledgeRecord.index_name == indices["published"],
            )).one()
            published.created_by = runtime.storage["owner"] + "-other"

        response, executed, wire = run_official_tool(
            runtime, TOOL, {"query": QUERY, "index_names": ["Fixture published"]}, "no read permission",
            version_no=version,
        )
        assert executed.agent_core == core
        model_input = json.dumps(wire)
        assert "No accessible knowledge bases remained" in model_input
        assert all(document_marker(label) not in response.text and document_marker(label) not in model_input
                   for label in LABELS)
        assert searches == [(indices["published"], 2), (indices["workbench"], 3)]

        with runtime.storage["sessions"]() as db:
            tools = db.scalars(select(ToolInstance).where(ToolInstance.tool_id == tool_id)).all()
            assert len(tools) == 2 and all(row.enabled and row.agent_id == runtime.agent_id for row in tools)
            assert {row.version_no: (row.params["index_names"], row.params["top_k"]) for row in tools} == {
                0: ([indices["draft"]], 1), version: ([indices["published"]], 2),
            }
            skills = db.scalars(select(SkillInstance).where(SkillInstance.skill_id == skill_id)).all()
            assert len(skills) == 2 and {row.version_no for row in skills} == {0, version}
            assert all(row.enabled and row.agent_id == runtime.agent_id and row.uses_shared_tool_config
                       and row.config_values is None for row in skills)

        record_property("local_knowledge_boundary", json.dumps({
            "core": core, "version": version, "requests": searches, "denied_requests": 0,
        }))
