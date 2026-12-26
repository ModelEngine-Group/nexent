# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Materialize AgentOS snapshots and execute synthetic evaluations inside Runtime."""

import asyncio
import logging
import shutil
from contextlib import ExitStack
from functools import partial
from hmac import compare_digest
from uuid import uuid4

from fastapi import HTTPException
from pydantic import ValidationError

from agentos.protocol import (
    ANALYSIS_TOOL_BINDING_PREFIX,
    KNOWLEDGE_TOOL_BINDING_PREFIX,
    AgentRunReference, EvaluationAgentResult, EvaluationAnalysisTool, EvaluationFileTool, FileToolDescription,
    ParallelExecutorBinding, PreparedAgentRun, PreparedEphemeralRun, PreparedEvaluationRun,
    WorkbenchDebugSkillLookup, WorkbenchSkillLookup,
)
from contracts.constants.environment import (
    AGENT_WORKSPACE_ROOT, NEXENT_AGENT_CORE,
    NEXENT_TOOL_FASTPATH_ALLOWED_TOOLS, NEXENT_TOOL_FASTPATH_ENABLED, OPS_MONITORING_ENABLED,
    RUNTIME_MCP_CLOSE_TIMEOUT_SECONDS,
)
from contracts.errors.exceptions import RunModelControlsError, ValidationError as AgentValidationError
from tools.snapshot.a2a import (
    build_external_agent_config, external_agent_execution_revision, extract_url_from_card,
)
from web.server.agent_attachments import validate_attachment_references
from nexent.core.agents.orchestration.core_policy import apply_agent_core_policy
from tools.snapshot.model_bindings import create_model_config_from_record, create_tenant_default_model_config
from contracts.model.selection import model_record_revision, normalize_model_revision
from tools.snapshot.generation import (
    apply_run_model_generation, get_provider_body_patch, merge_provider_body, provider_body_revision,
)
from nexent.core.agents.orchestration.builtin_tools import (
    PLAN_TOOL_NAMES, SANDBOX_COMMAND_TOOL, build_parallel_executor_tool_config, build_plan_tool_configs, build_sandbox_command_tool_config,
)
from agentos.identity import ServicePrincipal
from plugins.memory.io import memory_deadline
from infrastructure.object_storage.read_access import require_s3_read_access
from infrastructure.object_storage.run_files import RunFileStorage
from infrastructure.rdb.a2a_execution_records import read_external_agent_bindings
from infrastructure.rdb.agent_model_overrides import read_agent_model_overrides
from infrastructure.rdb.execution_models import get_model_by_model_id
from infrastructure.rdb.workbench_skill_records import read_workbench_derived_tools
from infrastructure.system_configuration.runtime import get_config_snapshot
from permission.authorization.workbench_plan import ResolvedSkillMount
from infrastructure.redis.run_state import runtime_state_service
from runtime.execution.workspace_paths import create_run_workspace
from nexent.core.agents.contracts.config import AgentConfig, ToolConfig
from nexent.core.agents.contracts.run import AgentRunInfo
from nexent.core.agents.context import ContextManagerConfig
from nexent.core.agents.context.authorized_input import build_authorized_context_input
from nexent.core.agents.cores.smolagents.agent import get_local_python_authorized_imports
from nexent.core.agents.prompt import AgentPromptBundle, AgentPromptComposer
from nexent.core.agents.prompt.composer import EXECUTOR_CONTEXT_IDS
from nexent.core.agents.sandbox.config import SandboxLevel
from nexent.core.agents.sandbox_contracts import SandboxBackendUnavailableError
from nexent.core.concurrency import run_blocking
from runtime.adapters.nexent.factory import materialize_run
from nexent.core.agents.orchestration.entry import agent_run
from runtime.adapters.nexent.sandbox import resolve_deployed_sandbox
from runtime.agentos.evaluation.router import collect_observer_output
from runtime.agentos.prepared.analysis import materialize_analysis_tools
from runtime.agentos.prepared.attachments import materialize_evaluation_input
from runtime.agentos.prepared.automation import materialize_automation_tool
from runtime.agentos.prepared.knowledge import materialize_knowledge_search
from runtime.agentos.prepared.langchain import materialize_langchain_tools
from runtime.agentos.prepared.local_tool import materialize_local_tools
from runtime.agentos.prepared.mcp import PreparedMCP
from web.server.mcp_header_passthrough import apply_bound_mcp_headers
from agentos.runtime_metadata import strip_reserved_runtime_metadata_fields
from runtime.agentos.prepared.memory import materialize_memory, recheck_prepared_memory
from runtime.agentos.prepared.skills import materialize_skill_tools, skill_stage_path
from runtime.execution.identity import uses_distributed_runtime
from runtime.sandbox.ownership import get_coordinator, release_agentos_sandbox, reserve_agentos_sandbox
from runtime.sandbox.dependencies import bind_runtime_sandbox
from runtime.sandbox.workspace import KubernetesWorkspace
from contracts.constants import environment
from contracts.errors.exceptions import AgentRunAlreadyActiveError
from runtime.execution.registry import agent_run_manager
from runtime.execution.threads import runtime_thread_manager, unregister_after_worker_exit


