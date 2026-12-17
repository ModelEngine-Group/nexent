# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import importlib.util
import json
import sys
import types
from pathlib import Path

import pytest
from unittest.mock import MagicMock, patch

REPO_ROOT = Path(__file__).resolve().parents[4]
_MODULE_MISSING = object()
_original_modules = {}


def _set_module(name, module):
    _original_modules.setdefault(name, sys.modules.get(name, _MODULE_MISSING))
    sys.modules[name] = module


def _pkg(name, path):
    mod = types.ModuleType(name)
    mod.__path__ = [str(path)]
    _set_module(name, mod)
    return mod


def _restore_modules():
    for name, original_module in _original_modules.items():
        if original_module is _MODULE_MISSING:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = original_module

_real_tools_common_spec = importlib.util.spec_from_file_location(
    "_real_tools_common_message",
    REPO_ROOT / "sdk" / "nexent" / "core" / "utils" / "tools_common_message.py",
)
_real_tools_common = importlib.util.module_from_spec(_real_tools_common_spec)
assert _real_tools_common_spec and _real_tools_common_spec.loader
_real_tools_common_spec.loader.exec_module(_real_tools_common)

sdk_pkg = _pkg("sdk", REPO_ROOT / "sdk")
nexent_pkg = _pkg("sdk.nexent", REPO_ROOT / "sdk" / "nexent")
core_pkg = _pkg("sdk.nexent.core", REPO_ROOT / "sdk" / "nexent" / "core")
tools_pkg = _pkg("sdk.nexent.core.tools", REPO_ROOT / "sdk" / "nexent" / "core" / "tools")
utils_pkg = _pkg("sdk.nexent.core.utils", REPO_ROOT / "sdk" / "nexent" / "core" / "utils")
models_pkg = _pkg("sdk.nexent.core.models", REPO_ROOT / "sdk" / "nexent" / "core" / "models")
vector_pkg = _pkg("sdk.nexent.vector_database", REPO_ROOT / "sdk" / "nexent" / "vector_database")
sdk_pkg.nexent = nexent_pkg
nexent_pkg.core = core_pkg
nexent_pkg.vector_database = vector_pkg
core_pkg.tools = tools_pkg
core_pkg.utils = utils_pkg
core_pkg.models = models_pkg

class MessageObserver:
    def add_message(self, *args, **kwargs):
        pass

class _ProcessType:
    OTHER = "OTHER"
    CARD = "CARD"
    SEARCH_CONTENT = "SEARCH_CONTENT"
    PICTURE_WEB = "PICTURE_WEB"

ProcessType = _ProcessType

observer_mod = types.ModuleType("sdk.nexent.core.utils.observer")
observer_mod.MessageObserver = MessageObserver
observer_mod.ProcessType = _ProcessType
_set_module("sdk.nexent.core.utils.observer", observer_mod)
utils_pkg.observer = observer_mod

class _EnumValue:
    def __init__(self, value):
        self.value = value

class _ToolCategory:
    SEARCH = _EnumValue("search")

class _ToolSign:
    KNOWLEDGE_BASE = _EnumValue("a")

class SearchResultTextMessage:
    def __init__(self, **kwargs):
        self.data = {
            "title": kwargs.get("title", ""),
            "content": kwargs.get("text", ""),
            "source_type": kwargs.get("source_type", ""),
            "url": kwargs.get("url", ""),
            "filename": kwargs.get("filename", ""),
            "published_date": kwargs.get("published_date", ""),
            "score": kwargs.get("score", 0),
            "score_details": kwargs.get("score_details", {}),
            "cite_index": kwargs.get("cite_index", 0),
            "search_type": kwargs.get("search_type", ""),
            "tool_sign": kwargs.get("tool_sign", ""),
        }

    def to_dict(self):
        return dict(self.data)

    def to_model_dict(self):
        return dict(self.data)


def build_knowledge_search_response(
    results,
    used_scope,
    permission_denied_scope,
    unavailable_scope,
    fallback_to_all,
    scope_was_specified,
):
    def format_scope(scope):
        return json.dumps(scope, ensure_ascii=False)

    filtered_messages = []
    if permission_denied_scope:
        filtered_messages.append(f"no read permission: {format_scope(permission_denied_scope)}")
    if unavailable_scope:
        filtered_messages.append(f"not configured or unavailable: {format_scope(unavailable_scope)}")
    filtered_notice = "; ".join(filtered_messages)
    if not used_scope:
        if filtered_notice:
            notice = f"NOTICE: Requested knowledge bases were filtered ({filtered_notice}). No accessible knowledge bases remained, so search was not executed."
        else:
            notice = "NOTICE: No configured knowledge bases are accessible, so search was not executed."
    elif filtered_notice and fallback_to_all:
            notice = f"NOTICE: Requested knowledge bases were filtered ({filtered_notice}). Search was broadened to all available configured knowledge bases {format_scope(used_scope)}. Do not retry the filtered knowledge bases."
    elif filtered_notice:
        notice = f"NOTICE: Requested knowledge bases were filtered ({filtered_notice}). Search was executed in the remaining available knowledge bases {format_scope(used_scope)}. Do not retry the filtered knowledge bases."
    elif scope_was_specified:
        notice = "NOTICE: Search was executed in the requested knowledge bases."
    else:
        notice = "NOTICE: No knowledge-base scope was specified. Search was executed using the agent's configured accessible knowledge bases."
    if not results and used_scope:
        notice += " No relevant information was found."
    return json.dumps(
        {
            "notice": notice,
            "results": results,
        }
    )

