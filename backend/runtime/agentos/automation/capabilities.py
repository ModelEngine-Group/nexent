# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Inspect the capabilities of the persisted Agent revision named by an automation draft."""

from dataclasses import dataclass

from contracts.agent.automation import CapabilityResolution
from contracts.agent.tool import resolve_tool_description_pair
from contracts.constants import environment
from contracts.constants.constants import SYSTEM_MANAGED_TOOL_NAMES
from contracts.errors.exceptions import (
    AgentNotFoundError,
    AutomationCapabilityNotReadyError,
    ValidationError,
)
from nexent.core.agents.contracts.config import AgentVerificationConfig, ToolConfig
from nexent.core.concurrency import run_blocking
from permission.authorization.dac import resolve_knowledge_permissions

from tools.snapshot.a2a import extract_url_from_card
from tools.local.system_descriptions import read_system_tool_descriptions, system_tool_description
from nexent.core.agents.orchestration.skill_tools import build_fixed_skill_tools
from runtime.agentos.prepared.tool_bindings import read_runtime_tool_records
from nexent.core.agents.orchestration.builtin_tools import build_parallel_executor_tool_config
from tools.automation.capabilities import assess_capabilities
from infrastructure.rdb.a2a_execution_records import read_external_agent_bindings
from infrastructure.rdb.account_access import (
    get_user_role_by_tenant,
    query_group_ids_by_user_in_tenant,
)
from infrastructure.rdb.agent_snapshot_records import (
    read_child_agent_relations,
    resolve_child_agent_version,
    search_agent_info_by_agent_id,
)
from infrastructure.rdb.knowledge_search_records import read_knowledge_search_records
from infrastructure.rdb.execution_models import get_model_by_model_id
from infrastructure.rdb.skill_execution_records import read_bound_skills
from infrastructure.system_configuration.runtime import get_config_snapshot


@dataclass(frozen=True)
class AgentDescriptor:
    name: str
    description: str | None


@dataclass(frozen=True)
class AgentCapabilities(AgentDescriptor):
    tools: list[ToolConfig]
    worker_agents: list[AgentDescriptor]
    external_a2a_agents: list[AgentDescriptor]


def _knowledge_metadata(index_names, tenant_id, user_id):
    rows = read_knowledge_search_records(tenant_id, index_names)
    names = {
        row["index_name"]: row["knowledge_name"] or row["index_name"]
        for row in rows if row["tenant_id"] == tenant_id
    }
    if not rows:
        return {"index_name_to_display_map": names, "allowed_index_names": []}
    role = get_user_role_by_tenant(user_id, tenant_id)
    membership = {"tenant_id": tenant_id, "user_roles": role} if role else None
    permissions = resolve_knowledge_permissions(
        rows, user_id, tenant_id, membership, query_group_ids_by_user_in_tenant(user_id, tenant_id),
        speed_mode=environment.IS_SPEED_MODE,
    )
    by_name = {row["index_name"]: row for row in rows}
    allowed = [name for name in index_names if permissions.get(name) is not None]
    if allowed:
        first = by_name[allowed[0]]
        model_id = first.get("embedding_model_id")
        model = get_model_by_model_id(model_id, tenant_id) if model_id and first["tenant_id"] == tenant_id else None
        if not model or model["model_type"] not in {"embedding", "multi_embedding"}:
            raise ValidationError(
                f"No embedding model found for index '{allowed[0]}'. Please configure an embedding model for this knowledge base."
            )
    return {
        "index_name_to_display_map": {name: names[name] for name in allowed if name in names},
        "allowed_index_names": allowed,
    }


