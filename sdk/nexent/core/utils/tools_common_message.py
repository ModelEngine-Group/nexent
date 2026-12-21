# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
from dataclasses import dataclass
from enum import Enum
from functools import wraps
from typing import Any, Dict, List, Optional, Sequence


KNOWLEDGE_TOOL_SCOPE_FIELDS = {
    "knowledge_base_search": "index_names",
    "datamate_search": "index_names",
    "aidp_search": "kds_list",
    "ind_aidp_search": "kds_list",
    "dify_search": "dataset_ids",
    "idata_search": "dataset_ids",
    "haotian_search": "dataset_ids",
    "ragflow_search": "dataset_ids",
}


def knowledge_search_inputs() -> dict:
    return {
        "query": {
            "type": "string",
            "description": "The search query to perform.",
            "description_zh": "要执行的搜索查询词",
        },
        "index_names": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Optional knowledge base IDs from the available scope. Omit or pass [] to use the default scope.",
            "description_zh": "可选。从可用范围中选择知识库标识，省略或传空数组时使用默认范围。",
            "nullable": True,
        },
    }


def validate_knowledge_query(query: str) -> None:
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query is required and must be a non-empty string")


def parse_knowledge_indices(value: Any, *, legacy: bool = False, single_id: bool = False) -> list[str]:
    if legacy and isinstance(value, str):
        value = value.strip()
        if not value:
            return []
        if single_id and not value.startswith("["):
            value = [value]
        else:
            try:
                value = json.loads(value)
            except json.JSONDecodeError as exc:
                raise ValueError("index_names must be an array of non-empty strings") from exc
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        raise ValueError("index_names must be an array of non-empty strings")
    return [item.strip() for item in value]


def accept_legacy_knowledge_arguments(*, scope_alias=None, query_alias=None, positional_scope=None, single_id=False):
    """Accept historical arguments without advertising them in the tool signature."""
    def decorate(forward):
        @wraps(forward)
        def call(self, *args, **kwargs):
            if query_alias and query_alias in kwargs:
                old_query = kwargs.pop(query_alias)
                query = args[0] if args else kwargs.setdefault("query", old_query)
                if query != old_query:
                    raise ValueError(f"query conflicts with {query_alias}")
            if scope_alias and scope_alias in kwargs:
                old_scope = kwargs.pop(scope_alias)
                old_scope = None if old_scope is None else parse_knowledge_indices(
                    old_scope, legacy=True, single_id=single_id,
                )
                if len(args) > positional_scope:
                    new_scope = args[positional_scope]
                else:
                    new_scope = kwargs.setdefault("index_names", old_scope)
                if new_scope is not None:
                    new_scope = parse_knowledge_indices(new_scope, legacy=True, single_id=single_id)
                if list(dict.fromkeys(new_scope or [])) != list(dict.fromkeys(old_scope or [])):
                    raise ValueError(f"index_names conflicts with {scope_alias}")
            if positional_scope is not None and len(args) > positional_scope and isinstance(args[positional_scope], str):
                scope = parse_knowledge_indices(args[positional_scope], legacy=True, single_id=single_id)
                args = (*args[:positional_scope], scope, *args[positional_scope + 1:])
            return forward(self, *args, **kwargs)
        return call
    return decorate


class ToolSign(Enum):
    """Tool identifier enum for distinguishing different search sources in summaries"""
    KNOWLEDGE_BASE = "a"      # Knowledge base search tool identifier
    EXA_SEARCH = "b"  # Exa search tool identifier
    LINKUP_SEARCH = "c"       # Linkup search tool identifier
    TAVILY_SEARCH = "d"  # Tavily search tool identifier
    DEEPSEEK_SEARCH = "o"  # DeepSeek search tool identifier
    DATAMATE_SEARCH = "e"  # DataMate search tool identifier
    FILE_OPERATION = "f"      # File operation tool identifier
    DIFY_SEARCH = "g"  # Dify search tool identifier
    IDATA_SEARCH = "h"  # iData search tool identifier
    HAOTIAN_SEARCH = "i"  # Haotian search tool identifier
    RAGFLOW_SEARCH = "k"  # RAGFlow search tool identifier
    AIDP_SEARCH = "j"  # AIDP search tool identifier
    INDEPENDENT_AIDP_SEARCH = "l"  # Independent AIDP search tool identifier
    MEMORY_OPERATION = "n"      # Memory operation tool identifier
    SKILL_OPERATION = "s"     # Skill script / file tool identifier
    TERMINAL_OPERATION = "t"  # Terminal operation tool identifier
    MULTIMODAL_OPERATION = "m"  # Multimodal operation tool identifier
    PLAN_OPERATION = "p"       # Plan / step-state tool identifier (v1.4)
    DATABASE_OPERATION = "z"  # Database operation tool identifier
    MCP_SEARCH = "q"  # MCP retrieval tool identifier (e.g. data-platform RAG via MCP)