tools_common_mod = types.ModuleType("sdk.nexent.core.utils.tools_common_message")
tools_common_mod.SearchResultTextMessage = SearchResultTextMessage
tools_common_mod.ToolCategory = _ToolCategory
tools_common_mod.ToolSign = _ToolSign
tools_common_mod.build_knowledge_search_response = build_knowledge_search_response
tools_common_mod.knowledge_search_inputs = _real_tools_common.knowledge_search_inputs
tools_common_mod.parse_knowledge_indices = _real_tools_common.parse_knowledge_indices
tools_common_mod.validate_knowledge_query = _real_tools_common.validate_knowledge_query
tools_common_mod.resolve_knowledge_search_scope = (
    _real_tools_common.resolve_knowledge_search_scope
)
_set_module("sdk.nexent.core.utils.tools_common_message", tools_common_mod)
utils_pkg.tools_common_message = tools_common_mod

constants_mod = types.ModuleType("sdk.nexent.core.utils.constants")
constants_mod.RERANK_OVERSEARCH_MULTIPLIER = 10
_set_module("sdk.nexent.core.utils.constants", constants_mod)
utils_pkg.constants = constants_mod

class BaseEmbedding:
    pass

class BaseRerank:
    pass

embedding_mod = types.ModuleType("sdk.nexent.core.models.embedding_model")
embedding_mod.BaseEmbedding = BaseEmbedding
_set_module("sdk.nexent.core.models.embedding_model", embedding_mod)
models_pkg.embedding_model = embedding_mod

rerank_mod = types.ModuleType("sdk.nexent.core.models.rerank_model")
rerank_mod.BaseRerank = BaseRerank
_set_module("sdk.nexent.core.models.rerank_model", rerank_mod)
models_pkg.rerank_model = rerank_mod

class VectorDatabaseCore:
    pass

vector_base_mod = types.ModuleType("sdk.nexent.vector_database.base")
vector_base_mod.VectorDatabaseCore = VectorDatabaseCore
_set_module("sdk.nexent.vector_database.base", vector_base_mod)
vector_pkg.base = vector_base_mod

smolagents_mod = types.ModuleType("smolagents")
smolagents_tools_mod = types.ModuleType("smolagents.tools")


class Tool:
    """Mock Tool class that properly handles Pydantic Field definitions."""

    def __init__(self, *args, **kwargs):
        from pydantic.fields import FieldInfo

        # Set all provided kwargs as instance attributes
        for key, value in kwargs.items():
            setattr(self, key, value)

        # For any Pydantic Field attributes defined in class hierarchy that weren't provided,
        # extract their default values
        for cls in type(self).__mro__:
            if cls is Tool:
                continue
            if hasattr(cls, '__annotations__'):
                for name, hint in cls.__annotations__.items():
                    # Skip if already set from kwargs
                    if name in self.__dict__:
                        continue
                    # Check if there's a class attribute that's a FieldInfo
                    if hasattr(cls, name):
                        value = getattr(cls, name)
                        # Unwrap FieldInfo to get the default
                        if isinstance(value, FieldInfo):
                            # Handle default_factory
                            if value.default_factory is not None:
                                value = value.default_factory()
                            else:
                                value = value.default
                        setattr(self, name, value)

    def __setattr__(self, name, value):
        from pydantic.fields import FieldInfo
        # Unwrap FieldInfo when it's set after __init__ completes (not from kwargs)
        if isinstance(value, FieldInfo):
            # Check if this is a class-level default by looking at the class
            for cls in type(self).__mro__:
                if cls is Tool:
                    continue
                if hasattr(cls, name):
                    class_attr = getattr(cls, name)
                    if class_attr is value:
                        # This is a class-level FieldInfo default, unwrap it
                        if value.default_factory is not None:
                            value = value.default_factory()
                        else:
                            value = value.default
                        break
            else:
                # Not found in class hierarchy, unwrap it anyway
                if value.default_factory is not None:
                    value = value.default_factory()
                else:
                    value = value.default
        self.__dict__[name] = value

    def __repr__(self):
        return f"<MockTool _internal_document_paths={getattr(self, '_internal_document_paths', 'MISSING')}>"


smolagents_tools_mod.Tool = Tool
smolagents_mod.tools = smolagents_tools_mod
_set_module("smolagents", smolagents_mod)
_set_module("smolagents.tools", smolagents_tools_mod)