def _configured_tools(agent_id, version_no, tenant_id, user_id, agent_name):
    tools = []
    names = set()
    for record in read_runtime_tool_records(agent_id, tenant_id, version_no=version_no):
        name, class_name = record.get("name"), record["class_name"]
        identifier = name or class_name
        if identifier in SYSTEM_MANAGED_TOOL_NAMES or class_name in {"StoreMemoryTool", "SearchMemoryTool"}:
            continue
        if identifier in names:
            raise ValidationError(f"Duplicate tool identifier '{identifier}' found in agent '{agent_name or agent_id}'.")
        names.add(identifier)
        params = {field["name"]: field.get("default") for field in record.get("params") or []}
        if class_name == "IndependentAidpSearchTool" and not (params.get("server_url") and params.get("api_key")):
            raise ValidationError("Independent AIDP search requires server_url and api_key in its tool configuration.")
        metadata = None
        if class_name == "KnowledgeBaseSearchTool":
            params["index_names"] = params.get("index_names") or []
            metadata = _knowledge_metadata(params["index_names"], tenant_id, user_id)
        description_en, description_zh = resolve_tool_description_pair(
            record.get("description"), record.get("description_zh"), record.get("description_en"),
        )
        tools.append(ToolConfig(
            name=name, class_name=class_name, description=description_en, description_zh=description_zh,
            source=record.get("source"), params=params, metadata=metadata,
        ))
    return tools


def _load_capabilities(agent_id, version_no, tenant_id, user_id, instruction, model_id):
    prepared = {}
    active = set()
    parallel_timeout = get_config_snapshot().get("RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS")
    system_descriptions = read_system_tool_descriptions(tenant_id)

    def build(current_id, current_version):
        identity = (current_id, current_version)
        if identity in active:
            raise ValidationError("Agent hierarchy contains a circular child binding.")
        if identity in prepared:
            return prepared[identity]
        active.add(identity)
        record = search_agent_info_by_agent_id(current_id, tenant_id, current_version)
        verification = AgentVerificationConfig.model_validate(record.get("verification_config") or {})
        if (environment.NEXENT_AGENT_CORE == "jiuwen" and verification.guardrail_config is not None
                and verification.guardrail_config.enabled):
            raise ValidationError("Jiuwen does not support the configured guardrail policy")
        name = record.get("name") or "undefined"
        skills = read_bound_skills(current_id, current_version, tenant_id)
        tools = _configured_tools(current_id, current_version, tenant_id, user_id, name)
        parallel_en, parallel_zh = system_tool_description(system_descriptions, "parallel_executor")
        tools.append(build_parallel_executor_tool_config(
            parallel_timeout, description=parallel_en, description_zh=parallel_zh,
        ))
        tools.extend(build_fixed_skill_tools(
            current_id, tenant_id, current_version, [{**skill, "config_values": skill["config"]} for skill in skills],
            skills_path=environment.CONTAINER_SKILLS_PATH,
            s3_descriptions=system_descriptions,
        ))
        workers = []
        for relation in read_child_agent_relations(current_id, tenant_id, current_version):
            child_id = relation["selected_agent_id"]
            child_version = resolve_child_agent_version(child_id, relation.get("selected_agent_version_no"), tenant_id)
            child, _, _ = build(child_id, child_version)
            workers.append(AgentDescriptor(child.name, child.description))
        external = [
            AgentDescriptor(row["name"], row["description"])
            for row in read_external_agent_bindings(current_id, tenant_id).values()
            if row.get("agent_url") or extract_url_from_card(row.get("raw_card"))
        ]
        descriptor = AgentCapabilities(name, record.get("description") or "undefined", tools, workers, external)
        result = descriptor, skills, record.get("display_name")
        prepared[identity] = result
        active.remove(identity)
        return result

    config, skills, display_name = build(agent_id, version_no)
    if model_id is not None and get_model_by_model_id(model_id, tenant_id) is None:
        raise ValidationError("The selected model is no longer available.")
    return assess_capabilities(
        config, skills, instruction, agent_id=agent_id, version_no=version_no, agent_display_name=display_name,
    )


async def resolve_agent_capabilities(
    agent_id: int, tenant_id: str, user_id: str, instruction: str, version_no: int = 0, *, model_id: int | None = None,
) -> CapabilityResolution:
    """Re-read the persisted resource versions, including when confirming a later turn."""
    try:
        return await run_blocking(
            "automation-agent-capabilities", _load_capabilities, agent_id, version_no, tenant_id, user_id,
            instruction, model_id, lane="control-io", owner="runtime",
        )
    except (AgentNotFoundError, ValidationError, ValueError) as exc:
        raise AutomationCapabilityNotReadyError("Required automation capabilities are not ready.") from exc
