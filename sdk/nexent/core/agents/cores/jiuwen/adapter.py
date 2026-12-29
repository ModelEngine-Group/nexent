# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Compile Nexent resources into a native Jiuwen agent and run its Runner."""

import asyncio
import inspect
import json
import logging
import time
import uuid
from contextlib import aclosing, contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import replace
from functools import partial
from importlib import import_module
from pathlib import Path
from threading import Lock
from types import SimpleNamespace

from nexent.core.agents.context.models import ContextItem, ContextItemType
from nexent.core.agents.context.rendering import ContextItemRenderer
from nexent.core.agents.contracts.adapter import AgentCoreAdapter, UnsupportedAgentCoreConfig
from nexent.core.agents.contracts.clarification import render_question_text
from nexent.core.agents.contracts.identity import root_clarification_allowed
from nexent.core.agents.cores.jiuwen.clarification import ClarificationRequested, JiuwenClarification
from nexent.core.agents.cores.jiuwen.delegation import DelegationPolicy
from nexent.core.agents.cores.jiuwen.errors import failure_error, public_error
from nexent.core.agents.cores.jiuwen.events import JiuwenEventAdapter
from nexent.core.agents.cores.jiuwen.parallel import (
    FILE_TOOL_CLASSES,
    child_parallel_mode,
    file_accesses,
    is_parallel_child,
    is_read_only_tool,
    workspace_access,
)
from nexent.core.agents.cores.jiuwen.tool_tracing import record_tool_result, tool_execution_trace
from nexent.core.agents.resources.monitoring import _is_retriever_tool, _wrap_tool_with_monitoring
from nexent.core.agents.resources.provider import AgentResources, SandboxExecutionFacts
from nexent.core.agents.resources.tool_tracing import tool_result_state
from nexent.core.agents.tool_descriptions import select_tool_description
from nexent.core.agents.sandbox.config import SandboxLevel
from nexent.core.agents.sandbox_callbacks import SandboxCallbackPublicError
from nexent.core.concurrency import ManagedTaskSpec, RunCancellationScope
from nexent.core.prompts import load_prompt, render_prompt_text
from nexent.core.concurrency.cancellation import RunTerminated
from nexent.core.tools.create_scheduled_task_tool import CreateScheduledTaskProposalTool
from nexent.core.tools.prompt_registry import PromptToolPolicySnapshot, filter_effective_prompt_tools
from nexent.core.utils.observer import ProcessType
from nexent.monitor import get_monitoring_manager
from nexent.monitor.phase_capture import trace_phase


logger = logging.getLogger(__name__)
_PARALLEL_PYTHON_CHILD_LIMIT = 4


def _prepend_context_messages(messages, prefix):
    """Replay authorized context without mixing dictionaries and native messages."""
    from openjiuwen.core.foundation.llm.schema.message import AssistantMessage, BaseMessage, ToolMessage, UserMessage

    def native(message):
        if not isinstance(message, dict):
            return message
        message_type = {"assistant": AssistantMessage, "tool": ToolMessage}.get(message["role"], BaseMessage)
        return message_type.model_validate(dict(message))

    current = [UserMessage(content=messages)] if isinstance(messages, str) else [native(item) for item in messages]
    # Keep the harness system prompt first, then previous turns, then this run.
    boundary = 0
    while boundary < len(current) and current[boundary].role in {"system", "developer"}:
        boundary += 1
    return [*current[:boundary], *(native(item) for item in prefix), *current[boundary:]]


def _tool_schema(inputs):
    """Convert existing tool parameter declarations into JSON Schema."""
    if isinstance(inputs, str):
        inputs = json.loads(inputs)
    inputs = inputs or {}
    if inputs.get("type") == "object" and "properties" in inputs:
        return inputs
    properties, required = {}, []
    for name, specification in inputs.items():
        value = dict(specification)
        nullable = value.pop("nullable", False)
        value.pop("description_zh", None)
        if value.get("type") == "any":
            value.pop("type")
        if value.get("type") == "array":
            value.setdefault("items", {})
        if not nullable and "default" not in value:
            required.append(name)
        properties[name] = value
    return {"type": "object", "properties": properties, "required": required}


