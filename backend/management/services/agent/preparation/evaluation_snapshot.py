# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Export authorized AgentOS snapshots from the Management compiler."""

from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING
from uuid import uuid4

from contracts.conversation.messages import format_annotations_for_llm
from contracts.agent.requests import AgentRequest, WorkbenchSessionConfig
from agentos.protocol import (
    AgentRunReference, EvaluationAgentRun, PreparedAgentRun, PreparedConversationHistory, PreparedConversationScope, PreparedEphemeralRun,
    PreparedTokenOrigin,
)
from contracts.errors.codes import ErrorCode
from agentos.errors import RuntimeMetadataValidationCode
from contracts.errors.exceptions import (
    AppException,
    ForbiddenError,
    RuntimeMetadataVersionConflict,
    SnapshotCompilationError,
    ValidationError,
)
from agentos.errors import RuntimeMetadataValidationError
from contracts.knowledge.scope import ConversationKnowledgeScopeRequest, ResolvedKnowledgeScope
from agentos.runtime_metadata import strip_reserved_runtime_metadata_fields, validate_runtime_metadata
from web.server.agent_attachments import validate_attachment_references
from tools.snapshot.compiler import compile_snapshot
from web.server.agent_attachment_input import export_conversation_history
from tools.snapshot.models import export_model_binding as _export_model
from tools.automation.prompt_text import render_automation_execution_query
from permission.authorization.agent_debug import require_agent_runnable
from infrastructure.rdb.account_access import get_user_role_by_tenant
from management.db.conversation.repository import get_conversation, get_historical_context
from nexent.core.agents.prompt.context_inputs import prepend_current_time
from management.services.configuration.user.memory import get_memory_switch
from nexent.core.concurrency import run_blocking

if TYPE_CHECKING:
    from management.services.agent.workbench import PreparedWorkbench


def _require_agent_runnable(agent_id: int, tenant_id: str, version_no: int | None, user_id: str) -> None:
    """Deny a native run when the caller holds no grant to the Agent.

    The row is read at the version the run compiles, so the decision covers
    the same Agent that ``create_agent_run_info`` uses.
    """
    from infrastructure.rdb.agent_snapshot_records import search_agent_info_by_agent_id
    from management.services.knowledge_base.scope import resolve_root_version

    agent = search_agent_info_by_agent_id(
        agent_id, tenant_id, resolve_root_version(agent_id, tenant_id, version_no, False),
    )
    require_agent_runnable(
        agent, user_id=user_id, user_role=get_user_role_by_tenant(user_id=user_id, tenant_id=tenant_id),
    )


async def prepare_evaluation_snapshot(
    request: EvaluationAgentRun, user_id: str, tenant_id: str, *, evaluation_prompt: str | None = None,
):
    from management.services.agent.preparation.run import create_agent_run_info

    # An evaluation case is a run of the Agent, so it needs a grant like a chat turn.
    await run_blocking(
        "snapshot-evaluation-grant", _require_agent_runnable,
        request.agent_id, tenant_id, request.version_no, user_id, lane="control-io", owner="management",
    )
    history = AgentRequest(
        agent_id=request.agent_id, query=request.query, history=request.history, is_debug=True,
    ).history
    return await create_agent_run_info(
        agent_id=request.agent_id, minio_files=None, query=request.query, history=history,
        tenant_id=tenant_id, user_id=user_id, allow_memory_search=False, is_debug=True,
        override_version_no=request.version_no, conversation_id=request.conversation_id,
        enable_automation_tool=False,
        **({"evaluation_prompt": evaluation_prompt} if evaluation_prompt is not None else {}),
    )