logger = logging.getLogger(__name__)


def _materialize_file_tools(bindings, actor, workspace_path, workspace_run_id):
    if not bindings:
        return []

    metadata = {
        "workspace_path": workspace_path,
        "minio_client": RunFileStorage(actor, workspace_run_id),
        "user_id": actor.user_id,
        "tenant_id": actor.tenant_id,
        "run_id": workspace_run_id,
        "validate_url_access": partial(require_s3_read_access, user_id=actor.user_id, tenant_id=actor.tenant_id),
    }
    tools = []
    seen = set()
    for binding in bindings:
        if binding.version != "1" or binding.credential_ref is not None or binding.tool_id in seen:
            raise ValueError("Unsupported file tool binding")
        builtin = EvaluationFileTool(binding.tool_id)
        description = FileToolDescription.model_validate(binding.parameters)
        tools.append(ToolConfig(
            class_name=builtin.class_name, name=builtin.value, source="builtin", usage="builtin",
            params={"workspace_path": workspace_path}, metadata=metadata,
            **description.model_dump(),
        ))
        seen.add(builtin.value)
    return tools


def _materialize_parallel_executor(bindings):
    if not bindings:
        return {}
    if len(bindings) != 1 or bindings[0].version != "1" or bindings[0].credential_ref is not None:
        raise ValueError("Unsupported parallel executor binding")
    config = ParallelExecutorBinding.model_validate(bindings[0].parameters)
    return {"parallel_executor": build_parallel_executor_tool_config(config.default_timeout_seconds)}


def _agent_options(resource, language, sandbox_enabled):
    if resource.evaluation_options is None:
        return {}
    options = resource.evaluation_options.model_dump()
    if options.pop("render_executor_context"):
        items = options.get("context_items") or []
        if any(item.get("id") in EXECUTOR_CONTEXT_IDS for item in items):
            raise ValueError("Executor context must be rendered by Runtime")
        role = "manager" if resource.subagents or resource.external_a2a else "managed"
        composer = AgentPromptComposer(AgentPromptBundle.from_resource(role=role, language=language, portable=True))
        context = composer.executor_context_item(
            sandbox_workspace_enabled=sandbox_enabled,
            restricted_python_authorized_imports=None if sandbox_enabled else get_local_python_authorized_imports(),
        )
        if context is not None:
            options["context_items"] = [*items, context]
    context_config = options.pop("context_manager_config")
    if context_config is not None:
        if "history_summary_sink" in context_config or "history_summary_status_sink" in context_config:
            raise ValueError("Callbacks must be constructed by Runtime")
        options["context_manager_config"] = ContextManagerConfig(**context_config)
    if options.get("verification_config") is None:
        del options["verification_config"]
    return options


def _materialize_external_agents(resource, actor):
    bindings = resource.external_a2a
    if not bindings:
        return []
    ids = [binding.agent_id for binding in bindings]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate external A2A execution binding")
    rows = read_external_agent_bindings(resource.agent_id, actor.tenant_id, ids)
    agents = []
    for binding in bindings:
        row = rows.get(binding.agent_id)
        if row is None:
            raise HTTPException(status_code=404, detail={"code": "AGENTOS_EXTERNAL_AGENT_NOT_FOUND"})
        try:
            url = row.get("agent_url") or extract_url_from_card(row.get("raw_card"))
            if not url:
                raise ValueError("Missing external A2A endpoint")
            config = build_external_agent_config(row, url).model_copy(update={"invocation_name": binding.invocation_name})
            revision = external_agent_execution_revision(config, actor.tenant_id, resource.agent_id)
        except (AttributeError, TypeError, ValueError) as exc:
            raise HTTPException(status_code=409, detail={"code": "AGENTOS_EXTERNAL_AGENT_REVISION_MISMATCH"}) from exc
        if not compare_digest(revision, binding.revision):
            raise HTTPException(status_code=409, detail={"code": "AGENTOS_EXTERNAL_AGENT_REVISION_MISMATCH"})
        agents.append(config)
    return agents


