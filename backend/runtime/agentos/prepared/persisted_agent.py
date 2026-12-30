# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Compile persisted Agent resources from Runtime-accessible catalogs."""

from dataclasses import dataclass
from functools import cache, lru_cache
from time import monotonic
from uuid import uuid4

from contracts.agent.requests import ToolParamsRequest, WorkbenchSessionConfig
from agentos.protocol import (
    PreparedAgentRun,
    PreparedConversationScope,
    PreparedEvaluationRun,
    RunInput,
)
from contracts.constants.constants import LANGUAGE
from contracts.constants import environment
from contracts.constants.environment import NEXENT_AGENT_CORE, NEXENT_SANDBOX_DEFAULT_LEVEL
from contracts.conversation.messages import HistoryItem
from contracts.errors.exceptions import (
    ForbiddenError,
    RunModelControlsError,
    ValidationError,
    WorkbenchError,
)
from contracts.knowledge.scope import (
    ConversationKnowledgeScopeRequest,
    ResolvedKnowledgeScope,
)
from contracts.model.requests import ModelConnectStatusEnum
from nexent.core.agents.contracts.config import AgentConfig
from nexent.core.agents.cores.smolagents.agent import (
    get_local_python_authorized_imports,
)
from nexent.core.agents.prompt import AgentPromptBundle, AgentPromptComposer
from nexent.core.model_service.profiles.protocol_parameters import (
    without_outlet_token_limits,
)
from nexent.core.model_service.profiles.runtime_parameters import (
    merge_runtime_parameters,
)

from tools.snapshot.a2a import (
    build_external_agent_config,
    extract_url_from_card,
)
from nexent.core.agents.prompt.context_inputs import build_context_inputs
from nexent.core.agents.context.policy import build_agent_context_policy
from infrastructure.rdb.agent_context_policy import (
    CONTEXT_POLICY_KEYS,
    decode_capacity_reserve_policy,
    decode_context_policy,
)
from permission.authorization.agent_debug import require_agent_runnable
from nexent.core.agents.orchestration.core_policy import apply_agent_core_policy
from permission.authorization.knowledge_scope import build_runtime_knowledge_resources, resolve_tree_knowledge_scope
from runtime.agentos.prepared.knowledge_tree import resolve_runtime_workbench_knowledge, snapshot_runtime_knowledge_tree
from tools.snapshot.model_bindings import build_agent_model_catalog
from contracts.model.selection import validate_selected_record
from tools.snapshot.generation import (
    apply_legacy_root_model_overrides,
    bind_agent_model_profiles,
)
from tools.snapshot.portable import compile_portable_tool_records
from tools.local.system_descriptions import read_system_tool_descriptions, system_tool_description
from runtime.agentos.prepared.tool_bindings import prepare_bound_portable_tools
from nexent.core.agents.orchestration.skill_tools import build_fixed_skill_tools
from tools.snapshot.bindings import merge_workbench_tool_records
from runtime.agentos.prepared.tool_bindings import read_runtime_tool_records
from nexent.core.agents.prompt.selection import (
    filter_agent_prompt_tools,
    load_agent_prompt_bundle,
    localized_system_prompt,
    resolve_prompt_runtime_flags,
    should_enable_automation_tool_policy,
)
from infrastructure.rdb.agent_context_policy import read_tenant_capacity_reserve_policy
from nexent.core.models.agent_budget import (
    _resolve_context_budget,
    _resolve_input_budget,
    build_context_manager_config,
)
from tools.snapshot.compiler import compile_snapshot
from web.server.agent_attachment_input import build_evaluation_input
from nexent.core.agents.orchestration.builtin_tools import (
    build_automation_proposal_tool,
    build_parallel_executor_tool_config,
    build_plan_tool_configs,
)
from agentos.identity import ServicePrincipal
from tools.knowledge.search import MANAGED_KNOWLEDGE_TOOL_CLASSES
from infrastructure.official_email_skill import email_runtime_description
from infrastructure.rdb.a2a_execution_records import read_external_agent_bindings
from infrastructure.rdb.account_access import get_user_role_by_tenant
from infrastructure.rdb.agent_snapshot_records import (
    read_child_agent_relations,
    resolve_child_agent_version,
    search_agent_info_by_agent_id,
)
from infrastructure.rdb.agent_tool_records import read_agent_tools
from infrastructure.rdb.knowledge_search_records import read_knowledge_search_records
from infrastructure.rdb.model_bindings import read_preparation_catalog
from infrastructure.rdb.execution_models import get_model_by_model_id
from infrastructure.rdb.skill_execution_records import read_bound_skills
from infrastructure.system_configuration.runtime import get_config_snapshot
from permission.authorization.workbench_plan import (
    ResolvedAgentPlan,
    resolve_runtime_workbench_plan,
    runtime_skill_snapshot,
)

