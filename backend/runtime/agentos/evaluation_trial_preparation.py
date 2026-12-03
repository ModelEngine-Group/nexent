# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Compile an evaluation trial from authorized persisted Agent resources."""

import logging
from functools import cache, partial

from contracts.agentos import PreparedEvaluationRun
from contracts.constants.constants import LANGUAGE
from contracts.constants.environment import NEXENT_AGENT_CORE
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import (
    AppException,
    RunModelControlsError,
    SnapshotCompilationError,
    ValidationError,
)
from contracts.evaluation import AgentEvaluationTrialRunRequest
from contracts.model import ModelConnectStatusEnum
from nexent.core.agents.contracts.config import AgentConfig
from nexent.core.agents.cores.smolagents.agent import (
    get_local_python_authorized_imports,
)
from nexent.core.agents.prompt import AgentPromptComposer
from nexent.core.concurrency import run_blocking
from nexent.core.model_service.profiles.outlet_storage import (
    encode_resolved_model_profile,
)
from nexent.core.model_service.registry import model_service_references

from infrastructure.a2a_execution import (
    build_external_agent_config,
    extract_url_from_card,
)
from infrastructure.agent_context_inputs import build_context_inputs
from infrastructure.agent_context_policy import (
    build_agent_context_policy,
    read_tenant_context_policy,
)
from infrastructure.agent_core_policy import apply_agent_core_policy
from infrastructure.agent_model_catalog import load_agent_model_catalog
from infrastructure.agent_model_overrides import (
    apply_legacy_root_model_overrides,
    bind_agent_model_profiles,
)
from infrastructure.agent_portable_tools import prepare_bound_portable_tools
from infrastructure.agent_preparation_skill_tools import build_fixed_skill_tools
from infrastructure.agent_prompt_catalog import (
    filter_agent_prompt_tools,
    load_agent_prompt_bundle,
    localized_system_prompt,
    resolve_prompt_runtime_flags,
    should_enable_automation_tool_policy,
)
from infrastructure.agent_run_budget import (
    _resolve_context_budget,
    _resolve_input_budget,
    build_context_manager_config,
)
from infrastructure.agent_snapshot import compile_snapshot
from infrastructure.agent_snapshot_input import build_evaluation_input
from infrastructure.agent_tool_config import build_parallel_executor_tool_config
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.rdb.a2a_execution_records import read_external_agent_bindings
from infrastructure.rdb.agent_snapshot_records import (
    read_child_agent_relations,
    resolve_child_agent_version,
    search_agent_info_by_agent_id,
)
from infrastructure.rdb.knowledge_search_records import read_knowledge_search_records
from infrastructure.rdb.model_bindings import get_bound_model
from infrastructure.rdb.model_records import get_model_by_model_id
from infrastructure.rdb.skill_execution_records import read_bound_skills
from infrastructure.system_configuration.runtime import get_config_snapshot

logger = logging.getLogger(__name__)
# The trial language selects the judge prompt. Agent prompts retain the existing trial default.
_LANGUAGE = LANGUAGE["ZH"]
_MEMORY_TOOL_NAMES = {"store_memory", "search_memory"}
_MEMORY_TOOL_CLASSES = {"StoreMemoryTool", "SearchMemoryTool"}


async def prepare_trial_snapshot(trial: AgentEvaluationTrialRunRequest, actor: ServicePrincipal) -> PreparedEvaluationRun:
    try:
        return await run_blocking(
            "evaluation-trial-snapshot", _compile_trial_snapshot, trial, actor,
            lane="control-io", owner="runtime",
        )
    except SnapshotCompilationError as exc:
        logger.warning(
            "evaluation_trial_snapshot_failed stage=%s category=%s error_type=%s",
            exc.stage, exc.category, exc.error_type,
        )
        raise AppException(ErrorCode.SYSTEM_INTERNAL_ERROR, "Failed to run trial evaluation") from exc