def _materialize_agent(
    resource, actor, workspace_path, workspace_run_id, model_aliases, used_aliases, mcp,
    *, language, sandbox_enabled, root_alias=None, publish_skill_artifacts=False, public_reference=None,
    root_only_alias=None, allow_scoped_aidp=False, native_knowledge=False, memory_conversation_id=None,
    workbench_version=None, allow_debug_planning=False, workbench_debug_run_id=None,
    workbench_skills: tuple[ResolvedSkillMount, ...] = (),
    local_skill_files=None, evaluation_probe=None,
):
    if any((
        resource.mcp_server_refs, resource.knowledge_base_refs,
        resource.memory_ref is not None,
    )):
        raise ValueError("Unsupported evaluation resource")
    if root_alias is not None and resource.model_alias not in (None, root_alias):
        raise ValueError("Evaluation root model binding mismatch")
    alias = resource.model_alias or root_alias
    if root_alias is None and root_only_alias is not None and alias == root_only_alias:
        raise ValueError("Workbench root model cannot be used by a child Agent")
    if alias not in model_aliases:
        raise ValueError("Missing evaluation model binding")
    used_aliases.add(alias)
    plan_bindings = [binding for binding in resource.tools if binding.tool_id in PLAN_TOOL_NAMES]
    if plan_bindings and (
        (public_reference is None and not allow_debug_planning) or len(plan_bindings) != len(PLAN_TOOL_NAMES)
        or {binding.tool_id for binding in plan_bindings} != PLAN_TOOL_NAMES
        or any(binding.version != "1" or binding.parameters or binding.credential_ref is not None
               for binding in plan_bindings)
    ):
        raise ValueError("Unsupported prepared planning bindings")

    evidence = {"evaluation_probe": evaluation_probe} if evaluation_probe is not None else {}
    local_tools, mounted_skills = materialize_skill_tools(
        resource, actor, workspace_path, publish_artifacts=publish_skill_artifacts,
        public_reference=public_reference, workbench_version=workbench_version,
        debug_run_id=workbench_debug_run_id, workbench_skills=workbench_skills,
        **({"local_skill_files": local_skill_files} if local_skill_files is not None else {}),
        **evidence,
    )
    try:
        mounted_tools = read_workbench_derived_tools(
            resource.agent_id, resource.version_no, actor.tenant_id, mounted_skills,
        ) if mounted_skills else []
    except AgentValidationError as exc:
        raise HTTPException(status_code=409, detail={"code": "AGENTOS_SKILL_TOOL_REVISION_MISMATCH"}) from exc
    local_tools.update(materialize_automation_tool(resource, actor, public_reference))
    memory_tools, pre_run_tool_events = materialize_memory(resource, actor, memory_conversation_id)
    local_tools.update(memory_tools)
    if plan_bindings:
        local_tools.update({tool.name: tool for tool in build_plan_tool_configs()})
    workbench_lookup = None
    if workbench_version is not None and public_reference is not None and mounted_tools:
        workbench_lookup = WorkbenchSkillLookup(
            conversation_id=public_reference.conversation_id, run_id=public_reference.run_id,
            agent_id=resource.agent_id, agent_version=resource.version_no, workbench_version=workbench_version,
        )
    elif workbench_debug_run_id is not None and mounted_tools:
        workbench_lookup = WorkbenchDebugSkillLookup(
            run_id=workbench_debug_run_id, agent_id=resource.agent_id, agent_version=resource.version_no,
        )
    workbench_root = resource.origin == "SYSTEM" and (
        workbench_version is not None or workbench_debug_run_id is not None
    )
    local_tools.update(materialize_local_tools(
        resource, actor, language, allow_scoped_aidp=allow_scoped_aidp or native_knowledge,
        require_scoped_aidp_instance=native_knowledge,
        allow_workbench_default_aidp=workbench_root,
        workbench_tools=mounted_tools, workbench_lookup=workbench_lookup, workspace_run_id=workspace_run_id, **evidence,
    ))
    local_tools.update(_materialize_parallel_executor(
        [binding for binding in resource.tools if binding.tool_id == "parallel_executor"],
    ))
    local_tools.update(materialize_knowledge_search(
        [binding for binding in resource.tools if binding.tool_id == "knowledge_base_search"
         or binding.tool_id.startswith(KNOWLEDGE_TOOL_BINDING_PREFIX)], actor, resource=resource,
        workbench_root=workbench_root, **evidence,
    ))
    local_tools.update(materialize_analysis_tools(
        [binding for binding in resource.tools if binding.tool_id in set(EvaluationAnalysisTool)
         or binding.tool_id.startswith(ANALYSIS_TOOL_BINDING_PREFIX)], actor, run_id=workspace_run_id,
    ))
    commands = [binding for binding in resource.tools if binding.tool_id == SANDBOX_COMMAND_TOOL]
    if commands:
        if (len(commands) != 1 or commands[0].version != "1" or commands[0].parameters
                or commands[0].credential_ref is not None or SANDBOX_COMMAND_TOOL in local_tools):
            raise ValueError("Unsupported sandbox command binding")
        local_tools[SANDBOX_COMMAND_TOOL] = build_sandbox_command_tool_config()
    ordered_tools = {
        "mcp": iter(mcp.materialize(resource, workbench_tools=mounted_tools, **evidence)),
        "langchain": iter(materialize_langchain_tools(resource, actor, workbench_tools=mounted_tools)),
    }
    files = iter(_materialize_file_tools(
        [binding for binding in resource.tools if binding.tool_id not in local_tools and binding.tool_id not in ordered_tools],
        actor, workspace_path, workspace_run_id,
    ))
    tools = [
        local_tools[binding.tool_id] if binding.tool_id in local_tools
        else next(ordered_tools.get(binding.tool_id, files))
        for binding in resource.tools
    ]
    from runtime.agentos.evolution import synchronize_catalog

    if resource.evaluation_options:
        synchronize_catalog(resource.evaluation_options.context_items, tools)
    options = _agent_options(resource, language, sandbox_enabled)
    legacy_root = root_alias is not None and resource.model_alias is None
    return AgentConfig(
        name=resource.name, description=resource.description, prompt_templates=resource.prompt_templates,
        agent_id=resource.agent_id, version_no=resource.version_no, tools=tools, model_name=alias,
        max_steps=resource.max_steps, origin=resource.origin, enable_planning=bool(plan_bindings),
        sandbox_policy=resource.sandbox_policy,
        pre_run_tool_events=pre_run_tool_events,
        invocation_name=f"agent_{resource.agent_id}_v{resource.version_no}" if legacy_root else resource.invocation_name,
        runtime_ref=f"agent:{resource.agent_id}:v{resource.version_no}" if legacy_root else resource.runtime_ref,
        external_a2a_agents=_materialize_external_agents(resource, actor),
        worker_agents=[
            _materialize_agent(
                child, actor, workspace_path, workspace_run_id, model_aliases, used_aliases, mcp,
                language=language, sandbox_enabled=sandbox_enabled, publish_skill_artifacts=publish_skill_artifacts,
                root_only_alias=root_only_alias, native_knowledge=native_knowledge,
                memory_conversation_id=memory_conversation_id,
                local_skill_files=local_skill_files,
            )
            for child in resource.subagents
        ],
        **options,
    )