_LANGUAGE = LANGUAGE["ZH"]
_MEMORY_TOOL_NAMES = {"store_memory", "search_memory"}
_MEMORY_TOOL_CLASSES = {"StoreMemoryTool", "SearchMemoryTool"}


@dataclass(frozen=True)
class _AgentDefinition:
    name: str
    display_name: str
    description: str
    max_steps: int
    provide_run_summary: bool | None
    allow_chat_metadata: bool
    enable_protocol_repair_retry: bool
    prompt: str
    bundle: AgentPromptBundle


def _compile_definition(language, is_manager, origin, prompt, name, display_name, description, **options):
    name = name if name is not None else "undefined"
    return _AgentDefinition(
        name=name, display_name=display_name or name,
        description=description if description is not None else "undefined",
        prompt=localized_system_prompt({"agent_origin": origin, "prompt": prompt}, language),
        bundle=load_agent_prompt_bundle(is_manager=is_manager, language=language, portable=True),
        **options,
    )


@lru_cache(maxsize=128, typed=True)
def _published_definition(tenant_id, agent_id, version, window, **inputs):
    return _compile_definition(**inputs)


def prepare_agent_definition(info, tenant_id, agent_id, version, language, is_manager):
    """Cache only scalar definition inputs and the immutable compiled bundle after authorization."""
    inputs = dict(
        language=language, is_manager=is_manager, origin=info.get("agent_origin"),
        prompt=str(info.get("prompt") or ""), name=info["name"], display_name=info.get("display_name"),
        description=info["description"], max_steps=info.get("max_steps", 15),
        provide_run_summary=info.get("provide_run_summary", False),
        allow_chat_metadata=info.get("allow_chat_metadata", False),
        enable_protocol_repair_retry=info.get("enable_protocol_repair_retry") is True,
    )
    if version <= 0:
        return _compile_definition(**inputs)
    # Include the authorized content as well as the version to catch in-place edits immediately.
    return _published_definition(tenant_id, agent_id, version, int(monotonic() // 60), **inputs)


def _capacity_fields(profile):
    """Project the fields used for model selection and budgeting without a storage round trip."""
    return {
        "model_id": profile.outlet_id,
        "profile_schema_version": profile.schema_version,
        "display_name": profile.identity.display_name,
        "model_name": profile.identity.request_model_id,
        "model_factory": profile.identity.provider_id,
        "context_window_tokens": profile.capabilities.context.combined_window,
        "max_output_tokens": profile.capabilities.context.output_limit,
        "tokenizer_family": profile.context_configuration.tokenizer_family,
    }


@dataclass(frozen=True)
class InteractiveAgentOptions:
    enable_planning: bool = False
    enable_automation_proposal: bool = False
    requested_output_tokens: int | None = None
    context_policy: dict | None = None


def _require_agent_runnable(agent, actor: ServicePrincipal) -> None:
    """Deny a run when the caller holds no grant to the Agent."""
    require_agent_runnable(
        agent, user_id=actor.user_id, user_role=get_user_role_by_tenant(user_id=actor.user_id, tenant_id=actor.tenant_id),
    )


def compile_persisted_snapshot(
    agent_id: int, version_no: int, query: str, actor: ServicePrincipal, *,
    history: list[HistoryItem] | None = None, metadata: dict | None = None, require_grant: bool = False,
) -> PreparedEvaluationRun:
    """Compile one persisted Agent version.

    ``require_grant`` applies the Agent grant for callers that run on their own
    behalf, such as evaluation trials. A2A endpoints leave it off: an enabled
    endpoint with a published version is an explicit publication.
    """
    preparation = _PersistedAgentPreparation(actor)
    root_info = preparation.read_agent(agent_id, version_no)
    if require_grant:
        _require_agent_runnable(root_info, actor)
    if metadata is not None and not root_info.get("allow_chat_metadata", False):
        raise ValidationError("Agent does not allow runtime metadata")
    root, models, overrides, versions = preparation.compile_tree(agent_id, version_no)
    run_input = build_evaluation_input(query, None, history, actor.user_id, actor.tenant_id)
    return compile_snapshot(
        root, models, query, None, tenant_id=actor.tenant_id, user_id=actor.user_id,
        conversation_id=None, language=_LANGUAGE, run_input=run_input,
        agent_model_overrides=overrides, catalog_model_versions=versions,
    )


def compile_workbench_snapshot(
    config: WorkbenchSessionConfig, scope: PreparedConversationScope | None, run_input: RunInput,
    actor: ServicePrincipal, *, model_id: int | None = None, tool_params: ToolParamsRequest | None = None,
    model_parameter_preferences: dict | None = None, language: str = _LANGUAGE,
    plan: ResolvedAgentPlan | None = None,
    knowledge: tuple[ResolvedKnowledgeScope, list[dict]] | None = None,
    deny_unavailable_knowledge: bool = True,
    interactive: InteractiveAgentOptions | None = None,
    debug: bool = False, local_skill_versions: bool = False,
) -> PreparedAgentRun | PreparedEvaluationRun:
    """Compile pinned Workbench resources for a conversation or a debug run."""
    if not debug and (scope is None or scope.workbench_config_version is None):
        raise WorkbenchError("WORKBENCH_CONFIG_UNAVAILABLE")
    tenant, user = actor.tenant_id, actor.user_id
    if plan is None:
        if debug:
            config, plan = resolve_runtime_workbench_plan(config, actor, is_debug=True)
        else:
            config, plan = resolve_runtime_workbench_plan(config, actor)
    identity = plan.root.identity
    agent_id, version = identity.agent_id, identity.version_no
    info = plan.root.published_snapshot
    skills = runtime_skill_snapshot(plan)
    records = merge_workbench_tool_records(read_agent_tools(agent_id, tenant, version_no=version), skills)
    knowledge_tools = knowledge_context = None
    if config.knowledge_scope is not None:
        resolved, knowledge_tools = knowledge if knowledge is not None else resolve_runtime_workbench_knowledge(
            config.knowledge_scope, agent_id, version, tenant_id=tenant, user_id=user,
            request_tool_params=tool_params,
            **({"runtime_records": records} if any(skill.get("shared_tool") for skill in skills) else {}),
        )
        if deny_unavailable_knowledge and any(warning["code"] == "KNOWLEDGE_SCOPE_ITEM_UNAVAILABLE" for warning in resolved.warnings):
            raise WorkbenchError("WORKBENCH_KNOWLEDGE_UNAVAILABLE")
        knowledge_context = build_runtime_knowledge_resources(resolved)
        tool_params = resolved.tool_params
    tools = compile_portable_tool_records(
        records, agent_id=agent_id, version_no=version, tenant_id=tenant, user_id=user,
        agent_name=info["name"], language=language, tool_params=tool_params, runtime_knowledge_tools=knowledge_tools,
    )
    preferences = _snapshot_model_preferences(model_parameter_preferences)
    child_params = tool_params
    if knowledge_tools is not None and tool_params is not None and info["name"] in tool_params.agents:
        child_params = tool_params.model_copy(deep=True)
        managed = MANAGED_KNOWLEDGE_TOOL_CLASSES | {
            item.get("name") for item in knowledge_tools if item.get("class_name") in MANAGED_KNOWLEDGE_TOOL_CLASSES
        }
        root_override = child_params.agents[info["name"]]
        root_override.tools = {name: value for name, value in root_override.tools.items() if name not in managed}
    preparation = _PersistedAgentPreparation(actor, language, tool_params=child_params)
    if model_id is not None:
        validate_selected_record(preparation.read_model(model_id))
    root, models, overrides, versions = preparation.compile_tree(
        agent_id, version, root_info=info, root_identity=identity, child_mounts=plan.child_mounts,
        root_tools=tools, root_skills=skills, knowledge_scope=knowledge_context,
        model_id=model_id, requested_output_tokens=plan.overlay.requested_output_tokens, interactive=interactive,
        model_parameter_preferences=preferences,
    )
    return compile_snapshot(
        root, models, run_input.query, None, tenant_id=tenant, user_id=user, language=language,
        conversation_id=scope.conversation_id if scope else None, run_input=run_input, prepared_conversation=scope,
        agent_model_overrides=overrides, catalog_model_versions=versions, workbench_skills=plan.root_skills,
        workbench_knowledge_tools=knowledge_tools, model_parameter_preferences=preferences,
        allow_debug_planning=debug, workbench_debug=debug, local_skill_versions=local_skill_versions,
    )


def compile_native_conversation_snapshot(
    agent_id: int, version: int, scope: PreparedConversationScope | None, run_input: RunInput,
    actor: ServicePrincipal, *, model_id: int | None = None, tool_params: ToolParamsRequest | None = None,
    selection: ConversationKnowledgeScopeRequest | None = None, model_parameter_preferences: dict | None = None,
    language: str = _LANGUAGE, interactive: InteractiveAgentOptions | None = None,
    knowledge: tuple[ResolvedKnowledgeScope, dict] | None = None,
    debug: bool = False,
    northbound_run: bool = False,
    local_skill_versions: bool = False,
    authorized_agent: dict | None = None,
) -> PreparedAgentRun | PreparedEvaluationRun:
    tenant, user = actor.tenant_id, actor.user_id
    authorized_tools = knowledge_context = None
    if knowledge is not None or selection is not None:
        resolved, authorized_tools = knowledge if knowledge is not None else resolve_native_conversation_knowledge(
            selection, agent_id, version, actor, tool_params=tool_params,
        )
        tool_params = resolved.tool_params
        knowledge_context = build_runtime_knowledge_resources(resolved)
        if scope is not None:
            scope = scope.model_copy(update={"native_knowledge": True})
    preferences = _snapshot_model_preferences(model_parameter_preferences)
    preparation = _PersistedAgentPreparation(actor, language, tool_params=tool_params, authorized_tools=authorized_tools)
    root_info = authorized_agent if authorized_agent is not None else preparation.read_agent(agent_id, version)
    if authorized_agent is None:
        # Conversation and automation runs share this compilation; debug passes an authorized Agent.
        _require_agent_runnable(root_info, actor)
    if model_id is not None:
        validate_selected_record(preparation.read_model(model_id))
        configured = root_info.get("model_ids") or []
        if not debug and configured and model_id not in configured:
            raise ForbiddenError("The selected model is not configured for this Agent")
    root, models, overrides, versions = preparation.compile_tree(
        agent_id, version, root_info=root_info, knowledge_scope=knowledge_context,
        model_id=model_id, model_parameter_preferences=preferences, interactive=interactive,
    )
    return compile_snapshot(
        root, models, run_input.query, None, tenant_id=tenant, user_id=user, language=language,
        conversation_id=scope.conversation_id if scope else None, run_input=run_input, prepared_conversation=scope,
        agent_model_overrides=overrides, catalog_model_versions=versions, model_parameter_preferences=preferences,
        allow_debug_planning=debug,
        northbound_run=northbound_run, local_skill_versions=local_skill_versions,
    )


def _snapshot_model_preferences(preferences):
    return {
        key: without_outlet_token_limits(value) if isinstance(value, dict) else value
        for key, value in (preferences or {}).items()
    }


def resolve_native_conversation_knowledge(selection, agent_id, version, actor, *, tool_params=None):
    tree = snapshot_runtime_knowledge_tree(agent_id, actor.tenant_id, version)
    knowledge = resolve_tree_knowledge_scope(
        selection, tenant_id=actor.tenant_id, user_id=actor.user_id, request_tool_params=tool_params, agent_tree=tree,
    )
    authorized = {
        (node["agent_id"], node["version_no"]): knowledge.managed_tool_overrides.get(node["agent_name"], {})
        for node in tree
    }
    return knowledge, authorized


class _PersistedAgentPreparation:
    def __init__(self, actor: ServicePrincipal, language: str = _LANGUAGE, *, tool_params=None, authorized_tools=None):
        self.actor = actor
        self.language = language
        self.tool_params = tool_params
        self.authorized_tools = authorized_tools
        tenant = actor.tenant_id
        self.read_agent = cache(lambda agent_id, version: search_agent_info_by_agent_id(agent_id, tenant, version))
        self.records, self.default_record, settings = read_preparation_catalog(tenant, CONTEXT_POLICY_KEYS)
        self.records_by_id = {row["model_id"]: row for row in self.records}
        self.model_snapshots: dict[int, dict] = {}
        self.default_model_snapshot: dict | None = None
        self.tenant_policy = decode_context_policy(settings)
        self.reserve_policy = decode_capacity_reserve_policy(settings)
        self.parallel_timeout = get_config_snapshot().get("RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS")

    def read_model(self, model_id):
        if model_id not in self.records_by_id:
            self.records_by_id[model_id] = get_model_by_model_id(model_id, self.actor.tenant_id)
        return self.records_by_id[model_id]

    def compile_tree(self, agent_id, version, *, model_parameter_preferences=None, **root_options):
        versions = {}
        models = build_agent_model_catalog(self.actor.tenant_id, self.records, self.default_record, versions=versions)
        self.model_snapshots = {}
        for model in models:
            profile = model.resolved_profile
            if profile is not None and profile.outlet_id is not None and profile.outlet_id not in self.model_snapshots:
                self.model_snapshots[profile.outlet_id] = _capacity_fields(profile)
        default_model_id = versions.get("main_model", (None, None))[0]
        self.default_model_snapshot = self.model_snapshots.get(default_model_id)
        root = self.compile_agent(agent_id, version, **root_options)
        apply_agent_core_policy(root, NEXENT_AGENT_CORE)
        info = root_options.get("root_info") or self.read_agent(agent_id, version)
        overrides = info.get("model_params_override") or {}
        base_model = next((model for model in models if model.cite_name == root.model_name), None)
        bind_agent_model_profiles(models, root, info, self.read_agent)
        apply_legacy_root_model_overrides(models, overrides, self.read_model)
        profile = getattr(base_model, "resolved_profile", None)
        if profile is not None and model_parameter_preferences:
            outlet = str(profile.outlet_id)
            if outlet in model_parameter_preferences:
                resolved = merge_runtime_parameters(
                    profile, overrides.get(outlet, {}), model_parameter_preferences[outlet],
                )
                selected = next(model for model in models if model.cite_name == root.model_name)
                root.model_name = "conversation_root_model_" + uuid4().hex
                models.append(selected.model_copy(deep=True, update={
                    "cite_name": root.model_name, "resolved_profile": resolved,
                }))
        return root, models, overrides, versions

    def compile_agent(
        self, agent_id: int, version: int, ancestors: frozenset[tuple[int, int]] = frozenset(), *,
        root_info=None, root_identity=None, child_mounts=(), root_tools=None, root_skills=None,
        knowledge_scope=None, model_id=None, requested_output_tokens=None, interactive=None,
    ) -> AgentConfig:
        key = (agent_id, version)
        if key in ancestors:
            raise ValidationError("Agent configuration contains a child Agent cycle")
        tenant = self.actor.tenant_id
        info = root_info if root_info is not None else self.read_agent(agent_id, version)
        children = []
        for relation in read_child_agent_relations(agent_id, tenant, version):
            child_id = relation["selected_agent_id"]
            child_version = resolve_child_agent_version(child_id, relation.get("selected_agent_version_no"), tenant)
            child = self.compile_agent(child_id, child_version, ancestors | {key})
            child.invocation_name = child.name
            children.append(child)

        used_names = {child.invocation_name for child in children}
        for mount in child_mounts:
            if (mount.agent_id, mount.version_no) == key:
                raise WorkbenchError("WORKBENCH_AGENT_CYCLE")
            if mount.invocation_name in used_names:
                raise WorkbenchError("WORKBENCH_AGENT_NAME_CONFLICT")
            child = self.compile_agent(
                mount.agent_id, mount.version_no, ancestors | {key}, root_identity=mount,
            )
            children.append(child)
            used_names.add(child.invocation_name)

        external = _external_agents(agent_id, tenant)
        tools = root_tools
        if tools is None and (self.tool_params is not None or self.authorized_tools is not None):
            tools = compile_portable_tool_records(
                read_runtime_tool_records(agent_id, tenant, version),
                agent_id=agent_id, version_no=version, tenant_id=tenant, user_id=self.actor.user_id,
                agent_name=info["name"], language=self.language, tool_params=self.tool_params,
                authorized_knowledge_tools=self.authorized_tools,
            )
        elif tools is None:
            tools = prepare_bound_portable_tools(
                agent_id, version, tenant_id=tenant, user_id=self.actor.user_id,
                agent_name=info["name"], language=self.language,
            )
        tools = [
            tool for tool in tools if tool.name not in _MEMORY_TOOL_NAMES and tool.class_name not in _MEMORY_TOOL_CLASSES
        ]
        system_descriptions = read_system_tool_descriptions(tenant)
        parallel_en, parallel_zh = system_tool_description(system_descriptions, "parallel_executor")
        tools.append(build_parallel_executor_tool_config(
            self.parallel_timeout, description=parallel_en, description_zh=parallel_zh,
        ))
        enable_planning = bool(interactive and interactive.enable_planning)
        if enable_planning:
            tools.extend(build_plan_tool_configs())
        if interactive is not None:
            if interactive.enable_automation_proposal:
                tools.append(build_automation_proposal_tool())
            requested_output_tokens = requested_output_tokens or interactive.requested_output_tokens
        summaries, no_indexes = _knowledge_summaries(tools, tenant)
        skills = root_skills if root_skills is not None else [
            {**skill, "config_values": skill["config"]} for skill in read_bound_skills(agent_id, version, tenant)
        ]
        tools.extend(build_fixed_skill_tools(
            agent_id, tenant, version, skills, skills_path=environment.CONTAINER_SKILLS_PATH,
            s3_descriptions=system_descriptions,
        ))

        tool_policy = info.get("prompt_tool_policy_snapshot")
        is_manager = bool(children or external)
        definition = prepare_agent_definition(info, tenant, agent_id, version, self.language, is_manager)
        bundle = definition.bundle
        verification, local_python = resolve_prompt_runtime_flags(info, sandbox_level=NEXENT_SANDBOX_DEFAULT_LEVEL)
        prompt_tools = filter_agent_prompt_tools(tools, tool_policy)
        prompt = definition.prompt
        if any(skill.get("selected_tool_ids") is not None for skill in skills):
            prompt = f"{prompt}\n\n{email_runtime_description(prompt_tools, self.language)}".strip()
        context = build_context_inputs(
            prompt=prompt, language=self.language, is_manager=is_manager,
            verification_enabled=verification.enabled, tools=prompt_tools, enable_planning=enable_planning,
            enable_automation_tool_policy=should_enable_automation_tool_policy(prompt_tools),
            skills=[{"name": skill["name"], "description": skill["description"]} for skill in skills],
            worker_agents={child.name: child for child in children},
            external_a2a_agents={agent.agent_id: agent for agent in external},
            knowledge_base_summaries=summaries, knowledge_base_no_indexes=no_indexes,
            knowledge_scope=knowledge_scope,
            restricted_python_authorized_imports=get_local_python_authorized_imports() if local_python else None,
            sandbox_workspace_enabled=not local_python, prompt_bundle=bundle,
        )

        model_name, model = self._resolve_model(info, agent_id, version, model_id=model_id)
        input_budget, capacity, resolved_capacity = _resolve_input_budget(model)
        budget = _resolve_context_budget(
            capacity_snapshot=resolved_capacity, tenant_id=tenant, reserve_policy=self.reserve_policy,
        )
        policy = build_agent_context_policy(
            info.get("enable_context_manager", False), self.tenant_policy, info.get("context_policy"),
            interactive.context_policy if interactive else None,
        )
        return AgentConfig(
            agent_id=agent_id, version_no=version,
            name=root_identity.invocation_name if root_identity else definition.name,
            display_name=root_identity.display_name if root_identity else definition.display_name,
            invocation_name=root_identity.invocation_name if root_identity else f"agent_{agent_id}_v{version}",
            runtime_ref=root_identity.runtime_ref if root_identity else f"agent:{agent_id}:v{version}",
            origin=root_identity.origin if root_identity else "PERSISTED",
            description=definition.description,
            prompt_templates=AgentPromptComposer(bundle).portable_stage_templates(),
            tools=tools, max_steps=definition.max_steps, model_name=model_name, worker_agents=children,
            provide_run_summary=definition.provide_run_summary,
            allow_chat_metadata=definition.allow_chat_metadata,
            enable_protocol_repair_retry=definition.enable_protocol_repair_retry,
            external_a2a_agents=external, context_items=context, prompt_tool_policy_snapshot=tool_policy,
            context_manager_config=build_context_manager_config(input_budget, resolved_capacity, budget, policy),
            automatic_memory_enabled=False, capacity_snapshot=capacity, context_budget_snapshot=budget,
            verification_config=verification, enable_planning=enable_planning,
        )

    def _resolve_model(self, info, agent_id, version, *, model_id=None):
        model_ids = info.get("model_ids") or []
        if model_id is None and not model_ids:
            return "main_model", self.default_model_snapshot or self.default_record or None
        if model_id is None:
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