def _compile_trial_snapshot(trial: AgentEvaluationTrialRunRequest, actor: ServicePrincipal) -> PreparedEvaluationRun:
    preparation = _TrialAgentPreparation(actor)
    root_info = preparation.read_agent(trial.agent_id, trial.agent_version_no)
    versions = {}
    models = load_agent_model_catalog(actor.tenant_id, versions=versions)
    references = model_service_references()
    preparation.model_snapshots = {
        model.resolved_profile.outlet_id: encode_resolved_model_profile(
            model.resolved_profile, registered_references=references,
        )
        for model in models
        if model.resolved_profile is not None and model.resolved_profile.outlet_id is not None
    }

    default_model_id = versions.get("main_model", (None, None))[0]
    preparation.default_model_snapshot = preparation.model_snapshots.get(default_model_id)

    root = preparation.compile_agent(trial.agent_id, trial.agent_version_no)
    apply_agent_core_policy(root, NEXENT_AGENT_CORE)
    overrides = root_info.get("model_params_override") or {}
    bind_agent_model_profiles(models, root, root_info, preparation.read_agent)
    apply_legacy_root_model_overrides(models, overrides, preparation.read_model)
    run_input = build_evaluation_input(trial.query, None, [], actor.user_id, actor.tenant_id)
    return compile_snapshot(
        root, models, trial.query, None, tenant_id=actor.tenant_id, user_id=actor.user_id,
        conversation_id=None, language=_LANGUAGE, run_input=run_input,
        agent_model_overrides=overrides, catalog_model_versions=versions,
    )