# Stub the gateway bridge: the tool only uses these adapter symbols for typing;
# the real gateway eagerly registers every vendor adapter and pulls absolute
# ``nexent.*`` / ``smolagents.*`` imports that the mocked env cannot satisfy.
_gateway_mod = types.ModuleType("sdk.nexent.core.gateway")
_gateway_mod.__path__ = []
_gateway_modality_mod = types.ModuleType("sdk.nexent.core.gateway.modality")
_gateway_modality_mod.__path__ = []
for _name in ("EmbeddingAdapter", "RerankAdapter"):
    setattr(_gateway_modality_mod, _name, MagicMock(name=f"gateway.modality.{_name}"))
_gateway_mod.modality = _gateway_modality_mod
_set_module("sdk.nexent.core.gateway", _gateway_mod)
_set_module("sdk.nexent.core.gateway.modality", _gateway_modality_mod)

MODULE_PATH = REPO_ROOT / "sdk" / "nexent" / "core" / "tools" / "knowledge_base_search_tool.py"
MODULE_NAME = "sdk.nexent.core.tools.knowledge_base_search_tool"
spec = importlib.util.spec_from_file_location(MODULE_NAME, MODULE_PATH)
knowledge_base_search_tool_module = importlib.util.module_from_spec(spec)
_set_module(MODULE_NAME, knowledge_base_search_tool_module)
assert spec and spec.loader
spec.loader.exec_module(knowledge_base_search_tool_module)
KnowledgeBaseSearchTool = knowledge_base_search_tool_module.KnowledgeBaseSearchTool
_restore_modules()


@pytest.fixture
def mock_observer():
    """Create a mock observer for testing"""
    observer = MagicMock(spec=MessageObserver)
    observer.lang = "en"
    return observer


@pytest.fixture
def mock_vdb_core():
    """Create a mock ElasticSearchCore for testing"""
    vdb_core = MagicMock()
    return vdb_core


@pytest.fixture
def mock_embedding_model():
    """Create a mock embedding model for testing"""
    model = MagicMock()
    return model


@pytest.fixture
def knowledge_base_search_tool(mock_observer, mock_vdb_core, mock_embedding_model):
    """Create KnowledgeBaseSearchTool instance for testing"""
    tool = KnowledgeBaseSearchTool(
        top_k=5,
        index_names=["test_index1", "test_index2"],
        observer=mock_observer,
        embedding_model=mock_embedding_model,
        vdb_core=mock_vdb_core,
        search_mode="hybrid",
        rerank=False,
        display_name_to_index_map={},
    )
    return tool


def create_mock_search_result(count=3):
    """Helper method to create mock search results"""
    results = []
    for i in range(count):
        result = {
            "document": {
                "title": f"Test Document {i}",
                "content": f"This is test content {i}",
                "filename": f"test_file_{i}.txt",
                "path_or_url": f"/path/to/file_{i}.txt",
                "create_time": "2024-01-01T12:00:00Z",
                "source_type": "file"
            },
            "score": 0.9 - (i * 0.1),
            "index": f"test_index_{i % 2 + 1}"
        }
        results.append(result)
    return results