def _materialize_model(binding, actor, resource):
    record = get_model_by_model_id(binding.model_id, actor.tenant_id)
    if not record or record.get("tenant_id") != actor.tenant_id or record.get("delete_flag") != "N":
        raise HTTPException(status_code=404, detail={"code": "MODEL_NOT_FOUND"})
    if record.get("model_type") != "llm":
        raise HTTPException(status_code=422, detail={"code": "MODEL_OPERATION_UNSUPPORTED"})
    if model_record_revision(record) != normalize_model_revision(binding.revision):
        raise HTTPException(status_code=409, detail={"code": "MODEL_REVISION_MISMATCH"})

    profile = binding.tenant_default_profile
    if profile is not None:
        if binding.provider_body_revision is not None:
            raise HTTPException(status_code=422, detail={"code": "AGENTOS_RESOURCE_UNSUPPORTED"})
        model = create_tenant_default_model_config(record, binding.alias, include_logprobs=profile == "logprobs")
    else:
        model = create_model_config_from_record(record)
    updates = binding.overrides.model_dump(exclude_unset=True) if binding.overrides is not None else {}
    if binding.provider_body_revision is not None:
        scope = (actor.tenant_id, resource.agent_id, resource.version_no, binding.model_id)
        overrides = read_agent_model_overrides(resource.agent_id, resource.version_no, actor.tenant_id)
        patch = get_provider_body_patch(overrides, binding.model_id)
        body = merge_provider_body(model.extra_body, patch) if patch else model.extra_body
        if patch is None or not compare_digest(provider_body_revision(scope, body), binding.provider_body_revision):
            raise HTTPException(status_code=409, detail={"code": "AGENTOS_MODEL_BODY_REVISION_MISMATCH"})
        updates["extra_body"] = body
    if model.resolved_profile is not None:
        from runtime.model.parameters import materialize_profile_parameters

        model = materialize_profile_parameters(model, binding, actor, resource)
    elif binding.agent_parameters is not None or binding.conversation_parameters is not None:
        raise HTTPException(status_code=422, detail={"code": "AGENTOS_RESOURCE_UNSUPPORTED"})
    model = model.model_copy(update={"cite_name": binding.alias, **updates})
    try:
        return apply_run_model_generation(model, binding.alias, binding.root_generation, binding.turn_generation)
    except RunModelControlsError as exc:
        raise HTTPException(status_code=422, detail={"code": exc.code}) from exc


