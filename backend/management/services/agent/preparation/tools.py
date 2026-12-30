# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Enrich effective tools with per-run providers and execution metadata."""

import copy
import logging
from typing import Any, Dict, List, Optional

from contracts.constants.constants import SYSTEM_MANAGED_TOOL_NAMES
from contracts.agent.tool import resolve_tool_description_pair
from contracts.constants import environment
from contracts.constants.environment import (
    AIDP_API_KEY,
    AIDP_SERVER_URL,
    AIDP_TENANT_ID,
)
from agentos.protocol import EvaluationAnalysisTool
from contracts.errors.exceptions import ValidationError
from agentos.settings import ToolParamsRequest
from nexent.core.agents.orchestration.skill_tools import build_fixed_skill_tools
from nexent.core.agents.orchestration.builtin_tools import PLAN_TOOL_NAMES, build_plan_tool_configs, is_plan_tool_config
from tools.local.aidp_images import create_ind_aidp_image_url_builder
from infrastructure.knowledge_tool_parameters import knowledge_tool_name, storage_knowledge_params
from tools.snapshot.portable import (
    _get_agent_tool_overrides,
    _merge_tool_params,
    _normalize_tool_params_request,
    compile_portable_tool_records,
)
from infrastructure.rdb.agent_snapshot_records import search_agent_info_by_agent_id
from management.services.agent.preparation.resource_resolver import _resolve_runtime_tool_records
from nexent.core.agents.contracts.config import AgentConfig, ToolConfig
from nexent.core.concurrency import run_blocking

from tools.local.execution import LOCAL_RERANK_TOOL_CLASSES
from tools.local.system_descriptions import read_system_tool_descriptions
from infrastructure.object_storage.client import minio_client
from tools.local.aidp import (
    restrict_aidp_access,
    shared_aidp_parameters,
)

logger = logging.getLogger("create_agent_info")
logger.setLevel(logging.INFO)


def _get_skill_script_tools(
    agent_id: int,
    tenant_id: str,
    version_no: int = 0,
    runtime_file_context: Optional[Dict[str, Any]] = None,
    runtime_skill_snapshot: Optional[List[Dict[str, Any]]] = None,
) -> List[ToolConfig]:
    """Build fixed file tools and skill tools for the current Agent.

    Args:
        agent_id: Agent ID for filtering available skills in error messages.
        tenant_id: Tenant ID for filtering available skills in error messages.
        version_no: Version number for filtering available skills.

    Returns:
        Fixed file-transfer tools plus skill tools when this Agent has skills.
    """
    try:
        from management.services.skill.service import SkillService

        enabled_skills = (
            SkillService(tenant_id=tenant_id).get_enabled_skills_for_agent(
                agent_id=agent_id,
                tenant_id=tenant_id,
                version_no=version_no,
            )
            if runtime_skill_snapshot is None
            else runtime_skill_snapshot
        )
    except Exception:
        logger.warning("Failed to resolve effective skill configuration", exc_info=True)
        enabled_skills = []
    try:
        system_descriptions = read_system_tool_descriptions(tenant_id)
        return build_fixed_skill_tools(
            agent_id, tenant_id, version_no, enabled_skills, runtime_file_context, skills_path=environment.CONTAINER_SKILLS_PATH,
            s3_descriptions=system_descriptions,
        )
    except Exception as exc:
        logger.warning(f"Failed to load skill script tool: {exc}")
        return []


def _inject_plan_tools(tools: List[ToolConfig], enable_planning: bool) -> None:
    """Inject plan tool configs into the given tools list if enable_planning is True."""
    if not enable_planning:
        return
    conflicts = sorted({tool.name for tool in tools if tool.name in PLAN_TOOL_NAMES and not is_plan_tool_config(tool)})
    if conflicts:
        raise ValidationError("Planning tool name conflict: " + ", ".join(conflicts))
    installed = {tool.name for tool in tools if is_plan_tool_config(tool)}
    if installed == PLAN_TOOL_NAMES:
        return
    tools.extend(tool for tool in build_plan_tool_configs() if tool.name not in installed)