class TestKnowledgeBaseSearchTool:
    """Test KnowledgeBaseSearchTool functionality"""

    def test_search_hybrid_merges_scores_and_highlight_terms(self, knowledge_base_search_tool):
        """Hybrid results merge branch scores and highlight terms into score_details."""
        mock_results = create_mock_search_result(1)
        mock_results[0]["scores"] = {"accurate": 0.6, "semantic": 0.8}
        mock_results[0]["highlight_terms"] = ["hybrid term"]
        knowledge_base_search_tool.vdb_core.hybrid_search.return_value = mock_results

        result = knowledge_base_search_tool.search_hybrid("test query", ["test_index1"], top_k=5)

        score_details = result["results"][0]["score_details"]
        assert score_details["accurate"] == 0.6
        assert score_details["semantic"] == 0.8
        assert score_details["retrieval_highlight_terms"] == ["hybrid term"]

    def test_search_hybrid_error(self, knowledge_base_search_tool):
        """Test hybrid search with error"""
        knowledge_base_search_tool.vdb_core.hybrid_search.side_effect = Exception("Search error")

        with pytest.raises(Exception) as excinfo:
            knowledge_base_search_tool.search_hybrid("test query", ["test_index1"], top_k=5)

        assert "Error during hybrid search" in str(excinfo.value)

    def test_forward_accurate_mode_success(self, knowledge_base_search_tool):
        """Test forward method with accurate search mode"""
        # Set search_mode to accurate
        knowledge_base_search_tool.search_mode = "accurate"

        # Mock search results
        mock_results = create_mock_search_result(2)
        knowledge_base_search_tool.vdb_core.accurate_search.return_value = mock_results

        result = knowledge_base_search_tool.forward("test query")

        # Parse result
        search_results = json.loads(result)["results"]

        # Verify result structure
        assert len(search_results) == 2

    def test_forward_semantic_mode_success(self, knowledge_base_search_tool):
        """Test forward method with semantic search mode"""
        # Set search_mode to semantic
        knowledge_base_search_tool.search_mode = "semantic"

        # Mock search results
        mock_results = create_mock_search_result(4)
        knowledge_base_search_tool.vdb_core.semantic_search.return_value = mock_results

        result = knowledge_base_search_tool.forward("test query")

        # Parse result
        search_results = json.loads(result)["results"]

        # Verify result structure
        assert len(search_results) == 4

    def test_forward_invalid_search_mode(self, knowledge_base_search_tool):
        """Test forward method with invalid search mode"""
        # Set invalid search_mode
        knowledge_base_search_tool.search_mode = "invalid"

        with pytest.raises(Exception) as excinfo:
            knowledge_base_search_tool.forward("test query")

        assert "Invalid search mode" in str(excinfo.value)
        assert "hybrid, accurate, semantic" in str(excinfo.value)

        # Verify card message is sent

    def test_forward_title_fallback(self, knowledge_base_search_tool):
        """Test forward method with title fallback to filename"""
        # Mock search results without title
        mock_results = [
            {
                "document": {
                    "title": None,  # No title
                    "content": "Test content",
                    "filename": "test.txt",  # Should be used as title
                    "path_or_url": "/path/test.txt",
                    "create_time": "2024-01-01T12:00:00Z",
                    "source_type": "file"
                },
                "score": 0.9,
                "index": "test_index"
            }
        ]
        knowledge_base_search_tool.vdb_core.hybrid_search.return_value = mock_results

        result = knowledge_base_search_tool.forward("test query")

        # Parse result
        search_results = json.loads(result)["results"]

        # Verify title fallback
        assert len(search_results) == 1
        assert search_results[0]["title"] == "test.txt"
        
    def test_forward_adds_picture_web_for_images(self, knowledge_base_search_tool, monkeypatch):
        """Forward should add picture messages when image results are present."""
        monkeypatch.setenv("DATA_PROCESS_SERVICE", "https://data-process")
        knowledge_base_search_tool.data_process_service = "https://data-process"

        mock_results = [
            {
                "document": {
                    "title": "Image Doc",
                    "content": json.dumps({"image_url": "s3://bucket/img.png"}),
                    "filename": "img.png",
                    "path_or_url": "/path/img.png",
                    "create_time": "2024-01-01T12:00:00Z",
                    "source_type": "file",
                    "process_source": "UniversalImageExtractor",
                },
                "score": 0.9,
                "index": "test_index"
            }
        ]
        knowledge_base_search_tool.vdb_core.hybrid_search.return_value = mock_results

        with patch.object(knowledge_base_search_tool, "_filter_images", return_value=["s3://bucket/img.png"]):
            knowledge_base_search_tool.forward("find images")

        calls = knowledge_base_search_tool.observer.add_message.call_args_list
        assert any(call.args[1] == ProcessType.PICTURE_WEB for call in calls)


class TestKnowledgeBaseSearchToolRerank:
    """Tests for KnowledgeBaseSearchTool rerank functionality."""

    def test_forward_with_rerank_enabled(self, mock_observer, mock_vdb_core, mock_embedding_model, mocker):
        """Test forward method when rerank is enabled and model is provided."""
        # Mock search results
        mock_results = [
            {
                "document": {
                    "title": "doc1",
                    "content": "content 1 about machine learning",
                    "filename": "doc1.txt",
                    "path_or_url": "/path/doc1.txt",
                    "create_time": "2024-01-01T12:00:00Z",
                    "source_type": "file"
                },
                "score": 0.9,
                "index": "kb1"
            },
            {
                "document": {
                    "title": "doc2",
                    "content": "content 2 about deep learning",
                    "filename": "doc2.txt",
                    "path_or_url": "/path/doc2.txt",
                    "create_time": "2024-01-01T12:00:00Z",
                    "source_type": "file"
                },
                "score": 0.8,
                "index": "kb1"
            }
        ]
        mock_vdb_core.hybrid_search.return_value = mock_results

        # Create mock rerank model
        mock_rerank_model = MagicMock()
        mock_rerank_model.rerank.return_value = [
            {"index": 1, "relevance_score": 0.95, "document": "content 2 about deep learning"},
            {"index": 0, "relevance_score": 0.85, "document": "content 1 about machine learning"},
        ]

        tool = KnowledgeBaseSearchTool(
            index_names=["kb1"],
            search_mode="hybrid",
            top_k=3,
            rerank=True,
            rerank_model_name="gte-rerank-v2",
            rerank_model=mock_rerank_model,
            vdb_core=mock_vdb_core,
            embedding_model=mock_embedding_model,
            observer=mock_observer,
            display_name_to_index_map={},
        )

        result = tool.forward("test query")
        results = json.loads(result)["results"]

        # Verify rerank was called
        mock_rerank_model.rerank.assert_called_once()
        call_args = mock_rerank_model.rerank.call_args
        assert call_args[1]["query"] == "test query"
        assert len(call_args[1]["documents"]) == 2

    def test_forward_rerank_error_continues(self, mock_observer, mock_vdb_core, mock_embedding_model):
        """Test that forward continues when rerank raises an exception."""
        # Mock search results
        mock_results = [
            {
                "document": {
                    "title": "doc1",
                    "content": "content 1",
                    "filename": "doc1.txt",
                    "path_or_url": "/path/doc1.txt",
                    "create_time": "2024-01-01T12:00:00Z",
                    "source_type": "file"
                },
                "score": 0.9,
                "index": "kb1"
            }
        ]
        mock_vdb_core.hybrid_search.return_value = mock_results

        # Create mock rerank model that raises exception
        mock_rerank_model = MagicMock()
        mock_rerank_model.rerank.side_effect = Exception("Rerank API error")

        tool = KnowledgeBaseSearchTool(
            index_names=["kb1"],
            search_mode="hybrid",
            top_k=3,
            rerank=True,
            rerank_model=mock_rerank_model,
            vdb_core=mock_vdb_core,
            embedding_model=mock_embedding_model,
            observer=mock_observer,
            display_name_to_index_map={},
        )

        # Should not raise, should continue with original results
        result = tool.forward("test query")
        assert result is not None