def _remove_skill_files(workspace_path: str | None) -> None:
    if workspace_path is None:
        return
    stage = skill_stage_path(workspace_path)
    if stage is None:
        return
    try:
        shutil.rmtree(stage)
    except FileNotFoundError:
        pass
    except OSError:
        logger.warning("Could not remove staged evaluation skill files", exc_info=True)


def _restore_conversation_history(history, actor):
    if history is None:
        return None
    refs = {ref.url for turn in history.conversation_turns for ref in turn.attachment_refs}
    try:
        validate_attachment_references(list(refs), actor.user_id, actor.tenant_id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail={"code": "AGENTOS_ATTACHMENT_FORBIDDEN"}) from exc

    return {
        "history_summary": history.history_summary.model_dump(exclude_none=True) if history.history_summary else None,
        "conversation_turns": [
            turn.model_dump(exclude={"attachment_refs"}) | {
                "attachments": [{"name": ref.name, "url": ref.url} for ref in turn.attachment_refs],
            }
            for turn in history.conversation_turns
        ],
    }


def _build_run_monitoring_catalog(payload, mcp: PreparedMCP, debug: bool):
    """Per-run MCP server identity catalog for monitoring facts (design D-003).

    Management attaches the tenant catalog to the prepared payload; Runtime
    projects it onto the URLs this run materialized. Omitted when monitoring
    is off, for debug runs, or when no MCP tools were materialized; filtering
    failures must never interrupt the business run.
    """
    from tools.snapshot.monitoring import filter_prepared_catalog

    return filter_prepared_catalog(
        getattr(payload, "monitoring_mcp_servers", None), mcp.used_urls,
        enabled=OPS_MONITORING_ENABLED, is_debug=debug,
    )


