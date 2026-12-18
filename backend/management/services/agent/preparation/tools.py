# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Enrich effective tools with per-run providers and execution metadata."""

import copy
import logging
from typing import Any, Dict, List, Optional

from contracts.constants.constants import SYSTEM_MANAGED_TOOL_NAMES
from contracts.constants.environment import (
    AIDP_API_KEY,
    AIDP_SERVER_URL,
    AIDP_TENANT_ID,
    DATA_PROCESS_SERVICE,
)
from contracts.errors.exceptions import ValidationError
from contracts.tool import ToolParamsRequest
from infrastructure.agent_preparation_skill_tools import build_fixed_skill_tools
from infrastructure.agent_tool_config import PLAN_TOOL_NAMES, build_plan_tool_configs, is_plan_tool_config
from infrastructure.ind_aidp_images import create_ind_aidp_image_url_builder
from infrastructure.knowledge_tool_parameters import knowledge_tool_name, storage_knowledge_params
from infrastructure.agent_portable_tools import (
    _get_agent_tool_overrides as _get_agent_tool_overrides,
    _merge_tool_params as _merge_tool_params,
    _normalize_tool_params_request as _normalize_tool_params_request,
    compile_portable_tool_records,
)
from infrastructure.local_tool_execution import LOCAL_RERANK_TOOL_CLASSES
from infrastructure.object_storage.client import minio_client
from infrastructure.shared_aidp_tool import restrict_aidp_access, shared_aidp_parameters
from management.db.agent.repository import search_agent_info_by_agent_id
from management.db.knowledge_base.repository import (
    get_knowledge_name_map_by_index_names,
)
from management.services.agent.resource_resolver import _resolve_runtime_tool_records
from management.services.file.service import validate_urls_access
from management.services.knowledge_base.service import (
    ElasticSearchService,
    get_embedding_model_by_index_name,
    get_vector_db_core,
)
from management.services.model.adapter import get_llm_adapter, get_vlm_adapter
from management.services.model.resolver import get_rerank_model
from nexent.core.agents.contracts.config import AgentConfig, ToolConfig
from nexent.core.concurrency import run_blocking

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
        return build_fixed_skill_tools(
            agent_id, tenant_id, version_no, enabled_skills, runtime_file_context,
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
        return compile_portable_tool_records(
            tools_list, agent_id=agent_id, version_no=version_no, tenant_id=tenant_id, user_id=user_id,
            agent_name=agent_name, language=language, tool_params=normalized_tool_params,
            runtime_knowledge_tools=runtime_knowledge_tools, authorized_knowledge_tools=authorized_knowledge_tools,
        )

    # Look up agent name for use in error messages.
    if runtime_knowledge_tools is not None:
        from management.services.knowledge_base.mount import MANAGED_CLASSES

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

        tool_config = ToolConfig(
            class_name=tool.get("class_name"),
            name=tool.get("name"),
            description=tool.get("description"),
            description_zh=tool.get("description_zh"),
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

        # Extract document_paths for KnowledgeBaseSearchTool (internal access control, not in DB schema)
        document_paths = None
        if override_params and "document_paths" in override_params:
            document_paths = override_params.get("document_paths")
        # Also check using the tool name as key
        if not document_paths:
            kb_overrides = agent_tool_overrides.get("knowledge_base_search")
            if kb_overrides and "document_paths" in kb_overrides:
                document_paths = kb_overrides.get("document_paths")

        # special logic for search tools that may use reranking models
        if tool_config.class_name == "KnowledgeBaseSearchTool":
            rerank = tool_config.params.get("rerank", False)
            rerank_model_name = tool_config.params.get("rerank_model_name", "")
            rerank_model = None
            if rerank and rerank_model_name:
                rerank_model = get_rerank_model(
                    tenant_id=tenant_id, model_name=rerank_model_name
                )

            # Build display_name to index_name mapping for LLM parameter conversion
            # Also build reverse mapping (index_name -> display_name) for knowledge_base_summary
            configured_index_names = tool_config.params.get("index_names") or []
            tool_config.params["index_names"] = configured_index_names

            # Enforce knowledge-base-level read permission for the chatting user.
            # Agent-level permission controls "who can use this agent", but each knowledge
            # base has its own "who can read" permission (group_ids + ingroup_permission).
            # Keep the complete configured scope in params so the SDK can distinguish
            # configured-but-denied indices from unconfigured ones.
            allowed_index_names = configured_index_names
            if configured_index_names:
                allowed_index_names = ElasticSearchService.filter_accessible_indices(
                    configured_index_names,
                    user_id=user_id,
                    tenant_id=tenant_id,
                )

            display_name_to_index_map = {}
            index_name_to_display_map = {}
            if configured_index_names:
                knowledge_name_map = get_knowledge_name_map_by_index_names(
                    configured_index_names,
                    tenant_id=tenant_id,
                )
                # Reverse the mapping: display_name (knowledge_name) -> index_name
                for idx_name, kb_name in knowledge_name_map.items():
                    display_name_to_index_map[kb_name] = idx_name
                    index_name_to_display_map[idx_name] = kb_name

            tool_config.metadata = {
                "vdb_core": get_vector_db_core(),
                "embedding_model": None,
                "rerank_model": rerank_model,
                "display_name_to_index_map": display_name_to_index_map,
                "index_name_to_display_map": index_name_to_display_map,
                # Internal access control: restrict results to specific document paths (path_or_urls)
                "document_paths": document_paths,
                # Defense-in-depth whitelist: forward() will reject any index not in this list,
                # even if the LLM fabricates an unauthorized index name.
                "allowed_index_names": list(allowed_index_names),
                "data_process_service_url": DATA_PROCESS_SERVICE,
            }

            if not allowed_index_names:
                # Keep the tool so the SDK can report which configured indices lack read access.
                logger.warning(
                    "Keeping knowledge_base_search tool for agent '%s' with no accessible "
                    "knowledge bases for user '%s' after permission filtering. "
                    "Tool will return a permission-denial message at search time.",
                    agent_name or agent_id,
                    user_id,
                )
                # Append the tool and skip embedding model lookup (no index to lookup from)
                tool_config_list.append(tool_config)
                continue

            embedding_model, _, _ = get_embedding_model_by_index_name(
                tenant_id,
                allowed_index_names[0],
            )
            if not embedding_model:
                raise ValidationError(
                    f"No embedding model found for index '{allowed_index_names[0]}'. "
                    f"Please configure an embedding model for this knowledge base."
                )
            tool_config.metadata["embedding_model"] = embedding_model
        elif tool_config.class_name in [
            "ExaSearchTool",
            "TavilySearchTool",
            "LinkupSearchTool",
        ]:
            tool_config.metadata = {
                "data_process_service_url": DATA_PROCESS_SERVICE,
            }
        elif tool_config.class_name in LOCAL_RERANK_TOOL_CLASSES:
            rerank = tool_config.params.get("rerank", False)
            rerank_model_name = tool_config.params.get("rerank_model_name", "")
            rerank_model = None
            if rerank and rerank_model_name:
                rerank_model = get_rerank_model(
                    tenant_id=tenant_id, model_name=rerank_model_name
                )

            tool_config.metadata = {
                "rerank_model": rerank_model,
            }
        elif tool_config.class_name == "AnalyzeTextFileTool":
            selected_model_id = param_dict.get("selected_model_id")
            tool_config.metadata = {
                "llm_model": get_llm_adapter(
                    tenant_id, selected_model_id, modality="llm_long_context"
                ),
                "storage_client": minio_client,
                "data_process_service_url": DATA_PROCESS_SERVICE,
                "validate_url_access": lambda urls: validate_urls_access(urls, user_id),
            }
        elif tool_config.class_name == "AnalyzeImageTool":
            selected_model_id = param_dict.get("selected_model_id")
            tool_config.metadata = {
                "vlm_model": get_vlm_adapter(tenant_id, selected_model_id, slot="vlm"),
                "storage_client": minio_client,
                "validate_url_access": lambda urls: validate_urls_access(urls, user_id),
            }
        elif tool_config.class_name == "AnalyzeAudioTool":
            selected_model_id = param_dict.get("selected_model_id")
            tool_config.metadata = {
                "vlm_model": get_vlm_adapter(tenant_id, selected_model_id, slot="vlm4"),
                "storage_client": minio_client,
                "validate_url_access": lambda urls: validate_urls_access(urls, user_id),
            }
        elif tool_config.class_name == "AnalyzeVideoTool":
            selected_model_id = param_dict.get("selected_model_id")
            tool_config.metadata = {
                "vlm_model": get_vlm_adapter(tenant_id, selected_model_id, slot="vlm3"),
                "storage_client": minio_client,
                "validate_url_access": lambda urls: validate_urls_access(urls, user_id),
            }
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