class TestEffectiveTopK:
    """Tests for effective_top_k calculation with rerank."""

    def test_effective_top_k_increases_with_rerank(self, mock_observer, mock_vdb_core, mock_embedding_model):
        """Test that effective_top_k is multiplied when rerank is enabled."""
        from sdk.nexent.core.utils.constants import RERANK_OVERSEARCH_MULTIPLIER

        mock_results = create_mock_search_result(10)
        mock_vdb_core.hybrid_search.return_value = mock_results

        tool = KnowledgeBaseSearchTool(
            index_names=["kb1"],
            search_mode="hybrid",
            top_k=5,
            rerank=True,
            vdb_core=mock_vdb_core,
            embedding_model=mock_embedding_model,
            observer=mock_observer,
            display_name_to_index_map={},
        )

        tool.forward("test query")

        call_kwargs = mock_vdb_core.hybrid_search.call_args[1]
        assert call_kwargs["top_k"] == 5 * RERANK_OVERSEARCH_MULTIPLIER


class TestKnowledgeBaseSearchToolMissingBranches:
    def test_convert_to_index_names_with_fieldinfo_default_factory(self, mock_observer, mock_vdb_core, mock_embedding_model):
        try:
            from pydantic import FieldInfo
        except ImportError:
            from pydantic.fields import FieldInfo

        tool = KnowledgeBaseSearchTool(
            index_names=["Knowledge A", "raw_index"],
            search_mode="hybrid",
            vdb_core=mock_vdb_core,
            embedding_model=mock_embedding_model,
            observer=mock_observer,
            display_name_to_index_map=FieldInfo(default_factory=lambda: {"Knowledge A": "es_index_a"}),
        )

        assert tool._convert_to_index_names(["Knowledge A", "raw_index"]) == ["es_index_a", "raw_index"]

    def test_apply_rerank_empty_and_invalid_results(self, mock_observer, mock_vdb_core, mock_embedding_model):
        tool = KnowledgeBaseSearchTool(
            index_names=["kb1"],
            search_mode="hybrid",
            vdb_core=mock_vdb_core,
            embedding_model=mock_embedding_model,
            observer=mock_observer,
            rerank=True,
            rerank_model=MagicMock(),
            display_name_to_index_map={},
        )

        kb_search_results = create_mock_search_result(2)
        tool.rerank_model.rerank.return_value = []
        assert tool._apply_rerank("query", kb_search_results, top_k=2) == kb_search_results

        tool.rerank_model.rerank.return_value = [{"index": 99, "relevance_score": 0.5}]
        assert tool._apply_rerank("query", kb_search_results, top_k=2) == kb_search_results

    def test_extract_image_url_success_and_failure(self):
        assert KnowledgeBaseSearchTool._extract_image_url(
            {
                "process_source": "UniversalImageExtractor",
                "content": json.dumps({"image_url": "s3://bucket/img.png"}),
            }
        ) == "s3://bucket/img.png"

        assert KnowledgeBaseSearchTool._extract_image_url(
            {
                "process_source": "UniversalImageExtractor",
                "content": "not-json",
            }
        ) is None

        assert KnowledgeBaseSearchTool._extract_image_url(
            {
                "process_source": "file",
                "content": json.dumps({"image_url": "s3://bucket/img.png"}),
            }
        ) is None

    def test_record_search_results_image_filter_paths(self, mock_observer, mock_vdb_core, mock_embedding_model):
        tool = KnowledgeBaseSearchTool(
            index_names=["kb1"],
            search_mode="hybrid",
            vdb_core=mock_vdb_core,
            embedding_model=mock_embedding_model,
            observer=mock_observer,
            display_name_to_index_map={},
        )

        search_results = [{"title": "Doc", "content": "Body"}]
        tool._record_search_results(search_results, [], "query")
        mock_observer.add_message.assert_called_once()
        mock_observer.add_message.reset_mock()

        with patch.object(tool, "_filter_images", return_value=[]):
            tool._record_search_results(search_results, ["img1"], "query")
        assert any(call.args[1] == ProcessType.PICTURE_WEB for call in mock_observer.add_message.call_args_list)
        mock_observer.add_message.reset_mock()

        with patch.object(tool, "_filter_images", side_effect=Exception("boom")):
            tool._record_search_results(search_results, ["img2"], "query")
        assert any(call.args[1] == ProcessType.PICTURE_WEB for call in mock_observer.add_message.call_args_list)

    def test_search_error_wrappers(self, mock_observer, mock_vdb_core, mock_embedding_model):
        tool = KnowledgeBaseSearchTool(
            index_names=["kb1"],
            search_mode="hybrid",
            vdb_core=mock_vdb_core,
            embedding_model=mock_embedding_model,
            observer=mock_observer,
            display_name_to_index_map={},
        )

        mock_vdb_core.accurate_search.side_effect = Exception("accurate boom")
        with pytest.raises(Exception, match="Error during accurate search"):
            tool.search_accurate("query", ["kb1"], top_k=1)

        mock_vdb_core.accurate_search.side_effect = None
        mock_vdb_core.semantic_search.side_effect = Exception("semantic boom")
        with pytest.raises(Exception, match="Error during semantic search"):
            tool.search_semantic("query", ["kb1"], top_k=1)

    def test_filter_images_success_and_event_loop_failure(self, mock_observer, mock_vdb_core, mock_embedding_model, monkeypatch, mocker):
        import asyncio

        tool = KnowledgeBaseSearchTool(
            index_names=["kb1"],
            search_mode="hybrid",
            vdb_core=mock_vdb_core,
            embedding_model=mock_embedding_model,
            observer=mock_observer,
            display_name_to_index_map={},
        )
        tool.data_process_service = "https://data-process"

        class FakeResponse:
            def __init__(self, status, payload=None):
                self.status = status
                self._payload = payload or {}

            async def json(self):
                return self._payload

        class FakePostContext:
            def __init__(self, url):
                self.url = url

            async def __aenter__(self):
                if self.url == "raise":
                    raise RuntimeError("request boom")
                if self.url == "bad":
                    return FakeResponse(500, {})
                if self.url == "skip":
                    return FakeResponse(200, {"is_important": False})
                return FakeResponse(200, {"is_important": True})

            async def __aexit__(self, exc_type, exc, tb):
                return False

        class FakeSession:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            def post(self, api_url, data):
                return FakePostContext(data["image_url"])

        fake_aiohttp = types.ModuleType("aiohttp")
        fake_aiohttp.TCPConnector = lambda limit=0: object()
        fake_aiohttp.ClientTimeout = lambda total=0: object()
        fake_aiohttp.ClientSession = FakeSession
        monkeypatch.setitem(sys.modules, "aiohttp", fake_aiohttp)

        assert tool._filter_images(["keep", "skip", "bad", "raise"], "query") == ["keep"]

        mocker.patch("asyncio.new_event_loop", side_effect=RuntimeError("loop boom"))
        assert tool._filter_images(["keep"], "query") == []