def prepare_run_snapshot(
    payload: PreparedEvaluationRun | PreparedAgentRun | PreparedEphemeralRun, actor: ServicePrincipal,
    *, sandbox_run_id: str | None = None, workbench_skills: tuple[ResolvedSkillMount, ...] = (),
) -> AgentRunInfo:
    if any((
        payload.models.summary, payload.models.verifier, payload.models.embedding, payload.models.rerank,
    )):
        raise HTTPException(status_code=422, detail={"code": "AGENTOS_RESOURCE_UNSUPPORTED"})

    probe = None
    if isinstance(payload, PreparedEvaluationRun) and payload.evolution_scope is not None:
        from runtime.agentos.evolution import EvaluationProbe, runtime_profile

        scope = payload.evolution_scope
        if runtime_profile() != {"core": scope.expected_core, "runtime_build": scope.expected_runtime_build}:
            raise HTTPException(status_code=409, detail={"code": "AGENTOS_RUNTIME_MISMATCH"})
        payload = payload.model_copy(deep=True)
        probe = EvaluationProbe(scope, payload.resource)
        probe.language = payload.language
    workbench_version = payload.workbench_config_version if isinstance(payload, PreparedAgentRun) else None
    root_generation = payload.models.llm.root_generation
    turn_generation = payload.models.llm.turn_generation
    debug = isinstance(payload, PreparedEphemeralRun) and payload.debug is True
    workbench_debug = debug and payload.resource.origin == "SYSTEM" and (
        payload.workbench_debug is True or root_generation is not None
    )
    if probe is not None and probe.scope.workbench_run_id:
        workbench_debug = True
    native_run = isinstance(payload, PreparedAgentRun) or debug
    native_knowledge = native_run and payload.native_knowledge is True
    if (
        (root_generation is not None and workbench_version is None and not workbench_debug)
        or (native_knowledge and (workbench_version is not None or workbench_debug))
        or (turn_generation is not None and (
            not native_run
            or (workbench_version is not None and root_generation is None)
            or (root_generation is not None and turn_generation.settings is not None)
        ))
        or any(binding.root_generation is not None or binding.turn_generation is not None
               for binding in payload.models.additional_llms)
    ):
        raise HTTPException(status_code=422, detail={"code": "AGENTOS_RESOURCE_UNSUPPORTED"})

    historical_context = (
        _restore_conversation_history(payload.historical_context, actor) if isinstance(payload, PreparedAgentRun) else None
    )
    from runtime.agentos import shell_files, shell_session

    grant = shell_session.grant_for(payload, actor) if isinstance(payload, PreparedAgentRun) else None
    if grant is None:
        query, history, files = materialize_evaluation_input(
            payload.input, actor, payload.language, include_history_in_query=NEXENT_AGENT_CORE != "jiuwen",
            **({"attachment_digests": probe.scope.attachment_digests} if probe else {}),
        )
    else:
        query, history, files = payload.input.query, None, None
        for turn in (historical_context or {}).get("conversation_turns", []):
            turn["attachments"] = []
    mcp = PreparedMCP(actor)
    bindings = [payload.models.llm, *payload.models.additional_llms]
    aliases = {binding.alias for binding in bindings}
    workspace_run_id = payload.run_id if isinstance(payload, (PreparedAgentRun, PreparedEphemeralRun)) else sandbox_run_id or uuid4().hex
    workspace_root = AGENT_WORKSPACE_ROOT
    coordinator = get_coordinator()
    if coordinator is not None:
        workspace = KubernetesWorkspace(workspace_root, coordinator.owner, execution_gid=environment.NEXENT_SANDBOX_EXECUTION_GID)
        lifecycle = coordinator.lifecycle(workspace_run_id)
        workspace_path = str(workspace.run_path(actor.tenant_id, actor.user_id, workspace_run_id))
        coordinator.record_workspace(workspace_run_id, workspace_path)
        workspace.prepare_run(actor.tenant_id, actor.user_id, workspace_run_id)
        workspace_root = workspace.owner_root
    else:
        lifecycle = None
        workspace_path = create_run_workspace(actor.user_id, workspace_run_id, workspace_root=workspace_root)
    with ExitStack() as cleanup:
        cleanup.callback(_remove_skill_files, workspace_path)
        try:
            sandbox_config = resolve_deployed_sandbox(payload.resource.sandbox_policy)

            if sandbox_config is not None and sandbox_config.level is SandboxLevel.KUBERNETES:
                bind_runtime_sandbox(sandbox_config, execution_run_id=workspace_run_id)
            sandbox_enabled = sandbox_config is not None and sandbox_config.level is not SandboxLevel.LOCAL
            if probe and probe.scope.script_grants and (not sandbox_enabled or not sandbox_config.network_disabled):
                raise ValueError("script_sandbox_required")
            if len(aliases) != len(bindings):
                raise ValueError("Duplicate evaluation model binding")
            used_aliases = set()
            agent_config = _materialize_agent(
                payload.resource, actor, workspace_path, workspace_run_id, aliases, used_aliases, mcp,
                language=payload.language, sandbox_enabled=sandbox_enabled, root_alias=payload.models.llm.alias,
                publish_skill_artifacts=isinstance(payload, (PreparedAgentRun, PreparedEphemeralRun)),
                root_only_alias=payload.models.llm.alias if root_generation is not None or turn_generation is not None else None,
                allow_scoped_aidp=workbench_version is not None or workbench_debug, native_knowledge=native_knowledge,
                public_reference=AgentRunReference(
                    run_id=payload.run_id, conversation_id=payload.conversation_id,
                ) if isinstance(payload, PreparedAgentRun) else None,
                memory_conversation_id=payload.conversation_id if isinstance(payload, PreparedAgentRun) else None,
                workbench_version=workbench_version, allow_debug_planning=debug,
                workbench_debug_run_id=(
                    probe.scope.workbench_run_id if probe is not None else payload.run_id if workbench_debug else None
                ), evaluation_probe=probe,
                workbench_skills=workbench_skills,
                local_skill_files=getattr(payload, "_skill_files", None),
            )
            command_access = None
            if grant:
                from infrastructure.object_storage.client import minio_client

                if sandbox_config is None or (sandbox_config.level == SandboxLevel.KUBERNETES) != (coordinator is not None):
                    raise ValueError("Missing trusted sandbox deployment")
                command_access = shell_session.bind_turn(
                    agent_config, sandbox_config, actor, workspace_run_id, workspace_path, grant,
                    NEXENT_AGENT_CORE, minio_client,
                )
            apply_agent_core_policy(agent_config, NEXENT_AGENT_CORE)
            if used_aliases != aliases:
                raise ValueError("Unused evaluation model binding")
        except SandboxBackendUnavailableError as exc:
            logger.warning("Sandbox preparation denied: %s", exc)
            raise HTTPException(status_code=422, detail={"code": "AGENTOS_RESOURCE_UNSUPPORTED"}) from exc
        except (ValidationError, TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail={"code": "AGENTOS_RESOURCE_UNSUPPORTED"}) from exc

        models = [_materialize_model(binding, actor, payload.resource) for binding in bindings]
        if isinstance(payload, (PreparedAgentRun, PreparedEphemeralRun)):
            header_metadata = payload.mcp_header_metadata if isinstance(payload, PreparedAgentRun) else None
            apply_bound_mcp_headers(
                list(mcp.hosts.values()), header_metadata, passthrough_allowed=header_metadata is not None,
                agent_id=payload.resource.agent_id, run_id=workspace_run_id,
            )
            monitoring_mcp_servers = _build_run_monitoring_catalog(payload, mcp, debug)
        else:
            monitoring_mcp_servers = None
        user_context = None
        if mcp.hosts or payload.tool_caller is not None:
            user_context = payload.tool_caller.model_dump() if payload.tool_caller is not None else {}
            user_context.update(user_id=actor.user_id, tenant_id=actor.tenant_id)
        configuration = get_config_snapshot()
        info = materialize_run(
            **({"command_access": command_access} if command_access else {}),
            sandbox_config=sandbox_config,
            workspace_root=workspace_root,
            mcp_host=list(mcp.hosts.values()) or None,
            mcp_request_timeout_seconds=configuration.get("MCP_REQUEST_TIMEOUT_SECONDS"),
            mcp_tool_timeout_seconds=configuration.get("RUNTIME_MCP_TOOL_TIMEOUT_SECONDS"),
            mcp_close_timeout_seconds=RUNTIME_MCP_CLOSE_TIMEOUT_SECONDS,
            user_context=user_context,
            query=query,
            history=history,
            minio_files=files or None,
            agent_config=agent_config,
            workspace_path=workspace_path,
            workspace_run_id=workspace_run_id,
            capacity_snapshot=agent_config.capacity_snapshot,
            context_budget_snapshot=agent_config.context_budget_snapshot,
            tool_fastpath_enabled=NEXENT_TOOL_FASTPATH_ENABLED,
            tool_fastpath_allowed_tools=list(NEXENT_TOOL_FASTPATH_ALLOWED_TOOLS),
            model_config_list=models,
            language=payload.language,
            conversation_id=None if isinstance(payload, PreparedEphemeralRun) else payload.conversation_id,
            user_id=actor.user_id,
            tenant_id=actor.tenant_id,
            redis_client=None,
            **({"monitoring_mcp_servers": monitoring_mcp_servers} if monitoring_mcp_servers else {}),
        )
        if isinstance(payload, (PreparedAgentRun, PreparedEphemeralRun)):
            info.runtime_metadata = strip_reserved_runtime_metadata_fields(payload.runtime_metadata)
        if isinstance(payload, PreparedAgentRun):
            info.runtime_metadata_version = payload.runtime_metadata_version
            context_config = info.agent_config.context_manager_config
            if context_config is not None and not payload.automation_proposal_only:
                context_config.defer_completed_turn_compaction = True
                if payload.historical_context is not None:
                    context_config.pending_history_summary_message_id = (
                        payload.historical_context.pending_history_summary_message_id
                    )
        if grant:
            from pathlib import Path

            if info._sandbox_commands is not command_access or not command_access.active(info):
                raise PermissionError("Missing verified command workspace")
            path = Path(workspace_path)
            cleanup.callback(shell_session.release_turn, info)
            info.query += shell_files.stage_inputs(
                path, actor, minio_client, *shell_files.plan_inputs(payload, actor, minio_client),
            )
            if coordinator is not None:
                workspace.seal_materials(path)
        if lifecycle is not None:
            info.__dict__["_runtime_run_lifecycle"] = lifecycle
        if probe is not None:
            probe.items_from_config(agent_config)
            info.observer._evaluation_probe = probe
        if info.agent_config.enable_planning:
            from runtime.agentos.planning import PlanningRun
            # Logical planning ownership is independent of the physical sandbox lifecycle.
            scope = ({"tenant_id": str(actor.tenant_id), "user_id": str(actor.user_id),
                      "conversation_id": info.conversation_id, "run_id": workspace_run_id}
                     if info.conversation_id is not None else None)
            plan_redis = runtime_state_service.client if not debug and runtime_state_service.enabled else None
            context = PlanningRun(scope=scope, redis_client=plan_redis,
                                  stop_event=info.stop_event, language=payload.language)
            bound = {tool.name: tool for tool in context.tool_configs()}
            info.agent_config.tools = [bound.get(tool.name, tool) for tool in info.agent_config.tools]
            info.local_tool_context = context
        if isinstance(payload, PreparedAgentRun):
            recheck_prepared_memory(
                payload.resource, info.agent_config, actor, payload.conversation_id, payload.language,
                deadline=memory_deadline(),
            )
        info.context_input = build_authorized_context_input(info, historical_context)
        cleanup.pop_all()
    return info


