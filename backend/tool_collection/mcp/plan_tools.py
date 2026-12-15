# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Model-selected plan proposals, execution registration and explicit progress updates.

Dependencies are injected; proposal decisions are not inferred from conversation forms.
"""

from __future__ import annotations

import json
import logging
from copy import deepcopy
from enum import Enum
from threading import RLock
from typing import Callable, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator
from pydantic.fields import FieldInfo
from smolagents.tools import Tool

from nexent.core.utils.observer import MessageObserver, ProcessType
from nexent.core.utils.tools_common_message import ToolCategory, ToolSign

logger = logging.getLogger("plan_tools")


def _local_optional_schema(schema):
    """Express optional scalar fields in the host tool bridge's nullable dialect."""
    for field in schema.get("properties", {}).values():
        variants = field.get("anyOf", [])
        non_null = [variant for variant in variants if variant.get("type") != "null"]
        if len(variants) == 2 and len(non_null) == 1:
            field.pop("anyOf")
            field.update(non_null[0])
            field["nullable"] = True


class PlanRegistrationRequired(RuntimeError):
    """A controlled lifecycle error, never a storage failure or implicit approval."""

    def __init__(self):
        super().__init__(
            "No active plan is registered in THIS run. History does not register an execution checklist. "
            "If the CURRENT user explicitly confirmed this plan, first call standalone "
            "create_plan(title=..., steps=[...], require_confirmation=False), preserving completed/skipped facts. "
            "Then use update_plan for actual progress. Do not request confirmation again. "
            "Without current confirmation, propose a plan for review instead."
        )


class UpdatePlanInput(BaseModel):
    """A progress transition or a complete structural replacement, never both."""

    model_config = ConfigDict(extra="forbid", strict=True, json_schema_extra=_local_optional_schema)
    step_id: Optional[str] = None
    status: Optional[Literal["pending", "in_progress", "completed", "skipped"]] = None
    title: Optional[str] = None
    steps: Optional[list] = None
    require_confirmation: StrictBool = True

    @model_validator(mode="after")
    def validate_operation(self):
        progress = self.step_id is not None or self.status is not None
        structure = self.title is not None or self.steps is not None
        if progress == structure:
            raise ValueError("Provide either step_id/status or title/steps")
        if progress and (not self.step_id or self.status is None or not self.require_confirmation):
            raise ValueError("Progress updates require step_id/status without a confirmation override")
        if structure and (self.title is None or self.steps is None):
            raise ValueError("Structural updates require a complete title and steps")
        return self


class PlanStatus(str, Enum):
    """Status of a plan step. Mirrors the Literal in PlanStep.status."""

    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    SKIPPED = "skipped"