async def _authorize_prepared_metadata(request: AgentRequest, tenant_id: str) -> None:
    from infrastructure.rdb.agent_snapshot_records import search_agent_info_by_agent_id

    try:
        validate_runtime_metadata(request.metadata)
    except RuntimeMetadataValidationError as exc:
        code = (
            ErrorCode.CHAT_METADATA_TOO_LARGE
            if exc.code == RuntimeMetadataValidationCode.METADATA_TOO_LARGE else ErrorCode.CHAT_METADATA_INVALID
        )
        raise AppException(code, details={"reason": exc.code.value}) from exc
    agent = await run_blocking(
        "prepared-metadata-policy", search_agent_info_by_agent_id,
        request.agent_id, tenant_id, request.version_no, lane="control-io", owner="management",
    )
    if not agent.get("allow_chat_metadata", False):
        raise AppException(ErrorCode.CHAT_METADATA_NOT_ALLOWED)


async def prepare_a2a_snapshot(request: AgentRequest, user_id: str, tenant_id: str) -> PreparedEphemeralRun | None:
    from management.services.agent.preparation.run import create_agent_run_info

    if not request.is_debug or request.conversation_id is not None or not request.version_no or request.version_no < 1:
        raise ValidationError("A2A execution requires an ephemeral request and a published Agent version")

    metadata = request.metadata
    if metadata is not None:
        await _authorize_prepared_metadata(request, tenant_id)

    snapshot = await create_agent_run_info(
        agent_id=request.agent_id, minio_files=request.minio_files,
        query=prepend_current_time(request.query, None, language="zh"), history=request.history,
        tenant_id=tenant_id, user_id=user_id, allow_memory_search=False, is_debug=True,
        override_version_no=request.version_no, enable_automation_tool=False,
    )
    if snapshot is None:
        return None
    return PreparedEphemeralRun(
        **snapshot.model_dump(exclude={"conversation_id"}), run_id=uuid4().hex,
        runtime_metadata=strip_reserved_runtime_metadata_fields(metadata),
    )


@dataclass(frozen=True)
class PreparedDebug:
    payload: PreparedEphemeralRun
    knowledge: ResolvedKnowledgeScope | None = None
    workbench: WorkbenchSessionConfig | None = None


async def _prepare_workbench_debug_snapshot(request, user_id, tenant_id, *, language, timezone):
    from infrastructure.rdb.agent_snapshot_records import search_agent_info_by_agent_id
    from management.services.agent.preparation.run import create_agent_run_info
    from management.services.agent.workbench import (
        PreparedWorkbench,
        resolve_runtime_workbench_plan,
        resolve_workbench_knowledge,
    )
    from permission.authorization.workbench_plan import runtime_skill_snapshot
    from agentos.identity import ServicePrincipal
    from management.services.model.run.controls import preflight_agent_turn_controls, validate_agent_model_selection

    config = request.workbench
    if config is None:
        return None

    await run_blocking(
        "snapshot-debug-model-selection", validate_agent_model_selection, request, tenant_id,
        search_agent_info_by_agent_id, lane="control-io", owner="management",
    )
    config, plan = await run_blocking(
        "snapshot-debug-workbench", resolve_runtime_workbench_plan, config, ServicePrincipal(user_id, tenant_id),
        is_debug=True, lane="control-io", owner="management",
    )
    root = plan.root.identity
    generation = None
    request = request.model_copy(update={
        "agent_id": root.agent_id, "version_no": root.version_no, "workbench": config,
        "model_id": request.model_id,
        "requested_output_tokens": config.requested_output_tokens or request.requested_output_tokens,
        "_runtime_generation_config": generation,
    })
    await run_blocking(
        "snapshot-debug-model-controls", preflight_agent_turn_controls, request, tenant_id,
        search_agent_info_by_agent_id, lane="control-io", owner="management",
    )
    if request.metadata is not None:
        await _authorize_prepared_metadata(request, tenant_id)
    knowledge = None
    tools = None
    compile_options = {}
    if config.knowledge_scope is not None:
        from permission.authorization.knowledge_scope import (
            build_runtime_knowledge_resources,
        )

        knowledge, tools = await run_blocking(
            "snapshot-debug-workbench-knowledge", resolve_workbench_knowledge, config, plan, request, user_id, tenant_id,
            lane="control-io", owner="management",
        )
        compile_options = {
            "runtime_knowledge_tools": tools,
            "runtime_knowledge_context": {"scope": build_runtime_knowledge_resources(knowledge)},
        }
    snapshot = await create_agent_run_info(
        agent_id=root.agent_id, minio_files=request.minio_files,
        query=prepend_current_time(format_annotations_for_llm(request.query, request.annotations), timezone, language=language), history=request.history,
        user_query=request.query,
        tenant_id=tenant_id, user_id=user_id, language=language, allow_memory_search=False, is_debug=True,
        override_version_no=root.version_no, override_model_id=request.model_id,
        tool_params=knowledge.tool_params if knowledge is not None else request.tool_params,
        requested_output_tokens=request.requested_output_tokens,
        model_parameter_preferences=request.model_parameter_preferences or getattr(request, "_runtime_model_parameter_preferences", {}),
        context_policy=request.context_policy, enable_automation_tool=False,
        enable_planning=bool(request.enable_plan), export_debug_planning=bool(request.enable_plan),
        runtime_skill_snapshot=runtime_skill_snapshot(plan),
        runtime_generation_config=generation,
        runtime_sub_agent_mounts=[asdict(child) for child in plan.child_mounts],
        prepared_workbench=PreparedWorkbench(config, plan, 0, 0, knowledge, tools),
        **compile_options,
    )
    if snapshot is None:
        return None
    return PreparedDebug(PreparedEphemeralRun(
        **snapshot.model_dump(exclude={"conversation_id"}), run_id=uuid4().hex,
        runtime_metadata=strip_reserved_runtime_metadata_fields(request.metadata), debug=True,
    ), knowledge=knowledge, workbench=config)


