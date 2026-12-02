# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from contracts.agent import WorkbenchSessionConfig
from contracts.constants.environment import AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS, AGENT_AUTOMATION_MIN_INTERVAL_SECONDS
from management.db.automation import repository as agent_automation_db
from management.db.conversation.repository import get_conversation
from management.services.conversation.service import (
    create_new_conversation,
    update_conversation_agent_id_service,
)
from management.services.automation import agent_identity as agent_identity_adapter
from management.services.automation.capabilities import resolve_agent_capabilities, validate_bindings_available
from management.services.automation.conversation import automation_conversation_adapter
from contracts.errors.exceptions import AutomationCapabilityBindingInvalidError, AutomationCapabilityNotReadyError, AutomationConversationAlreadyBoundError, AutomationNotFoundError, AutomationScheduleInvalidError
from management.services.automation.intent import AutomationIntentContext, automation_intent_analyzer
from contracts.automation import AutomationProposalConfirmRequest, AutomationProposalCreateRequest, AutomationProposalPatchRequest, AutomationProposalStatus, AutomationRunStatus, AutomationSource, AutomationTaskCreateRequest, AutomationTaskPatchRequest, AutomationTaskStatus, CapabilityBinding, ScheduleTrigger
from management.services.automation.prompt import (
    AutomationPromptContext,
    AutomationTaskContent,
    automation_prompt_generator,
    detect_instruction_language,
)
from management.services.automation.scheduler import compute_next_fire_at, is_valid_cron_expression

logger = logging.getLogger("agent_automation.facade")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime | str) -> datetime:
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _json(data: Any) -> Any:
    if hasattr(data, "model_dump"):
        return data.model_dump(mode="json")
    if isinstance(data, list):
        return [_json(item) for item in data]
    return data


def _agent_reference(task: Dict[str, Any]) -> tuple[int, int]:
    return int(task["agent_id"]), int(task.get("agent_version_no") or 0)


def _enrich_tasks_with_agent_names(
    tasks: List[Dict[str, Any]],
    tenant_id: str,
    user_id: str,
) -> List[Dict[str, Any]]:
    if not tasks:
        return []
    try:
        names = agent_identity_adapter.resolve_agent_display_names(
            [_agent_reference(task) for task in tasks],
            tenant_id,
        )
    except Exception:
        logger.warning("Failed to resolve Agent display names", exc_info=True)
        names = {}
    try:
        active_run_task_ids = agent_automation_db.get_active_run_task_ids(
            [int(task["task_id"]) for task in tasks],
            tenant_id,
            user_id,
        )
    except Exception:
        logger.warning("Failed to resolve active automation runs", exc_info=True)
        active_run_task_ids = set()
    enriched = []
    for task in tasks:
        snapshot = task.get("runtime_snapshot") or {}
        agent_id, version_no = _agent_reference(task)
        agent_name = (
            names.get((agent_id, version_no))
            or snapshot.get("display_name")
            or snapshot.get("name")
            or f"Agent #{agent_id}"
        )
        public_task = task
        if agent_automation_db.WORKBENCH_EXECUTION_KEY in snapshot:
            public_task = {
                **task, "runtime_snapshot": {
                    key: value for key, value in snapshot.items()
                    if key != agent_automation_db.WORKBENCH_EXECUTION_KEY
                },
            }
        enriched.append({
            **public_task,
            "agent_name": agent_name,
            "is_running": int(task["task_id"]) in active_run_task_ids,
        })
    return enriched


def _enrich_task_with_agent_name(task: Dict[str, Any], tenant_id: str, user_id: str) -> Dict[str, Any]:
    return _enrich_tasks_with_agent_names([task], tenant_id, user_id)[0]


def _paginate(items: List[Dict[str, Any]], page: int, page_size: int) -> Dict[str, Any]:
    start = (page - 1) * page_size
    return {
        "items": items[start:start + page_size],
        "total": len(items),
        "page": page,
        "page_size": page_size,
    }


def _parse_trigger(raw: Dict[str, Any] | ScheduleTrigger) -> ScheduleTrigger:
    return raw if isinstance(raw, ScheduleTrigger) else ScheduleTrigger.model_validate(raw)