class CreatePlanTool(Tool):
    """Backend operation for plan proposals and confirmed execution registration."""

    name = "create_plan"
    description = (
        "Propose a plan and end this turn for user review. For a plan explicitly confirmed "
        "in the current user turn, set require_confirmation=False to register it and execute directly."
    )
    description_zh = (
        "提出计划并结束本轮等待用户选择；本轮用户已确认计划时，设置require_confirmation=False登记后直接执行。"
    )

    inputs = {
        "title": {
            "type": "string",
            "description": "Short plan title",
            "description_zh": "简短的计划标题",
        },
        "steps": {
            "type": "array",
            "description": (
                "List of 1-32 steps. Each step is a dict with keys: "
                "id (str, e.g. 'step-1'), title (str, short), description (str)."
            ),
            "description_zh": (
                "1-32 个步骤的列表，每个步骤是字典，包含 id（字符串，如 step-1）、"
                "title（字符串，简短）、description（字符串，详细描述）三个键。"
            ),
        },
    }
    inputs["require_confirmation"] = {
        "type": "boolean",
        "nullable": True,
        "default": True,
        "description": "Default true: propose and finish. False: register the plan confirmed in the current turn and continue.",
        "description_zh": "默认true：提出计划并结束本轮。false：登记本轮用户已确认计划并继续执行。",
    }
    output_type = "object"

    category = ToolCategory.PLANNING.value
    tool_sign = ToolSign.PLAN_OPERATION.value

    def __init__(
        self,
        observer: MessageObserver = Field(description="Message observer", default=None, exclude=True),
        plan_repo: "object" = Field(description="PlanRepo for persisting plan state", default=None, exclude=True),
        on_plan_created: Callable = Field(
            description="Hook invoked after a plan is created", default=None, exclude=True
        ),
        get_conversation_id: Callable = Field(
            description="Returns the current conversation ID", default=None, exclude=True
        ),
        get_user_id: Callable = Field(description="Returns the current user ID", default=None, exclude=True),
    ) -> None:
        super().__init__()
        self.observer = None if isinstance(observer, FieldInfo) else observer
        self.plan_repo = None if isinstance(plan_repo, FieldInfo) else plan_repo
        self._on_plan_created = None if isinstance(on_plan_created, FieldInfo) else on_plan_created
        self._get_conversation_id = None if isinstance(get_conversation_id, FieldInfo) else get_conversation_id
        self._get_user_id = None if isinstance(get_user_id, FieldInfo) else get_user_id

    def forward(self, title: str, steps: list, require_confirmation: bool = True) -> dict:
        from nexent.core.agents.contracts.planning import build_plan

        if type(require_confirmation) is not bool:
            raise ValueError("require_confirmation must be a boolean")
        owner = getattr(self._on_plan_created, "__self__", None)
        if owner is not None and (
            getattr(owner, "current_plan", None) is not None or getattr(owner, "_checkpoint_plan_id", None) is not None
        ):
            raise RuntimeError("A plan is already registered; use update_plan for progress or structure changes")
        plan = build_plan(title, steps)
        if require_confirmation:
            # The local Runtime binding consumes a terminal receipt; a proposal
            # never installs an execution plan or writes an execution checkpoint.
            owner = getattr(self._on_plan_created, "__self__", None)
            if owner is None or not callable(getattr(owner, "_propose_plan", None)):
                raise RuntimeError("Plan review requires the root interactive agent")
            return owner._propose_plan(plan)
        owner = getattr(self._on_plan_created, "__self__", None)
        lock = getattr(owner, "_plan_lock", None) or RLock()
        with lock:
            from nexent.core.agents.contracts.planning import advance_plan

            advance_plan(plan)
            if self._on_plan_created is not None:
                self._on_plan_created(plan)
            _persist_plan(self, owner, plan)
            _emit_plan(self, owner, plan)
        return {"plan_id": plan.plan_id, "step_count": len(plan.steps)}


def _persist_plan(tool, owner, plan):
    if owner is not None and callable(getattr(owner, "_save_plan_checkpoint", None)):
        owner._save_plan_checkpoint()
    elif tool.plan_repo is not None:
        tool.plan_repo.save(
            plan.model_dump(),
            conversation_id=tool._get_conversation_id() if tool._get_conversation_id else 0,
            user_id=str(tool._get_user_id() if tool._get_user_id else "anonymous"),
        )


def _emit_plan_event(tool, owner, kind, content):
    emit = getattr(owner, "_emit_plan_event", None) if owner is not None else None
    if callable(emit):
        emit(kind, content)
    else:
        tool.observer.add_message("", kind, content)


def _emit_plan(tool, owner, plan):
    if tool.observer is None:
        return
    try:
        _emit_plan_event(
            tool,
            owner,
            ProcessType.PLAN,
            json.dumps(plan.model_dump(exclude={"current_step_index"}), ensure_ascii=False),
        )
    except Exception:
        if owner is not None:
            owner._plan_recoverable = False
        raise


