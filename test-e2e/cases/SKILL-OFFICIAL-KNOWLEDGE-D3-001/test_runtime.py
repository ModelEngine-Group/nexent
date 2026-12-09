# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Observe the real Dify, DataMate and iData provider requests in both Cores."""

import json
from contextlib import contextmanager

import pytest
from fastapi import FastAPI, Request
from sqlalchemy import select

from infrastructure.rdb.mcp_execution_records import ToolInstance
from infrastructure.rdb.skill_execution_records import SkillInstance
from model_controls.official_skill import (
    install_official_skill, official_skill_runtime, publish_official_agent, run_official_tool, save_official_skill,
)
from model_controls.runtime import serve_fixture

CASE_ID = "SKILL-OFFICIAL-KNOWLEDGE-D3-001"
QUERY = "Controlled knowledge question"
KEY = "official-knowledge-local-fixture"
TITLE = "OWNED_KNOWLEDGE_"
PUBLISHED = "published"
DRAFT = "draft"
WORKBENCH = "temporary"
USER = "fixture-provider-user"
RERANK_MODEL = "fixture-rank-model"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D3")]


@contextmanager
def knowledge_provider():
    calls = []
    downloads = []
    app = FastAPI()

    def authorized(request):
        return request.headers.get("authorization") == f"Bearer {KEY}"

    @app.post("/datasets/{dataset}/retrieve")
    async def dify(dataset: str, request: Request):
        body = await request.json()
        retrieval = body["retrieval_model"]
        calls.append({"query": body["query"], "dataset": dataset, "top_k": retrieval["top_k"],
                      "method": retrieval["search_method"], "authenticated": authorized(request)})
        return {"records": [
            {"score": 0.9, "segment": {"content": "Dify result", "document": {
                "id": str(index), "name": f"{TITLE}{dataset}_{index}",
            }}} for index in range(1, retrieval["top_k"] + 1)
        ]}

    @app.get("/datasets/{dataset}/documents/{doc_id}/upload-file")
    async def document(dataset: str, doc_id: int, request: Request):
        downloads.append((dataset, doc_id, authorized(request)))
        return {"download_url": f"https://fixture.invalid/{dataset}/{doc_id}"}

    @app.post("/api/knowledge-base/retrieve")
    async def datamate(request: Request):
        body = await request.json()
        dataset, = body["knowledgeBaseIds"]
        calls.append({"query": body["query"], "dataset": dataset, "top_k": body["topK"],
                      "threshold": body["threshold"]})
        return {"data": [
            {"entity": {"text": "DataMate result", "score": 0.9, "metadata": {
                "file_name": f"{TITLE}{dataset}_{index}", "original_file_id": str(index),
                "absolute_directory_path": f"/fixture/{dataset}",
            }}} for index in range(1, body["topK"] + 1)
        ]}

    @app.post("/apiaccess/modelmate/north/machine/v1/retrievals")
    async def idata(request: Request):
        body = await request.json()
        selected, = body["knowledgeBaseFilter"]
        dataset = selected["knowledgeBaseId"]
        calls.append({"query": body["question"], "dataset": dataset, "top_k": body["rankTopN"],
                      "threshold": body["similarityThreshold"], "keyword_weight": body["keywordSimilarityWeight"],
                      "vector_weight": body["vectorSimilarityWeight"], "user": body["userId"],
                      "rank_model": body["rerankModelId"], "authenticated": authorized(request)})
        return {"code": "1", "data": {"retrievalData": [{"chunks": [
            {"documentId": str(index), "documentName": f"{TITLE}{dataset}_{index}",
             "datasetId": dataset, "content": "iData result"}
            for index in range(1, body["rankTopN"] + 1)
        ]}]}}

    with serve_fixture(app) as url:
        yield url, calls, downloads


def scope_options(provider, dataset):
    if provider == "datamate":
        return {"index_names": [dataset]}
    if provider == "dify":
        # Skill forms may submit the array directly even though the SDK expects JSON.
        return {"dataset_ids": [dataset]}
    return {"dataset_ids": json.dumps([dataset])}