def _proposal_response_from_row(proposal: Dict[str, Any]) -> Dict[str, Any]:
    proposed_task = proposal.get("proposed_task") or {}
    public_task = {
        key: value for key, value in proposed_task.items() if not key.startswith("_")
    }
    resolution = proposal.get("capability_resolution") or {}
    return {
        "proposal_id": proposal["proposal_id"],
        "conversation_id": proposal["conversation_id"],
        "confidence": 1.0,
        "executable": bool(resolution.get("executable", True)),
        "task": public_task,
        "capability_resolution": resolution,
        "intent_analysis_source": "existing",
        "task_content_source": "existing",
    }


def _validate_schedule_policy(trigger: ScheduleTrigger) -> None:
    if trigger.mode.value == "ONCE" and _as_utc(trigger.start_at) <= _utcnow():
        raise AutomationScheduleInvalidError(
            "Automation execution time must be in the future.",
            details={"start_at": trigger.start_at.isoformat()},
        )
    if trigger.rule_type.value == "CRON" and not is_valid_cron_expression(trigger.cron_expr or ""):
        raise AutomationScheduleInvalidError(
            "Automation cron expression is invalid.",
            details={"cron_expr": trigger.cron_expr},
        )
    if (
        trigger.rule_type.value == "INTERVAL"
        and trigger.interval_seconds is not None
        and trigger.interval_seconds < AGENT_AUTOMATION_MIN_INTERVAL_SECONDS
    ):
        raise AutomationScheduleInvalidError(
            f"Automation interval must be at least {AGENT_AUTOMATION_MIN_INTERVAL_SECONDS} seconds.",
            details={
                "min_interval_seconds": AGENT_AUTOMATION_MIN_INTERVAL_SECONDS,
                "interval_seconds": trigger.interval_seconds,
            },
        )