class TestSearchContentObserver:
    """Tests for SEARCH_CONTENT observer message."""

    def test_forward_no_search_content_without_observer(self, mock_vdb_core, mock_embedding_model):
        """Test that forward works without observer and doesn't send SEARCH_CONTENT."""
        mock_results = create_mock_search_result(1)
        mock_vdb_core.hybrid_search.return_value = mock_results

        tool = KnowledgeBaseSearchTool(
            index_names=["kb1"],
            search_mode="hybrid",
            vdb_core=mock_vdb_core,
            embedding_model=mock_embedding_model,
            observer=None,
            display_name_to_index_map={},
        )

        result = tool.forward("test query")

        assert result is not None


class TestToolMetadata:
    """Tests for tool metadata attributes."""

    def test_tool_category(self, knowledge_base_search_tool):
        """Test tool category is SEARCH."""
        from sdk.nexent.core.utils.tools_common_message import ToolCategory
        assert knowledge_base_search_tool.category == ToolCategory.SEARCH.value

    def test_inputs_contain_required_fields(self):
        """Test that inputs dict contains required fields."""
        assert "query" in KnowledgeBaseSearchTool.inputs
        assert KnowledgeBaseSearchTool.inputs["query"]["type"] == "string"



class TestFieldInfoDefaultFactory:
    """Tests for FieldInfo default_factory handling.

    smolagents Tool may not properly expand Field defaults, so the code
    handles FieldInfo objects with both .default and .default_factory attributes.
    These tests verify the correct handling of both cases.
    """

    def test_convert_to_index_names_with_fieldinfo_default_factory(self, mock_observer, mock_vdb_core, mock_embedding_model):
        """Test _convert_to_index_names handles FieldInfo with default_factory correctly."""
        try:
            from pydantic import FieldInfo
        except ImportError:
            from pydantic.fields import FieldInfo

        # Create a FieldInfo with default_factory only (Pydantic doesn't allow both)
        field_info_with_factory = FieldInfo(
            default_factory=lambda: {"Knowledge X": "es_index_x", "Knowledge Y": "es_index_y"}
        )

        tool = KnowledgeBaseSearchTool(
            index_names=[],
            search_mode="hybrid",
            vdb_core=mock_vdb_core,
            embedding_model=mock_embedding_model,
            observer=mock_observer,
            display_name_to_index_map=field_info_with_factory,
        )

        result = tool._convert_to_index_names(["Knowledge X", "Knowledge Y"])

        # Should convert using the factory result
        assert result == ["es_index_x", "es_index_y"]

