# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Compose authorized Agent input and render request-local time."""

from datetime import datetime, tzinfo
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from nexent.core.agents.contracts.context import ContextItemInput
from nexent.core.agents.prompt.user_context import (
    CURRENT_TIME_MARKER,
    has_current_time_marker,
    render_user_context,
)


def _composer(language: str, is_manager: bool, prompt_bundle):
    """Create a run-local composer from an explicitly supplied prompt snapshot."""
    from nexent.core.agents.prompt import AgentPromptComposer

    if prompt_bundle is None:
        raise ValueError("prompt_bundle is required")
    if (
        prompt_bundle.role != ("manager" if is_manager else "managed")
        or prompt_bundle.language != language
    ):
        raise ValueError("Agent prompt bundle role or language does not match this run")
    return AgentPromptComposer(prompt_bundle)


def build_context_inputs(
    prompt: Optional[str] = None,
    language: str = "zh",
    is_manager: bool = True,
    enable_planning: bool = False,
    verification_enabled: bool = False,
    tools: Optional[Dict[str, Any]] = None,
    skills: Optional[List[Dict[str, str]]] = None,
    worker_agents: Optional[Dict[str, Any]] = None,
    external_a2a_agents: Optional[Dict[str, Any]] = None,
    memory_list: Optional[List[Any]] = None,
    memory_search_query: Optional[str] = None,
    enable_memory_tool_policy: bool = False,
    enable_automation_tool_policy: bool = False,
    long_term_memory_items: Optional[List[dict[str, Any]]] = None,
    knowledge_base_summaries: Optional[List[dict[str, Any]]] = None,
    knowledge_base_no_indexes: bool = False,
    knowledge_scope: Optional[Dict[str, Any]] = None,
    restricted_python_authorized_imports: Optional[List[str]] = None,
    include_tools: bool = True,
    include_skills: bool = True,
    include_memory: bool = True,
    include_knowledge_base: bool = True,
    include_worker_agents: bool = True,
    include_external_agents: bool = True,
    include_app_context: bool = True,
    sandbox_workspace_enabled: bool = False,
    *,
    prompt_bundle,
) -> List[ContextItemInput]:
    """Compose authorized context from one business prompt and platform resources."""
    composer = _composer(language, is_manager, prompt_bundle)
    arguments = locals().copy()
    arguments.pop("composer")
    arguments.pop("prompt_bundle")
    return composer.compose_context_inputs(**arguments)


def prepend_current_time(
    query: str,
    timezone: str | tzinfo | None,
    *,
    now: datetime | None = None,
    language: str = "en",
) -> str:
    """Append local time before workspace; retain the legacy public function name."""
    if timezone and query and not has_current_time_marker(query):
        try:
            zone = ZoneInfo(timezone) if isinstance(timezone, str) else timezone
            current = now.astimezone(zone) if now is not None else datetime.now(zone)
            return render_user_context(
                language,
                "current_time",
                {"time": current.strftime("%Y-%m-%d %H:%M:%S"), "query": query},
            )
        except Exception:
            pass
    return query


def strip_current_time_prefix(query: str | None) -> str | None:
    """Remove only the current runtime marker appended after the request."""
    if query:
        return CURRENT_TIME_MARKER.sub("", query, count=1)
    return query
