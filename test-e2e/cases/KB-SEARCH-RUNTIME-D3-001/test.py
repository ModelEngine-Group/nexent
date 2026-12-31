# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import asyncio
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import httpx
import pytest
from openjiuwen.core.foundation.tool import LocalFunction, ToolCard
from smolagents.local_python_executor import LocalPythonExecutor

from runtime.knowledge_base.tools.search_tool import KnowledgeBaseSearchTool
from tools.snapshot.bindings import merge_runtime_tool_records
from nexent.core.agents.contracts.config import ToolConfig
from nexent.core.agents.cores.jiuwen.adapter import _tool_schema
from nexent.core.agents.resources.tools import ToolResources
from nexent.core.utils.observer import MessageObserver


CASE_ID = "KB-SEARCH-RUNTIME-D3-001"
SCOPE = ["catalog-a", "catalog-b"]


def provider_response(path, payload):
    if path.endswith("/FusionSearch"):
        ids = payload["kds_list"]
        return ids, {"result": [{"text_id": item, "text": item} for item in ids]}
    if path.endswith("/retrievals"):
        ids = [item["knowledgeBaseId"] for item in payload["knowledgeBaseFilter"]]
        assert payload["question"] == "policy"
        chunks = [{"documentId": "shared-doc", "content": item} for item in ids]
        return ids, {"code": "1", "data": {"retrievalData": [{"chunks": chunks}]}}
    if path.endswith("/datasets/search"):
        ids = payload["dataset_ids"]
        assert payload["question"] == "policy"
        assert payload["doc_ids"] == ["doc-fixture"]
        return ids, {"code": 0, "data": {"chunks": [{"content_with_weight": item, "similarity": 1} for item in ids]}}
    if path.startswith("/datasets/") and path.endswith("/retrieve"):
        dataset = path.split("/")[2]
        return [dataset], {"records": [{"segment": {"content": dataset}}]}
    if path == "/api/knowledge-base/retrieve":
        ids = payload["knowledgeBaseIds"]
        return ids, {"data": [{"entity": {"text": item}} for item in ids]}
    if path == "/haotian":
        ids = payload["dataset_ids"]
        return ids, {"records": [{"content": item} for item in ids]}
    assert path == "/local"
    ids = payload["index_names"]
    return ids, {"results": [{"index": item, "score": 1, "content": item} for item in ids]}


@pytest.fixture
def provider():
    requests = []

    class ProviderHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            ids, response = provider_response(self.path, payload)
            requests.extend(ids)
            data = json.dumps(response).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), ProviderHandler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", requests
        finally:
            server.shutdown()
            thread.join(timeout=5)
            assert not thread.is_alive()


class ProviderVectorSearch:
    def __init__(self, url):
        self.url = url

    def __call__(self, *, index_names, query, **_options):
        response = httpx.post(f"{self.url}/local", json={"index_names": index_names, "query": query})
        response.raise_for_status()
        return response.json()


def materialize(name, url):
    constructor_params = {
        "KnowledgeBaseSearchTool": {"index_names": SCOPE},
        "DataMateSearchTool": {"server_url": url, "index_names": SCOPE},
        "DifySearchTool": {"server_url": url, "api_key": "fixture", "dataset_ids": SCOPE},
        "IdataSearchTool": {
            "server_url": url, "api_key": "fixture", "dataset_ids": SCOPE,
            "user_id": "fixture", "knowledge_space_id": "fixture", "rerank_model_id": "fixture",
        },
        "RAGFlowSearchTool": {"server_url": url, "api_key": "fixture", "dataset_ids": SCOPE},
        "HaotianSearchTool": {"list_url": f"{url}/list", "retrieve_url": f"{url}/haotian", "authorization": "fixture", "dataset_ids": SCOPE},
        "AidpSearchTool": {"server_url": url, "api_key": "fixture", "tenant_id": "fixture", "kds_list": SCOPE},
        "IndependentAidpSearchTool": {"server_url": url, "api_key": "fixture", "tenant_id": "fixture", "kds_list": SCOPE},
    }
    resources = ToolResources()
    resources.observer = MessageObserver()
    local = name == "KnowledgeBaseSearchTool"
    tool_class = KnowledgeBaseSearchTool if local else resources._resolve_tool_class(name)
    config = ToolConfig(
        name=tool_class.name,
        class_name=name, source="local", inputs='{"question":{"type":"string"},"kds_list":{"type":"array"}}',
        params=constructor_params[name],
        metadata={"knowledge_searcher": ProviderVectorSearch(url), "allowed_index_names": SCOPE, "allowed_kds_set": SCOPE},
    )
    if local:
        config._knowledge_tool_class = tool_class
    return resources.create_local_tool(config)