async def prepare_debug_snapshot(
    request: AgentRequest, user_id: str, tenant_id: str, *, language: str, timezone: str | None,
) -> PreparedDebug | None:
    if request.entrypoint == "workbench":
        return await _prepare_workbench_debug_snapshot(
            request, user_id, tenant_id, language=language, timezone=timezone,
        )

    from permission.authorization.agent_debug import authorize_debug_version
    from management.services.agent.preparation.run import create_agent_run_info
    from management.services.model.run.controls import preflight_turn_controls

    if request.entrypoint or request.workbench is not None or not request.agent_id:
        return None
    version = request.version_no if request.version_no is not None else 0
    agent = await run_blocking(
        "snapshot-debug-authorization", authorize_debug_version, request.agent_id, version, user_id, tenant_id,
        lane="control-io", owner="management",
    )
    if request.metadata is not None:
        await _authorize_prepared_metadata(request.model_copy(update={"version_no": version}), tenant_id)
    await run_blocking(
        "snapshot-debug-model-controls", preflight_turn_controls, request, tenant_id, agent,
        lane="control-io", owner="management",
    )
    knowledge = None
    compile_options = {}
    if request.knowledge_scope is not None:
        from permission.authorization.knowledge_scope import (
            build_runtime_knowledge_resources,
        )

        scope = await run_blocking(
            "snapshot-debug-knowledge", prepare_native_knowledge,
            request.model_copy(update={"version_no": version}), None, user_id, tenant_id,
            lane="control-io", owner="management",
        )
        knowledge = scope.resolution
        compile_options = {
            "authorized_knowledge_tools": scope.authorized_tools,
            "runtime_knowledge_context": {"scope": build_runtime_knowledge_resources(knowledge)},
        }
    snapshot = await create_agent_run_info(
        agent_id=request.agent_id, minio_files=request.minio_files,
        query=prepend_current_time(format_annotations_for_llm(request.query, request.annotations), timezone, language=language), history=request.history,
        user_query=request.query,
        tenant_id=tenant_id, user_id=user_id, language=language, allow_memory_search=False, is_debug=True,
        override_version_no=version, override_model_id=request.model_id,
        tool_params=knowledge.tool_params if knowledge is not None else request.tool_params,
        requested_output_tokens=request.requested_output_tokens, context_policy=request.context_policy,
        enable_automation_tool=False, enable_planning=bool(request.enable_plan),
        export_debug_planning=bool(request.enable_plan),
        model_parameter_preferences=request.model_parameter_preferences,
        **compile_options,
    )
    if snapshot is None:
        return None
    payload = PreparedEphemeralRun(
        **snapshot.model_dump(exclude={"conversation_id"}), run_id=uuid4().hex,
        runtime_metadata=strip_reserved_runtime_metadata_fields(request.metadata),
        debug=True, native_knowledge=True if knowledge is not None else None,
    )
    return PreparedDebug(payload, knowledge)