async def create_tool_config_list(
    agent_id,
    tenant_id,
    user_id,
    version_no: int = 0,
    tool_params: Optional[ToolParamsRequest | Dict[str, Any]] = None,
    runtime_skill_snapshot: Optional[List[Dict[str, Any]]] = None,
    runtime_knowledge_tools: Optional[List[Dict[str, Any]]] = None,
    language: str = "zh",
    *,
    portable_evaluation: bool = False,
    authorized_knowledge_tools: dict | None = None,
):
    tool_config_list = []
    if not portable_evaluation:
        langchain_tools = await discover_langchain_tools()
    normalized_tool_params = _normalize_tool_params_request(tool_params)

    tools_list = _resolve_runtime_tool_records(
        agent_id=agent_id,
        tenant_id=tenant_id,
        version_no=version_no,
        runtime_skill_snapshot=runtime_skill_snapshot,
    )

    # Agent name is optional for tool_params matching (matching uses tool identifiers only),
    # but we include it in error messages so callers can identify which agent/tool caused a failure.
    agent_info = search_agent_info_by_agent_id(
        agent_id=agent_id, tenant_id=tenant_id, version_no=version_no
    )
    agent_name = agent_info.get("name") if agent_info else None
    if portable_evaluation:
        tools = compile_portable_tool_records(
            tools_list, agent_id=agent_id, version_no=version_no, tenant_id=tenant_id, user_id=user_id,
            agent_name=agent_name, language=language, tool_params=normalized_tool_params,
            runtime_knowledge_tools=runtime_knowledge_tools, authorized_knowledge_tools=authorized_knowledge_tools,
            prepare_knowledge=False,
        )
        from management.services.agent.preparation.knowledge_search import prepare_knowledge_search

        overrides = _get_agent_tool_overrides(normalized_tool_params, agent_name)
        for tool in tools:
            if tool.class_name != "KnowledgeBaseSearchTool":
                continue
            paths = tool.params.get("document_paths") or (overrides.get("knowledge_base_search") or {}).get("document_paths")
            if not await prepare_knowledge_search(tool, user_id, tenant_id, paths):
                raise ValidationError(f"Unsupported knowledge search tool configuration: {tool.name}")
        return tools

    # Look up agent name for use in error messages.
    if runtime_knowledge_tools is not None:
        from permission.authorization.knowledge_scope import MANAGED_CLASSES

        tools_list = [
            tool for tool in tools_list if tool.get("class_name") not in MANAGED_CLASSES
        ]
        tools_list.extend(
            copy.deepcopy(
                [
                    tool
                    for tool in runtime_knowledge_tools
                    if tool.get("class_name") in MANAGED_CLASSES
                ]
            )
        )

    agent_tool_overrides = _get_agent_tool_overrides(normalized_tool_params, agent_name)

    tool_keys_seen = set()
    for tool in tools_list:
        tool_identifier = tool.get("name") or tool.get("class_name")
        # System-managed tools are injected below with run-scoped metadata. Ignore
        # legacy agent bindings so they cannot create duplicate tool definitions.
        if tool_identifier in SYSTEM_MANAGED_TOOL_NAMES:
            continue
        if tool_identifier in tool_keys_seen:
            raise ValidationError(
                f"Duplicate tool identifier '{tool_identifier}' found in agent '{agent_name or agent_id}'."
            )
        tool_keys_seen.add(tool_identifier)

        override_params = None
        if tool.get("name") in agent_tool_overrides:
            override_params = agent_tool_overrides[tool.get("name")]
        elif tool.get("class_name") in agent_tool_overrides:
            override_params = agent_tool_overrides[tool.get("class_name")]

        scoped_knowledge_tool = authorized_knowledge_tools is not None and tool.get("class_name") in {
            "AidpSearchTool", "KnowledgeBaseSearchTool",
        }
        if scoped_knowledge_tool:
            authorized = authorized_knowledge_tools.get((agent_id, version_no), {}).get(tool_identifier)
            if authorized is None:
                raise ValidationError("Agent knowledge configuration changed while preparing the run")
            try:
                name = knowledge_tool_name(tool.get("name"), tool.get("class_name"))
                override_params = {**(storage_knowledge_params(name, override_params) or {}), **authorized}
            except ValueError as exc:
                raise ValidationError(str(exc)) from exc

        # Independent AIDP endpoint, credential, and default KDS scope are
        # instance configuration. Request-level config overrides must not
        # rewrite them; forward() may still receive a per-call kds_list.
        effective_override_params = (
            None
            if tool.get("class_name") == "IndependentAidpSearchTool"
            else override_params
        )
        param_dict = _merge_tool_params(tool, effective_override_params)
        if tool.get("class_name") == "DeepSeekSearchTool":
            param_dict.pop("localization", None)
            param_dict.pop("max_content_chars", None)
            # Run language is authoritative over persisted or request-level tool parameters.
            param_dict["language"] = language
        is_shared_aidp = tool.get("class_name") == "AidpSearchTool"
        if is_shared_aidp:
            param_dict = shared_aidp_parameters(param_dict)
            param_dict.update(server_url=AIDP_SERVER_URL, api_key=AIDP_API_KEY, tenant_id=AIDP_TENANT_ID)

        if tool.get("class_name") == "IndependentAidpSearchTool":
            if not param_dict.get("server_url") or not param_dict.get("api_key"):
                raise ValidationError(
                    "Independent AIDP search requires server_url and api_key in its tool configuration."
                )

        aidp_snapshot = None
        if is_shared_aidp:
            try:
                from ext_components.aidp.services.aidp_access_service import (
                    resolve_current_aidp_access,
                )

                aidp_snapshot = await run_blocking(
                    "resolve-runtime-aidp-access",
                    resolve_current_aidp_access,
                    server_url=AIDP_SERVER_URL,
                    api_key=AIDP_API_KEY,
                    user_id=user_id,
                    tenant_id=tenant_id,
                    aidp_tenant_id=AIDP_TENANT_ID,
                    lane="control-io",
                    owner="agents.create_agent_info",
                )
            except Exception as exc:  # pragma: no cover - defensive
                logger.warning(
                    "AIDP access snapshot lookup failed: %s",
                    exc,
                )

        description_en, description_zh = resolve_tool_description_pair(
            tool.get("description"), tool.get("description_zh"), tool.get("description_en"),
        )
        tool_config = ToolConfig(
            class_name=tool.get("class_name"),
            name=tool.get("name"),
            description=description_en,
            description_zh=description_zh,
            inputs=tool.get("inputs"),
            output_type=tool.get("output_type"),
            params=param_dict,
            source=tool.get("source"),
            usage=tool.get("usage"),
            # Raw wire name on the MCP server; used for lazy tool invocation
            # where the prompt name (sanitized) differs from the live name.
            origin_name=tool.get("origin_name"),
        )
        if is_shared_aidp:
            tool_config.metadata = restrict_aidp_access(param_dict["kds_list"], aidp_snapshot)
            langchain_tool = next((item for item in langchain_tools if item.name == tool_config.class_name), None)
            if langchain_tool is not None:
                tool_config.metadata["langchain_tool"] = langchain_tool

        if tool.get("class_name") == "IndependentAidpSearchTool":
            existing = (
                tool_config.metadata if isinstance(tool_config.metadata, dict) else {}
            )
            tool_config.metadata = {
                **existing,
                "image_url_builder": create_ind_aidp_image_url_builder(
                    agent_id=agent_id,
                    tool_id=tool.get("tool_id"),
                    tenant_id=tenant_id,
                    version_no=version_no,
                    aidp_tenant_id=param_dict.get("tenant_id") or "aidp",
                ),
            }

        if (
            tool.get("source") == "langchain"
            and tool.get("class_name") != "AidpSearchTool"
        ):
            tool_class_name = tool.get("class_name")
            for langchain_tool in langchain_tools:
                if langchain_tool.name == tool_class_name:
                    tool_config.metadata = langchain_tool
                    break

        # Export needs only persisted parameters. Runtime materializes model-backed
        # tools from the portable bindings compiled above for actual runs.
        if (
            tool_config.class_name in LOCAL_RERANK_TOOL_CLASSES
            or tool_config.class_name == "KnowledgeBaseSearchTool"
            or EvaluationAnalysisTool.for_class_name(tool_config.class_name) is not None
        ):
            tool_config.metadata = {}
        elif tool_config.class_name in ["DownloadFromS3Tool", "UploadToS3Tool"]:
            tool_config.metadata = {
                "minio_client": minio_client,
                "user_id": user_id,
                "tenant_id": tenant_id,
            }

        tool_config_list.append(tool_config)

    return tool_config_list