# Tool sign mapping for backward compatibility
TOOL_SIGN_MAPPING = {
    "deepseek_search": ToolSign.DEEPSEEK_SEARCH.value,
    "knowledge_base_search": ToolSign.KNOWLEDGE_BASE.value,
    "tavily_search": ToolSign.TAVILY_SEARCH.value,
    "linkup_search": ToolSign.LINKUP_SEARCH.value,
    "exa_search": ToolSign.EXA_SEARCH.value,
    "datamate_search": ToolSign.DATAMATE_SEARCH.value,
    "dify_search": ToolSign.DIFY_SEARCH.value,
    "idata_search": ToolSign.IDATA_SEARCH.value,
    "haotian_search": ToolSign.HAOTIAN_SEARCH.value,
    "ragflow_search": ToolSign.RAGFLOW_SEARCH.value,
    "aidp_search": ToolSign.AIDP_SEARCH.value,
    "ind_aidp_search": ToolSign.INDEPENDENT_AIDP_SEARCH.value,
    "file_operation": ToolSign.FILE_OPERATION.value,
    "terminal_operation": ToolSign.TERMINAL_OPERATION.value,
    "multimodal_operation": ToolSign.MULTIMODAL_OPERATION.value,
    "database_operation": ToolSign.DATABASE_OPERATION.value,
    "memory_operation": ToolSign.MEMORY_OPERATION.value,
}

# Reverse mapping for lookup
REVERSE_TOOL_SIGN_MAPPING = {v: k for k, v in TOOL_SIGN_MAPPING.items()}


class ToolCategory(Enum):
    """Enumeration for MCP tool categories"""
    SEARCH = "search"
    FILE = "file"
    EMAIL = "email"
    TERMINAL = "terminal"
    MULTIMODAL = "multimodal"
    DATABASE = "database"
    MEMORY = "memory"
    SKILL = "skill"
    PLANNING = "planning"


@dataclass
class SearchResultTextMessage:
    """
    Unified search result message class, containing all fields for search and FinalAnswerFormat tools.
    """

    def __init__(self, title: str, url: str, text: str, published_date: Optional[str] = None,
                 source_type: Optional[str] = None, filename: Optional[str] = None, score: Optional[str] = None,
                 score_details: Optional[Dict[str, Any]] = None, cite_index: Optional[int] = None,
                 search_type: Optional[str] = None, tool_sign: Optional[str] = None):
        self.title = title
        self.url = url
        self.text = text
        self.published_date = published_date
        self.source_type = source_type
        self.filename = filename
        self.score = score
        self.score_details = score_details
        self.cite_index = cite_index
        self.search_type = search_type
        self.tool_sign = tool_sign

    def to_dict(self) -> Dict[str, Any]:
        """Convert SearchResult object to dictionary format to save all data."""
        return {"title": self.title, "url": self.url, "text": self.text, "published_date": self.published_date,
                "source_type": self.source_type, "filename": self.filename, "score": self.score,
                "score_details": self.score_details, "cite_index": self.cite_index, "search_type": self.search_type,
                "tool_sign": self.tool_sign}

    def to_model_dict(self) -> Dict[str, Any]:
        """Format for input to the large model summary."""
        index = f"{self.tool_sign}{self.cite_index}"
        return {
            "title": self.title,
            "text": self.text,
            "index": index,
            "reference_mark": f"[[{index}]]",
        }


@dataclass(frozen=True)
class KnowledgeSearchScope:
    """Resolved knowledge-base scope for search tools."""

    used_scope: List[str]
    permission_denied_scope: List[str]
    unavailable_scope: List[str]
    fallback_to_all: bool
    scope_was_specified: bool