def _prepare_conversation_history(history, user_id, tenant_id) -> PreparedConversationHistory:
    return export_conversation_history(history, user_id, tenant_id, validate_attachments=validate_attachment_references)


@dataclass(frozen=True)
class PreparedNativeKnowledge:
    resolution: ResolvedKnowledgeScope
    root_version: int
    authorized_tools: dict


def prepare_native_knowledge(
    request: AgentRequest, conversation: dict | None, user_id: str, tenant_id: str,
) -> PreparedNativeKnowledge | None:
    from management.services.knowledge_base.scope import (
        resolve_knowledge_scope,
        resolve_root_version,
        snapshot_runtime_knowledge_tree,
    )

    stored = conversation.get("knowledge_scope") if conversation is not None else None
    selection = request.knowledge_scope
    if selection is None and isinstance(stored, dict):
        selection = ConversationKnowledgeScopeRequest.model_validate(stored)
    if selection is None or request.agent_id is None:
        return None

    debug = bool(request.is_debug)
    version = resolve_root_version(request.agent_id, tenant_id, request.version_no, is_debug=debug)
    tree = snapshot_runtime_knowledge_tree(request.agent_id, tenant_id, version)
    resolved = resolve_knowledge_scope(
        selection, request.agent_id, tenant_id, user_id, version, debug, request.tool_params,
        runtime_agent_tree=tree,
    )
    if conversation is not None and request.knowledge_scope is not None:
        denied = sorted({warning["source"] for warning in resolved.warnings
                         if warning["code"] == "KNOWLEDGE_SCOPE_ITEM_UNAVAILABLE"})
        if denied:
            raise ValidationError(f"Some selected knowledge bases are unavailable or inaccessible: {', '.join(denied)}.")
    authorized = {
        (node["agent_id"], node["version_no"]): resolved.managed_tool_overrides.get(node["agent_name"], {})
        for node in tree
    }
    return PreparedNativeKnowledge(resolved, version, authorized)