class JiuwenAdapter(AgentCoreAdapter):
    core_name = "jiuwen"

    def __init__(self, run_info):
        super().__init__(run_info)
        self.local_tool_context = getattr(run_info, "local_tool_context", None)
        self.native_agent = None
        self.resources = None
        self.mcp = None
        self.context_bridge = None
        self.owner_id = f"nexent_{uuid.uuid4().hex}"
        self.session_id = f"{self.owner_id}_session"
        self.events = JiuwenEventAdapter(
            getattr(run_info, "observer", None),
            getattr(getattr(run_info, "agent_config", None), "name", "jiuwen"), self.owner_id,
            capacity_provider=lambda: self.context_bridge.capacity_metadata() if self.context_bridge else None)
        self.artifact_output = getattr(run_info.agent_config, "response_mode", "chat") == "artifact"
        self.events.artifact_output = self.artifact_output
        self._active_resource = ContextVar("jiuwen_resource", default=None)
        self._sandbox_execution = SandboxExecutionFacts(self._execution_call_id)
        self._skill_result_name = None
        self._tool_result_rail_enabled = False
        self._pending_tool_results = {}
        self._child_context = ContextVar("jiuwen_child_context", default=(None, None))
        self._run_completed = False
        self.tool_configs = []
        self.visible_tool_names = set()
        self.business_tools = {}
        self.prefix_messages = []
        self._closed = False
        self._sandbox_lock = Lock()
        self._sandbox_session = None
        self._tool_executions = []
        self.text_protocol = False
        self._nl2agent_native = False
        self._nl2agent_creator = False
        self._prompt_retrieval = False
        self._prompt_file_links = False
        self._parallel_children = {}
        self._parallel_skill_name = None
        self._parallel_prompt_tools: set[str] = set()
        self._shared_workspace_executions = set()
        self._interrupted_workspace_executions = set()
        self._native_call_names = {}
        self._python_child_slots = asyncio.BoundedSemaphore(_PARALLEL_PYTHON_CHILD_LIMIT)
        config = getattr(run_info, "agent_config", None)
        from nexent.core.agent_names import resolve_external_agent_configs

        reserved_names = [
            *(tool.name or tool.class_name for tool in getattr(config, "tools", ()) or ()),
            *(child.invocation_name or child.name for child in getattr(config, "worker_agents", ()) or ()),
            "nexent_execute_python", "nexent_execute_block",
        ]
        self.external_agents = resolve_external_agent_configs(
            getattr(config, "external_a2a_agents", None) or [], reserved_names,
        )
        self.delegation = DelegationPolicy(getattr(run_info, "query", ""), [
            *(getattr(config, "worker_agents", None) or []),
            *self.external_agents,
        ])
        occupied = {*reserved_names, *(child.invocation_name for child in self.external_agents)}
        self.clarification = JiuwenClarification(
            occupied, host_actions=self.local_tool_context,
            workbench=getattr(config, "origin", None) == "SYSTEM" and config.name == "workbench_main",
        ) if (
            root_clarification_allowed(run_info) and getattr(config, "response_mode", "chat") == "chat"
            and getattr(getattr(run_info, "observer", None), "enable_nl2a_wrapper", False) is not True
        ) else None

    @classmethod
    def warmup(cls) -> None:
        import_module("nexent.core.agents.cores.jiuwen.native_dependencies")

    @classmethod
    def capabilities(cls):
        return frozenset({"tools", "mcp", "skills", "streaming", "history", "cancellation", "workers", "a2a",
                          "human_interaction", "planning"})

    def validate(self):
        config = self.run_info.agent_config
        if self.delegation.pending and not self.delegation.names:
            raise UnsupportedAgentCoreConfig("Explicit delegation requires an authorized collaborator")
        unsupported = []
        if getattr(config, "enable_planning", False) and self.local_tool_context is None:
            unsupported.append("planning requires host-bound local tools")
        if getattr(config, "enable_planning", False) and self.clarification is None:
            unsupported.append("planning requires the root interactive chat agent")
        if config.verification_config.enabled or (
            config.verification_config.guardrail_config and config.verification_config.guardrail_config.enabled
        ):
            unsupported.append("verification_config")
        if config.enable_protocol_repair_retry or (
            config.output_protocol != "code_action" and not self.artifact_output
        ):
            unsupported.append("smolagents output protocol")
        if self.artifact_output and (config.tools or config.worker_agents or self.external_agents):
            unsupported.append("artifact output cannot execute tools or collaborators")
        if config.provide_run_summary:
            unsupported.append("provide_run_summary")
        if config.model_name and any(model.cite_name == config.model_name and model.prompt_cache
                                     for model in self.run_info.model_config_list):
            unsupported.append("provider prompt_cache policy")
        if unsupported:
            raise UnsupportedAgentCoreConfig("Jiuwen does not yet support: " + ", ".join(unsupported))
        self.model_config = next(
            (model for model in self.run_info.model_config_list if model.cite_name == config.model_name), None,
        )
        if self.model_config is None:
            raise ValueError(f"Model alias not found: {config.model_name}")
        profile = self.model_config.resolved_profile
        from nexent.core.model_service.profiles.resolved_profile import ResolvedModelProfile

        if not isinstance(profile, ResolvedModelProfile):
            raise UnsupportedAgentCoreConfig("Jiuwen requires a trusted resolved model outlet snapshot")
        if profile.outlet_id is None:
            raise UnsupportedAgentCoreConfig("Jiuwen requires a saved model outlet identity")
        if str(self.run_info.tenant_id or "") != profile.identity.tenant_id:
            raise UnsupportedAgentCoreConfig("Jiuwen model outlet tenant mismatch")
        if (self.model_config.model_name != profile.identity.request_model_id
                or self.model_config.url.rstrip("/") != profile.connection.base_url.rstrip("/")):
            raise UnsupportedAgentCoreConfig("Jiuwen model outlet identity mismatch")
        self.text_protocol = not self.artifact_output and profile.capabilities.tools.status != "supported"
        from nexent.core.agents.sandbox.tool_policy import bound_access, commands_enabled

        self.tool_configs = list(config.tools)
        self._parallel_tool_config = next(
            (tool for tool in self.tool_configs if tool.class_name == "ParallelExecutorTool"), None,
        )
        if not commands_enabled(self.run_info):
            self.tool_configs = [tool for tool in self.tool_configs if tool.class_name != "RunSandboxCommandTool"]
        if self.native_parallel:
            self.tool_configs = [
                tool for tool in self.tool_configs if tool.class_name != "ParallelExecutorTool"
            ]
        if self.run_info.parallel_child_mode == "read_only":
            if not is_parallel_child(config, self.run_info.model_config_list):
                raise UnsupportedAgentCoreConfig("Jiuwen parallel child requires a native read-only leaf")
            self.tool_configs = [tool for tool in self.tool_configs if is_read_only_tool(tool)]
        if self.run_info.parallel_child_mode == "sandbox" and child_parallel_mode(config, self.run_info) != "sandbox":
            raise UnsupportedAgentCoreConfig("Jiuwen parallel Python requires a native Docker child with a workspace")
        registry = {tool.name or tool.class_name: tool for tool in self.tool_configs}
        if len(registry) != len(self.tool_configs):
            raise ValueError("Duplicate tool names in agent configuration")
        from nexent.core.agents.cores.jiuwen.protocol import EXECUTION_TOOL, NATIVE_EXECUTION_TOOL

        reserved = {EXECUTION_TOOL, NATIVE_EXECUTION_TOOL, "read_execution_output"}
        if reserved.intersection(registry):
            raise UnsupportedAgentCoreConfig("Reserved Jiuwen execution tool name")
        self.visible_tool_names = set(registry)
        if config.prompt_tool_policy_snapshot is not None:
            policy = PromptToolPolicySnapshot.from_mapping(config.prompt_tool_policy_snapshot)
            effective = filter_effective_prompt_tools(
                registry, enabled=set(policy.enabled), allowed=set(policy.allowed),
                system_default_hidden=set(policy.system_default_hidden), policy_version=policy.policy_version,
                tool_schema_version=policy.tool_schema_version,
            )
            self.tool_configs = list(effective.execution_tools.values())
            self.visible_tool_names = set(effective.tools)
        if bound_access(self.run_info) is not None:
            if self.text_protocol or "run_sandbox_command" not in self.visible_tool_names:
                raise UnsupportedAgentCoreConfig("Shell sessions require a native tool-capable model")
            self.visible_tool_names.discard("upload_to_s3")
        collaborator_names = [child.invocation_name or child.name for child in config.worker_agents]
        collaborator_names.extend(child.invocation_name for child in self.external_agents)
        all_names = [*registry, *collaborator_names]
        if len(all_names) != len(set(all_names)) or reserved.intersection(collaborator_names):
            raise UnsupportedAgentCoreConfig("Duplicate or reserved collaboration tool name")
        self.visible_tool_names.update(collaborator_names)
        if any(tool.source == "mcp" for tool in self.tool_configs) and not self.run_info.mcp_host:
            raise ValueError("Authorized MCP tools require resolved MCP hosts")

    @property
    def native_parallel(self):
        return not self.text_protocol and self.run_info.agent_config.response_mode == "chat"

    def _execution_call_id(self):
        active = self._active_resource.get()
        return (active[1] or active[0]) if active else None

    @contextmanager
    def _observe_tool(self, name, arguments, *, provider_call_id=None):
        from nexent.core.agents.cores.jiuwen.collaboration import native_tool_call_id

        if (self._local_tool_terminal() is not None
                or getattr(self.run_info.observer, "boundary_reached", False) is True):
            raise asyncio.CancelledError()
        if provider_call_id is None:
            provider_call_id = native_tool_call_id(self.session_id, name)
        call_id = uuid.uuid4().hex
        parent = self._active_resource.get()
        if name == "run_sandbox_command":
            arguments = {k: v for k, v in arguments.items() if k in {"command", "args", "mode"}}
        elif (getattr(self.run_info, "_sandbox_commands", None) is not None and isinstance(arguments.get("code"), str)
              and "run_sandbox_command" in arguments["code"]):
            arguments = {"code": "[sandbox command]"}
        provider_id = self.events.tool_call(name, arguments, call_id, parent_call_id=parent[0] if parent else None,
                                            provider_call_id=provider_call_id)
        source = self._resource_source(name)
        parent_call_id = parent[0] if parent else None
        token = self._active_resource.set((call_id, provider_id, name, source, parent_call_id))
        try:
            with self.run_info.observer.tool_call_context(call_id), tool_execution_trace(
                get_monitoring_manager, name, self.run_info.agent_config.name, {
                "nexent.runtime.turn_id": self.events.turn_id,
                "nexent.model.request_id": self.events.model_request_id,
                "nexent.runtime.step_number": self.events.step_number,
                "nexent.tool.local_call_id": call_id,
                "nexent.tool.provider_call_id": provider_id,
                "nexent.tool.parent_call_id": parent[0] if parent else None,
                "nexent.tool.source": source,
            }, tool_input=arguments, tool=self.business_tools.get(name), observer=self.run_info.observer):
                try:
                    yield
                except BaseException as error:
                    diagnostic = self._resource_failure(error, source, name)
                    public_output = error.public_message if isinstance(error, SandboxCallbackPublicError) else None
                    if diagnostic is None:
                        result = "Cancelled"
                    elif public_output:
                        result = public_output
                    else:
                        result = public_error(diagnostic, self.run_info.observer.lang).safe_message
                    if diagnostic is None or not self._defer_tool_result(
                        self._active_resource.get(), result, diagnostic,
                    ):
                        self._publish_tool_result(self._active_resource.get(), result, diagnostic)
                    raise
        finally:
            self._active_resource.reset(token)

    def _defer_tool_result(self, resource, result, diagnostic):
        _, provider_id, name, _, parent_call_id = resource
        if not self._tool_result_rail_enabled or not provider_id or parent_call_id is not None:
            return False
        if diagnostic is None and name != self._skill_result_name:
            return False
        self._pending_tool_results[provider_id, name] = resource, result, diagnostic
        return True

    def _complete_native_tool_result(self, provider_id, name, message):
        pending = self._pending_tool_results.pop((provider_id, name), None)
        if pending is None:
            return
        resource, result, diagnostic = pending
        if message is not None:
            if diagnostic is None:
                content = message.content
                result = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, default=str)
            else:
                # Use the same caller-visible failure that the conversation records.
                message.content = result
        self._publish_tool_result(resource, result, diagnostic)

    def _publish_tool_result(self, resource, result, diagnostic):
        call_id, provider_id, name, _, parent_call_id = resource
        self.events.tool_result(
            call_id, provider_id, result, is_error=diagnostic is not None,
            error=diagnostic, parent_call_id=parent_call_id,
        )
        if self.context_bridge is not None:
            if (provider_id and parent_call_id is None and diagnostic is None
                    and isinstance(result, str) and len(result) > 2400
                    and "read_execution_output" in self.business_tools):
                key = self.execution_history.register(self.owner_id, {"OUTPUT": result})
                self.context_bridge.recoverable_tool_results[provider_id] = key
                self.events.output(ProcessType.EXECUTION_RESULT, json.dumps({"execution_key": key}),
                                   tool_call_id=call_id)
            self.context_bridge.completed_tool(
                name, result, call_id, provider_call_id=provider_id, parent_call_id=parent_call_id,
            )

    def _resource_source(self, name):
        if any((tool.name or tool.class_name) == name and tool.source == "mcp" for tool in self.tool_configs):
            return "mcp"
        if any((child.invocation_name or child.name) == name for child in self.run_info.agent_config.worker_agents):
            return "subagent"
        if any(child.invocation_name == name for child in self.external_agents):
            return "a2a"
        if name in {"nexent_execute_python", "nexent_execute_block"}:
            return "sandbox"
        return "tool"

    def _resource_failure(self, error, source, name):
        diagnostic = failure_error(
            error, source=source, name=name,
            request_id=self.events.turn_id, lang=getattr(self.run_info.observer, "lang", "en"),
        )
        if diagnostic is not None:
            try:
                error._nexent_resource_error = diagnostic
            except (AttributeError, TypeError):
                pass
            self.events.resource_error = diagnostic
            logger.warning("event=jiuwen_resource_failed source=%s resource=%s category=%s request_id=%s",
                           source, name, diagnostic.category, diagnostic.request_id)
        return diagnostic

    def record_failure(self, error, *, phase="execution", source="agent"):
        diagnostic = failure_error(
            error, request_id=self.events.turn_id,
            lang=getattr(self.run_info.observer, "lang", "en"), source=source, phase=phase,
        )
        if diagnostic is None:
            return
        previous = self.events.last_error
        if previous is not None and phase == "cleanup":
            return
        if diagnostic.category == "JIUWEN_EXECUTION_FAILED":
            if previous is not None and previous.category not in {
                "JIUWEN_EXECUTION_FAILED", "JIUWEN_TERMINAL_MISSING",
            }:
                diagnostic = previous
            elif diagnostic.diagnostic_code is None:
                diagnostic = self.events.resource_error or previous or diagnostic
        self.events.record_error(diagnostic)
        origin = error.__traceback__
        while origin is not None and origin.tb_next is not None:
            origin = origin.tb_next
        location = None
        if origin is not None:
            frame = origin.tb_frame
            location = f"{frame.f_globals.get('__name__')}.{frame.f_code.co_name}:{origin.tb_lineno}"
        logger.error(
            "event=jiuwen_run_failed phase=%s category=%s reason=%s request_id=%s turn_id=%s "
            "step=%s exception_type=%s exception_site=%s",
            phase, diagnostic.category, diagnostic.diagnostic_code or "unclassified", diagnostic.request_id,
            self.events.turn_id, self.events.step_number, type(error).__name__, location,
        )

    def _resource_result(self, result):
        workflow_output = getattr(self.run_info.agent_config, "response_mode", "chat") == "python_workflow"
        active = self._active_resource.get()
        value, is_error = tool_result_state(result, active[3] if active is not None else None)
        if active is not None:
            rendered = result if isinstance(result, str) else json.dumps(value, ensure_ascii=False, default=str)
            record_tool_result(is_error, result, fingerprint_value=value)
            diagnostic = (
                self._resource_failure(RuntimeError("Resource returned failure"), active[3], active[2])
                if is_error else None
            )
            if self._defer_tool_result(active, rendered, diagnostic):
                return
            self._publish_tool_result(active, rendered, diagnostic)
        # Keep legacy side channels for artifacts and existing consumers.
        log_text = str(result)
        if workflow_output:
            if is_error:
                return
            # MCPTool.invoke wraps the compact transport text in one result
            # field. Decode that carrier, never arbitrary nested business JSON.
            if isinstance(value, dict) and set(value) == {"result"} and isinstance(value["result"], str):
                log_text = value["result"]
            elif isinstance(value, dict) and isinstance(value.get("logs"), str):
                log_text = value["logs"]
            elif isinstance(value, dict) and isinstance(value.get("content"), list):
                log_text = "\n".join(
                    part["text"] for part in value["content"]
                    if isinstance(part, dict) and isinstance(part.get("text"), str)
                )
        self.run_info.observer.add_message(self.run_info.agent_config.name, ProcessType.EXECUTION_LOGS, log_text)

    def prepare(self):
        with trace_phase("agent.runtime.prepare"):
            from nexent.core.agents.cores.jiuwen.native_dependencies import (
                AgentCard,
                CollaborationAgent,
                LocalFunction,
                create_collaboration_host,
                create_deep_agent,
            )
            from nexent.core.agents.orchestration.children import child_invocation_factory
            from nexent.core.agents.orchestration.execution import _get_default_agent_thread_manager

            info = self.run_info
            self.manager = info.thread_manager or _get_default_agent_thread_manager()
            self.scope = info.cancellation_scope or RunCancellationScope(info.stop_event)
            if self.scope.cancelled:
                raise RunTerminated()
            self.resources = AgentResources(
                observer=info.observer, model_config_list=info.model_config_list, stop_event=info.stop_event,
                redis_client=info.redis_client, sandbox_config=info.sandbox_config, minio_client=info.minio_client,
                conversation_id=info.conversation_id, user_id=info.user_id, tenant_id=info.tenant_id,
                workspace_path=info.workspace_path, workspace_run_id=info.workspace_run_id, minio_files=info.minio_files,
                cancellation_scope=self.scope, user_context=info.user_context,
                child_invocation_factory=child_invocation_factory(info, parallel_mode=lambda: self._child_context.get()[1]),
                runtime_lifecycle=info.__dict__.get("_runtime_run_lifecycle"),
            )
            self.resources.core_run_info = info
            self._sandbox_session = self.resources._run_sandbox_session(info)
            native_tools, collaborators = [], []
            resource_accesses = {}
            for config in self.tool_configs:
                if config.source == "mcp" or config.class_name == "ParallelExecutorTool":
                    continue
                # The shared execution boundary owns one span for this actual call.
                tool = self._sandbox_execution.bind_runtime_tool(self.resources.create_tool(config), config)
                if _is_retriever_tool(tool):
                    # Retain the distinct retrieval phase, not a second TOOL span.
                    tool = _wrap_tool_with_monitoring(
                        tool, info.agent_config.name, observer=info.observer, retriever_only=True,
                    )
                name = config.name or tool.name
                self.business_tools[name] = tool
                if name in self.visible_tool_names:
                    file_tool = config.source in {"local", "builtin"} and config.class_name in FILE_TOOL_CLASSES
                    skill_script = config.source == "builtin" and config.class_name == "RunSkillScriptTool"
                    if self.native_parallel and file_tool:
                        resource_accesses[name] = partial(file_accesses, config.class_name, tool, resources=self.resources)
                    schema = _tool_schema(tool.inputs)
                    if config.class_name == "RunSandboxCommandTool":
                        schema["additionalProperties"] = False
                    language = getattr(info.observer, "lang", "en")
                    if isinstance(tool, CreateScheduledTaskProposalTool):
                        # Saved descriptions may still carry another Core's execution protocol.
                        description = select_tool_description(tool, language)
                    else:
                        description = (
                            select_tool_description(config, language)
                            or select_tool_description(tool, language)
                        )
                    card = self._tool_card(
                        name=name, description=description,
                        input_params=schema,
                        parallel_safe=self.native_parallel and (file_tool or is_read_only_tool(config)),
                    )
                    handler = self._business_handler(
                        name, tool.forward, workspace_operation=(
                            skill_script or (file_tool and self.native_parallel) or config.class_name == "RunSandboxCommandTool"
                        ),
                    )
                    native_tools.append(LocalFunction(card, handler))
            # The actual backend determines whether a child can join the prepared Docker workspace.
            self.resources.agent = SimpleNamespace(tools=self.business_tools, python_executor=None)
        if info.parallel_child_mode != "read_only":
            self._bind_skill_sandbox()
        for child in info.agent_config.worker_agents:
            tool = self.resources._create_subagent_definition(child, {}, scope_factory=lambda: self._child_context.get()[0])
            self.business_tools[tool.name] = tool
            mode = child_parallel_mode(child, info) if self.native_parallel else None
            if mode is not None:
                self._parallel_children[tool.name] = mode
            if mode == "sandbox":
                resource_accesses[tool.name] = lambda _: (
                    workspace_access(info.workspace_path, write=True, shared_execution=True),
                )
            collaborators.append((tool, mode is not None, self._business_handler(
                tool.name, tool, lane="control-io", collaborator=True, local_child=True,
            )))
        for external in self.external_agents:
            from nexent.core.agents.resources.subagents import SubAgentDefinition

            description = external.description or external.name
            definition = SubAgentDefinition(external.invocation_name, description)
            tool = self.resources._wrap_subagent(definition, external, agent_id=str(external.agent_id))
            self.business_tools[tool.name] = tool
            collaborators.append((tool, self.native_parallel, self._business_handler(
                tool.name, self._remote_handler(tool, external, parallel=self.native_parallel), collaborator=True,
            )))
        if self.clarification is not None:
            # A configured class may expose a different runtime tool name.
            self.clarification = JiuwenClarification(
                set(self.business_tools) | self.visible_tool_names, workbench=self.clarification.workbench,
                host_actions=self.local_tool_context,
            )
        skill_accesses = self._enable_parallel_skill(native_tools)
        self._parallel_prompt_tools = {
            *(entry.card.name for entry in native_tools if entry.card.parallel_safe),
            *(tool.name for tool, parallel_safe, _ in collaborators if parallel_safe),
        }
        if skill_accesses is not None:
            resource_accesses[self._parallel_skill_name] = skill_accesses
        if info.parallel_child_mode == "sandbox":
            self.query = self.resources._prepare_file_workspace(info.query, inherited=True)
        else:
            self.query = self.resources._prepare_file_workspace(info.query)
        prompt = self._compile_context()
        from nexent.core.agents.context.action_history import register_historical_results
        from nexent.core.agents.context.execution_history import ExecutionHistory
        from nexent.core.tools.read_execution_output_tool import ReadExecutionOutputTool
        history = getattr(info.observer, "execution_history", None)
        self.execution_history = history if isinstance(history, ExecutionHistory) else ExecutionHistory()
        self.context_items = register_historical_results(self.context_items, self.execution_history, self.owner_id)
        if self.execution_history.has_conversation_reader or any(
                item.metadata.get("execution_source_refs") for item in self.context_items):
            reader = ReadExecutionOutputTool(self.execution_history, self.owner_id, lambda: None)
            self.business_tools[reader.name] = reader
            self.visible_tool_names.add(reader.name)
            native_tools.append(LocalFunction(
                self._tool_card(name=reader.name, description=reader.description, input_params=_tool_schema(reader.inputs)),
                self._business_handler(reader.name, reader.forward),
            ))
        from nexent.core.agents.cores.jiuwen.tool_results import ToolResultRail

        rails = self._skill_rails()
        rails.append(ToolResultRail(self._complete_native_tool_result))
        self._tool_result_rail_enabled = True
        for tool in self.tool_configs:
            if tool.source == "builtin" and tool.class_name == "RunSkillScriptTool":
                name = tool.name or "run_skill_script"
                if name in self.business_tools:
                    self._skill_result_name = name
                    break
        model = self._create_model()
        from nexent.core.agents.cores.jiuwen.context import JiuwenContextBridge

        self.context_bridge = JiuwenContextBridge(info, self.scope, self.manager, model, self.context_items,
                                                  message_format="openai_chat_completions")
        self.context_bridge.context_manager.config.execution_history = self.execution_history
        model.prepare_messages = self._prepare_model_messages
        model.context_recovery = self.context_bridge
        model.prefix = []
        create_agent = create_collaboration_host if collaborators or self.native_parallel else create_deep_agent
        self.native_agent = create_agent(
            model, card=AgentCard(id=self.owner_id, name=info.agent_config.name,
                                 description=info.agent_config.description),
            tool_owner_id=self.owner_id, system_prompt=prompt, tools=native_tools, rails=rails,
            max_iterations=info.agent_config.max_steps, workspace=info.workspace_path,
            enable_task_loop=False, enable_sys_operation=False, enable_read_image_multimodal=False,
            enable_model_anomaly_detection_rail=False, language="cn" if info.observer.lang == "zh" else "en",
            enable_tool_resilience_rail=False, enable_skill_discovery=False,
            parallel_tool_calls=self.native_parallel,
        )
        if self.native_parallel:
            self.native_agent.ability_manager.resource_accesses.update(resource_accesses)
            self.native_agent.ability_manager.dispatch_tools.update(tool.card.name for tool in native_tools)
        for tool, parallel_safe, handler in collaborators:
            card = AgentCard(
                id=f"{self.owner_id}_agent_{tool.name}", name=tool.name, description=tool.description,
                input_params={**_tool_schema(tool.inputs), "additionalProperties": False},
            )
            self.events.local_tool_schemas[card.name] = deepcopy(card.input_params)
            self.native_agent.ability_manager.add_collaborator(
                CollaborationAgent(card, self.session_id, handler), parallel_safe=parallel_safe,
            )
        if self.clarification is not None:
            # Publish the schema for native callers. The model boundary handles
            # terminal forms before Runner can dispatch any tool in the response.
            def terminal_only(**_arguments):
                raise RuntimeError("Clarification escaped the model boundary")

            card = self._tool_card(name=self.clarification.name,
                            description="Ask for essential missing user information and end this turn awaiting input.",
                            input_params=self.clarification.schema)
            self.native_agent.ability_manager.add_ability(card, LocalFunction(card, terminal_only))
        if not (self.native_parallel or self._nl2agent_native) and any(config.class_name == "ParallelExecutorTool" and
               (config.name or "parallel_executor") in self.visible_tool_names for config in self.tool_configs):
            self._bind_parallel_tool()
        from nexent.core.agents.sandbox.tool_policy import ShellAccess, bound_access

        if (not (self.artifact_output or self._nl2agent_native) and info.parallel_child_mode != "read_only"
                and bound_access(info) in (None, ShellAccess.PYTHON)):
            self._bind_text_executor()

    def _remote_handler(self, tool, external, *, parallel=False):
        from nexent.core.agents.cores.jiuwen.a2a import invoke_native_a2a
        from nexent.core.agents.cores.jiuwen.collaboration import current_a2a_batch_slots
        from nexent.core.agents.output.answer import normalize_public_answer
        from nexent.core.agents.resources.a2a_preview import A2AAnswerPreview
        from nexent.core.agents.sandbox.execution_policy import check_remote_isolation

        async def invoke(task):
            info = self.run_info
            check_remote_isolation(getattr(info, "require_remote_isolation", False))
            events = JiuwenEventAdapter(info.observer, external.name)
            preview = A2AAnswerPreview(events.answer_preview)
            try:
                timeout = min(external.timeout, self._collaboration_deadline() - time.monotonic())
                if timeout <= 0:
                    raise TimeoutError("Collaboration deadline exceeded")
                answer = await invoke_native_a2a(
                    external.to_a2a_agent_info(), task, scope=self.scope, runtime_metadata=info.runtime_metadata,
                    user_context=info.user_context, timeout=timeout, close_timeout=info.mcp_close_timeout_seconds,
                    batch_slots=current_a2a_batch_slots() if parallel else None,
                    manager=self.manager if parallel else None,
                    on_preview=preview.update,
                )
                events.final_answer = normalize_public_answer(answer)
            except asyncio.CancelledError:
                events.finish("stopped")
                raise
            except Exception as error:
                diagnostic = failure_error(
                    error, source="a2a", name=tool.name, request_id=events.turn_id, lang=info.observer.lang,
                )
                events.finish("failed", error=diagnostic)
                # Upstream framework exceptions may contain remote response bodies or credentials.
                logger.warning("event=jiuwen_a2a_failed agent_id=%s error_type=%s",
                               external.agent_id, type(error).__name__)
                if diagnostic is not None and diagnostic.category == "a2a_timeout":
                    raise TimeoutError("A2A request timed out") from None
                raise RuntimeError("A2A request failed") from None
            events.finish(previewed=preview.emitted)
            return events.final_answer

        async def observed(task):
            return await tool.invoke_async(invoke, task=task)

        return observed

    def _collaboration_deadline(self):
        info = self.run_info
        deadline = time.monotonic() + min(info.collaboration_timeout_seconds, info.tool_call_timeout_seconds)
        return min(deadline, info.model_deadline) if info.model_deadline is not None else deadline

    def _tool_card(self, *, parallel_safe=False, **values):
        """Set the outer invocation limit for native tools."""
        from openjiuwen.core.foundation.tool import ToolCard

        card = ToolCard(parallel_safe=parallel_safe, **values)
        self._set_tool_timeout(card)
        self.events.local_tool_schemas[card.name] = deepcopy(card.input_params)
        return card

    def _set_tool_timeout(self, card):
        """Keep provider metadata while overriding Jiuwen's global 300-second fallback."""
        properties = dict(card.properties or {})
        properties["resilience"] = {
            **properties.get("resilience", {}),
            "timeout_s": self.run_info.tool_call_timeout_seconds,
        }
        card.properties = properties

    def begin_request(self):
        """Reset the existing bounded execution reader for one model invocation."""
        if getattr(self, "execution_history", None) is not None:
            self.execution_history.reset_read_budget(self.owner_id)

    @contextmanager
    def _runtime_tool_lifetime(self):
        lifecycle = self.run_info.__dict__.get("_runtime_run_lifecycle")
        holder = lifecycle.begin("callback") if lifecycle is not None else None
        try:
            yield
        finally:
            if holder is not None:
                lifecycle.finish(holder)

    def _business_handler(self, name, forward, *, lane="model-tool-io", collaborator=False, local_child=False,
                          parallel_skill=False, workspace_operation=False):
        async def invoke(arguments, *, provider_call_id=None):
            if self.scope.cancelled:
                raise asyncio.CancelledError()
            parallel_mode = None
            if provider_call_id is not None:
                if self._native_call_names.get(provider_call_id) != name:
                    raise PermissionError("Jiuwen collaborator call does not match an accepted model call")
                del self._native_call_names[provider_call_id]
                if parallel_skill:
                    parallel_mode = "sandbox"
                elif local_child:
                    from nexent.core.agents.cores.jiuwen.collaboration import is_parallel_dispatch

                    if is_parallel_dispatch(provider_call_id):
                        parallel_mode = self._parallel_children.get(name)
                        if parallel_mode is None:
                            raise PermissionError("Jiuwen parallel child has no isolated execution policy")
            with self._observe_tool(name, arguments, provider_call_id=provider_call_id), self._runtime_tool_lifetime():
                if inspect.iscoroutinefunction(forward):
                    result = await forward(**arguments)
                else:
                    child_scope = RunCancellationScope(parent_stop_event=self.scope.stop_event) \
                        if local_child or parallel_skill else None
                    deadline = None
                    if lane == "control-io":
                        deadline = self._collaboration_deadline()
                    sandbox_slot = parallel_mode == "sandbox"
                    if sandbox_slot:
                        loop = asyncio.get_running_loop()
                        await asyncio.wait_for(self._python_child_slots.acquire(), max(0.0, deadline - time.monotonic()))
                    close_hook = child_scope.cancel if child_scope is not None else None
                    if lane == "sandbox" and self.run_info.parallel_child_mode == "sandbox":
                        close_hook = self.scope.cancel
                    lifecycle = self.run_info.__dict__.get("_runtime_run_lifecycle")
                    worker_holder = None
                    token = self._child_context.set((child_scope, parallel_mode))
                    try:
                        if lifecycle is not None:
                            worker_holder = lifecycle.begin("callback")
                        execution = self.manager.submit(
                            lane, ManagedTaskSpec(task_name=f"jiuwen-tool-{name}", owner=__name__, close_hook=close_hook,
                                                  deadline_monotonic=deadline),
                            forward, **arguments,
                        )
                    except BaseException:
                        if sandbox_slot:
                            self._python_child_slots.release()
                        if worker_holder is not None:
                            lifecycle.finish(worker_holder)
                        raise
                    finally:
                        self._child_context.reset(token)
                    if sandbox_slot:
                        # A timed-out caller still owns its slot until the worker has released the kernel.
                        def release_slot(_):
                            if not loop.is_closed():
                                loop.call_soon_threadsafe(self._python_child_slots.release)

                        execution.future.add_done_callback(release_slot)
                    if worker_holder is not None:
                        execution.future.add_done_callback(lambda _: lifecycle.finish(worker_holder))
                    self._tool_executions.append(execution)
                    if sandbox_slot:
                        self._shared_workspace_executions.add(execution.execution_id)
                    try:
                        if deadline is not None:
                            result = await asyncio.wait_for(asyncio.wrap_future(execution.future),
                                                            max(0.0, deadline - time.monotonic()))
                        else:
                            result = await asyncio.wrap_future(execution.future)
                    except TimeoutError:
                        if lane != "control-io":
                            raise
                        logger.warning(
                            "event=agent_collaboration_timeout agent_name=%s timeout_seconds=%.3f "
                            "phase=queue_or_execution error_type=TimeoutError",
                            name, self.run_info.collaboration_timeout_seconds,
                        )
                        if parallel_mode is None:
                            self.scope.cancel()
                        elif parallel_skill and not execution.future.done():
                            # A running script can still write to the shared directory.
                            self._interrupted_workspace_executions.add(execution.execution_id)
                            self.scope.cancel()
                        self.manager.cancel(execution.execution_id, reason="Collaboration deadline exceeded",
                                            wait_timeout=0, mark_stuck_on_timeout=False)
                        raise
                    except asyncio.CancelledError:
                        if workspace_operation and not execution.future.cancel() and not execution.future.done():
                            # Cancelling the await cannot interrupt a running synchronous file operation.
                            self._interrupted_workspace_executions.add(execution.execution_id)
                            self.scope.cancel()
                        self.manager.cancel(execution.execution_id, reason="Jiuwen run cancelled", wait_timeout=0,
                                            mark_stuck_on_timeout=False)
                        raise
                    if inspect.isawaitable(result):
                        result = await result
                self._resource_result(result)
                self.delegation.record_dispatch(name)
                return result

        if collaborator:
            return invoke

        async def execute(**arguments):
            return await invoke(arguments)

        return execute

    def _compile_context(self):
        from nexent.core.agents.cores.nl2agent_prompt import nl2agent_protocol
        from nexent.core.agents.cores.nl2skill_prompt import nl2skill_protocol
        from nexent.core.agents.orchestration.execution import _get_authorized_context_items, _get_authorized_history

        config = self.run_info.agent_config
        items = _get_authorized_context_items(self.run_info) or ()
        context = []
        for item in items:
            if item.type not in {ContextItemType.SYSTEM, ContextItemType.TOOL, ContextItemType.SKILL,
                                 ContextItemType.WORKER_AGENT, ContextItemType.EXTERNAL_AGENT,
                                 ContextItemType.CURRENT_TASK}:
                context.append(ContextItem.from_input(item))
        self.context_items = context
        self.prefix_messages = ContextItemRenderer().render(context)
        self.prefix_messages.extend(
            {"role": history.role, "content": history.content}
            for history in _get_authorized_history(self.run_info) or ()
        )
        from nexent.core.agents.cores.jiuwen.protocol import NATIVE_PROTOCOL_INSTRUCTION
        from nexent.core.agents.cores.jiuwen.prompt import contains_retrieval_evidence, executor_guidance, run_behavior
        from nexent.core.agents.prompt.policies import business_system_instructions, with_automation_tool_policy

        language = "zh" if getattr(self.run_info.observer, "lang", "en") == "zh" else "en"
        execution = load_prompt(language, "cores/jiuwen/chat") if config.response_mode == "chat" else None
        automation = None
        tool_name = CreateScheduledTaskProposalTool.name
        if (execution is not None and tool_name in self.visible_tool_names
                and isinstance(self.business_tools.get(tool_name), CreateScheduledTaskProposalTool)):
            key = "automation_proposal_text" if self.text_protocol else "automation_proposal_native"
            automation = execution[key]
        items = with_automation_tool_policy(items, language, automation)
        creator = nl2agent_protocol(items, language, "jiuwen" if self.text_protocol else "native")
        self._nl2agent_creator = creator is not None
        self._nl2agent_native = creator is not None and not self.text_protocol
        visible = {tool.class_name: tool.name or tool.class_name for tool in self.tool_configs
                   if (tool.name or tool.class_name) in self.visible_tool_names}
        history = self.prefix_messages
        collaborators = bool(getattr(config, "worker_agents", ()) or self.external_agents)
        self._prompt_retrieval = (collaborators or any(name.endswith("SearchTool") for name in visible)
                                  or contains_retrieval_evidence(history))
        upload = visible.get("UploadToS3Tool")
        download = visible.get("DownloadFromS3Tool")
        self._prompt_file_links = (collaborators or upload is not None or download is not None
                                   or "RunSkillScriptTool" in visible or "s3://" in str(history))
        is_subagent = not root_clarification_allowed(self.run_info)
        guidance = run_behavior(language, is_subagent=is_subagent, creator=self._nl2agent_creator,
                                file_links=self._prompt_file_links, retrieval=self._prompt_retrieval,
                                upload_tool=upload, download_tool=download)
        duty = next((item.content.get("text", "") for item in items if item.id == "system:duty"), "")
        instructions = config.instructions or config.description or ""
        if instructions and (duty.strip() == instructions.strip() or duty.strip().endswith("\n" + instructions.strip())):
            instructions = ""
        shared = business_system_instructions(
            instructions, items, language,
            is_subagent=is_subagent, guidance=guidance,
            excluded_ids={"system:available_resources_header", "system:sandbox_workspace_guidance"},
        )
        protocol = ""
        if not (self.text_protocol or self.artifact_output or creator is not None):
            if execution is not None:
                if self.run_info.parallel_child_mode == "read_only":
                    protocol = execution["read_only"]
                else:
                    protocol = execution["native"] + "\n" + execution["native_python"]
            else:
                protocol = NATIVE_PROTOCOL_INSTRUCTION
        if self.artifact_output:
            shared = [config.instructions or "", *(
                item.content.get("text", "") for item in items
                if item.type == ContextItemType.SYSTEM
            )]
            if config.output_protocol == "final_envelope":
                skill_protocol = nl2skill_protocol(items, language)
                if skill_protocol is not None:
                    protocol = skill_protocol.content["text"]
        if config.response_mode == "python_workflow" and not self.text_protocol and creator is None:
            protocol += (
                "\nThe shared creation workflow describes Python action PAYLOADS. Its code tags and print examples "
                "are not the response wire format. Execute each complete action by calling nexent_execute_python "
                "with that Python as the code argument; never emit executable tags in a native response. "
                "Keep the workflow's authorization, fields, card boundaries and completion rules. "
                "Return completion summaries as ordinary text. Target Agent prompts use Core-neutral tool-use "
                "examples, without requiring Python actions or final_answer tags."
            )
        executor = ""
        if (not self.artifact_output and not self._nl2agent_creator
                and self.run_info.parallel_child_mode != "read_only"):
            executor = executor_guidance(language, getattr(self.run_info, "sandbox_config", None),
                                         workspace=getattr(self.run_info, "workspace_path", None))
        clarification = self.clarification.instructions(
            language, text_protocol=self.text_protocol,
        ) if self.clarification is not None else ""
        creator_text = creator.content["text"] if creator is not None else ""
        planning = load_prompt(language, "agent/planning")["guidance"] if getattr(config, "enable_planning", False) else ""
        return "\n\n".join(
            text for text in (*shared, self.delegation.instruction, executor, protocol, creator_text, clarification,
                              planning)
            if text
        )

    def _create_model(self):
        from nexent.core.agents.cores.jiuwen.model import JiuwenServiceModel
        from nexent.core.model_service.registry import AuthenticationRegistry
        from nexent.core.model_service.service import ModelService

        info, config = self.run_info, self.model_config
        observer = getattr(info, "observer", None)
        profile = config.resolved_profile
        # Retired output budgets never constrain model dispatch, for any Core.
        service = info.model_service
        if service is None:
            # Capture credentials before any later configuration mutation.
            credential = config.api_key
            tenant = profile.identity.tenant_id
            reference = profile.connection.credential_ref

            def lookup(selected_tenant, selected_reference):
                if selected_tenant != tenant or selected_reference != reference:
                    raise PermissionError("Model credential scope mismatch")
                return credential

            auth = AuthenticationRegistry()
            headers = dict(config.http_headers)
            service = ModelService(lambda snapshot: auth.sender_for(snapshot, lookup, http_headers=headers))
        step = 0

        def on_step(_request):
            nonlocal step
            step += 1
            self.events.begin_step(_request)

        def on_event(event):
            self.events.model_event(event)
            if event.type == "message_completed":
                self._native_call_names = {call.provider_call_id: call.name for call in event.message.tool_calls}
                info.observer.add_message(info.agent_config.name, ProcessType.TOKEN_COUNT,
                                          event.message.usage.model_dump_json())
                if self.context_bridge is not None:
                    self.context_bridge.accepted_response(event.message,
                        self.context_bridge.summary_model.model.last_native_message)

        return JiuwenServiceModel(service, profile, self.scope, prefix=self.prefix_messages,
                                  run_id=self.owner_id, deadline=info.model_deadline,
                                  on_step=on_step, on_event=on_event,
                                  on_error=self.events.record_error, on_recovery=self.events.recovery,
                                  delegation=self.delegation, artifact_output=self.artifact_output,
                                  clarification=self.clarification,
                                  verification_pending=getattr(observer, "has_pending_nl2agent_verification", None),
                                  full_generation_pending=getattr(observer, "pending_full_generation_action", None),
                                  prompt_language="zh" if getattr(observer, "lang", "en") == "zh" else "en",
                                  protocol_instruction="" if self._nl2agent_creator else None)

    def _bind_text_executor(self):
        from openjiuwen.core.foundation.tool import LocalFunction
        from smolagents.agents import AgentError

        from nexent.core.agents.cores.jiuwen.protocol import EXECUTION_TOOL, NATIVE_EXECUTION_TOOL
        from nexent.core.agents.sandbox.config import SandboxConfig
        from nexent.core.agents.sandbox.execution import _execute_with_tool_context

        def execute(code):
            commands = getattr(self.run_info, "_sandbox_commands", None)
            if commands is None:
                return run_python(code)
            if "run_sandbox_command" in code:
                raise ValueError("Use the sandbox command tool directly")
            if not commands.allows_python or not commands.active(self.run_info):
                raise PermissionError("Python access revoked")
            return run_python(code)

        def run_python(code):
            if self._closed or self.scope.cancelled:
                raise RunTerminated("Python execution was cancelled")
            executor = self.resources.agent.python_executor
            if executor is None:
                executor = self._allocate_python_executor(self.run_info.sandbox_config or SandboxConfig())
            # The sandbox lane waits on the run loop, never on another sandbox execution.
            # Native and text calls share the exact ability, including MCP deadlines/identity.
            bindings = self.resource_bridge.bindings()
            if getattr(self.run_info, "_sandbox_commands", None) is not None:
                bindings = {key: value for key, value in bindings.items() if key != "run_sandbox_command"}
                bindings.pop("upload_to_s3", None)
            executor.send_tools(bindings)
            started = time.time()
            try:
                output = _execute_with_tool_context(executor, code, trace_execution=True)
            except AgentError as error:
                logs = getattr(error, "execution_logs", None)
                if not isinstance(logs, str):
                    raise
                # The kernel supplies partial stdout/stderr and the execution error.
                detail = f"{logs}\n\n{error}" if logs else str(error)
                raise SandboxCallbackPublicError(detail) from error
            backend = getattr(executor, "_nexent_backend", None)
            if backend in ("docker", "kubernetes"):
                self._sandbox_execution.record(name, backend, started)
            return json.dumps({"output": str(output.output), "logs": output.logs,
                               "is_final_answer": output.is_final_answer}, ensure_ascii=False)

        name = EXECUTION_TOOL if self.text_protocol else NATIVE_EXECUTION_TOOL
        sandbox = getattr(self.run_info, "sandbox_config", None)
        description = ("Execute complete Python with the restricted local interpreter and registered tools. "
                       "Use only permitted imports. Return actual output and logs.")
        if sandbox is not None and sandbox.level in {SandboxLevel.DOCKER, SandboxLevel.KUBERNETES}:
            description = ("Execute complete Python in the configured isolated sandbox. "
                           "Use only authorized tools and obey sandbox restrictions. Return actual output and logs.")
        card = self._tool_card(name=name, description=description,
                        input_params={"type": "object", "properties": {"code": {"type": "string"}},
                                      "required": ["code"], "additionalProperties": False})
        self.native_agent.ability_manager.add_ability(
            card, LocalFunction(card, self._business_handler(
                name, execute, lane="sandbox", workspace_operation=self.native_parallel,
            )),
        )

    def _skill_rails(self):
        from nexent.core.agents.cores.jiuwen.skills import NexentSkillRail

        directories, names, authorized_by_root, skill_name_to_id = set(), set(), {}, {}
        skill_tools = {}
        catalog = {}
        guidance_keys = {"ReadSkillMdTool": "skill_read", "ReadSkillConfigTool": "skill_config",
                         "RunSkillScriptTool": "skill_script"}
        for config in self.tool_configs:
            if config.class_name not in guidance_keys:
                continue
            parameters = config.params or {}
            authorized = parameters.get("authorized_skill_names")
            if authorized is None:
                raise UnsupportedAgentCoreConfig("Jiuwen Skills require an explicit authorized skill snapshot")
            name = config.name or config.class_name
            if name not in self.visible_tool_names:
                continue
            skill_tools[guidance_keys[config.class_name]] = name
            if parameters.get("local_skills_dir"):
                directories.add(parameters["local_skills_dir"])
                names.update(authorized)
                authorized_by_root.setdefault(parameters["local_skills_dir"], set()).update(authorized)
                metadata = getattr(config, "metadata", None) or {}
                for skill_name, description in metadata.get("skill_descriptions", {}).items():
                    if skill_name in authorized:
                        directory = Path(parameters["local_skills_dir"]) / metadata["tenant_id"] / skill_name
                        catalog[skill_name] = (directory, description)
            for name, skill_id in (parameters.get("skill_name_to_id") or {}).items():
                if name in names and skill_id is not None:
                    skill_name_to_id[name] = skill_id
        if not (directories and names):
            return []
        if self.native_parallel:
            # Skill tools lazily import sibling modules, which may contend on first use.
            import_module("nexent.skills")
        return [NexentSkillRail(sorted(directories), sorted(names), authorized_by_root=authorized_by_root,
                                skill_name_to_id=skill_name_to_id, skill_tools=skill_tools,
                                catalog=catalog if catalog.keys() == names else None)]

    def _bind_skill_sandbox(self):
        def check_cancelled():
            scope = self._child_context.get()[0]
            if self.scope.cancelled or (scope is not None and scope.cancelled):
                raise RunTerminated("Skill call was cancelled")

        self.resources._bind_sandbox_skill_scripts(
            self.business_tools.values(), facts=self._sandbox_execution, session=self._sandbox_session,
            parallel=self.native_parallel,
            host_tools_exist=True, check_cancelled=check_cancelled,
        )

    def _allocate_python_executor(self, config):
        from nexent.core.agents.sandbox.execution import build_python_executor, release_python_executor
        from nexent.core.agents.sandbox_contracts import SandboxBackendUnavailableError

        with self._sandbox_lock:
            if self._closed or self.scope.cancelled:
                raise RunTerminated("Python execution was cancelled")
            executor = getattr(self.resources.agent, "python_executor", None)
            if executor is not None:
                return executor
            protected = config.level in {SandboxLevel.DOCKER, SandboxLevel.KUBERNETES}
            effective = replace(config, failure_policy="error") if protected else config
            options = {}
            if self._sandbox_session is not None:
                options["session"] = self._sandbox_session.session
            commands = getattr(self.run_info, "_sandbox_commands", None)
            host_tools = True
            if commands is not None:
                host_tools = bool((set(self.business_tools) | self.visible_tool_names) - {"run_sandbox_command"})
            executor = build_python_executor(
                effective, logger, host_tools_exist=host_tools, cancellation_scope=self.scope, **options,
            )
            try:
                if protected and getattr(executor, "_nexent_backend", None) != config.level.value:
                    raise SandboxBackendUnavailableError("Python requires the configured isolated backend")
                if protected and getattr(self.resources, "workspace_path", None):
                    container = getattr(executor, "container", None)
                    if container is not None and not any(
                        item.id == container.id for item in self.resources._sandbox_containers()
                    ):
                        self.resources._push_file_workspace_to_sandbox(containers=[container])
                    self.resources._initialize_sandbox_workspaces(executors=[executor])
                if self._closed or self.scope.cancelled:
                    raise RunTerminated("Python execution was cancelled")
                if self._sandbox_session is not None:
                    self._sandbox_session.retain_owner_of(executor)
            except BaseException:
                release_python_executor(executor, logger)
                raise
            parent = getattr(self.run_info, "_parallel_workspace_parent", None)
            if parent is not None and getattr(executor, "container", None) is not None:
                # The parent publishes the shared workspace even when it never needs its own kernel.
                parent._parallel_workspace_containers.setdefault(executor.container.id, executor.container)
            self.resources._sandbox_scope = config.scope.value
            self.resources._sandbox_executors.append(executor)
            self.resources.agent.python_executor = executor
            return executor

    def _enable_parallel_skill(self, native_tools):
        """Bind native Skill dispatch and return its workspace conflict policy."""
        from pathlib import Path

        from openjiuwen.core.foundation.tool import LocalFunction

        from nexent.core.agents.cores.jiuwen.collaboration import is_parallel_dispatch, native_tool_call_id

        info = self.run_info
        if not self.native_parallel or not info.workspace_path:
            return
        config = info.sandbox_config
        if config is None or config.level not in {SandboxLevel.DOCKER, SandboxLevel.KUBERNETES}:
            return
        docker = config.level == SandboxLevel.DOCKER
        if not docker:
            if config.workspace_access is None or self.resources.workspace_mapping is None:
                return
        elif Path(info.workspace_path).drive and self.resources.workspace_mapping is None:
            return
        script = next((config for config in self.tool_configs
                       if config.source == "builtin" and config.class_name == "RunSkillScriptTool"), None)
        upload = next((config for config in self.tool_configs if config.source == "builtin"
                       and config.class_name == "UploadToS3Tool" and config.name == "upload_to_s3"), None)
        if script is None or upload is None:
            return
        name = script.name or "run_skill_script"
        for index, entry in enumerate(native_tools):
            if entry.card.name != name:
                continue
            tool = self.business_tools[name]

            def work(**arguments):
                if self._child_context.get()[0].cancelled:
                    raise RunTerminated("Skill call was cancelled")
                return tool.execute(**arguments, raise_execution_errors=True)

            serial = self._business_handler(name, tool.forward, collaborator=True, workspace_operation=True)
            parallel = self._business_handler(
                name, work, lane="control-io", collaborator=True, parallel_skill=True, workspace_operation=True,
            )

            async def invoke(**arguments):
                call_id = native_tool_call_id(self.session_id, name)
                if is_parallel_dispatch(call_id):
                    return await parallel(arguments, provider_call_id=call_id)
                return await serial(arguments, provider_call_id=call_id)

            entry.card.parallel_safe = True
            native_tools[index] = LocalFunction(entry.card, invoke)
            self._parallel_skill_name = name
            # Docker pins staged skills. Kubernetes staging needs exclusive workspace
            # access, but does not conflict with independent Runtime-only reads.
            return lambda _: (workspace_access(info.workspace_path, write=True, shared_execution=docker),)

    def _bind_parallel_tool(self):
        from openjiuwen.core.foundation.tool import LocalFunction

        from nexent.core.tools.parallel_executor import ParallelExecutorTool

        # Reuse the existing scheduler/results/timeout contract. Bridge waiters
        # use control-io; actual resource effects still use model-tool-io.
        scheduler = ParallelExecutorTool(execution_lane="control-io")

        def parallel(tasks, timeout=None, max_workers=4):
            bindings = self.resource_bridge.bindings()
            prepared = []
            for task in tasks:
                name = task["tool_name"]
                if name == "parallel_executor" or name not in bindings:
                    raise PermissionError("Parallel task references an unavailable resource")
                item = (bindings[name], task.get("arguments") or {})
                if task.get("result_key") is not None:
                    item += (task["result_key"],)
                prepared.append(item)
            return scheduler.forward(prepared, timeout=timeout, max_workers=max_workers)

        language = "zh" if self.run_info.observer.lang == "zh" else "en"
        guidance = load_prompt(language, "cores/jiuwen/chat")["parallel_executor"]
        description = (
            select_tool_description(getattr(self, "_parallel_tool_config", None), language)
            or guidance["description"]
        )
        card = self._tool_card(name="parallel_executor", description=description,
                        input_params={"type": "object", "properties": {"tasks": {
                            "type": "array", "maxItems": 16, "description": guidance["tasks"],
                            "items": {"type": "object", "properties": {"tool_name": {"type": "string"},
                                "arguments": {"type": "object"}, "result_key": {"type": "string"}},
                                "required": ["tool_name"], "additionalProperties": False}},
                            "timeout": {"type": "integer", "minimum": 1, "default": 120},
                            "max_workers": {"type": "integer", "minimum": 1, "maximum": 16, "default": 4}},
                            "required": ["tasks"], "additionalProperties": False})
        self.native_agent.ability_manager.add_ability(
            card, LocalFunction(
                card, self._business_handler("parallel_executor", parallel, lane="background-service")),
        )

    def _with_execution_notes(self, messages, note):
        """Associate evidence with the model's copy of a tool result, never the original payload."""
        from nexent.core.agents.cores.jiuwen.messages import _mapping

        by_id = self._sandbox_execution.call_notes()
        current = [{"role": "system", "content": note}]
        if isinstance(messages, str):
            return [*current, {"role": "user", "content": messages}]
        for message in messages:
            key = message.get("tool_call_id") if isinstance(message, dict) else getattr(message, "tool_call_id", None)
            if key in by_id:
                message = _mapping(message)
                if message.get("role") == "tool" and isinstance(message.get("content"), str):
                    message["content"] = f"[Nexent execution] {by_id[key]}\n[Tool output]\n{message['content']}"
            current.append(message)
        return current

    async def _prepare_model_messages(self, messages, tools):
        """Stop native loop retries at the model boundary after a resource failure."""
        if (self._local_tool_terminal() is not None
                or getattr(self.run_info.observer, "boundary_reached", False) is True):
            raise asyncio.CancelledError()
        if self.mcp is not None and self.mcp.terminal_error is not None:
            raise self.mcp.terminal_error
        if self.native_parallel and self._parallel_prompt_tools and self.run_info.parallel_child_mode != "read_only":
            language = "zh" if self.run_info.observer.lang == "zh" else "en"
            execution = load_prompt(language, "cores/jiuwen/chat")
            parallel_prompt = execution["parallel"]
            if self._parallel_skill_name:
                sandbox = getattr(self.run_info, "sandbox_config", None)
                key = ("parallel_skill_kubernetes" if getattr(sandbox, "level", None) == SandboxLevel.KUBERNETES
                       else "parallel_skill")
                parallel_prompt += "\n" + render_prompt_text(
                    execution[key], {"tool_name": self._parallel_skill_name},
                )
            messages = _prepend_context_messages(messages, [{"role": "system", "content": parallel_prompt}])
        resources = getattr(self, "resources", None)
        if resources is not None and resources.agent is not None:
            from nexent.core.agents.cores.jiuwen.messages import _mapping

            by_id = self._sandbox_execution.call_notes()
            attached = {value.get("tool_call_id") for value in map(_mapping, messages)
                        if value.get("role") == "tool" and isinstance(value.get("content"), str)
                        and value.get("tool_call_id") in by_id} if not isinstance(messages, str) else set()
            note = self._sandbox_execution.model_note(resources.agent.python_executor, attached_call_ids=attached)
            if note:
                messages = self._with_execution_notes(messages, note)
        if self.run_info.agent_config.response_mode == "chat":
            from nexent.core.agents.cores.jiuwen.prompt import contains_retrieval_evidence
            from nexent.core.agents.cores.jiuwen.messages import _mapping

            language = "zh" if self.run_info.observer.lang == "zh" else "en"
            sections = load_prompt(language, "agent/response_style")
            evidence = messages if isinstance(messages, str) else [
                value.get("content") for value in map(_mapping, messages)
                if value.get("role") not in {"system", "developer"}
            ]
            extra = []
            if not self._prompt_retrieval and contains_retrieval_evidence(evidence):
                extra.append(sections["retrieval"])
            if not self._prompt_file_links and "s3://" in str(evidence):
                extra.append(sections["file_links"])
            if extra:
                messages = _prepend_context_messages(messages, [{"role": "system", "content": "\n\n".join(extra)}])
        prepared = await self.context_bridge.prepare_messages(messages, tools)
        if self.mcp is not None and self.mcp.terminal_error is not None:
            raise self.mcp.terminal_error
        return prepared

    def _connect_mcp(self):
        """Establish the blocking session owner on the admitted Agent worker.

        Entering the collection does not contact any server: tools are built
        from the cached ToolConfig schemas and each server connects lazily on
        the first invocation of one of its tools.
        """
        from nexent.core.agents.cores.jiuwen.mcp import JiuwenMCPCollection

        info = self.run_info
        mcp_tools = [tool for tool in self.tool_configs if tool.source == "mcp" and
                     (tool.name or tool.class_name) in self.visible_tool_names]
        if mcp_tools:
            self.mcp = JiuwenMCPCollection(
                observe=self._observe_tool, manager=self.manager,
                emit_result=self._resource_result, user_context=info.user_context,
                observer=info.observer,
                server_parameters=info.mcp_host, cancellation_scope=self.scope,
                tool_timeout_seconds=info.mcp_tool_timeout_seconds,
                close_timeout_seconds=info.mcp_close_timeout_seconds,
                connect_timeout_seconds=info.mcp_request_timeout_seconds or 10.0,
                require_remote_isolation=getattr(info, "require_remote_isolation", False),
            )
            collection = self.mcp.__enter__()
            for tool_config in mcp_tools:
                tool = collection.create_tool(tool_config)
                tool.card.parallel_safe = self.native_parallel and tool.parallel_access is not None
                if tool.card.parallel_safe:
                    self._parallel_prompt_tools.add(tool.card.name)
                    # Bind the tool object, not its parallel_access value: the
                    # scheduler calls this resolver per batch, and the lazy
                    # collection backfills mcp_read_only onto the card at the
                    # first connect — a registration-time snapshot would keep
                    # serializing read-only tools even after the backfill.
                    self.native_agent.ability_manager.resource_accesses[tool.card.name] = (
                        lambda _, tool=tool: (tool.parallel_access,)
                    )
                    self.native_agent.ability_manager.dispatch_tools.add(tool.card.name)
                self._set_tool_timeout(tool.card)
                self.native_agent.ability_manager.add_ability(tool.card, tool)

    @property
    def current_plan(self):
        return getattr(getattr(self, "local_tool_context", None), "current_plan", None)

    @property
    def current_step_index(self):
        plan = self.current_plan
        return plan.current_step_index if plan is not None else 0

    def _local_tool_terminal(self):
        return getattr(getattr(self, "local_tool_context", None), "terminal_answer", None)

    def _finish_local_tool_turn(self):
        answer = self._local_tool_terminal()
        self.events.waiting_for_input = True
        self.events.final_answer = answer
        self.events.output(ProcessType.FINAL_ANSWER, answer)
        self._run_completed = True
        return answer

    def run(self):
        from nexent.core.agents.cores.jiuwen.execution_loop import get_execution_loop

        context = getattr(self, "local_tool_context", None)
        if context is not None:
            context.begin(self.owner_id, self.events.output)
        try:
            try:
                self._connect_mcp()
            except Exception as error:
                self.record_failure(error, source="mcp")
                raise
            answer = get_execution_loop(self.manager).run(self._run_async, cancel=self.scope.cancel)
            if self._local_tool_terminal() is not None:
                return self._finish_local_tool_turn()
            if getattr(self.run_info.observer, "boundary_reached", False):
                self.events.waiting_for_input = True
                self._run_completed = True
                return ""
            if self.events.final_answer is None:
                self.events.last_error = self.events.error("JIUWEN_TERMINAL_MISSING")
                raise RuntimeError("Jiuwen stream ended without a terminal answer")
            self._run_completed = True
            return answer
        except ClarificationRequested as requested:
            if getattr(self, "scope", None) is not None and self.scope.cancelled:
                raise RunTerminated() from None
            if not root_clarification_allowed(self.run_info):
                answer = render_question_text(requested.form)
                self.events.final_answer = answer
                self._run_completed = True
                return answer
            self.events.output(ProcessType.HUMAN_INTERACTION,
                               json.dumps({"schema_version": 1, **requested.form.model_dump(mode="json", exclude_none=True)},
                                          ensure_ascii=False))
            self.events.waiting_for_input = True
            self._run_completed = True
            return render_question_text(requested.form)
        except asyncio.CancelledError:
            if self._local_tool_terminal() is not None:
                return self._finish_local_tool_turn()
            if getattr(self.run_info.observer, "boundary_reached", False):
                self.events.waiting_for_input = True
                self._run_completed = True
                return ""
            raise RunTerminated() from None
        finally:
            if context is not None:
                context.close()

    async def _run_async(self):
        from openjiuwen.core.runner import Runner

        from nexent.core.agents.cores.jiuwen.collaboration import remove_run_abilities
        info = self.run_info
        current = asyncio.current_task()
        loop = asyncio.get_running_loop()
        from nexent.core.agents.cores.jiuwen.resources import JiuwenResourceBridge

        self.resource_bridge = JiuwenResourceBridge(
            self.native_agent, loop, self.scope, self.visible_tool_names, self.session_id,
        )

        def cancel_run():
            if not current.done() and not current.cancelling():
                current.cancel()

        token = self.scope.register_closer(lambda: loop.call_soon_threadsafe(cancel_run))

        async def watch_stop():
            while not info.stop_event.is_set():
                await asyncio.sleep(0.05)
            self.scope.cancel()

        watcher = asyncio.create_task(watch_stop())
        events = self.events
        try:
            info.observer.add_message(info.agent_config.name, ProcessType.AGENT_NEW_RUN, self.query)
            for event in info.agent_config.pre_run_tool_events:
                info.observer.add_message(
                    info.agent_config.name, ProcessType.OTHER, json.dumps(event, ensure_ascii=False))
            async with aclosing(Runner.run_agent_streaming(
                self.native_agent, {"query": self.query, "conversation_id": self.session_id}, session=self.session_id,
            )) as stream:
                async for chunk in stream:
                    if self.scope.cancelled:
                        raise asyncio.CancelledError()
                    if self.mcp and self.mcp.terminal_error:
                        raise self.mcp.terminal_error
                    events.emit(chunk)
            if self.scope.cancelled:
                raise asyncio.CancelledError()
            return events.final_answer
        finally:
            watcher.cancel()
            try:
                await asyncio.gather(watcher, return_exceptions=True)
            finally:
                # A queued cancellation must not bypass native session cleanup.
                self.scope.unregister_closer(token)
                try:
                    await Runner.release(self.session_id)
                finally:
                    for provider_id, name in tuple(self._pending_tool_results):
                        self._complete_native_tool_result(provider_id, name, None)
                    if self.native_agent is not None:
                        remove_run_abilities(self.native_agent)

    def close(self):
        if self._closed:
            return
        try:
            self._close_resources()
        except BaseException as error:
            self.record_failure(error, phase="cleanup")
            self._run_completed = False
            raise
        finally:
            if self.events.waiting_for_input:
                status = "completed"
            elif self.run_info.stop_event.is_set():
                status = "stopped"
            else:
                status = "completed" if self._run_completed else "failed"
            if (status == "completed" and not self.events.waiting_for_input and self.context_bridge is not None
                    and root_clarification_allowed(self.run_info) and self.events.final_answer is not None):
                checkpoint = self.context_bridge.finish_run(str(self.events.final_answer))
                if self.run_info.stop_event.is_set():
                    status, checkpoint = "stopped", None
                if isinstance(checkpoint, dict):
                    self.events.output(ProcessType.HISTORY_SUMMARY, json.dumps(checkpoint, ensure_ascii=False))
            self.run_info.run_result = self.events.finish(status)

    def _close_resources(self):
        if self._closed:
            return
        self._closed = True
        if self.context_bridge is not None:
            self.context_bridge.close()
        if self.native_agent is not None:
            from nexent.core.agents.cores.jiuwen.collaboration import remove_run_abilities

            remove_run_abilities(self.native_agent)
        for execution in self._tool_executions:
            if not execution.future.done():
                outcome = self.manager.cancel(execution.execution_id, reason="Jiuwen tool cleanup",
                                              wait_timeout=self.run_info.mcp_close_timeout_seconds,
                                              mark_stuck_on_timeout=True)
                if execution.execution_id in self._interrupted_workspace_executions and outcome.stuck:
                    self._retain_shared_workspace()
                    raise RuntimeError("Workspace still has an active operation; retaining its owned resources")
                if (self.run_info.parallel_child_mode == "sandbox"
                    or execution.execution_id in self._shared_workspace_executions) and outcome.stuck:
                    self._retain_shared_workspace()
                    raise RuntimeError("Sandbox still has an active operation; retaining its owned resources")
        granted = getattr(self.run_info, "_sandbox_commands", None) is not None
        retained = getattr(self.run_info, "_retain_workspace", False)
        if retained and not granted:
            raise RuntimeError("A child still has an active workspace operation; retaining owned resources")
        discard = granted
        try:
            if self.mcp:
                self.mcp.close()
            discard = granted and (retained or not self._run_completed or self.events.waiting_for_input
                                    or self.scope.cancelled or self.run_info.stop_event.is_set())
        finally:
            if self.resources:
                if (discard or self.run_info.parallel_child_mode is not None or self._interrupted_workspace_executions
                        or (self.scope.cancelled and self._shared_workspace_executions)):
                    self.resources.close(publish_outputs=False)
                else:
                    self.resources.close()

    def _retain_shared_workspace(self):
        self.run_info._retain_workspace = True
        parent = getattr(self.run_info, "_parallel_workspace_parent", None)
        if parent is not None:
            parent._retain_workspace = True