def _unique_scope(scope: Sequence[str]) -> List[str]:
    return list(dict.fromkeys(str(item) for item in scope))


def resolve_knowledge_search_scope(
    configured_scope: Sequence[str],
    available_scope: Sequence[str],
    requested_scope: Optional[Sequence[str]],
    *,
    permission_tracking_enabled: bool = True,
) -> KnowledgeSearchScope:
    """Resolve requested, configured, and permission-filtered knowledge-base scopes."""
    configured = _unique_scope(configured_scope)
    permitted = set(_unique_scope(available_scope))
    available = [item for item in configured if item in permitted]
    available_set = set(available)

    if requested_scope is None or len(requested_scope) == 0:
        return KnowledgeSearchScope(
            used_scope=available,
            permission_denied_scope=[],
            unavailable_scope=[],
            fallback_to_all=False,
            scope_was_specified=False,
        )

    requested = _unique_scope(requested_scope)
    configured_set = set(configured)
    used_scope = [item for item in requested if item in available_set]
    permission_denied_scope = (
        [item for item in requested if item in configured_set and item not in available_set]
        if permission_tracking_enabled
        else []
    )
    unavailable_scope = [item for item in requested if item not in configured_set]
    return KnowledgeSearchScope(
        used_scope=used_scope,
        permission_denied_scope=permission_denied_scope,
        unavailable_scope=unavailable_scope,
        fallback_to_all=False,
        scope_was_specified=True,
    )


def resolve_external_knowledge_ids(configured: list[str], requested: Optional[list[str]]) -> list[str]:
    if requested is not None:
        requested = parse_knowledge_indices(requested)
    return resolve_knowledge_search_scope(configured, configured, requested).used_scope


def empty_knowledge_scope_notice(requested: Optional[list[str]]) -> str:
    message = "No requested knowledge bases are available." if requested else "No knowledge base selected."
    return json.dumps(f"{message} No relevant information found.", ensure_ascii=False)


def build_knowledge_search_response(
    results: List[Dict[str, Any]],
    used_scope: List[str],
    permission_denied_scope: List[str],
    unavailable_scope: List[str],
    fallback_to_all: bool,
    scope_was_specified: bool,
    *,
    trace_graph: Optional[Dict[str, Any]] = None,
) -> str:
    """Build a concise model-facing response for a knowledge-base search."""

    def format_scope(scope: List[str]) -> str:
        return json.dumps(scope, ensure_ascii=False)

    filtered_messages = []
    if permission_denied_scope:
        filtered_messages.append(
            f"no read permission: {format_scope(permission_denied_scope)}"
        )
    if unavailable_scope:
        filtered_messages.append(
            f"not configured or unavailable: {format_scope(unavailable_scope)}"
        )
    filtered_notice = "; ".join(filtered_messages)

    if not used_scope:
        if filtered_notice:
            notice = (
                f"NOTICE: Requested knowledge bases were filtered ({filtered_notice}). "
                "No accessible knowledge bases remained, so search was not executed."
            )
        else:
            notice = (
                "NOTICE: No configured knowledge bases are accessible, so search was "
                "not executed."
            )
    elif filtered_notice and fallback_to_all:
        notice = (
            f"NOTICE: Requested knowledge bases were filtered ({filtered_notice}). "
            f"Search was broadened to all available configured knowledge bases {format_scope(used_scope)}. "
            "Do not retry the filtered knowledge bases."
        )
    elif filtered_notice:
        notice = (
            f"NOTICE: Requested knowledge bases were filtered ({filtered_notice}). "
            f"Search was executed in the remaining available knowledge bases {format_scope(used_scope)}. "
            "Do not retry the filtered knowledge bases."
        )
    elif scope_was_specified:
        notice = "NOTICE: Search was executed in the requested knowledge bases."
    else:
        notice = (
            "NOTICE: No knowledge-base scope was specified. Search was executed "
            "using the agent's configured accessible knowledge bases."
        )

    if not results and used_scope and not trace_graph:
        notice += " No relevant information was found."

    response = {"notice": notice, "results": results}
    if trace_graph and used_scope:
        response["trace_graph"] = trace_graph
    # Omit repeated whitespace in graph payloads while preserving the original formatting for other callers.
    return json.dumps(response, ensure_ascii=False, separators=(",", ":") if "trace_graph" in response else None)