async def prepare_conversation_snapshot(
    request: AgentRequest, reference: AgentRunReference, user_id: str, tenant_id: str, *,
    language: str = "zh", timezone: str | None = None, current_user_message_id: int | None = None,
    before_message_index: int | None = None, new_conversation: bool = False,
    metadata_from_northbound: bool = False, workbench: "PreparedWorkbench | None" = None,
    native_knowledge: PreparedNativeKnowledge | None = None, owned_conversation: dict | None = None,
    preserve_shared_reasoning: bool = False, northbound_run: bool = False,
    automation_confirmation: bool = False, automation_execution: bool = False,
    token_origin: PreparedTokenOrigin | None = None,
) -> PreparedAgentRun | None:
    """Compile a conversation bound to an owned row or an internal reserved sequence value."""
    from infrastructure.rdb.agent_snapshot_records import search_agent_info_by_agent_id
    from management.services.agent.preparation.run import create_agent_run_info
    from management.services.model.run.controls import (
        preflight_agent_turn_controls,
        validate_agent_model_selection,
    )

    if request.conversation_id != reference.conversation_id:
        raise ForbiddenError("Conversation does not match the admitted run")
    conversation = owned_conversation if owned_conversation is not None else {}
    if not new_conversation and owned_conversation is None:
        conversation = await run_blocking(
            "snapshot-conversation-scope", get_conversation, reference.conversation_id,
            user_id=user_id, tenant_id=tenant_id, lane="control-io", owner="management",
        )
        if conversation is None:
            raise ForbiddenError("Conversation is not accessible to the current identity")
    if request.is_debug or (workbench is None and (
        request.agent_id is None or request.entrypoint == "workbench" or conversation.get("workbench_config") is not None
    )):
        return None
    if workbench is None:
        # Workbench runs are authorized while their Agent mounts are resolved.
        await run_blocking(
            "snapshot-conversation-grant", _require_agent_runnable,
            request.agent_id, tenant_id, request.version_no, user_id, lane="control-io", owner="management",
        )
    if workbench is None and native_knowledge is None and (
        request.knowledge_scope is not None or isinstance(conversation.get("knowledge_scope"), dict)
    ):
        native_knowledge = await run_blocking(
            "snapshot-conversation-knowledge", prepare_native_knowledge,
            request, None if new_conversation else conversation, user_id, tenant_id, lane="control-io", owner="management",
        )
    from plugins.memory.io import memory_deadline, optional_memory_io

    automation_proposal_only = not automation_execution and (
        request.entrypoint == "automation" or automation_confirmation
    )
    memory_query_deadline = memory_deadline()
    memory_enabled = not automation_proposal_only and bool(await optional_memory_io(
        "snapshot-memory-policy", get_memory_switch, user_id, deadline=memory_query_deadline,
    ))
    compile_options = {}
    metadata_policy_version = request.version_no or 0
    if workbench is not None:
        from permission.authorization.workbench_plan import runtime_skill_snapshot

        root = workbench.plan.root.identity
        config = workbench.config
        generation = None
        request = request.model_copy(update={
            "agent_id": root.agent_id, "version_no": root.version_no, "workbench": config,
            "model_id": request.model_id,
            "requested_output_tokens": config.requested_output_tokens or request.requested_output_tokens,
            "knowledge_scope": config.knowledge_scope,
            "_runtime_generation_config": generation,
        })
        compile_options = {
            "runtime_sub_agent_mounts": [asdict(child) for child in workbench.plan.child_mounts],
            "runtime_skill_snapshot": runtime_skill_snapshot(workbench.plan),
            "runtime_generation_config": generation,
            "prepared_workbench": workbench,
        }
        if workbench.knowledge is not None:
            from permission.authorization.knowledge_scope import (
                build_runtime_knowledge_resources,
            )

            request = request.model_copy(update={"tool_params": workbench.knowledge.tool_params})
            compile_options.update(
                runtime_knowledge_tools=workbench.knowledge_tools,
                runtime_knowledge_context={"scope": build_runtime_knowledge_resources(workbench.knowledge)},
            )
    if native_knowledge is not None:
        from permission.authorization.knowledge_scope import (
            build_runtime_knowledge_resources,
        )

        resolved = native_knowledge.resolution
        request = request.model_copy(update={"tool_params": resolved.tool_params, "version_no": native_knowledge.root_version})
        compile_options.update(
            authorized_knowledge_tools=native_knowledge.authorized_tools,
            runtime_knowledge_context={"scope": build_runtime_knowledge_resources(resolved)},
        )
    from nexent.core.model_service.profiles.protocol_parameters import (
        without_outlet_token_limits,
    )

    saved_preferences = conversation.get("model_parameter_preferences") or {}
    saved_preferences = {key: without_outlet_token_limits(value) if isinstance(value, dict) else value
                         for key, value in saved_preferences.items()}
    if request.model_id is None and conversation.get("selected_model_id") is not None:
        request = request.model_copy(update={"model_id": conversation["selected_model_id"]})
    request.__dict__["_runtime_model_parameter_preferences"] = saved_preferences
    validate_agent_model_selection(request, tenant_id, search_agent_info_by_agent_id)
    preflight_agent_turn_controls(request, tenant_id, search_agent_info_by_agent_id)
    if request.metadata is not None and workbench is None and not metadata_from_northbound:
        # Native requests check the specified version or the draft policy before compilation.
        await _authorize_prepared_metadata(request.model_copy(update={"version_no": metadata_policy_version}), tenant_id)
    historical_context = None
    if current_user_message_id is not None or before_message_index is not None:
        boundary = {"before_message_index": before_message_index} if before_message_index is not None else {}
        history = await run_blocking(
            "snapshot-conversation-history", get_historical_context,
            reference.conversation_id, current_user_message_id, user_id, tenant_id,
            lane="control-io", owner="management", **boundary,
        )
        if history is None:
            raise ForbiddenError("Conversation history boundary is not accessible")
        historical_context = _prepare_conversation_history(history, user_id, tenant_id)
    metadata = strip_reserved_runtime_metadata_fields(conversation.get("runtime_metadata"))
    metadata_version = conversation.get("runtime_metadata_version") or 0
    if request.metadata is not None:
        if not new_conversation and request.expected_metadata_version not in (None, metadata_version):
            raise RuntimeMetadataVersionConflict(metadata_version)
        if workbench is not None:
            await _authorize_prepared_metadata(request, tenant_id)
        metadata = strip_reserved_runtime_metadata_fields(request.metadata)
        metadata_version += 1
    scope = PreparedConversationScope(
        token_origin=token_origin,
        **reference.model_dump(),
        memory_enabled=True if memory_enabled else None,
        automation_proposal_only=True if automation_proposal_only else None,
        historical_context=historical_context,
        workbench_config_version=workbench.version if workbench is not None else None,
        native_knowledge=True if native_knowledge is not None else None,
        runtime_metadata=metadata,
        runtime_metadata_version=metadata_version,
    )
    query = format_annotations_for_llm(request.query, request.annotations)
    if automation_execution:
        query = render_automation_execution_query(query)
    snapshot = await create_agent_run_info(
        agent_id=request.agent_id, minio_files=request.minio_files,
        query=prepend_current_time(query, timezone, language=language), history=request.history,
        user_query=request.query,
        tenant_id=tenant_id, user_id=user_id, language=language, allow_memory_search=memory_enabled,
        override_version_no=request.version_no, override_model_id=request.model_id,
        model_parameter_preferences=request.model_parameter_preferences or getattr(request, "_runtime_model_parameter_preferences", {}),
        requested_output_tokens=request.requested_output_tokens, tool_params=request.tool_params,
        conversation_id=reference.conversation_id, context_policy=request.context_policy,
        enable_automation_tool=request.enable_automation_tool and not automation_execution,
        enable_planning=bool(request.enable_plan),
        prepared_conversation=scope, northbound_run=northbound_run,
        memory_query_deadline=memory_query_deadline, **compile_options,
    )
    if snapshot is not None and metadata_from_northbound and request.metadata is not None:
        from web.server.mcp_snapshot_headers import prepare_bound_mcp_header_metadata

        transport = await run_blocking(
            "snapshot-northbound-mcp-headers", prepare_bound_mcp_header_metadata, request.metadata,
            snapshot.resource, tenant_id, lane="control-io", owner="management",
        )
        if transport is not None:
            snapshot = snapshot.model_copy(update={"mcp_header_metadata": transport})
    if snapshot is not None:
        from contracts.constants.environment import LOCAL_MCP_SERVER, OPS_MONITORING_ENABLED
        from tools.snapshot.mcp import get_tenant_local_mcp_server
        from management.services.agent.preparation.monitoring_catalog import prepare_tenant_monitoring_catalog

        if OPS_MONITORING_ENABLED:
            local_server_url = get_tenant_local_mcp_server(tenant_id) if LOCAL_MCP_SERVER else None
            catalog = await run_blocking(
                "snapshot-monitoring-catalog", prepare_tenant_monitoring_catalog,
                tenant_id, local_server_url, lane="control-io", owner="management",
            )
            if catalog is not None:
                snapshot = snapshot.model_copy(update={"monitoring_mcp_servers": catalog})
    return snapshot