class AgentAutomationFacade:
    async def create_proposal(
        self,
        request: AutomationProposalCreateRequest,
        tenant_id: str,
        user_id: str,
        *,
        persist_conversation_exchange: bool = True,
        source_message_id: Optional[int] = None,
        force_llm: bool = False,
    ) -> Dict[str, Any]:
        if source_message_id is not None:
            existing = agent_automation_db.get_proposal_by_source_message(
                source_message_id,
                tenant_id,
                user_id,
            )
            if existing:
                return _proposal_response_from_row(existing)
        try:
            parsed = await automation_intent_analyzer.analyze(AutomationIntentContext(
                tenant_id=tenant_id,
                user_id=user_id,
                message=request.message,
                timezone=request.timezone,
                model_id=request.model_id,
                force_llm=force_llm,
            ))
        except ValueError as exc:
            raise AutomationScheduleInvalidError(
                f"无法解析任务执行时间：{exc}",
                details={"input": request.message, "timezone": request.timezone},
            ) from exc
        if not parsed.get("is_automation_intent"):
            return {
                "proposal_id": None,
                "conversation_id": request.conversation_id,
                "confidence": parsed.get("confidence", 0),
                "executable": False,
                "task": None,
                "capability_resolution": None,
                "intent_analysis_source": parsed.get("analysis_source", "rule"),
                "task_content_source": parsed.get("task_content_source"),
            }
        if parsed.get("schedule_error") or not parsed.get("schedule_trigger"):
            raise AutomationScheduleInvalidError(
                parsed.get("schedule_error") or "Unable to determine the automation schedule.",
                details={
                    "input": request.message,
                    "timezone": request.timezone,
                    "missing_fields": parsed.get("missing_fields") or [],
                    "clarification_question": parsed.get("clarification_question"),
                },
            )
        _validate_schedule_policy(parsed["schedule_trigger"])

        if parsed.get("task_content_generated"):
            task_content = AutomationTaskContent(
                title=parsed["title"],
                instruction=parsed["instruction"],
            )
        else:
            task_content = await automation_prompt_generator.generate_task_content(AutomationPromptContext(
                tenant_id=tenant_id,
                instruction=parsed["instruction"],
                language=detect_instruction_language(parsed["instruction"]),
            ))

        conversation_id = request.conversation_id
        if conversation_id is None:
            conversation = create_new_conversation(
                task_content.title,
                user_id,
                agent_id=request.agent_id,
            )
            conversation_id = conversation["conversation_id"]
        else:
            conversation = get_conversation(conversation_id, user_id)
        if not conversation:
            raise AutomationNotFoundError("Conversation does not exist or is not accessible.")
        if conversation_id == request.conversation_id:
            update_conversation_agent_id_service(
                conversation_id,
                request.agent_id,
                user_id,
            )
        if agent_automation_db.get_task_by_conversation(conversation_id, user_id):
            raise AutomationConversationAlreadyBoundError("Conversation already has an active automation task.")

        resolution = await resolve_agent_capabilities(
            agent_id=request.agent_id,
            tenant_id=tenant_id,
            user_id=user_id,
            instruction=task_content.instruction,
            version_no=request.agent_version_no or 0,
        )
        agent_name = (
            resolution.agent_snapshot.get("display_name")
            or resolution.agent_snapshot.get("name")
            or f"Agent #{request.agent_id}"
        )
        proposed_task = {
            "title": task_content.title,
            "instruction": task_content.instruction,
            "original_instruction": parsed["instruction"],
            "agent_id": request.agent_id,
            "agent_name": agent_name,
            "agent_version_no": request.agent_version_no,
            "model_id": request.model_id,
            "tool_params": request.tool_params,
            "schedule_trigger": parsed["schedule_trigger"].model_dump(mode="json"),
        }
        proposal_values = {
            "tenant_id": tenant_id,
            "user_id": user_id,
            "conversation_id": conversation_id,
            "agent_id": request.agent_id,
            "source_message_id": source_message_id,
            "proposed_task": proposed_task,
            "capability_resolution": resolution.model_dump(mode="json"),
            "status": AutomationProposalStatus.PENDING.value,
            "expires_at": _utcnow() + timedelta(hours=24),
        }
        try:
            proposal = agent_automation_db.create_proposal(proposal_values, user_id)
        except IntegrityError:
            if source_message_id is not None:
                existing = agent_automation_db.get_proposal_by_source_message(
                    source_message_id,
                    tenant_id,
                    user_id,
                )
                if existing:
                    return _proposal_response_from_row(existing)
            raise
        response = {
            "proposal_id": proposal["proposal_id"],
            "conversation_id": conversation_id,
            "confidence": parsed["confidence"],
            "executable": resolution.executable,
            "task": proposed_task,
            "capability_resolution": resolution.model_dump(mode="json"),
            "intent_analysis_source": parsed.get("analysis_source", "rule"),
            "task_content_source": parsed.get("task_content_source", "rule"),
        }
        if persist_conversation_exchange:
            try:
                message_refs = automation_conversation_adapter.append_proposal_exchange(
                    conversation_id,
                    request.message,
                    response,
                    user_id,
                    tenant_id,
                )
                stored_task = {
                    **proposed_task,
                    "_conversation_message_id": message_refs["message_id"],
                    "_conversation_unit_id": message_refs["unit_id"],
                }
                agent_automation_db.update_proposal_task(
                    proposal["proposal_id"],
                    tenant_id,
                    user_id,
                    stored_task,
                )
            except Exception as exc:
                logger.warning("Failed to persist automation proposal card: %s", exc, exc_info=True)
        return response

    async def update_proposal(
        self,
        proposal_id: int,
        request: AutomationProposalPatchRequest,
        tenant_id: str,
        user_id: str,
    ) -> Dict[str, Any]:
        proposal = agent_automation_db.get_proposal(proposal_id, tenant_id, user_id)
        editable_statuses = {
            AutomationProposalStatus.PENDING.value,
            AutomationProposalStatus.ACCEPTED.value,
        }
        if not proposal or proposal["status"] not in editable_statuses:
            raise AutomationNotFoundError("Automation proposal does not exist or is not editable.")
        expires_at = proposal.get("expires_at")
        if (
            proposal["status"] == AutomationProposalStatus.PENDING.value
            and expires_at
            and _as_utc(expires_at) <= _utcnow()
        ):
            agent_automation_db.update_proposal_status(
                proposal_id,
                tenant_id,
                user_id,
                AutomationProposalStatus.EXPIRED.value,
            )
            raise AutomationNotFoundError("Automation proposal has expired.")

        proposed_task = dict(proposal["proposed_task"])
        if request.title is not None:
            proposed_task["title"] = request.title.strip()
        if request.instruction is not None:
            proposed_task["instruction"] = request.instruction.strip()
        if request.schedule_trigger is not None:
            _validate_schedule_policy(request.schedule_trigger)
            proposed_task["schedule_trigger"] = request.schedule_trigger.model_dump(mode="json")

        confirmed_task_id = None
        if proposal["status"] == AutomationProposalStatus.ACCEPTED.value:
            receipt = proposal.get("confirmed_task_id")
            task = (agent_automation_db.get_task(receipt, tenant_id, user_id) if receipt
                    else self.get_task_for_conversation(proposal["conversation_id"], tenant_id, user_id))
            if not task:
                raise AutomationNotFoundError("Confirmed automation task does not exist.")
            updated_task = await self.patch_task(
                task["task_id"],
                AutomationTaskPatchRequest(
                    title=request.title,
                    instruction=request.instruction,
                    schedule_trigger=request.schedule_trigger,
                ),
                tenant_id,
                user_id,
            )
            confirmed_task_id = updated_task["task_id"]
            resolution_data = (
                updated_task.get("capability_requirements")
                or proposal.get("capability_resolution")
                or {}
            )
            executable = True
        else:
            resolution = await resolve_agent_capabilities(
                agent_id=proposal["agent_id"],
                tenant_id=tenant_id,
                user_id=user_id,
                instruction=proposed_task["instruction"],
                version_no=proposed_task.get("agent_version_no") or 0,
            )
            resolution_data = resolution.model_dump(mode="json")
            executable = resolution.executable
        if not agent_automation_db.update_proposal(
            proposal_id,
            tenant_id,
            user_id,
            proposed_task,
            resolution_data,
            proposal["status"],
        ):
            raise AutomationNotFoundError("Automation proposal does not exist or is not editable.")

        public_task = {key: value for key, value in proposed_task.items() if not key.startswith("_")}
        public_task["agent_name"] = (
            (updated_task if confirmed_task_id is not None else {}).get("agent_name")
            or (resolution_data.get("agent_snapshot") or {}).get("display_name")
            or (resolution_data.get("agent_snapshot") or {}).get("name")
            or proposed_task.get("agent_name")
            or f"Agent #{proposal['agent_id']}"
        )
        response = {
            "proposal_id": proposal_id,
            "conversation_id": proposal["conversation_id"],
            "executable": executable,
            "task": public_task,
            "capability_resolution": resolution_data,
        }
        if confirmed_task_id is not None:
            response["confirmed_task_id"] = confirmed_task_id
        try:
            automation_conversation_adapter.update_proposal(
                proposed_task.get("_conversation_unit_id"),
                response,
                user_id,
            )
        except Exception as exc:
            logger.warning("Failed to persist updated automation proposal card: %s", exc, exc_info=True)
        return response

    async def confirm_proposal(
        self,
        proposal_id: int,
        request: AutomationProposalConfirmRequest,
        tenant_id: str,
        user_id: str,
    ) -> Dict[str, Any]:
        proposal = agent_automation_db.get_proposal(proposal_id, tenant_id, user_id)
        if proposal and proposal["status"] == AutomationProposalStatus.ACCEPTED.value:
            confirmed_task_id = proposal.get("confirmed_task_id")
            if confirmed_task_id:
                existing_task = agent_automation_db.get_task(confirmed_task_id, tenant_id, user_id)
                if existing_task is not None:
                    task = _enrich_task_with_agent_name(existing_task, tenant_id, user_id)
                    self._update_confirmed_card(proposal, task, user_id)
                    return task
        if not proposal or proposal["status"] != AutomationProposalStatus.PENDING.value:
            raise AutomationNotFoundError("Automation proposal does not exist or is not pending.")
        expires_at = proposal.get("expires_at")
        if expires_at and _as_utc(expires_at) <= _utcnow():
            agent_automation_db.update_proposal_status(
                proposal_id,
                tenant_id,
                user_id,
                AutomationProposalStatus.EXPIRED.value,
            )
            raise AutomationNotFoundError("Automation proposal has expired.")

        proposed_task = proposal["proposed_task"]
        instruction = request.instruction or proposed_task["instruction"]
        resolution = await resolve_agent_capabilities(
            agent_id=proposal["agent_id"],
            tenant_id=tenant_id,
            user_id=user_id,
            instruction=instruction,
            version_no=proposed_task.get("agent_version_no") or 0,
        )
        if not resolution.executable:
            raise AutomationCapabilityNotReadyError(
                "Required automation capabilities are not ready.",
                details=resolution.model_dump(mode="json"),
            )

        create_request = AutomationTaskCreateRequest(
            title=proposed_task["title"],
            agent_id=proposal["agent_id"],
            instruction=instruction,
            original_instruction=proposed_task.get("original_instruction") or instruction,
            schedule_trigger=_parse_trigger(proposed_task["schedule_trigger"]),
            conversation_id=proposal["conversation_id"],
            agent_version_no=proposed_task.get("agent_version_no"),
            model_id=proposed_task.get("model_id"),
            tool_params=proposed_task.get("tool_params"),
            capability_bindings=resolution.matched_capabilities,
        )
        task = await self.create_task(create_request, tenant_id, user_id, confirming_proposal=proposal)
        self._update_confirmed_card(proposal, task, user_id)
        return task

    @staticmethod
    def _update_confirmed_card(proposal: dict, task: dict, user_id: str) -> None:
        proposed_task = proposal["proposed_task"]
        public_task = {key: value for key, value in proposed_task.items() if not key.startswith("_")}
        public_task["agent_name"] = (
            task.get("agent_name")
            or proposed_task.get("agent_name")
            or f"Agent #{proposal['agent_id']}"
        )
        try:
            automation_conversation_adapter.update_proposal(
                proposed_task.get("_conversation_unit_id"),
                {
                    "proposal_id": proposal["proposal_id"],
                    "executable": True,
                    "task": public_task,
                    "capability_resolution": proposal["capability_resolution"],
                    "confirmed_task_id": task["task_id"],
                },
                user_id,
            )
        except Exception as exc:
            logger.warning("Failed to persist confirmed automation proposal card: %s", exc, exc_info=True)

    async def create_task(
        self,
        request: AutomationTaskCreateRequest,
        tenant_id: str,
        user_id: str,
        *,
        confirming_proposal: dict | None = None,
    ) -> Dict[str, Any]:
        trigger = request.schedule_trigger
        _validate_schedule_policy(trigger)
        conversation_id = request.conversation_id
        conversation = get_conversation(conversation_id, user_id)
        if not conversation:
            raise AutomationNotFoundError("Conversation does not exist or is not accessible.")

        if confirming_proposal is None and agent_automation_db.get_task_by_conversation(conversation_id, user_id):
            raise AutomationConversationAlreadyBoundError("Conversation already has an active automation task.")

        resolution = await resolve_agent_capabilities(
            agent_id=request.agent_id,
            tenant_id=tenant_id,
            user_id=user_id,
            instruction=request.instruction,
            version_no=request.agent_version_no or 0,
        )
        if not resolution.executable:
            raise AutomationCapabilityNotReadyError(
                "Required automation capabilities are not ready.",
                details=resolution.model_dump(mode="json"),
            )

        if request.capability_bindings:
            check = await validate_bindings_available(
                request.agent_id,
                tenant_id,
                user_id,
                request.instruction,
                [_json(binding) for binding in request.capability_bindings],
                request.agent_version_no or 0,
            )
            if check["unavailable_bindings"]:
                raise AutomationCapabilityBindingInvalidError(
                    "Submitted capability bindings are not available for this agent.",
                    details=check,
                )
            bindings = [_json(binding) for binding in request.capability_bindings]
        else:
            bindings = resolution.model_dump(mode="json")["matched_capabilities"]

        next_fire_at = compute_next_fire_at(trigger, _utcnow(), 0)
        runtime_snapshot = {
            **resolution.agent_snapshot,
            "display_name": (
                resolution.agent_snapshot.get("display_name")
                or resolution.agent_snapshot.get("name")
                or f"Agent #{request.agent_id}"
            ),
            "model_id": request.model_id,
            "tool_params": request.tool_params,
            "original_instruction": request.original_instruction or request.instruction,
        }
        workbench = agent_automation_db.workbench_execution_config(
            None, conversation.get("workbench_config"), conversation.get("workbench_config_version"),
        )
        if workbench is not None:
            try:
                config = WorkbenchSessionConfig.model_validate(workbench["config"])
            except ValidationError as exc:
                raise AutomationCapabilityNotReadyError(
                    "The configuration saved for this Workbench conversation is invalid.",
                ) from exc
            runtime_snapshot[agent_automation_db.WORKBENCH_EXECUTION_KEY] = {
                **workbench, "config": config.model_dump(mode="json"),
            }
        task_data = {
            "tenant_id": tenant_id,
            "user_id": user_id,
            "conversation_id": conversation_id,
            "agent_id": request.agent_id,
            "agent_version_no": request.agent_version_no,
            "title": request.title,
            "instruction": request.instruction,
            "status": AutomationTaskStatus.ACTIVE.value,
            "source": AutomationSource.CHAT_INTENT.value,
            "schedule_mode": trigger.mode.value,
            "schedule_rule_type": trigger.rule_type.value,
            "schedule_expr": trigger.cron_expr or str(trigger.interval_seconds or trigger.start_at),
            "schedule_config": trigger.model_dump(mode="json"),
            "capability_requirements": resolution.model_dump(mode="json"),
            "capability_bindings": bindings,
            "runtime_snapshot": runtime_snapshot,
            "timezone": trigger.timezone,
            "next_fire_at": next_fire_at,
            "fire_count": 0,
            "consecutive_failures": 0,
            "timeout_seconds": request.timeout_seconds or AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS,
            "overlap_policy": "SKIP",
            "misfire_policy": "SKIP" if trigger.mode.value == "RECURRING" else "RUN_ONCE",
        }
        try:
            if confirming_proposal is None:
                task = agent_automation_db.create_task(task_data, user_id)
            else:
                task = agent_automation_db.create_task_from_proposal(task_data, confirming_proposal, user_id)
        except IntegrityError as exc:
            constraint_name = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
            if constraint_name == "uq_agent_automation_conversation_active":
                raise AutomationConversationAlreadyBoundError(
                    "Conversation already has an active automation task."
                ) from exc
            raise
        return _enrich_task_with_agent_name(task, tenant_id, user_id)

    def list_tasks(
        self,
        tenant_id: str,
        user_id: str,
        status: Optional[str] = None,
        search: Optional[str] = None,
        agent_name: Optional[str] = None,
        page: Optional[int] = None,
        page_size: Optional[int] = None,
    ) -> Dict[str, Any] | List[Dict[str, Any]]:
        if status == "ENABLED":
            db_status = "ACTIVE"
        elif status == "RUNNING":
            db_status = None
        else:
            db_status = status
        needs_post_filter = status in {"ENABLED", "RUNNING"} or bool((agent_name or "").strip())
        if page is not None and page_size is not None and not needs_post_filter:
            paged = agent_automation_db.list_tasks_paginated(
                tenant_id,
                user_id,
                db_status,
                search,
                page,
                page_size,
            )
            return {
                **paged,
                "items": _enrich_tasks_with_agent_names(paged["items"], tenant_id, user_id),
            }

        tasks = agent_automation_db.list_tasks(tenant_id, user_id, db_status, search)
        enriched_tasks = _enrich_tasks_with_agent_names(tasks, tenant_id, user_id)
        if status == "ENABLED":
            enriched_tasks = [task for task in enriched_tasks if not task["is_running"]]
        elif status == "RUNNING":
            enriched_tasks = [task for task in enriched_tasks if task["is_running"]]
        normalized_agent_name = (agent_name or "").strip().casefold()
        if normalized_agent_name:
            enriched_tasks = [
                task for task in enriched_tasks
                if normalized_agent_name in str(task.get("agent_name") or "").casefold()
            ]
        if page is not None and page_size is not None:
            return _paginate(enriched_tasks, page, page_size)
        return enriched_tasks

    @staticmethod
    def _get_owned_task(task_id: int, tenant_id: str, user_id: str) -> Dict[str, Any]:
        task = agent_automation_db.get_task(task_id, tenant_id, user_id)
        if not task:
            raise AutomationNotFoundError("Automation task not found.")
        return task

    def get_task(self, task_id: int, tenant_id: str, user_id: str) -> Dict[str, Any]:
        task = self._get_owned_task(task_id, tenant_id, user_id)
        return _enrich_task_with_agent_name(task, tenant_id, user_id)

    def get_task_for_conversation(
        self,
        conversation_id: int,
        tenant_id: str,
        user_id: str,
    ) -> Optional[Dict[str, Any]]:
        task = agent_automation_db.get_task_by_conversation(conversation_id, user_id)
        return _enrich_task_with_agent_name(task, tenant_id, user_id) if task else None

    async def patch_task(
        self,
        task_id: int,
        request: AutomationTaskPatchRequest,
        tenant_id: str,
        user_id: str,
    ) -> Dict[str, Any]:
        task = self._get_owned_task(task_id, tenant_id, user_id)
        values: Dict[str, Any] = {}
        instruction = request.instruction or task["instruction"]
        if request.title is not None:
            values["title"] = request.title
        if request.instruction is not None:
            values["instruction"] = request.instruction
        if request.timeout_seconds is not None:
            values["timeout_seconds"] = request.timeout_seconds
        if request.model_id is not None or request.tool_params is not None:
            snapshot = dict(task.get("runtime_snapshot") or {})
            if request.model_id is not None:
                snapshot["model_id"] = request.model_id
            if request.tool_params is not None:
                snapshot["tool_params"] = request.tool_params
            values["runtime_snapshot"] = snapshot
        if request.schedule_trigger is not None:
            trigger = request.schedule_trigger
            _validate_schedule_policy(trigger)
            values.update({
                "schedule_mode": trigger.mode.value,
                "schedule_rule_type": trigger.rule_type.value,
                "schedule_expr": trigger.cron_expr or str(trigger.interval_seconds or trigger.start_at),
                "schedule_config": trigger.model_dump(mode="json"),
                "timezone": trigger.timezone,
                "next_fire_at": compute_next_fire_at(trigger, _utcnow(), int(task.get("fire_count") or 0)),
            })
        if request.instruction is not None or request.capability_bindings is not None:
            resolution = await resolve_agent_capabilities(
                task["agent_id"], tenant_id, user_id, instruction, task.get("agent_version_no") or 0)
            if not resolution.executable:
                raise AutomationCapabilityNotReadyError(
                    "Required automation capabilities are not ready.",
                    details=resolution.model_dump(mode="json"),
                )
            values["capability_requirements"] = resolution.model_dump(mode="json")
            values["capability_bindings"] = (
                _json(request.capability_bindings)
                if request.capability_bindings
                else resolution.model_dump(mode="json")["matched_capabilities"]
            )
            snapshot = dict(values.get("runtime_snapshot") or task.get("runtime_snapshot") or {})
            snapshot.update(resolution.agent_snapshot)
            if request.instruction is not None:
                snapshot["original_instruction"] = request.instruction
            values["runtime_snapshot"] = snapshot
        updated = agent_automation_db.update_task(task_id, tenant_id, user_id, values)
        if not updated:
            raise AutomationNotFoundError("Automation task not found.")
        return _enrich_task_with_agent_name(updated, tenant_id, user_id)

    def pause_task(self, task_id: int, tenant_id: str, user_id: str) -> Dict[str, Any]:
        task = agent_automation_db.update_task(
            task_id,
            tenant_id,
            user_id,
            {"status": AutomationTaskStatus.PAUSED.value},
        )
        if not task:
            raise AutomationNotFoundError("Automation task not found.")
        return _enrich_task_with_agent_name(task, tenant_id, user_id)

    def resume_task(self, task_id: int, tenant_id: str, user_id: str) -> Dict[str, Any]:
        task = self.get_task(task_id, tenant_id, user_id)
        trigger = _parse_trigger(task["schedule_config"])
        next_fire_at = compute_next_fire_at(trigger, _utcnow(), int(task.get("fire_count") or 0))
        if next_fire_at is None:
            raise AutomationScheduleInvalidError("Automation task has no future fire time.")
        updated = agent_automation_db.update_task(task_id, tenant_id, user_id, {
            "status": AutomationTaskStatus.ACTIVE.value,
            "next_fire_at": next_fire_at,
        })
        if not updated:
            raise AutomationNotFoundError("Automation task not found.")
        return _enrich_task_with_agent_name(updated, tenant_id, user_id)

    async def delete_task(self, task_id: int, tenant_id: str, user_id: str) -> bool:
        task = self.get_task(task_id, tenant_id, user_id)
        await self._cancel_active_runs_for_conversation(
            task["conversation_id"],
            user_id,
            tenant_id,
            "Automation task was deleted.",
        )
        if not agent_automation_db.soft_delete_task(task_id, tenant_id, user_id):
            raise AutomationNotFoundError("Automation task not found.")
        return True

    def list_runs(
        self,
        task_id: int,
        tenant_id: str,
        user_id: str,
        page: Optional[int] = None,
        page_size: Optional[int] = None,
    ) -> Dict[str, Any] | List[Dict[str, Any]]:
        self.get_task(task_id, tenant_id, user_id)
        if page is not None and page_size is not None:
            return agent_automation_db.list_runs_paginated(task_id, tenant_id, user_id, page, page_size)
        return agent_automation_db.list_runs(task_id, tenant_id, user_id)

    async def run_task_now(self, task_id: int, tenant_id: str, user_id: str) -> Dict[str, Any]:
        task = self._get_owned_task(task_id, tenant_id, user_id)
        from management.services.automation.runner import agent_automation_runner
        return await agent_automation_runner.execute_task(task, trigger_type="MANUAL")

    async def cancel_run(self, run_id: int, tenant_id: str, user_id: str) -> Dict[str, Any]:
        run, stop_target = self.prepare_run_cancellation(run_id, tenant_id, user_id)
        if stop_target is not None:
            from management.services.automation.runner import agent_automation_runner
            await agent_automation_runner.cancel_runtime_run(
                stop_target.get("runtime_run_id"), stop_target["conversation_id"], user_id, tenant_id,
            )
        return run

    def prepare_run_cancellation(self, run_id: int, tenant_id: str, user_id: str) -> tuple[dict, dict | None]:
        run = agent_automation_db.get_run(run_id, tenant_id, user_id)
        if not run:
            raise AutomationNotFoundError("Automation run not found.")

        if run["status"] not in {AutomationRunStatus.QUEUED.value, AutomationRunStatus.RUNNING.value}:
            return run, None

        from management.services.automation.runner import agent_automation_runner

        if run.get("projection_message_index") is not None:
            canceled = agent_automation_db.cancel_run(
                run_id, tenant_id, user_id, "Automation run was canceled by user.",
            )
            return (
                canceled or agent_automation_db.get_run(run_id, tenant_id, user_id) or run,
                run if canceled else None,
            )
        task = self.get_task(run["task_id"], tenant_id, user_id)
        canceled, won = agent_automation_runner.cancel_run_by_user(run, task)
        return canceled, run if won else None


    def delete_run(self, run_id: int, tenant_id: str, user_id: str) -> bool:
        run = agent_automation_db.get_run(run_id, tenant_id, user_id)
        if not run:
            raise AutomationNotFoundError("Automation run not found.")

        terminal_statuses = {
            AutomationRunStatus.SUCCEEDED.value,
            AutomationRunStatus.FAILED.value,
            AutomationRunStatus.SKIPPED.value,
            AutomationRunStatus.CANCELED.value,
            AutomationRunStatus.TIMEOUT.value,
        }
        if run["status"] not in terminal_statuses:
            raise AutomationScheduleInvalidError(
                "Active automation runs must be canceled before deletion."
            )

        deleted = agent_automation_db.soft_delete_run(
            run_id,
            tenant_id,
            user_id,
            list(terminal_statuses),
        )
        if not deleted:
            raise AutomationNotFoundError("Automation run not found or no longer deletable.")

        remaining_runs = agent_automation_db.list_runs(
            run["task_id"],
            tenant_id,
            user_id,
            limit=1,
        )
        latest_run = remaining_runs[0] if remaining_runs else None
        agent_automation_db.update_task(
            run["task_id"],
            tenant_id,
            user_id,
            {
                "last_run_status": latest_run.get("status") if latest_run else None,
                "last_error": latest_run.get("error_message") if latest_run else None,
            },
        )
        return True

    async def on_conversation_deleted(self, conversation_id: int, user_id: str, tenant_id: str) -> int:
        await self._cancel_active_runs_for_conversation(
            conversation_id,
            user_id,
            tenant_id,
            "Conversation was deleted.",
        )
        return agent_automation_db.soft_delete_task_by_conversation(conversation_id, user_id)

    async def _cancel_active_runs_for_conversation(self, conversation_id: int, user_id: str, tenant_id: str, reason: str) -> None:
        await self._request_conversation_stop(conversation_id, user_id, tenant_id)
        agent_automation_db.cancel_runs_by_conversation(conversation_id, user_id, tenant_id, reason)

    async def _request_conversation_stop(self, conversation_id: int, user_id: str, tenant_id: str) -> None:
        from management.services.automation.runner import agent_automation_runner

        try:
            await agent_automation_runner.cancel_for_conversation(conversation_id, user_id, tenant_id)
        except Exception:
            logger.warning("Unable to request automation cancellation for conversation_id=%s", conversation_id)


agent_automation_facade = AgentAutomationFacade()
