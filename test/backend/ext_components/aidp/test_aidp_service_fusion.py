# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit tests for ext_components.aidp.services.aidp_service.fusion_search_impl.

The evaluation case-generation flow calls this helper server-side; these
tests exercise the wire mapping, response parsing and error translation with
a stubbed HTTP client (no AIDP server, no retries). Everything else imports
for real (backend consts, SDK http client manager, httpx) — no sys.modules
stubs, so this file cannot pollute sibling test modules.
"""

import importlib
import sys
from pathlib import Path
from unittest.mock import MagicMock

import httpx
import pytest

_REPO_ROOT = Path(__file__).resolve().parents[4]
for _p in (str(_REPO_ROOT), str(_REPO_ROOT / "backend"), str(_REPO_ROOT / "sdk")):
    if _p not in sys.path:
        sys.path.insert(0, _p)


@pytest.fixture
def fusion():
    """Freshly imported aidp_service module (stateless helpers under test)."""
    if "ext_components.aidp.services.aidp_service" in sys.modules:
        del sys.modules["ext_components.aidp.services.aidp_service"]
    return importlib.import_module("ext_components.aidp.services.aidp_service")


@pytest.fixture
def chunk_service():
    """Freshly imported split chunk service (search lives there now)."""
    if "ext_components.aidp.services.aidp_chunk_service" in sys.modules:
        del sys.modules["ext_components.aidp.services.aidp_chunk_service"]
    return importlib.import_module("ext_components.aidp.services.aidp_chunk_service")


def _install_client(monkeypatch, fusion, response) -> MagicMock:
    """Swap the shared http client for one returning ``response`` on POST."""
    client = MagicMock()
    client.post.return_value = response
    monkeypatch.setattr(
        fusion.http_client_manager, "get_sync_client", MagicMock(return_value=client)
    )
    return client


def _ok_response(payload: dict) -> httpx.Response:
    return httpx.Response(
        200, json=payload, request=httpx.Request("POST", "http://aidp.example/x")
    )


SERVER_URL = "http://aidp.example"
API_KEY = "test-key"


def _call_fusion(fusion, **overrides):
    kwargs = {
        "server_url": SERVER_URL,
        "api_key": API_KEY,
        "query": "q1",
        "kds_list": ["k1"],
    }
    kwargs.update(overrides)
    return fusion.fusion_search_impl(**kwargs)


class TestFusionSearchImpl:
    def test_posts_to_fusion_search_and_returns_records(self, fusion, monkeypatch):
        records = [{"id": 1, "text": "a"}, {"id": 2, "text": "b"}]
        client = _install_client(monkeypatch, fusion, _ok_response({"result": records}))

        out = _call_fusion(fusion, tenant_id="aidp", kds_list=["k1", "k2"], top_k=3)

        assert out == records
        assert client.post.call_count == 1
        url = client.post.call_args.args[0]
        payload = client.post.call_args.kwargs["json"]
        assert "/KnowledgeBase/Tenants/aidp/Retrieval/FusionSearch" in url
        assert payload["query"] == "q1"
        assert payload["kds_list"] == ["k1", "k2"]
        assert payload["search_method"] == "hybrid_search"
        assert payload["top_k"] == 3
        assert payload["multi_modal"] is False
        assert payload["reranking_enable"] is True
        assert (
            client.post.call_args.kwargs["headers"]["Authorization"]
            == f"Bearer {API_KEY}"
        )

    def test_missing_result_field_returns_empty(self, fusion, monkeypatch):
        _install_client(monkeypatch, fusion, _ok_response({"value": []}))
        assert _call_fusion(fusion) == []

    def test_non_dict_result_returns_empty(self, fusion, monkeypatch):
        _install_client(monkeypatch, fusion, _ok_response([1, 2, 3]))
        assert _call_fusion(fusion) == []

    def test_http_error_translates_to_app_exception(self, fusion, monkeypatch):
        bad = httpx.Response(
            500,
            json={"error": {"message": "internal"}},
            request=httpx.Request("POST", "http://aidp.example/x"),
        )
        client = _install_client(monkeypatch, fusion, bad)
        monkeypatch.setattr(
            fusion, "_request_with_retry", lambda fn, **kw: client.post(None)
        )

        with pytest.raises(Exception) as ei:
            _call_fusion(fusion)
        assert ei.value.error_code == fusion.ErrorCode.AIDP_SERVICE_ERROR

    def test_auth_error_maps_to_auth_code(self, fusion, monkeypatch):
        bad = httpx.Response(
            401, json={}, request=httpx.Request("POST", "http://aidp.example/x")
        )
        client = _install_client(monkeypatch, fusion, bad)
        monkeypatch.setattr(
            fusion, "_request_with_retry", lambda fn, **kw: client.post(None)
        )

        with pytest.raises(Exception) as ei:
            _call_fusion(fusion)
        assert ei.value.error_code == fusion.ErrorCode.AIDP_AUTH_ERROR

    def test_request_error_translates_to_connection_error(self, fusion, monkeypatch):
        client = MagicMock()
        client.post.side_effect = httpx.RequestError("connection refused")
        monkeypatch.setattr(
            fusion.http_client_manager, "get_sync_client", MagicMock(return_value=client)
        )

        with pytest.raises(Exception) as ei:
            _call_fusion(fusion)
        assert ei.value.error_code == fusion.ErrorCode.AIDP_CONNECTION_ERROR


class TestChunkSearchImpl:
    """The dedicated chunk search path reuses the SDK payload builder."""

    @pytest.mark.parametrize("optional, expected_metadata", [
        ({}, {}),
        ({"metadata": None, "file_url": None}, {}),
        ({"metadata": "unavailable"}, {}),
        ({"metadata": {"topic": "A"}}, {"topic": "A"}),
    ])
    def test_hit_without_file_locator_still_returns_text(self, chunk_service, monkeypatch, optional, expected_metadata):
        hit = {"id": 1, "text": "match", "title": "old.txt", "chunk_type": "text", "pages": [], "score": 0.8}
        monkeypatch.setattr(chunk_service, "_request_aidp_json", lambda *a, **kw: {"result": [{**hit, **optional}]})

        result = chunk_service.search_aidp_chunks_impl(SERVER_URL, API_KEY, "kb", "old.txt", "match")
        assert result["total_count"] == 1
        row = result["value"][0]
        assert row["chunk_text"] == "match"
        assert row["file_url"] == ""
        assert row["metadata"] == expected_metadata

    def test_builds_file_name_condition_and_maps_hits(
        self, chunk_service, monkeypatch
    ):
        captured = {}

        def fake_request(
            server_url, api_key, method, path, *, context=None,
            params=None, json_body=None,
        ):
            captured.update({
                "server_url": server_url,
                "api_key": api_key,
                "method": method,
                "path": path,
                "context": context,
                "payload": json_body,
            })
            return {
                "result": [
                    {
                        "id": 1001,
                        "score": 0.91,
                        "title": "演示.pdf",
                        "text": "检索内容",
                        "chunk_type": "table",
                        "pages": [2],
                        "metadata": {"章节": "检索指标"},
                        "file_url": "https://example.test/demo.pdf",
                    },
                ]
            }

        monkeypatch.setattr(chunk_service, "_request_aidp_json", fake_request)

        result = chunk_service.search_aidp_chunks_impl(
            SERVER_URL, API_KEY, "aidp-kb-demo", "演示.pdf", "检索", top_k=5,
            tenant_id="aidp",
        )

        payload = captured["payload"]
        assert captured["method"] == "POST"
        assert "/KnowledgeBase/Tenants/aidp/Retrieval/FusionSearch" in captured["path"]
        assert payload["kds_list"] == ["aidp-kb-demo"]
        assert payload["search_method"] == "vector_search|full_text_search"
        assert payload["topk"] == 5
        assert payload["multi_modal_enable"] is True
        assert payload["metadata_condition"] == {
            "logical_operator": "or",
            "conditions": [{
                "name": "original_file_name",
                # The chunk search is scoped to one exact original file name;
                # "is" prevents similarly named files from leaking in.
                "comparison_operator": "is",
                "value": "演示.pdf",
            }],
        }
        assert result["total_count"] == 1
        assert result["value"][0]["chunk_id"] == 1001
        assert result["value"][0]["chunk_type"] == "TABLE"
        assert result["value"][0]["page_ids"] == [2]
        assert result["value"][0]["metadata"] == {"章节": "检索指标"}