class TestDocumentPathsAccessControl:
    """Tests for document_paths access control functionality."""

    def _create_mock_formatted_results_with_paths(self, paths: list) -> list:
        """Create mock search results in FORMATTED format for _filter_by_document_paths tests.

        After search_hybrid processes VDB results, the path_or_url is at the top level.
        """
        results = []
        for path in paths:
            results.append({
                "path_or_url": path,
                "title": f"Document {path}",
                "content": f"Content for {path}",
                "filename": f"{path}.txt",
                "source_type": "file",
                "create_time": "2024-01-01T12:00:00Z",
                "score": 0.9,
                "index": "test_index"
            })
        return results

    def _create_mock_vdb_results_with_paths(self, paths: list) -> list:
        """Create mock search results in VDB format for forward() tests.

        VDB returns results with a nested 'document' object.
        """
        results = []
        for path in paths:
            results.append({
                "document": {
                    "path_or_url": path,
                    "title": f"Document {path}",
                    "content": f"Content for {path}",
                    "filename": f"{path}.txt",
                    "source_type": "file",
                    "create_time": "2024-01-01T12:00:00Z",
                },
                "score": 0.9,
                "index": "test_index"
            })
        return results
        return results

    def test_set_document_paths_method(self, mock_vdb_core, mock_embedding_model):
        """Test the set_document_paths method updates the internal filter."""
        tool = KnowledgeBaseSearchTool(
            index_names=["kb1"],
            search_mode="hybrid",
            vdb_core=mock_vdb_core,
            embedding_model=mock_embedding_model,
            document_paths=None,
        )

        # Initially no filter
        results = self._create_mock_formatted_results_with_paths(["s3://bucket/doc1.txt", "s3://bucket/doc2.txt"])
        assert len(tool._filter_by_document_paths(results)) == 2

        # Set document_paths filter
        tool.set_document_paths(["s3://bucket/doc1.txt"])
        filtered = tool._filter_by_document_paths(results)

        # Only doc1 should be returned
        assert len(filtered) == 1
        assert filtered[0].get("path_or_url") == "s3://bucket/doc1.txt"

    def test_forward_with_document_paths_filter(self, mock_vdb_core, mock_embedding_model, mock_observer):
        """Test that forward method applies document_paths filter to search results."""
        tool = KnowledgeBaseSearchTool(
            index_names=["kb1"],
            search_mode="hybrid",
            vdb_core=mock_vdb_core,
            embedding_model=mock_embedding_model,
            observer=mock_observer,
            document_paths=["s3://bucket/doc1.txt"],
            top_k=5,
        )

        # Mock VDB returns 3 results, but only 1 matches the filter
        # VDB returns nested 'document' format
        mock_results = self._create_mock_vdb_results_with_paths(["s3://bucket/doc1.txt", "s3://bucket/doc2.txt", "s3://bucket/doc3.txt"])
        mock_vdb_core.hybrid_search.return_value = mock_results

        result = tool.forward("test query")
        search_results = json.loads(result)["results"]

        # Only doc1 should be in the result
        assert len(search_results) == 1
        assert search_results[0].get("url") == "s3://bucket/doc1.txt"

    def test_forward_with_document_paths_filter_no_results_after_filter(self, mock_vdb_core, mock_embedding_model, mock_observer):
        """All filtered results should produce a safe no-evidence observation."""
        tool = KnowledgeBaseSearchTool(
            index_names=["kb1"],
            search_mode="hybrid",
            vdb_core=mock_vdb_core,
            embedding_model=mock_embedding_model,
            observer=mock_observer,
            document_paths=["s3://bucket/nonexistent.txt"],
            top_k=5,
        )

        # Mock VDB returns 3 results, none match the filter
        mock_results = self._create_mock_vdb_results_with_paths(["s3://bucket/doc1.txt", "s3://bucket/doc2.txt", "s3://bucket/doc3.txt"])
        mock_vdb_core.hybrid_search.return_value = mock_results

        result = json.loads(tool.forward("test query"))

        assert result["results"] == []
        assert "No knowledge-base scope was specified" in result["notice"]
        assert "No relevant information was found" in result["notice"]

    def test_filter_by_document_paths_unwraps_fieldinfo_default(self, mock_vdb_core, mock_embedding_model):
        """Filter should tolerate a FieldInfo default instead of a concrete list.

        Regression: smolagents' Tool wrapper does not expand FieldInfo defaults for
        parameters declared with `exclude=True`, so `self._internal_document_paths`
        may arrive as a FieldInfo. The filter must unwrap it instead of failing with
        `TypeError: argument of type 'FieldInfo' is not iterable`.
        """
        try:
            from pydantic import FieldInfo
        except ImportError:
            from pydantic.fields import FieldInfo

        field_info_default = FieldInfo(default=["s3://bucket/doc1.txt"])

        tool = KnowledgeBaseSearchTool(
            index_names=["kb1"],
            search_mode="hybrid",
            vdb_core=mock_vdb_core,
            embedding_model=mock_embedding_model,
            document_paths=None,
        )
        # Simulate a FieldInfo being assigned directly (e.g. from smolagents wrapper).
        tool._internal_document_paths = field_info_default

        results = self._create_mock_formatted_results_with_paths(
            ["s3://bucket/doc1.txt", "s3://bucket/doc2.txt"]
        )
        filtered = tool._filter_by_document_paths(results)

        assert len(filtered) == 1
        assert filtered[0]["path_or_url"] == "s3://bucket/doc1.txt"