async def discover_langchain_tools():
    """
    Discover LangChain tools implemented with the `@tool` decorator.

    Returns:
        list: List of discovered LangChain tool instances
    """
    from management.services.tool.langchain import discover_langchain_modules

    langchain_tools = []

    # ----------------------------------------------
    # Discover LangChain tools implemented with the
    # `@tool` decorator and convert them to ToolConfig
    # ----------------------------------------------
    try:
        # Use the utility function to discover all BaseTool objects
        discovered_tools = discover_langchain_modules()

        for obj, filename in discovered_tools:
            try:
                # Log successful tool discovery
                logger.info(f"Loaded LangChain tool '{obj.name}' from {filename}")
                langchain_tools.append(obj)
            except Exception as e:
                logger.error(f"Error processing LangChain tool from {filename}: {e}")

    except Exception as e:
        logger.error(f"Unexpected error scanning LangChain tools directory: {e}")

    return langchain_tools


def filter_mcp_servers_and_tools(
    input_agent_config: AgentConfig, mcp_info_dict
) -> list:
    """
    Filter mcp servers and tools, only keep the actual used mcp servers
    Support multi-level agent, recursively check all sub-agent tools
    """
    used_mcp_urls = set()

    # Recursively check all agent tools
    def check_agent_tools(agent_config: AgentConfig):
        # Check current agent tools
        for tool in agent_config.tools:
            if tool.source == "mcp" and tool.usage in mcp_info_dict:
                used_mcp_urls.add(mcp_info_dict[tool.usage]["remote_mcp_server"])

        # Recursively check sub-agents (only internal AgentConfig, not external A2A)
        for sub_agent_config in agent_config.worker_agents:
            check_agent_tools(sub_agent_config)

    # Check all agent tools
    check_agent_tools(input_agent_config)

    return list(used_mcp_urls)
