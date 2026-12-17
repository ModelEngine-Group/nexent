# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

import importlib.util
import json
import os
import sys
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock

import httpx
import pytest


PROJECT_ROOT = str(Path(__file__).resolve().parents[3])
MODULE_PATH = os.path.join(PROJECT_ROOT, "sdk", "nexent", "core", "ext_components", "aidp", "aidp_search_tool.py")


@pytest.fixture
def aidp_module():
    original_modules = {}

    def register_module(name: str, module: ModuleType):
        if name in sys.modules:
            original_modules[name] = sys.modules[name]
        sys.modules[name] = module

    sdk_pkg = ModuleType("sdk")
    sdk_pkg.__path__ = []
    register_module("sdk", sdk_pkg)

    nexent_pkg = ModuleType("sdk.nexent")
    nexent_pkg.__path__ = []
    register_module("sdk.nexent", nexent_pkg)

    core_pkg = ModuleType("sdk.nexent.core")
    core_pkg.__path__ = [os.path.join(PROJECT_ROOT, "sdk", "nexent", "core")]
    register_module("sdk.nexent.core", core_pkg)

    tools_pkg = ModuleType("sdk.nexent.core.tools")
    tools_pkg.__path__ = [os.path.dirname(MODULE_PATH)]
    register_module("sdk.nexent.core.tools", tools_pkg)

    utils_pkg = ModuleType("sdk.nexent.core.utils")
    utils_pkg.__path__ = [os.path.join(PROJECT_ROOT, "sdk", "nexent", "core", "utils")]
    register_module("sdk.nexent.core.utils", utils_pkg)

    sdk_utils_pkg = ModuleType("sdk.nexent.utils")
    sdk_utils_pkg.__path__ = [os.path.join(PROJECT_ROOT, "sdk", "nexent", "utils")]
    register_module("sdk.nexent.utils", sdk_utils_pkg)

    smolagents_pkg = ModuleType("smolagents")
    smolagents_pkg.__path__ = []
    register_module("smolagents", smolagents_pkg)

    smolagents_tools_mod = ModuleType("smolagents.tools")

    class DummyTool:
        def __init__(self, *args, **kwargs):
            # Intentionally empty: stand-in for smolagents Tool that skips
            # validation in unit tests.
            return

    smolagents_tools_mod.Tool = DummyTool
    register_module("smolagents.tools", smolagents_tools_mod)

    observer_spec = importlib.util.spec_from_file_location(
        "sdk.nexent.core.utils.observer",
        os.path.join(PROJECT_ROOT, "sdk", "nexent", "core", "utils", "observer.py"),
    )
    observer_module = importlib.util.module_from_spec(observer_spec)
    register_module("sdk.nexent.core.utils.observer", observer_module)
    observer_spec.loader.exec_module(observer_module)

    message_spec = importlib.util.spec_from_file_location(
        "sdk.nexent.core.utils.tools_common_message",
        os.path.join(PROJECT_ROOT, "sdk", "nexent", "core", "utils", "tools_common_message.py"),
    )
    message_module = importlib.util.module_from_spec(message_spec)
    register_module("sdk.nexent.core.utils.tools_common_message", message_module)
    message_spec.loader.exec_module(message_module)

    http_client_mod = ModuleType("sdk.nexent.utils.http_client_manager")
    http_client_mod.http_client_manager = MagicMock()
    register_module("sdk.nexent.utils.http_client_manager", http_client_mod)

    module_name = "sdk.nexent.core.ext_components.aidp.aidp_search_tool"
    spec = importlib.util.spec_from_file_location(module_name, MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    module.__package__ = "sdk.nexent.core.ext_components.aidp"
    register_module(module_name, module)
    spec.loader.exec_module(module)

    try:
        yield module
    finally:
        for name in [
            module_name,
            "sdk.nexent.utils.http_client_manager",
            "sdk.nexent.core.utils.tools_common_message",
            "sdk.nexent.core.utils.observer",
            "smolagents.tools",
            "smolagents",
            "sdk.nexent.utils",
            "sdk.nexent.core.utils",
            "sdk.nexent.core.tools",
            "sdk.nexent.core",
            "sdk.nexent",
            "sdk",
        ]:
            if name in original_modules:
                sys.modules[name] = original_modules[name]
            else:
                sys.modules.pop(name, None)


@pytest.fixture
def mock_observer(aidp_module):
    observer = MagicMock(spec=aidp_module.MessageObserver)
    observer.lang = "en"
    observer.reserve_citations.side_effect = aidp_module.MessageObserver(lang="en").reserve_citations
    return observer


@pytest.fixture
def aidp_tool(aidp_module, mock_observer):
    mock_client = MagicMock()
    aidp_module.http_client_manager.get_sync_client.return_value = mock_client
    tool = aidp_module.AidpSearchTool(
        server_url="https://aidp.example.com/",
        api_key="jwt-token",
        tenant_id="aidp",
        kds_list='["kb1", "kb2"]',
        search_method="hybrid_search",
        reranking_enable=True,
        reranking_mode="high_accuracy",
        rewrite_enable=True,
        related_search_enable=True,
        score_threshold=0.7,
        top_k=2,
        hybrid_top_k=1,
        graph_top_k=1,
        multi_modal=True,
        observer=mock_observer,
    )
    tool._mock_http_client = mock_client
    return tool


def test_forward_rejects_more_than_ten_indices_before_retrieval(aidp_tool):
    with pytest.raises(ValueError, match="index_names supports up to 10"):
        aidp_tool.forward("question", index_names=[f"kb-{number}" for number in range(11)])

    aidp_tool._mock_http_client.post.assert_not_called()


def _build_aidp_response(records=None):
    if records is None:
        records = [
            {
                "id": "chunk-1",
                "chunk_type": "text",
                "title": "Text Doc",
                "text": "First result",
                "file_url": "https://aidp.example.com/files/1",
                "score": 0.95,
                "pages": [1],
                "metadata": {"source": "doc-1"},
            },
            {
                "id": "chunk-2",
                "chunk_type": "image",
                "title": "Image Doc",
                "text": "Image result",
                "file_url": "https://aidp.example.com/files/2.png",
                "score": 0.88,
                "pages": [2],
                "metadata": {"source": "doc-2"},
            },
        ]
    return {"result": records}


class TestAidpSearchToolInit:
    def test_init_success(self, aidp_module, mock_observer):
        mock_client = MagicMock()
        aidp_module.http_client_manager.get_sync_client.return_value = mock_client

        tool = aidp_module.AidpSearchTool(
                server_url="https://aidp.example.com/",
                api_key="jwt-token",
                tenant_id="aidp",
                kds_list='["kb1", "kb2"]',
                search_method="vector_search",
                reranking_enable=True,
                reranking_mode="high_accuracy",
                rewrite_enable=True,
                related_search_enable=True,
                score_threshold=1.0,
                top_k=100,
                multi_modal=True,
                observer=mock_observer,
            )

        assert tool.base_url == "https://aidp.example.com"
        assert tool.api_key == "jwt-token"
        assert tool.kds_list == ["kb1", "kb2"]
        assert tool.search_method == "vector_search"
        assert tool.reranking_enable is True
        assert tool.reranking_mode == "high_accuracy"
        assert tool.rewrite_enable is True
        assert tool.related_search_enable is True
        assert tool.score_threshold == pytest.approx(1.0)
        assert tool.top_k == 100
        assert tool.multi_modal is True
        assert tool.observer == mock_observer

    @pytest.mark.parametrize(
        "server_url,api_key,kds_list,expected_error",
        [
            ("", "jwt-token", '["kb1"]', "server_url is required and must be a non-empty string"),
            ("https://aidp.example.com", "", '["kb1"]', "api_key is required and must be a non-empty string"),
        ],
    )
    def test_init_invalid_required_values(
        self,
        server_url,
        api_key,
        kds_list,
        expected_error,
        mock_observer,
        aidp_module,
    ):
        with pytest.raises(ValueError) as exc_info:
            aidp_module.AidpSearchTool(
                server_url=server_url,
                api_key=api_key,
                tenant_id="aidp",
                kds_list=kds_list,
                observer=mock_observer,
            )

        assert expected_error in str(exc_info.value)

    def test_init_invalid_json_kds_list(self, aidp_module, mock_observer):
        with pytest.raises(ValueError) as exc_info:
            aidp_module.AidpSearchTool(
                server_url="https://aidp.example.com",
                api_key="jwt-token",
                tenant_id="aidp",
                kds_list="not-json",
                observer=mock_observer,
            )

        assert "kds_list must be a valid JSON array" in str(exc_info.value)

class TestAidpSearchToolForward:
    def test_forward_empty_query_raises(self, aidp_tool):
        with pytest.raises(ValueError) as exc_info:
            aidp_tool.forward("   ")

        assert "query is required and must be a non-empty string" in str(exc_info.value)

    def test_forward_reports_display_names_but_sends_kds_ids(self, aidp_tool):
        aidp_tool.kds_name_to_id_map = {
            "AIDP FAQ": "kb1",
            "AIDP API Guide": "kb2",
        }
        mock_response = MagicMock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {"result": []}
        aidp_tool._mock_http_client.post.return_value = mock_response

        result = json.loads(
            aidp_tool.forward("query", kds_list=["AIDP FAQ", "missing-kb"])
        )

        assert aidp_tool._mock_http_client.post.call_args.kwargs["json"]["kds_list"] == ["kb1"]
        assert set(result) == {"notice", "results"}
        assert 'not configured or unavailable: ["missing-kb"]' in result["notice"]
        assert 'remaining available knowledge bases ["AIDP FAQ"]' in result["notice"]
        assert "kb1" not in result["notice"]

    def test_forward_http_error_raises_wrapped_exception(self, aidp_tool):
        aidp_tool._mock_http_client.post.side_effect = httpx.HTTPError("boom")

        with pytest.raises(Exception) as exc_info:
            aidp_tool.forward("query")

        assert "AIDP HTTP error: request failed (HTTPError" in str(exc_info.value)

    def test_forward_invalid_response_shape_raises_wrapped_exception(self, aidp_tool):
        mock_response = MagicMock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {"result": {"unexpected": True}}
        aidp_tool._mock_http_client.post.return_value = mock_response

        with pytest.raises(Exception) as exc_info:
            aidp_tool.forward("query")

        assert "AIDP response field 'result' must be a list" in str(exc_info.value)


class TestAidpBuildImageUrl:
    """``_build_image_url`` joins the AIDP base URL, the KnowledgeBases path
    prefix, and the relative ``file_url`` returned by FusionSearch into a
    fully-qualified URL that the image proxy can GET with a Bearer token.
    """

    def test_empty_file_url_returns_empty_string(self, aidp_tool):
        assert aidp_tool._build_image_url("") == ""

    def test_forward_with_relative_file_url_emits_full_url_in_picture_channel(
        self, aidp_tool, mock_observer, aidp_module
    ):
        """End-to-end: a chunk whose file_url is a relative path must end up
        in the PICTURE_WEB message as the fully-qualified URL the image
        proxy can fetch."""
        mock_response = MagicMock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = _build_aidp_response(
            records=[
                {
                    "id": "img-1",
                    "chunk_type": "image",
                    "title": "Relative image",
                    "text": "",
                    "file_url": "kb-1/data/picture.png",
                    "score": 0.88,
                    "pages": [1],
                    "metadata": {},
                }
            ]
        )
        aidp_tool._mock_http_client.post.return_value = mock_response

        aidp_tool.forward("image query")

        picture_call = mock_observer.add_message.call_args_list[-1]
        assert picture_call.args[1] == aidp_module.ProcessType.PICTURE_WEB
        assert (
            "https://aidp.example.com/KnowledgeBase/Tenants/aidp/KnowledgeBases/kb-1/data/picture.png"
            in picture_call.args[2]
        )

class TestAidpFileIdentityAndNorthboundDownload:
    """Original-file identity and the northbound-only model download link."""

    FILE_UUID = "11111111-2222-4333-8444-555555555555"

    @classmethod
    def _records(cls):
        identity = {"kds_id": "kb-42", "file_uuid": cls.FILE_UUID}
        return [
            {
                "id": "chunk-1",
                "chunk_type": "text",
                "title": "Manual.pdf",
                "text": "first chunk",
                "file_url": "",
                "metadata": dict(identity),
            },
            {
                "id": "chunk-2",
                "chunk_type": "text",
                "title": "Manual.pdf",
                "text": "second chunk of the same file",
                "file_url": "",
                "metadata": dict(identity),
            },
            {
                "id": "chunk-3",
                "chunk_type": "text",
                "title": "No identity.pdf",
                "text": "the metadata has no locator",
                "file_url": "kb-42/data/picture.png",
                "metadata": {"source": "doc"},
            },
        ]

    def test_identity_is_projected_to_the_page_reference_only(self, aidp_tool):
        aidp_tool.top_k = 3
        ui_results, model_results, _ = aidp_tool._process_records(self._records())

        assert ui_results[0]["score_details"]["kds_id"] == "kb-42"
        assert ui_results[0]["score_details"]["file_uuid"] == self.FILE_UUID
        assert "kds_id" not in ui_results[2]["score_details"]
        assert "file_uuid" not in ui_results[2]["score_details"]
        assert all("northbound_api_download_url" not in item for item in model_results)
        assert all("northbound_api_download_url" not in item for item in ui_results)

    def test_northbound_link_is_model_only_and_stable_per_file(self, aidp_tool):
        aidp_tool.top_k = 3
        aidp_tool.set_northbound_download("https://api.example.com/api/")
        ui_results, model_results, _ = aidp_tool._process_records(self._records())

        expected = (
            "https://api.example.com/api/nb/v1/knowledge-bases/kb-42/files/"
            f"{self.FILE_UUID}/download"
        )
        assert model_results[0]["northbound_api_download_url"] == expected
        assert model_results[1]["northbound_api_download_url"] == expected
        assert "northbound_api_download_url" not in model_results[2]
        assert all("northbound_api_download_url" not in item for item in ui_results)

    def test_invalid_northbound_base_degrades_to_no_link(self, aidp_tool):
        aidp_tool.set_northbound_download("not-a-url")
        _, model_results, _ = aidp_tool._process_records(self._records())

        assert all("northbound_api_download_url" not in item for item in model_results)

    def test_path_segments_are_encoded(self, aidp_tool):
        aidp_tool.set_northbound_download("https://api.example.com")
        _, model_results, _ = aidp_tool._process_records(
            [
                {
                    "id": "chunk-1",
                    "title": "x",
                    "text": "x",
                    "metadata": {"kds_id": "kb/42", "file_uuid": "uuid 1"},
                }
            ]
        )

        assert model_results[0]["northbound_api_download_url"].endswith(
            "/knowledge-bases/kb%2F42/files/uuid%201/download"
        )


class TestAidpImageNorthboundDownload:
    """Northbound-only image download link for FusionSearch image chunks."""

    IMAGE_ID = "142515840_4e779b95-bc61-4d2d-bec4-3405717e1836.png"
    EXPECTED = (
        "https://api.example.com/api/nb/v1/knowledge-bases/kb-42/images/"
        f"{IMAGE_ID}/download?source=aidp"
    )

    @staticmethod
    def _image_chunk(file_url):
        return {
            "id": "image-1",
            "chunk_type": "image",
            "title": "Imaging.png",
            "text": "An image of the lesion.",
            "file_url": file_url,
        }

    def test_view_image_form_is_projected_to_the_model(self, aidp_tool):
        aidp_tool.top_k = 1
        aidp_tool.set_northbound_download("https://api.example.com/api/")
        ui_results, model_results, _ = aidp_tool._process_records(
            [self._image_chunk(f"kb-42/ViewImage/{self.IMAGE_ID}")]
        )

        assert model_results[0]["northbound_api_image_download_url"] == self.EXPECTED
        assert self.EXPECTED in model_results[0]["text"]
        assert "northbound_api_image_download_url" not in ui_results[0]

    def test_page_run_has_no_northbound_image_link(self, aidp_tool):
        aidp_tool.top_k = 1
        _, model_results, _ = aidp_tool._process_records(
            [self._image_chunk(f"kb-42/ViewImage/{self.IMAGE_ID}")]
        )

        assert "northbound_api_image_download_url" not in model_results[0]
        assert "Northbound image download URL" not in model_results[0]["text"]


class TestAidpSearchToolWhitelist:
    """Tests for the v7.1 whitelist mechanism (_whitelist_installed /
    _allowed_kds_set / set_allowed_kds / _filter_by_whitelist) and its
    integration with forward().

    Three semantics of set_allowed_kds:
      * None  → whitelist NOT installed (legacy / SDK unit-test mode)
      * []    → whitelist installed, empty (block ALL KBs)
      * [ids] → whitelist installed, only these KBs allowed
    """

    # ------------------------------------------------------------------
    # A. set_allowed_kds three semantics
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # B. _filter_by_whitelist behaviour
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # C. forward() with empty whitelist — block before HTTP call
    # ------------------------------------------------------------------

    def test_forward_empty_whitelist_returns_observation_without_http_call(self, aidp_tool):
        """An empty whitelist returns a denial observation without calling AIDP."""
        aidp_tool.set_allowed_kds([])

        result = json.loads(aidp_tool.forward("some query"))

        assert result["results"] == []
        assert "No configured knowledge bases are accessible" in result["notice"]
        aidp_tool._mock_http_client.post.assert_not_called()

    def test_forward_invalid_scope_with_no_available_kds_reports_no_search(self, aidp_tool):
        """An invalid request with an empty whitelist must not claim a search ran."""
        aidp_tool.set_allowed_kds([])

        result = json.loads(aidp_tool.forward("query", kds_list=["kb-missing"]))

        assert result["results"] == []
        assert 'not configured or unavailable: ["kb-missing"]' in result["notice"]
        assert "No accessible knowledge bases remained" in result["notice"]
        aidp_tool._mock_http_client.post.assert_not_called()

    # ------------------------------------------------------------------
    # D. forward() with privilege-escalation attempt
    # ------------------------------------------------------------------

    def test_forward_strips_unauthorized_kds_from_user_input(self, aidp_tool):
        """When the LLM passes kds_list that includes a non-whitelisted KB,
        that KB is silently removed and the query proceeds with allowed ones."""
        aidp_tool.set_allowed_kds(["kb1", "kb2"])

        mock_response = MagicMock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = _build_aidp_response(
            records=[
                {
                    "id": "chunk-1",
                    "chunk_type": "text",
                    "title": "Doc",
                    "text": "result",
                    "file_url": "",
                    "score": 0.9,
                    "pages": [],
                    "metadata": {},
                }
            ]
        )
        aidp_tool._mock_http_client.post.return_value = mock_response

        # "kb-99" is not whitelisted and must be stripped
        aidp_tool.forward("query", kds_list=["kb1", "kb-99", "kb2"])

        # Verify the HTTP call used only whitelisted KBs
        call_kwargs = aidp_tool._mock_http_client.post.call_args.kwargs
        sent_payload = call_kwargs["json"]
        assert "kb-99" not in sent_payload["kds_list"]
        assert "kb1" in sent_payload["kds_list"]
        assert "kb2" in sent_payload["kds_list"]

    def test_forward_notice_distinguishes_permission_and_unknown_kds(self, aidp_tool):
        aidp_tool.kds_name_to_id_map = {
            "AIDP FAQ": "kb1",
            "AIDP API Guide": "kb2",
        }
        aidp_tool.set_allowed_kds(["kb1"])
        aidp_tool._mock_http_client.post.return_value = MagicMock(
            raise_for_status=MagicMock(),
            json=MagicMock(return_value={"result": []}),
        )

        result = json.loads(
            aidp_tool.forward(
                "query", kds_list=["AIDP FAQ", "AIDP API Guide", "missing-kb"]
            )
        )

        sent_payload = aidp_tool._mock_http_client.post.call_args.kwargs["json"]
        assert sent_payload["kds_list"] == ["kb1"]
        assert 'no read permission: ["AIDP API Guide"]' in result["notice"]
        assert 'not configured or unavailable: ["missing-kb"]' in result["notice"]

    def test_forward_all_kds_filtered_returns_observation(self, aidp_tool):
        """An all-invalid explicit request stops before provider I/O."""
        aidp_tool.set_allowed_kds(["kb1"])
        mock_response = MagicMock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {"result": []}
        aidp_tool._mock_http_client.post.return_value = mock_response

        result = json.loads(
            aidp_tool.forward("query", kds_list=["kb-bad1", "kb-bad2"])
        )

        assert result["results"] == []
        assert 'not configured or unavailable: ["kb-bad1", "kb-bad2"]' in result["notice"]
        assert "search was not executed" in result["notice"]
        aidp_tool._mock_http_client.post.assert_not_called()

    def test_forward_no_whitelist_passes_all_kds(self, aidp_tool):
        """When set_allowed_kds was never called, all configured KBs pass."""
        # Default: _whitelist_installed is False
        mock_response = MagicMock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = _build_aidp_response()
        aidp_tool._mock_http_client.post.return_value = mock_response

        aidp_tool.forward("query")

        call_kwargs = aidp_tool._mock_http_client.post.call_args.kwargs
        sent_payload = call_kwargs["json"]
        assert sent_payload["kds_list"] == ["kb1", "kb2"]

    # ------------------------------------------------------------------
    # E. State switching
    # ------------------------------------------------------------------

    def test_filter_after_uninstall_becomes_noop(self, aidp_tool):
        """After uninstalling the whitelist, _filter_by_whitelist reverts
        to no-op behaviour."""
        aidp_tool.set_allowed_kds(["kb-1"])
        assert aidp_tool._filter_by_whitelist(["kb-99"]) == []

        aidp_tool.set_allowed_kds(None)
        assert aidp_tool._filter_by_whitelist(["kb-99"]) == ["kb-99"]


# ---------------------------------------------------------------------------
# _execute_request retry logic (502/503/504 transient retries)
# ---------------------------------------------------------------------------


class TestExecuteRequestRetry:
    """Covers the transient HTTP retry logic in _execute_request
    (502 / 503 / 504 with exponential backoff)."""

    def _make_response(self, status_code, json_data=None):
        resp = MagicMock()
        resp.status_code = status_code
        resp.reason_phrase = "Error"
        resp.request = httpx.Request("POST", "http://test")
        if json_data is not None:
            resp.json.return_value = json_data
            resp.raise_for_status.return_value = None
        else:
            resp.raise_for_status.side_effect = httpx.HTTPStatusError(
                message=f"{status_code}",
                request=resp.request,
                response=resp,
            )
        return resp

    def test_retry_503_all_attempts_exhausted_raises_shared_error(self, aidp_tool, monkeypatch):
        """All three failures use the shared status and attempt-count error."""
        resp_503 = self._make_response(503)
        aidp_tool._mock_http_client.post.return_value = resp_503

        import time as _time
        monkeypatch.setattr(_time, "sleep", lambda s: None)

        with pytest.raises(Exception) as exc_info:
            aidp_tool._execute_request("query", ["kb1"])
        assert "HTTP 503 after 3 attempts" in str(exc_info.value)
        assert aidp_tool._mock_http_client.post.call_count == 3

# ---------------------------------------------------------------------------
# _resolve_field_default with FieldInfo
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Init with empty tenant_id (line 183)
# ---------------------------------------------------------------------------


class TestInitEmptyTenantId:
    def test_non_string_tenant_id_raises(self, aidp_module, mock_observer):
        with pytest.raises(ValueError, match="tenant_id is required"):
            aidp_module.AidpSearchTool(
                server_url="https://aidp.example.com",
                api_key="jwt-token",
                tenant_id=123,
                kds_list='["kb1"]',
                observer=mock_observer,
            )


# ---------------------------------------------------------------------------
# forward() without observer (hits _emit_running_prompt and _emit_results
# early-return paths, lines 259, 319)
# ---------------------------------------------------------------------------


class TestForwardWithoutObserver:
    def test_forward_no_observer_succeeds(self, aidp_module):
        """Tool with observer=None exercises the early-return paths
        in _emit_running_prompt and _emit_results."""
        mock_client = MagicMock()
        aidp_module.http_client_manager.get_sync_client.return_value = mock_client

        mock_response = MagicMock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = _build_aidp_response(
            records=[
                {
                    "id": "chunk-1", "chunk_type": "text", "title": "Doc",
                    "text": "ok", "file_url": "", "score": 0.9,
                    "pages": [], "metadata": {},
                }
            ]
        )
        mock_client.post.return_value = mock_response

        tool = aidp_module.AidpSearchTool(
            server_url="https://aidp.example.com",
            api_key="jwt-token",
            tenant_id="aidp",
            kds_list='["kb1"]',
            observer=None,
        )
        tool._http_client = mock_client
        result = tool.forward("no observer query")
        parsed = json.loads(result)
        assert len(parsed["results"]) == 1


class TestResolveFieldDefault:
    """Covers _resolve_field_default when value is a FieldInfo instance."""

# ---------------------------------------------------------------------------
# _parse_kds_list with non-string input (pre-parsed list)
# ---------------------------------------------------------------------------


class TestParseKdsListNonString:
    def test_too_many_kds_raises(self, aidp_module):
        with pytest.raises(ValueError, match="0-10"):
            aidp_module._parse_kds_list(["kb"] * 11)

# ---------------------------------------------------------------------------
# _build_retrieve_payload with reranking disabled
# ---------------------------------------------------------------------------


class TestBuildRetrievePayload:
    def test_reranking_disabled_omits_reranking_mode(self, aidp_module, mock_observer):
        mock_client = MagicMock()
        aidp_module.http_client_manager.get_sync_client.return_value = mock_client

        tool = aidp_module.AidpSearchTool(
            server_url="https://aidp.example.com",
            api_key="jwt-token",
            tenant_id="aidp",
            kds_list='["kb1"]',
            reranking_enable=False,
            observer=mock_observer,
        )
        payload = tool._build_retrieve_payload("q", ["kb1"])
        assert "reranking_mode" not in payload

# ---------------------------------------------------------------------------
# _convert_to_kds_ids (kds_name -> kds_id resolution)
# ---------------------------------------------------------------------------


class TestConvertKdsIds:
    """Covers _convert_to_kds_ids and its integration with forward()."""

    def test_forward_converts_kds_names_before_whitelist_filter(self, aidp_tool, aidp_module):
        """End-to-end: set kds_name_to_id_map, call forward with kds_list
        containing a kds_name, verify the HTTP call uses the converted kds_id."""
        aidp_tool.kds_name_to_id_map = {"kb-a": "real-id-1"}
        aidp_tool.kds_list = ["real-id-1"]
        aidp_tool.set_allowed_kds(["real-id-1"])

        mock_response = MagicMock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = _build_aidp_response(
            records=[
                {
                    "id": "chunk-1", "chunk_type": "text", "title": "Doc",
                    "text": "result", "file_url": "", "score": 0.9,
                    "pages": [], "metadata": {},
                }
            ]
        )
        aidp_tool._mock_http_client.post.return_value = mock_response

        aidp_tool.forward("query", kds_list=["kb-a"])

        call_kwargs = aidp_tool._mock_http_client.post.call_args.kwargs
        sent_payload = call_kwargs["json"]
        # The HTTP call should use the resolved kds_id, not the kds_name
        assert "real-id-1" in sent_payload["kds_list"]
        assert "kb-a" not in sent_payload["kds_list"]
