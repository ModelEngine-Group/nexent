# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Own plan state and consume trusted local MCP receipts inside one Runtime run."""

import hashlib
import json
from copy import deepcopy
from functools import partial
from uuid import uuid4

from fastmcp.tools.tool import ToolResult
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, ConfigDict, StrictBool

from nexent.core.agents.orchestration.builtin_tools import build_plan_tool_configs
from infrastructure.planning_tool_context import PLAN_RECEIPT_KEY, bind_planning_context
from tools.mcp.nl2agent.plan_policy import plan_form, render_plan_review_text
from nexent.core.concurrency.cancellation import RunTerminated
from nexent.core.model_service.contracts import ModelError
from nexent.core.utils.observer import ProcessType
from runtime.agentos.plan_state import PlanningState
from tools.mcp.nl2agent.plan_tools import (
    CreatePlanTool,
    PlanRegistrationRequired,
    UpdatePlanInput,
    UpdatePlanTool,
    create_plan,
    update_plan,
)


class CreatePlanInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    title: str
    steps: list
    require_confirmation: StrictBool = True


class PlanningRun(PlanningState):
    """One run's state, immutable receipt scope and runtime-specific event sink."""

    def __init__(self, *, scope=None, redis_client=None, stop_event=None, language="en"):
        self._initialize_plan_state(redis_client, enabled=True)
        self.scope_base = scope
        self.stop_event = stop_event
        self.language = language
        self.terminal_answer = None
        self._proposed_answer = None
        self._events = []
        self._issued = {}
        self._seen = {}
        self._sink = None
        self._started = False
        self._context_id = uuid4().hex
        self.create_tool = CreatePlanTool(observer=self, on_plan_created=self._on_plan_created)
        self.update_tool = UpdatePlanTool(observer=self, on_step_updated=self._on_step_updated)

    def begin(self, invocation_id, emit):
        with self._plan_lock:
            if self._started or self._plan_closed:
                raise RuntimeError("Planning run cannot be rebound or restarted")
            self._begin_plan_run(self.scope_base, invocation_id)
            self._receipt_scope = {
                **(self.scope_base or {}),
                "context_id": self._context_id,
                "invocation_id": invocation_id,
            }
            self._sink = emit
            self._started = True

    def require_active(self, *, consuming_receipt=False):
        if self.stop_event is not None and self.stop_event.is_set():
            raise RunTerminated()
        if not self._started or self._plan_closed or self.terminal_answer is not None:
            raise RuntimeError("No active planning run")
        if self._issued and not consuming_receipt:
            raise RuntimeError("Consume the pending planning receipt before another local call")

    def _emit_plan_event(self, kind, content):
        self._events.append({"type": kind.value, "content": deepcopy(content)})

    def _propose_plan(self, plan):
        from tools.mcp.nl2agent.plan_policy import build_plan

        # Include inherited terminal facts in the existing confirmation byte budget.
        build_plan(
            plan.title,
            [
                {
                    "id": step.id,
                    "title": step.title,
                    "description": step.description,
                    **({"status": step.status} if step.status in {"completed", "skipped"} else {}),
                }
                for step in plan.steps
            ],
        )
        form = plan_form(plan, self.language)
        self._emit_plan_event(
            ProcessType.PLAN, json.dumps(plan.model_dump(exclude={"current_step_index"}), ensure_ascii=False)
        )
        self._emit_plan_event(
            ProcessType.HUMAN_INTERACTION, {"schema_version": 1, **form.model_dump(mode="json", exclude_none=True)}
        )
        self._proposed_answer = render_plan_review_text(plan, form)
        return {"plan_id": plan.plan_id, "requires_confirmation": True}

    def issue_receipt(self, tool_name, result):
        receipt = {
            "event_id": uuid4().hex,
            "scope": deepcopy(self._receipt_scope),
            "tool_name": tool_name,
            "events": self._events,
            "terminal_answer": self._proposed_answer,
        }
        self._issued[receipt["event_id"]] = deepcopy(receipt)
        self._events = []
        self._proposed_answer = None
        return ToolResult(content=json.dumps(result, ensure_ascii=False), meta={PLAN_RECEIPT_KEY: receipt})

    def consume_receipt(self, tool_name, meta):
        with self._plan_lock:
            self.require_active(consuming_receipt=True)
            receipt = meta.get(PLAN_RECEIPT_KEY) if isinstance(meta, dict) else None
            if not isinstance(receipt, dict):
                raise ValueError("Missing trusted planning receipt")
            event_id = receipt.get("event_id")
            try:
                serialized = json.dumps(receipt, sort_keys=True, ensure_ascii=False)
                digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
                same_scope = json.dumps(receipt.get("scope"), sort_keys=True) == json.dumps(
                    self._receipt_scope, sort_keys=True
                )
            except (TypeError, ValueError, UnicodeError) as error:
                raise ValueError("Planning receipt does not match this active local call") from error
            if not same_scope or receipt.get("tool_name") != tool_name:
                raise ValueError("Planning receipt does not match this active local call")
            if isinstance(event_id, str) and event_id in self._seen:
                if self._seen[event_id] != digest:
                    raise ValueError("Planning receipt does not match this active local call")
                return False
            expected = self._issued.get(event_id) if isinstance(event_id, str) else None
            if expected is None or serialized != json.dumps(expected, sort_keys=True, ensure_ascii=False):
                raise ValueError("Planning receipt does not match this active local call")
            self._issued.pop(event_id)
            try:
                for event in receipt["events"]:
                    self._sink(ProcessType(event["type"]), event["content"])
            except BaseException:
                self._plan_recoverable = False
                self.close()
                raise
            self._seen[event_id] = digest
            self.terminal_answer = receipt["terminal_answer"]
            return True

    def invoke(self, operation, **arguments):
        with self._plan_lock:
            self.require_active()
            try:
                with bind_planning_context(self):
                    output = {"create_plan": create_plan, "update_plan": update_plan}[operation](**arguments)
                self.consume_receipt(operation, output.meta)
                return json.loads("".join(getattr(item, "text", "") for item in output.content))
            except BaseException as error:
                self._events.clear()
                self._issued.clear()
                self._proposed_answer = None
                if isinstance(error, PlanRegistrationRequired):
                    error._nexent_resource_error = ModelError(
                        category="planning_registration_required",
                        scope="protocol",
                        retryable=False,
                        safe_message=str(error),
                        request_id="planning",
                    )
                raise

    def tool_configs(self):
        configs = []
        for config in build_plan_tool_configs():
            name = config.name

            tool = StructuredTool.from_function(
                func=partial(self.invoke, name),
                name=name,
                description=config.description,
                args_schema=CreatePlanInput if name == "create_plan" else UpdatePlanInput.model_json_schema(),
                metadata={"nexent_execute_on_host": True},
            )
            configs.append(config.model_copy(update={"source": "langchain", "metadata": tool, "usage": None}))
        return configs

    def classify_code_action(self, code):
        """Classify only the current model action, never historical user decisions."""
        from nexent.core.agents.contracts.host_actions import HostToolAction
        from tools.mcp.nl2agent.plan_policy import parse_plan_call, parse_plan_update_call

        creation = parse_plan_call(code)
        if creation is not None:
            plan, review = creation
            return HostToolAction("create_plan", {
                "title": plan.title,
                "steps": [
                    {"id": step.id, "title": step.title, "description": step.description,
                     **({"status": step.status} if step.status != "pending" else {})}
                    for step in plan.steps
                ],
                "require_confirmation": review,
            }, requires_interaction=review)
        revision = parse_plan_update_call(code)
        return (HostToolAction("update_plan", revision,
                               requires_interaction=revision.get("require_confirmation", True))
                if revision is not None else None)

    def validate_host_calls(self, calls, *, text_protocol, execution_tool, native_execution_tool):
        """Validate an exclusive current proposal before the runtime dispatches siblings."""
        from nexent.core.agents.contracts.host_actions import HostActionError
        from tools.mcp.nl2agent.plan_policy import build_plan, build_plan_revision

        handled = False
        for name, arguments in calls:
            if name == "create_plan" or (name == "update_plan" and ("title" in arguments or "steps" in arguments)):
                if text_protocol:
                    raise HostActionError("plan_call_invalid" if name == "create_plan" else "plan_mode_mismatch")
                if set(arguments) - {"title", "steps", "require_confirmation"}:
                    raise HostActionError("plan_call_invalid" if name == "create_plan" else "plan_arguments_invalid")
                if type(arguments.get("require_confirmation", True)) is not bool:
                    raise HostActionError("plan_confirmation_invalid")
                builder = build_plan if name == "create_plan" else build_plan_revision
                builder(arguments["title"], arguments["steps"])
                handled = True
            elif name in {execution_tool, native_execution_tool}:
                action = self.classify_code_action(arguments["code"])
                if action is not None:
                    if not text_protocol or name != execution_tool:
                        raise HostActionError("plan_mode_mismatch")
                    handled = True
            if handled and len(calls) != 1:
                raise HostActionError("plan_mixed_actions")
        return handled

    def close(self):
        with self._plan_lock:
            self._cleanup_plan()
            self._issued.clear()
            self._seen.clear()
            self._events.clear()
            self._sink = None