# ============================================================================
# KB Read Permission Control Tests (Issue #3339)
# ============================================================================


class TestAllowedIndexNamesWhitelist:
    """Tests for allowed_index_names whitelist filtering in forward()."""

    def test_forward_filters_unauthorized_indices(self, mock_observer, mock_vdb_core, mock_embedding_model):
        """
        When allowed_index_names is set, forward() filters out any index_name not in the whitelist
        before calling hybrid_search.
        """
        mock_results = create_mock_search_result(2)
        mock_vdb_core.hybrid_search.return_value = mock_results

        tool = KnowledgeBaseSearchTool(
            top_k=5,
            index_names=["allowed_kb", "forbidden_kb"],
            observer=mock_observer,
            embedding_model=mock_embedding_model,
            vdb_core=mock_vdb_core,
            search_mode="hybrid",
            allowed_index_names=["allowed_kb"],
            display_name_to_index_map={},
        )

        result = tool.forward("test query")

        # Verify hybrid_search was called with only the allowed index
        call_kwargs = mock_vdb_core.hybrid_search.call_args[1]
        assert call_kwargs["index_names"] == ["allowed_kb"]
        assert "forbidden_kb" not in call_kwargs["index_names"]

    def test_forward_notice_distinguishes_permission_and_unknown_indices(
        self, mock_observer, mock_vdb_core, mock_embedding_model
    ):
        mock_vdb_core.hybrid_search.return_value = []
        tool = KnowledgeBaseSearchTool(
            top_k=5,
            index_names=["allowed_kb", "forbidden_kb"],
            observer=mock_observer,
            embedding_model=mock_embedding_model,
            vdb_core=mock_vdb_core,
            search_mode="hybrid",
            allowed_index_names=["allowed_kb"],
            display_name_to_index_map={
                "Allowed KB": "allowed_kb",
                "Forbidden KB": "forbidden_kb",
            },
        )

        result = json.loads(
            tool.forward("test query", index_names=["Allowed KB", "Forbidden KB", "Missing KB"])
        )

        assert mock_vdb_core.hybrid_search.call_args.kwargs["index_names"] == ["allowed_kb"]
        assert 'no read permission: ["Forbidden KB"]' in result["notice"]
        assert 'not configured or unavailable: ["Missing KB"]' in result["notice"]

    @pytest.mark.parametrize(
        ("requested", "expected_used", "expected_ignored", "rejected"),
        [
            (["kb1", "kb2"], ["kb1", "kb2"], [], False),
            (["kb1", "kb-missing"], ["kb1"], ["kb-missing"], False),
            (["kb-missing"], [], ["kb-missing"], True),
        ],
    )
    def test_forward_corrects_requested_scope(
        self,
        requested,
        expected_used,
        expected_ignored,
        rejected,
        mock_observer,
        mock_vdb_core,
        mock_embedding_model,
    ):
        mock_vdb_core.hybrid_search.return_value = []
        tool = KnowledgeBaseSearchTool(
            top_k=5,
            index_names=["kb1", "kb2", "kb3"],
            observer=mock_observer,
            embedding_model=mock_embedding_model,
            vdb_core=mock_vdb_core,
            search_mode="hybrid",
            display_name_to_index_map={},
        )

        response = json.loads(tool.forward("test query", index_names=requested))

        if expected_used:
            call_kwargs = mock_vdb_core.hybrid_search.call_args.kwargs
            assert call_kwargs["index_names"] == expected_used
        else:
            mock_vdb_core.hybrid_search.assert_not_called()
        if expected_ignored:
            assert "not configured or unavailable" in response["notice"]
            for ignored_index in expected_ignored:
                assert ignored_index in response["notice"]
            if rejected:
                assert "search was not executed" in response["notice"]
            else:
                assert "remaining available knowledge bases" in response["notice"]
        else:
            assert "Search was executed in the requested knowledge bases" in response["notice"]

    def test_forward_with_no_overlap_returns_early(self, mock_observer, mock_vdb_core, mock_embedding_model):
        """
        When allowed_index_names has no intersection with configured indices,
        forward() returns early without calling hybrid_search.
        """
        tool = KnowledgeBaseSearchTool(
            top_k=5,
            index_names=["kb1", "kb2"],
            observer=mock_observer,
            embedding_model=mock_embedding_model,
            vdb_core=mock_vdb_core,
            search_mode="hybrid",
            allowed_index_names=["kb3", "kb4"],
            display_name_to_index_map={},
        )

        result = tool.forward("test query")

        mock_vdb_core.hybrid_search.assert_not_called()
        # Clear permission-denial observation is returned
        result = json.loads(result)
        assert result["results"] == []
        assert "No configured knowledge bases are accessible" in result["notice"]