class _TrialAgentPreparation:
    def __init__(self, actor: ServicePrincipal):
        self.actor = actor
        tenant = actor.tenant_id
        self.read_agent = cache(lambda agent_id, version: search_agent_info_by_agent_id(agent_id, tenant, version))
        self.read_model = cache(partial(get_model_by_model_id, tenant_id=tenant))
        self.read_default_model = cache(partial(get_bound_model, tenant, "llm"))
        self.model_snapshots: dict[int, dict] = {}
        self.default_model_snapshot: dict | None = None
        self.tenant_policy = read_tenant_context_policy(tenant)
        self.parallel_timeout = get_config_snapshot().get("RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS")

    def compile_agent(self, agent_id: int, version: int, ancestors: frozenset[tuple[int, int]] = frozenset()) -> AgentConfig:
        key = (agent_id, version)
        if key in ancestors:
            raise ValidationError("Agent configuration contains a child Agent cycle")
        tenant = self.actor.tenant_id
        info = self.read_agent(agent_id, version)
        children = []
        for relation in read_child_agent_relations(agent_id, tenant, version):
            child_id = relation["selected_agent_id"]
            child_version = resolve_child_agent_version(child_id, relation.get("selected_agent_version_no"), tenant)
            child = self.compile_agent(child_id, child_version, ancestors | {key})
            child.invocation_name = child.name
            children.append(child)

        external = _external_agents(agent_id, tenant)
        tools = prepare_bound_portable_tools(
            agent_id, version, tenant_id=tenant, user_id=self.actor.user_id, agent_name=info["name"], language=_LANGUAGE,
        )
        tools = [
            tool for tool in tools if tool.name not in _MEMORY_TOOL_NAMES and tool.class_name not in _MEMORY_TOOL_CLASSES
        ]
        tools.append(build_parallel_executor_tool_config(self.parallel_timeout))
        summaries, no_indexes = _knowledge_summaries(tools, tenant)
        skills = read_bound_skills(agent_id, version, tenant)
        tools.extend(build_fixed_skill_tools(
            agent_id, tenant, version, [{**skill, "config_values": skill["config"]} for skill in skills],
        ))

        tool_policy = info.get("prompt_tool_policy_snapshot")
        is_manager = bool(children or external)
        bundle = load_agent_prompt_bundle(is_manager=is_manager, language=_LANGUAGE)
        verification, local_python = resolve_prompt_runtime_flags(info)
        prompt_tools = filter_agent_prompt_tools(tools, tool_policy)
        context = build_context_inputs(
            prompt=localized_system_prompt(info, _LANGUAGE), language=_LANGUAGE, is_manager=is_manager,
            verification_enabled=verification.enabled, tools=prompt_tools,
            enable_automation_tool_policy=should_enable_automation_tool_policy(prompt_tools),
            skills=[{"name": skill["name"], "description": skill["description"]} for skill in skills],
            worker_agents={child.name: child for child in children},
            external_a2a_agents={agent.agent_id: agent for agent in external},
            knowledge_base_summaries=summaries, knowledge_base_no_indexes=no_indexes,
            restricted_python_authorized_imports=get_local_python_authorized_imports() if local_python else None,
            sandbox_workspace_enabled=not local_python, prompt_bundle=bundle,
        )

        model_name, model = self._resolve_model(info, agent_id, version)
        input_budget, capacity, resolved_capacity = _resolve_input_budget(model)
        budget = _resolve_context_budget(
            capacity_snapshot=resolved_capacity, tenant_id=tenant,
            agent_requested_output_tokens=None, request_requested_output_tokens=None,
        )
        policy = build_agent_context_policy(
            info.get("enable_context_manager", False), self.tenant_policy, info.get("context_policy"), None,
        )
        name = info["name"] if info["name"] is not None else "undefined"
        return AgentConfig(
            agent_id=agent_id, version_no=version, name=name, display_name=info.get("display_name") or name,
            invocation_name=f"agent_{agent_id}_v{version}", runtime_ref=f"agent:{agent_id}:v{version}",
            origin="PERSISTED", description=info["description"] if info["description"] is not None else "undefined",
            prompt_templates=AgentPromptComposer(bundle).compatibility_templates(),
            tools=tools, max_steps=info.get("max_steps", 15), model_name=model_name, worker_agents=children,
            provide_run_summary=info.get("provide_run_summary", False),
            allow_chat_metadata=info.get("allow_chat_metadata", False),
            enable_protocol_repair_retry=info.get("enable_protocol_repair_retry") is True,
            external_a2a_agents=external, context_items=context, prompt_tool_policy_snapshot=tool_policy,
            context_manager_config=build_context_manager_config(input_budget, resolved_capacity, budget, policy),
            automatic_memory_enabled=False, capacity_snapshot=capacity, context_budget_snapshot=budget,
            verification_config=verification,
        )

    def _resolve_model(self, info, agent_id, version):
        model_ids = info.get("model_ids") or []
        if not model_ids:
            return "main_model", self.default_model_snapshot or self.read_default_model()
        model_id = next(
            (
                candidate for candidate in model_ids
                if ModelConnectStatusEnum.get_value((self.read_model(candidate) or {}).get("connect_status"))
                == ModelConnectStatusEnum.AVAILABLE.value
            ),
            model_ids[0],
        )
        model = self.model_snapshots.get(model_id) if self.model_snapshots else self.read_model(model_id)
        if model is None:
            raise RunModelControlsError(
                "model_not_available", agent_id=agent_id, version_no=version,
                agent_name=(info.get("display_name") or "").strip() or (info.get("name") or "").strip() or str(agent_id),
            )
        return model["display_name"], model


def _external_agents(agent_id: int, tenant_id: str):
    agents = []
    for row in read_external_agent_bindings(agent_id, tenant_id).values():
        url = row.get("agent_url") or extract_url_from_card(row.get("raw_card"))
        if url:
            agents.append(build_external_agent_config(row, url))
    return agents


def _knowledge_summaries(tools, tenant_id: str) -> tuple[list[dict[str, str]], bool]:
    tool = next((item for item in tools if item.class_name == "KnowledgeBaseSearchTool"), None)
    if tool is None:
        return [], False
    metadata = tool.metadata or {}
    index_names = metadata.get("allowed_index_names") or []
    if not index_names:
        return [], True
    display_names = metadata.get("index_name_to_display_map") or {}
    rows = read_knowledge_search_records(tenant_id, index_names)
    descriptions = {
        row["index_name"]: row["knowledge_describe"]
        for row in sorted(rows, key=lambda row: row["tenant_id"] == tenant_id)
    }
    return [
        {"index_name": name, "display_name": display_names.get(name, name), "summary": str(descriptions[name])}
        for name in index_names if name in descriptions
    ], False