def verify_knowledge_scope(monkeypatch, tmp_path, core, provider, record_property):
    tool = f"{provider}_search"
    package = f"search-{provider}"
    if provider == "dify":
        base = {"api_key": KEY, "rerank": False}
        published_options = {"search_method": "semantic_search"}
        workbench_options = {"search_method": "hybrid_search"}
        wire_base = {"authenticated": True}
        published_wire = {"method": "semantic_search"}
        workbench_wire = {"method": "hybrid_search"}
    elif provider == "datamate":
        base = {"rerank": False, "verify_ssl": True}
        published_options = published_wire = {"threshold": 0.37}
        workbench_options = workbench_wire = {"threshold": 0.55}
        wire_base = {}
    else:
        base = {"api_key": KEY, "user_id": USER, "knowledge_space_id": "fixture-space",
                "rerank_model_id": RERANK_MODEL, "keyword_similarity_weight": 0.25, "vector_similarity_weight": 0.6}
        published_options = {"similarity_threshold": 0.37}
        workbench_options = {"similarity_threshold": 0.55}
        wire_base = {"authenticated": True, "user": USER, "rank_model": RERANK_MODEL,
                     "keyword_weight": 0.25, "vector_weight": 0.6}
        published_wire = {"threshold": 0.37}
        workbench_wire = {"threshold": 0.55}

    with (
        knowledge_provider() as (url, calls, downloads),
        official_skill_runtime(monkeypatch, tmp_path, core) as runtime,
    ):
        skill_id, tool_id = install_official_skill(runtime, package, tool)
        base["server_url"] = url
        save_official_skill(runtime, skill_id, {
            **base, **scope_options(provider, PUBLISHED), **published_options, "top_k": 2,
        })
        version = publish_official_agent(runtime)
        save_official_skill(runtime, skill_id, {**scope_options(provider, DRAFT), "top_k": 1})

        argument = "question" if provider == "idata" else "query"
        runs = [
            (PUBLISHED, 2, published_options, {"version_no": version}),
            (WORKBENCH, 3, workbench_options, {"entrypoint": "workbench", "workbench": {
                "mode": "generic_chat", "skill_mounts": [{"skill_id": skill_id, "config_values": {
                    **base, **scope_options(provider, WORKBENCH), **workbench_options, "top_k": 3,
                }}],
            }}),
        ]
        for dataset, limit, options, request in runs:
            title = f"{TITLE}{dataset}_"
            response, executed, wire = run_official_tool(runtime, tool, {argument: QUERY}, f"{title}1", **request)
            assert executed.agent_core == core
            registered, = [item for item in executed.tools if item.name == tool]
            assert registered.params["top_k"] == limit
            assert all(registered.params[key] == value for key, value in options.items())
            model_input = json.dumps(wire)
            assert all(f"{title}{i}" in model_input for i in range(1, limit + 1))
            assert f"{title}{limit + 1}" not in model_input
            assert all(
                f"{TITLE}{other}_" not in model_input for other in (DRAFT, PUBLISHED, WORKBENCH) if other != dataset
            )
            assert KEY not in response.text and KEY not in model_input
            if dataset == WORKBENCH:
                assert executed.origin == "SYSTEM" and '"type": "workbench_config_resolved"' in response.text

        assert calls == [
            {"query": QUERY, "dataset": PUBLISHED, "top_k": 2, **wire_base, **published_wire},
            {"query": QUERY, "dataset": WORKBENCH, "top_k": 3, **wire_base, **workbench_wire},
        ]
        if provider == "dify":
            assert sorted(downloads) == [(PUBLISHED, 1, True), (PUBLISHED, 2, True),
                                         (WORKBENCH, 1, True), (WORKBENCH, 2, True), (WORKBENCH, 3, True)]

        with runtime.storage["sessions"]() as db:
            tools = db.scalars(select(ToolInstance).where(ToolInstance.tool_id == tool_id)).all()
            assert len(tools) == 2
            assert all(item.enabled and item.agent_id == runtime.agent_id for item in tools)
            assert {item.version_no: item.params["top_k"] for item in tools} == {0: 1, version: 2}
            for item in tools:
                dataset = DRAFT if item.version_no == 0 else PUBLISHED
                actual_scope = (
                    item.params["index_names"] if provider == "datamate" else json.loads(item.params["dataset_ids"])
                )
                assert actual_scope == [dataset]
            skills = db.scalars(select(SkillInstance).where(SkillInstance.skill_id == skill_id)).all()
            assert len(skills) == 2 and {item.version_no for item in skills} == {0, version}
            assert all(item.enabled and item.agent_id == runtime.agent_id and item.uses_shared_tool_config
                       and item.config_values is None for item in skills)

        record_property("provider_contract", json.dumps({
            "core": core, "package": package, "version": version, "requests": calls,
        }))


@pytest.mark.parametrize("core", ["smolagents", "jiuwen"])
def test_dify_uses_bound_knowledge_scope(monkeypatch, tmp_path, core, record_property):
    verify_knowledge_scope(monkeypatch, tmp_path, core, "dify", record_property)


@pytest.mark.parametrize("core", ["smolagents", "jiuwen"])
def test_datamate_uses_bound_knowledge_scope(monkeypatch, tmp_path, core, record_property):
    verify_knowledge_scope(monkeypatch, tmp_path, core, "datamate", record_property)


@pytest.mark.parametrize("core", ["smolagents", "jiuwen"])
def test_idata_uses_bound_knowledge_scope(monkeypatch, tmp_path, core, record_property):
    verify_knowledge_scope(monkeypatch, tmp_path, core, "idata", record_property)