def prepare_evaluation_run(payload: PreparedEvaluationRun, actor: ServicePrincipal, *, sandbox_run_id=None) -> AgentRunInfo:
    if sandbox_run_id is None:
        return prepare_run_snapshot(payload, actor)
    return prepare_run_snapshot(payload, actor, sandbox_run_id=sandbox_run_id)


def _remove_abandoned_skill_files(preparation: asyncio.Task) -> None:
    if not preparation.cancelled() and preparation.exception() is None:
        discard_prepared_workspace(preparation.result())


async def load_prepared_run(payload, actor, materialize, *, settle_on_cancel=False) -> AgentRunInfo:
    preparation = asyncio.create_task(run_blocking(
        "agentos-materialize-run", materialize, payload, actor,
        lane="control-io", owner="runtime",
    ))
    try:
        return await asyncio.shield(preparation)
    except asyncio.CancelledError:
        if settle_on_cancel or uses_distributed_runtime():
            settled = asyncio.gather(preparation, return_exceptions=True)
            while not settled.done():
                try:
                    await asyncio.shield(settled)
                except asyncio.CancelledError:
                    continue
            _remove_abandoned_skill_files(preparation)
        else:
            preparation.add_done_callback(_remove_abandoned_skill_files)
        raise


def discard_prepared_workspace(info: AgentRunInfo) -> None:
    def finish(_=None):
        if getattr(info, "_retain_workspace", False) is not True:
            if getattr(info, "_sandbox_commands", None) is None:
                _remove_skill_files(info.workspace_path)
            else:
                from runtime.agentos.shell_session import release_turn

                release_turn(info)

    future = info.thread_future
    if future is not None and not future.done():
        future.add_done_callback(finish)
    else:
        finish()


