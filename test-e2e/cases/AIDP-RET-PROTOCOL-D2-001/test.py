# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Consumer HTTP contract: actual SDK wrappers, policy, transport and response conversion."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import httpx
import pytest

from nexent.core.ext_components.aidp.aidp_search_tool import AidpSearchError, AidpSearchTool
from nexent.core.ext_components.aidp.retrieval_client import AidpRetrievalError
from nexent.core.ext_components.aidp.retrieval_config import SEARCH_METHODS, validate_config
from nexent.core.tools.ind_aidp_search_tool import IndependentAidpSearchError, IndependentAidpSearchTool
from nexent.core.utils.observer import MessageObserver

CASE_ID = "AIDP-RET-PROTOCOL-D2-001"


@pytest.fixture
def provider():
    state = {"requests": [], "statuses": [], "body": {"result": [{"text_id":"chunk", "text":"fixture", "score":0,
             "pages":[2,"3"], "retrieval_source":{"methods":["graph_search"], "extra":"retained"}}]}}
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state["requests"].append((self.path, self.headers.get("Authorization"), body))
            self.send_response(state["statuses"].pop(0) if state["statuses"] else 200)
            self.send_header("Content-Type","application/json")
            self.end_headers()
            self.wfile.write(state["body"] if isinstance(state["body"], bytes) else json.dumps(state["body"]).encode())

        def log_message(self, *_):
            pass
    server = ThreadingHTTPServer(("127.0.0.1",0),Handler)
    thread = Thread(target=server.serve_forever,daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", state
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def tools(url, **config):
    config = validate_config(config)
    return [cls(server_url=url, api_key="fixture-token", tenant_id="fixture",kds_list=["kb"], **config)
            for cls in (AidpSearchTool, IndependentAidpSearchTool)]


@pytest.mark.case_id(CASE_ID)
@pytest.mark.stage("D2")
@pytest.mark.parametrize("method",sorted(SEARCH_METHODS))
def test_wire_channels_and_sources(provider, method):
    url, state = provider
    policies = []
    for tool in tools(url, search_method=method, top_k=7, reranking_enable=False, multi_modal=False):
        tool.observer = MessageObserver()
        if isinstance(tool,AidpSearchTool):
            tool.set_allowed_kds(["kb"])
        with httpx.Client() as client:
            tool._http_client = client
            result = json.loads(tool.forward("fixture question"))
        path, auth, payload = state["requests"][-1]
        assert path == "/KnowledgeBase/Tenants/fixture/Retrieval/FusionSearch"
        assert auth == "Bearer fixture-token"
        assert payload["kds_list"] == ["kb"]
        assert payload["search_method"] == method
        assert payload["topk"] == 7 and payload["multi_modal_enable"] is False
        assert not {"top_k","multi_modal","reranking_mode","metadata_condition","file_reorder_enable"} & payload.keys()
        enabled = set(method.split("|"))
        assert ("graph_search_config" in payload) == ("graph_search" in enabled)
        assert ("hybrid_search_config" in payload) == bool(enabled & {"vector_search","full_text_search"})
        if "graph_search_config" in payload:
            assert payload["graph_search_config"] == {"graph_score_threshold":0,"graph_reranking_enable":False,"with_logic_chain":False}
        if "hybrid_search_config" in payload:
            h=payload["hybrid_search_config"]
            assert "hybrid_top_k" not in h
            for channel,prefix in (("vector_search","vector"),("full_text_search","full_text")):
                assert (f"{prefix}_candidates" in h) == (channel in enabled)
                if channel in enabled:
                    assert h[f"{prefix}_candidates"]==10
                    assert h[f"{prefix}_score_threshold"]==0
        assert set(result) == {"notice", "results"}
        assert result["results"][0]["text"] == "fixture"
        messages = [json.loads(raw) for raw in tool.observer.get_cached_message()]
        chunk = json.loads(next(m["content"] for m in messages if m["type"] == "search_content"))[0]
        assert chunk["score"] == "0"
        assert chunk["score_details"]["chunk_id"] == "chunk"
        assert chunk["score_details"]["pages"] == [2,"3"]
        assert chunk["score_details"]["retrieval_source"] == state["body"]["result"][0]["retrieval_source"]
        policies.append(payload)
    assert policies[0] == policies[1]


@pytest.mark.case_id(CASE_ID)
@pytest.mark.stage("D2")
def test_wire_retry_errors_and_no_invalid_http(provider):
    url,state=provider
    for tool in tools(url):
        assert AidpSearchError is IndependentAidpSearchError is AidpRetrievalError
        for statuses,body,attempts,fails in [([503,200],{"result":[]},2,False),([503]*3,{"result":[]},3,True),([400],{"result":[]},1,True),([200],b"not-json",1,True),([200],{"result":{}},1,True),([200],{},1,True),([200],{"result":None},1,True),([200],[],1,True)]:
            state.update(statuses=statuses,body=body)
            before=len(state["requests"])
            with httpx.Client() as client:
                tool._http_client=client
                if fails:
                    with pytest.raises(AidpRetrievalError):
                        tool._execute_request("q",["kb"])
                else:
                    assert tool._execute_request("q", ["kb"]).records == []
            assert len(state["requests"])-before==attempts
    before=len(state["requests"])
    for config in ({"hybrid_top_k":8,"graph_top_k":5},{"reranking_enable":False,"graph_reranking_enable":True}):
        with pytest.raises(ValueError):
            tools(url,**config)
    for kind, operator, value in [
        ("number", ">=", "9007199254740993."), ("date", "before", "2026-12-19 10:30:10+08:00"),
    ]:
        with pytest.raises(ValueError):
            AidpSearchTool(
                server_url=url, api_key="fixture-token", tenant_id="fixture", kds_list=["kb"],
                metadata_filter={"enabled": True, "conditions": [
                    {"field_name": "field", "field_type": kind, "operator": operator, "value": value},
                ]},
            )
    assert len(state["requests"])==before


@pytest.mark.case_id(CASE_ID)
@pytest.mark.stage("D2")
@pytest.mark.parametrize("method", ["graph_search", "vector_search|graph_search"])
def test_model_trace_graph_and_legacy_fallback(provider, method):
    url, state = provider
    state["body"]["result"] *= 6
    graph = {
        "nodes": [
            {"graph_id": "entity:a", "label": "entity", "text": "Database", "score": 0},
            {"graph_id": "entity:b", "label": "entity", "text": "Host"},
            {"graph_id": "original_text:x", "label": "chunk", "score": 1},
        ],
        "edges": [
            {"source": "entity:a", "relation": "deployed_on", "target": "entity:b", "weight": 0.8},
            {"source": "entity:a", "relation": "text_conclude", "target": "original_text:x", "weight": 1},
        ],
    }
    for tool in tools(url, search_method=method, top_k=5, with_logic_chain=True):
        if isinstance(tool, AidpSearchTool):
            tool.set_allowed_kds(["kb"])
        with httpx.Client() as client:
            tool._http_client = client
            for raw in (graph, None, {"nodes": [], "edges": []}):
                tool.observer = MessageObserver()
                state["body"]["trace_graph"] = raw
                before = len(state["requests"])
                response = json.loads(tool.forward("fixture question"))
                assert len(state["requests"]) == before + 1
                assert state["requests"][-1][2]["graph_search_config"]["with_logic_chain"] is True
                assert len(response["results"]) == 6
                for row in response["results"]:
                    assert row["reference_mark"] == f"[[{row['index']}]]"
                messages = [json.loads(m) for m in tool.observer.get_cached_message()]
                chunks = json.loads(next(m["content"] for m in messages if m["type"] == "search_content"))
                assert len(chunks) == 6 and all("trace_graph" not in c for c in chunks)
                events = [json.loads(m["content"]) for m in messages if m["type"] == "aidp_trace_graph"]
                if raw is not graph:
                    assert not events
                    assert set(response) == {"notice", "results"}
                    continue
                trace = response["trace_graph"]
                assert events == [{
                    "trace_graph": trace,
                    "query": "fixture question",
                    "citation_keys": [item["index"] for item in response["results"]],
                }]
                assert "edge_fields" in trace["description"] and trace["description"].isascii()
                assert trace["nodes"]["E1"] == {"label": "entity", "text": "Database", "score": 0}
                assert trace["nodes"]["C1"] == {"label": "chunk", "score": 1}
                assert trace["edge_fields"] == ["source", "relation", "target", "weight"]
                assert trace["edges"] == [["E1", "deployed_on", "E2", 0.8], ["E1", "text_conclude", "C1", 1]]
                assert set(trace["relation_definitions"]) == {"text_conclude"}


@pytest.mark.case_id(CASE_ID)
@pytest.mark.stage("D2")
@pytest.mark.parametrize("method", ["graph_search", "vector_search|full_text_search|graph_search"])
def test_metadata_and_trace_share_one_search(provider, method):
    url, state = provider
    tool = AidpSearchTool(
        server_url=url, api_key="fixture-token", tenant_id="fixture", kds_list=["kb"],
        search_method=method, with_logic_chain=True, metadata_filter={"enabled": True, "match": "all", "conditions": [
            {"operator": "ends_with", "value": ".pdf"},
            {"field_name": "dept", "field_type": "string", "operator": "is", "value": "B"},
            {"field_name": "count", "field_type": "number", "operator": ">=", "value": "+9007199254740993"},
            {"field_name": "date", "field_type": "date", "operator": "before", "value": "2026-12-19 10:30:10"},
        ]},
    )
    tool.set_allowed_kds(["kb"])
    tool.observer = MessageObserver()
    graph = {
        "nodes": [{"graph_id": "entity:a", "label": "entity", "text": "A"},
                  {"graph_id": "original_text:x", "label": "chunk"}],
        "edges": [{"source": "entity:a", "relation": "text_conclude", "target": "original_text:x", "weight": 1}],
    }
    with httpx.Client() as client:
        tool._http_client = client
        state["body"]["trace_graph"] = graph
        hit = json.loads(tool.forward("fixture question"))
        assert hit["results"] and hit["trace_graph"]["edges"]
        state["body"] = {"result": [], "total_return_count": 0, "trace_graph": None}
        empty = json.loads(tool.forward("another question"))
        assert empty["results"] == [] and "trace_graph" not in empty
    assert len(state["requests"]) == 2
    for _, _, payload in state["requests"]:
        assert payload["search_method"] == method
        assert payload["graph_search_config"]["with_logic_chain"] is True
        assert "with_logic_chain" not in payload
        assert payload["metadata_condition"] == {"logical_operator": "and", "conditions": [
            {"name": "original_file_name", "comparison_operator": "end with", "value": ".pdf"},
            {"name": "dept", "comparison_operator": "is", "value": "B"},
            {"name": "count", "comparison_operator": ">=", "value": 9007199254740993},
            {"name": "date", "comparison_operator": "before", "value": "2026-12-19 10:30:10"},
        ]}