class UpdatePlanTool(Tool):
    """Tool the LLM calls to update a plan step's status during execution."""

    name = "update_plan"
    description = (
        "Record progress with step_id/status, or replace structure with title/steps. Structural changes "
        "default to user review and end this turn. For a minor change only, set require_confirmation=False. "
        "Retain completed/skipped steps unchanged; optional statuses must match recorded progress."
    )
    description_zh = (
        "用step_id/status记录进度，或用title/steps调整完整结构；结构调整默认结束本轮等待重新确认。"
        "仅非重大局部调整可显式require_confirmation=False；保留已完成/跳过项，状态只能用于校验已记录事实。"
    )

    inputs = {
        "step_id": {
            "type": "string",
            "description": "Step id to update, e.g. 'step-2'",
            "description_zh": "要更新的步骤 id，如 'step-2'",
        },
        "status": {
            "type": "string",
            "enum": [s.value for s in PlanStatus],
            "description": "New status: in_progress when starting, completed when done, skipped if no longer needed",
            "description_zh": "新状态：开始时为 in_progress，完成时为 completed，不再需要时为 skipped",
        },
    }
    for _field in inputs.values():
        _field["nullable"] = True
    inputs.update(
        {
            "title": {"type": "string", "nullable": True, "description": "Complete revised plan title"},
            "steps": {
                "type": "array",
                "nullable": True,
                "description": "Complete revised steps with id/title/description and optional matching status assertions, retaining terminal work",
            },
            "require_confirmation": {
                "type": "boolean",
                "nullable": True,
                "description": "Default true for structural review; false only for minor changes",
            },
        }
    )
    output_type = "object"

    category = ToolCategory.PLANNING.value
    tool_sign = ToolSign.PLAN_OPERATION.value
    emit_tool_event = False

    def __init__(
        self,
        observer: MessageObserver = Field(description="Message observer", default=None, exclude=True),
        plan_repo: "object" = Field(description="PlanRepo for persisting plan state", default=None, exclude=True),
        on_step_updated: Callable = Field(
            description="Hook invoked after a step's status changes", default=None, exclude=True
        ),
        get_conversation_id: Callable = Field(
            description="Returns the current conversation ID", default=None, exclude=True
        ),
        get_user_id: Callable = Field(description="Returns the current user ID", default=None, exclude=True),
    ) -> None:
        super().__init__()
        self.observer = None if isinstance(observer, FieldInfo) else observer
        self.plan_repo = None if isinstance(plan_repo, FieldInfo) else plan_repo
        self._on_step_updated = None if isinstance(on_step_updated, FieldInfo) else on_step_updated
        self._get_conversation_id = None if isinstance(get_conversation_id, FieldInfo) else get_conversation_id
        self._get_user_id = None if isinstance(get_user_id, FieldInfo) else get_user_id

    def forward(
        self,
        step_id: Optional[str] = None,
        status: Optional[str] = None,
        title: Optional[str] = None,
        steps: Optional[list] = None,
        require_confirmation: bool = True,
    ) -> dict:
        from nexent.core.agents.contracts.planning import advance_plan

        arguments = UpdatePlanInput(
            step_id=step_id, status=status, title=title, steps=steps, require_confirmation=require_confirmation
        )
        if arguments.steps is not None:
            return self._revise(arguments.title, arguments.steps, arguments.require_confirmation)
        new_status = PlanStatus(status).value
        owner = getattr(self._on_step_updated, "__self__", None)
        lock = getattr(owner, "_plan_lock", None) or RLock()
        with lock:
            if owner is not None and hasattr(owner, "_checkpoint_plan_id") and not owner._checkpoint_plan_id:
                raise PlanRegistrationRequired()
            plan = getattr(owner, "current_plan", None) if owner else None
            if (
                plan is not None
                and hasattr(owner, "_checkpoint_plan_id")
                and owner._checkpoint_plan_id != plan.plan_id
            ):
                raise RuntimeError("Plan does not match the active owner")
            if plan is None and owner is not None and callable(getattr(owner, "_restore_plan_checkpoint", None)):
                plan = owner._restore_plan_checkpoint()
                if plan is not None:
                    _emit_plan(self, owner, plan)
            if plan is None:
                if getattr(owner, "_checkpoint_plan_id", None) is not None:
                    raise RuntimeError(
                        "No active plan can be recovered in this run; stop and restart "
                        "from the confirmed plan in a new run."
                    )
                raise RuntimeError(
                    "No active plan; register the confirmed plan with create_plan(require_confirmation=False)"
                )
            candidate = deepcopy(plan)
            target = next((step for step in candidate.steps if step.id == step_id), None)
            if target is None:
                raise ValueError("Unknown plan step ID")
            old_status = target.status
            if old_status == new_status:
                return {"step_id": step_id, "status": new_status, "previous_status": old_status}
            if old_status in {"completed", "skipped"} or new_status == "pending":
                raise ValueError("Cannot reset a terminal step or regress work to pending")
            if new_status == "in_progress" and candidate.steps[candidate.current_step_index].id != step_id:
                raise ValueError("Only the current step can be in progress")
            target.status = new_status
            advance_plan(candidate)
            if self._on_step_updated is not None:
                self._on_step_updated(candidate, step_id, new_status)
            _persist_plan(self, owner, candidate)
            changes = [
                (step.id, step.status)
                for step, previous in zip(candidate.steps, plan.steps)
                if step.status != previous.status
            ]
            changes.sort(key=lambda item: item[0] != step_id)
            try:
                if self.observer is not None:
                    for changed_id, changed_status in changes:
                        _emit_plan_event(
                            self,
                            owner,
                            ProcessType.PLAN_STEP_UPDATE,
                            json.dumps({"step_id": changed_id, "status": changed_status}, ensure_ascii=False),
                        )
            except Exception:
                if owner is not None:
                    owner._plan_recoverable = False
                raise
            return {"step_id": step_id, "status": new_status, "previous_status": old_status}

    def _revise(self, title: str, steps: list, require_confirmation: bool) -> dict:
        from nexent.core.agents.contracts.planning import (
            advance_plan,
            build_plan_revision,
        )

        candidate = build_plan_revision(title, steps)
        owner = getattr(self._on_step_updated, "__self__", None)
        lock = getattr(owner, "_plan_lock", None) or RLock()
        with lock:
            if owner is None or getattr(owner, "_plan_closed", False):
                raise RuntimeError("No active plan owner")
            if hasattr(owner, "_checkpoint_plan_id") and not owner._checkpoint_plan_id:
                raise PlanRegistrationRequired()
            plan = owner.current_plan
            if plan is None:
                plan = owner._restore_plan_checkpoint()
            if plan is None:
                if getattr(owner, "_checkpoint_plan_id", None) is not None:
                    raise RuntimeError(
                        "No active plan can be recovered in this run; stop and restart "
                        "from the confirmed plan in a new run."
                    )
                raise RuntimeError("No active plan; register the confirmed plan first")
            if hasattr(owner, "_checkpoint_plan_id") and owner._checkpoint_plan_id != plan.plan_id:
                raise RuntimeError("Plan does not match the active owner")
            previous_by_id = {step.id: step for step in plan.steps}
            for supplied in steps:
                if "status" not in supplied:
                    continue
                previous = previous_by_id.get(supplied["id"])
                expected = previous.status if previous is not None else "pending"
                unfinished_hint = (
                    previous is not None
                    and expected in {"pending", "in_progress"}
                    and supplied["status"] in {"pending", "in_progress"}
                )
                if supplied["status"] != expected and not unfinished_hint:
                    raise ValueError(
                        "Status assertions must match recorded progress; use step_id/status to record changes"
                    )
            proposed = {step.id: step for step in candidate.steps}
            for previous in plan.steps:
                following = proposed.get(previous.id)
                same = following is not None and (following.title, following.description) == (
                    previous.title,
                    previous.description,
                )
                if previous.status in {"completed", "skipped"} and not same:
                    raise ValueError("Retain completed and skipped steps unchanged")
                if same and previous.status in {"completed", "skipped"}:
                    following.status = previous.status
            if require_confirmation:
                for step in candidate.steps:
                    if step.status not in {"completed", "skipped"}:
                        step.status = "pending"
                candidate.current_step_index = next(
                    (i for i, step in enumerate(candidate.steps) if step.status not in {"completed", "skipped"}),
                    len(candidate.steps),
                )
                return owner._propose_plan(candidate)
            candidate.plan_id = plan.plan_id
            advance_plan(candidate)
            if candidate == plan:
                return {"plan_id": plan.plan_id, "updated": False, "requires_confirmation": False}
            self._on_step_updated(candidate, "", "")
            _persist_plan(self, owner, candidate)
            _emit_plan(self, owner, candidate)
            return {"plan_id": candidate.plan_id, "updated": True, "requires_confirmation": False}


__all__ = [
    "PlanStatus",
    "CreatePlanTool",
    "UpdatePlanTool",
    "create_plan",
    "update_plan",
]


def create_plan(title: str, steps: list, require_confirmation: bool = True):
    """Propose a plan or register the plan confirmed in the current user turn."""
    from infrastructure.planning_tool_context import require_planning_context

    context = require_planning_context()
    with context._plan_lock:
        context.require_active()
        result = context.create_tool.forward(title, steps, require_confirmation)
        return context.issue_receipt("create_plan", result)


def update_plan(
    step_id: Optional[str] = None,
    status: Optional[str] = None,
    title: Optional[str] = None,
    steps: Optional[list] = None,
    require_confirmation: bool = True,
):
    """Record progress or revise structure through the trusted current Runtime owner."""
    from infrastructure.planning_tool_context import require_planning_context

    context = require_planning_context()
    with context._plan_lock:
        context.require_active()
        result = context.update_tool.forward(step_id, status, title, steps, require_confirmation)
        return context.issue_receipt("update_plan", result)