def release_prepared_run(info: AgentRunInfo, conversation_id: int, user_id: str, status: str) -> bool:
    """Return whether the workspace can be released after the worker exits."""
    try:
        unregister_after_worker_exit(agent_run_manager, conversation_id, user_id, status, info)
    finally:
        discard_prepared_workspace(info)
    return getattr(info, "_retain_workspace", False) is not True


async def execute_prepared_evaluation(
    payload: PreparedEvaluationRun, actor: ServicePrincipal, *, run_id: str | None = None,
) -> EvaluationAgentResult:
    execution_id = run_id or uuid4().hex
    root = asyncio.current_task()
    loop = asyncio.get_running_loop()
    ownership = await reserve_agentos_sandbox(
        actor.tenant_id, actor.user_id, f"evaluation:{payload.conversation_id or execution_id}", execution_id, kind="EVALUATION",
        cancel=lambda: loop.call_soon_threadsafe(root.cancel),
    )
    materialize = prepare_evaluation_run
    if ownership is not None or run_id is not None:
        materialize = partial(prepare_evaluation_run, sandbox_run_id=execution_id)
    info = None
    try:
        info = await load_prepared_run(payload, actor, materialize)
        try:
            agent_run_manager.register_agent_run(payload.conversation_id, info, actor.user_id)
        except Exception as exc:
            _remove_skill_files(info.workspace_path)
            if isinstance(exc, AgentRunAlreadyActiveError):
                raise HTTPException(status_code=409, detail={"code": "AGENTOS_RUN_ALREADY_ACTIVE"}) from exc
            raise

        status = "failed"
        try:
            if payload.evolution_scope is None:
                info.observer.capture_tool_results = True
            result = await collect_observer_output(info, agent_run, runtime_thread_manager)
            if payload.evolution_scope is not None:
                result.receipt = info.observer._evaluation_probe.receipt(execution_id, result.events)
            else:
                result.execution_id = execution_id
            status = info.attempt_outcome or "completed"
            return result
        except asyncio.CancelledError:
            status = "stopped"
            raise
        finally:
            release_prepared_run(info, payload.conversation_id, actor.user_id, status)
    finally:
        if ownership is not None:
            await release_agentos_sandbox(ownership, info.thread_future if info is not None else None)