def executor_for(tool, core, options):
    schema = _tool_schema(tool.inputs)
    assert schema["properties"].keys() == {"query", "index_names", *options}
    assert schema["required"] == ["query"]

    if core == "jiuwen":
        async def execute(**arguments):
            return tool.forward(**arguments)

        native = LocalFunction(ToolCard(name=tool.name, description=tool.description, input_params=schema), execute)

        def invoke(**arguments):
            return asyncio.run(native.invoke(arguments))
    else:
        executor = LocalPythonExecutor(additional_authorized_imports=[])
        executor.send_tools({tool.name: tool})

        def invoke(**arguments):
            return executor(f"{tool.name}(**{arguments!r})").output

    return invoke


@pytest.mark.case_id(CASE_ID)
@pytest.mark.stage("D3")
@pytest.mark.parametrize("core", ["smolagents", "jiuwen"])
@pytest.mark.parametrize("name", [
    "KnowledgeBaseSearchTool", "DataMateSearchTool", "DifySearchTool", "IdataSearchTool",
    "RAGFlowSearchTool", "HaotianSearchTool", "AidpSearchTool", "IndependentAidpSearchTool",
])
def test_canonical_scope_reaches_provider(name, core, provider):
    url, requests = provider
    tool = materialize(name, url)
    options = {"doc_id": "doc-fixture"} if name == "RAGFlowSearchTool" else {}
    invoke = executor_for(tool, core, options)

    result = json.loads(invoke(query="policy", index_names=[SCOPE[1]], **options))
    results = result["results"] if isinstance(result, dict) else result
    assert requests == [SCOPE[1]]
    assert results[0]["text"] == SCOPE[1]

    requests.clear()
    invoke(query="policy", **options)
    assert requests == SCOPE

    requests.clear()
    invoke(query="policy", index_names=[], **options)
    assert requests == SCOPE

    requests.clear()
    notice = invoke(query="policy", index_names=["outside"], **options)
    assert "outside" in notice or "No requested knowledge bases" in notice
    assert requests == []


@pytest.mark.case_id(CASE_ID)
@pytest.mark.stage("D3")
@pytest.mark.parametrize("core", ["smolagents", "jiuwen"])
def test_refreshed_skill_scope_reaches_provider(core, provider):
    url, requests = provider
    definition = {
        "tool_id": 29, "name": "dify_search", "source": "local", "class_name": "DifySearchTool",
        "params": [{"name": "dataset_ids", "default": "[]"}, {"name": "server_url", "default": url},
                   {"name": "api_key", "default": "fixture"}],
    }
    skill = {"name": "search-dify", "config_values": {"index_names": ["package-default"]}, "tool_ids": [29]}
    old_binding = {"config_values": {"dataset_ids": json.dumps(SCOPE)}}
    [record] = merge_runtime_tool_records([], [(old_binding, skill)], lambda _ids: [definition])
    resources = ToolResources()
    resources.observer = MessageObserver()
    tool = resources.create_local_tool(ToolConfig(
        name=record["name"], class_name=record["class_name"], source=record["source"],
        params={item["name"]: item["default"] for item in record["params"]},
    ))
    result = json.loads(executor_for(tool, core, {})(query="policy", index_names=[SCOPE[1]]))
    assert requests == [SCOPE[1]]
    assert result[0]["text"] == SCOPE[1]
    assert definition["params"][0]["default"] == "[]"
