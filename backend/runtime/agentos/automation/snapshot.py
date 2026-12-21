# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Compile an admitted manual automation's persisted source inside Runtime."""

from dataclasses import dataclass

from contracts.agent.requests import ToolParamsRequest, WorkbenchSessionConfig
from agentos.protocol import (
    PreparedAgentRun,
    PreparedConversationScope,
    RunHistoryMessage,
    RunInput,
)
from agentos.ingress.automation import AutomationPreparedSource
from contracts.constants.environment import ENABLE_AGENT_WORKBENCH
from contracts.errors.exceptions import WorkbenchError
from contracts.knowledge.scope import ConversationKnowledgeScopeRequest
from agentos.runtime_metadata import strip_reserved_runtime_metadata_fields
from pydantic import ValidationError
from runtime.agentos.prepared.persisted_agent import (
    compile_native_conversation_snapshot,
    compile_workbench_snapshot,
)

from nexent.core.agents.prompt.context_inputs import prepend_current_time
from runtime.agentos.prepared.knowledge_tree import resolve_root_version
from web.server.agent_attachment_input import export_conversation_history
from agentos.identity import ServicePrincipal
from tools.automation.prompt_text import render_automation_execution_query
from runtime.execution.monitoring_catalog import prepare_runtime_monitoring_catalog
from infrastructure.rdb.automation_messages import read_manual_automation_turn
from infrastructure.rdb.workbench_mounts import workbench_execution_config
from infrastructure.workbench_credentials import conversation_mount_scope, open_workbench_config


@dataclass(frozen=True)
class CompiledAutomationTurn:
    snapshot: PreparedAgentRun
    assistant_message_index: int


def compile_manual_automation_turn(
    task_id: int, run_id: int, source: AutomationPreparedSource, actor: ServicePrincipal,
) -> CompiledAutomationTurn | None:
    saved = read_manual_automation_turn(task_id, run_id, source, actor.user_id, actor.tenant_id)
    if saved is None:
        return None
    task, run, conversation = saved.task, saved.run, saved.conversation
    history = export_conversation_history(saved.history, actor.user_id, actor.tenant_id)
    scope = PreparedConversationScope(
        run_id=run["runtime_run_id"], conversation_id=run["conversation_id"],
        historical_context=history, runtime_metadata=strip_reserved_runtime_metadata_fields(
            conversation.get("runtime_metadata"),
        ),
        runtime_metadata_version=conversation.get("runtime_metadata_version") or 0,
    )
    prompt = run["generated_prompt"]
    turn_messages = []
    for turn in history.conversation_turns:
        turn_messages.extend([
            RunHistoryMessage(role="user", content=turn.user_message, attachment_refs=turn.attachment_refs),
            RunHistoryMessage(role="assistant", content=turn.assistant_final_answer),
        ])
    run_input = RunInput(
        query=render_automation_execution_query(prompt), user_query=prompt, history=turn_messages,
    )
    stored = task.get("runtime_snapshot") or {}
    options = {
        "model_id": source.model_id,
        "tool_params": ToolParamsRequest.model_validate(stored["tool_params"]) if stored.get("tool_params") else None,
        "model_parameter_preferences": conversation.get("model_parameter_preferences"),
    }
    workbench = workbench_execution_config(
        stored, conversation.get("workbench_config"), conversation.get("workbench_config_version"),
    )
    if workbench is not None:
        if not ENABLE_AGENT_WORKBENCH:
            raise WorkbenchError("WORKBENCH_DISABLED", status_code=404)
        version = workbench["version"]
        if type(version) is not int or version < 1 or conversation.get("workbench_config") is None:
            raise WorkbenchError("WORKBENCH_CONFIG_UNAVAILABLE")
        try:
            config = WorkbenchSessionConfig.model_validate(
                open_workbench_config(workbench["config"], conversation_mount_scope(actor.user_id, scope.conversation_id)),
            )
        except (ValidationError, KeyError, ValueError) as exc:
            raise WorkbenchError("WORKBENCH_CONFIG_INVALID") from exc
        snapshot = compile_workbench_snapshot(
            config, scope.model_copy(update={"workbench_config_version": version}), run_input, actor, **options,
        )
    else:
        selection = conversation.get("knowledge_scope")
        version = resolve_root_version(task["agent_id"], actor.tenant_id, task["agent_version_no"], is_debug=False)
        snapshot = compile_native_conversation_snapshot(
            task["agent_id"], version, scope, run_input, actor,
            selection=ConversationKnowledgeScopeRequest.model_validate(selection) if selection is not None else None,
            **options,
        )
    catalog = prepare_runtime_monitoring_catalog(actor.tenant_id)
    if catalog is not None:
        snapshot = snapshot.model_copy(update={"monitoring_mcp_servers": catalog})
    return CompiledAutomationTurn(snapshot, saved.history["current_user_message_index"] + 1)
