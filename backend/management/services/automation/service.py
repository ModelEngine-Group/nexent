# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
from infrastructure.rdb import automation_execution
from infrastructure.rdb import automation_proposal_store
from infrastructure.rdb import workbench_mounts
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy.exc import IntegrityError

from tools.automation.execution import prepare_run_cancellation
from tools.automation.confirmation import build_task_record, confirm_proposal, confirmed_card_payload
from tools.automation.schedule import validate_schedule_policy
from tools.automation.proposal import create_proposal
from management.db.automation import repository as agent_automation_db
from management.db.conversation.repository import get_conversation
from management.services.conversation.service import (
    create_new_conversation,
    get_conversation_history_service,
    update_conversation_agent_id_service,
)
from infrastructure.rdb import automation_agent_identity as agent_identity_adapter
from management.services.automation.capabilities import resolve_agent_capabilities, validate_bindings_available
from management.services.automation.conversation import automation_conversation_adapter
from contracts.errors.exceptions import AutomationCapabilityBindingInvalidError, AutomationCapabilityNotReadyError, AutomationConversationAlreadyBoundError, AutomationNotFoundError, AutomationScheduleInvalidError
from management.services.automation.intent.service import automation_intent_analyzer
from contracts.agent.automation import AutomationProposalConfirmRequest, AutomationProposalCreateRequest, AutomationProposalPatchRequest, AutomationProposalStatus, AutomationRunStatus, AutomationTaskCreateRequest, AutomationTaskPatchRequest, AutomationTaskStatus, ScheduleTrigger
from management.services.automation.prompt import (
    automation_prompt_generator,
)
from tools.automation.schedule import compute_next_fire_at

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
        names, deleted_references = agent_identity_adapter.resolve_agent_identities(
            [_agent_reference(task) for task in tasks],
            tenant_id,
        )
    except Exception:
        logger.warning("Failed to resolve Agent display names", exc_info=True)
        names = {}
        deleted_references = set()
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
        if workbench_mounts.WORKBENCH_EXECUTION_KEY in snapshot:
            public_task = {
                **task, "runtime_snapshot": {
                    key: value for key, value in snapshot.items()
                    if key != workbench_mounts.WORKBENCH_EXECUTION_KEY
                },
            }
        enriched.append({
            **public_task,
            "agent_name": agent_name,
            "agent_deleted": (agent_id, version_no) in deleted_references,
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


def _validate_schedule_policy(trigger: ScheduleTrigger) -> None:
    validate_schedule_policy(trigger, _utcnow())


def _prepare_proposal_conversation(request: AutomationProposalCreateRequest, title: str, user_id: str) -> int:
    conversation_id = request.conversation_id
    if conversation_id is None:
        conversation = create_new_conversation(
            title,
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
    return conversation_id


def _persist_proposal_exchange(request, response, proposed_task, tenant_id, user_id):
    try:
        message_refs = automation_conversation_adapter.append_proposal_exchange(
            response["conversation_id"],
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
            response["proposal_id"],
            tenant_id,
            user_id,
            stored_task,
        )
    except Exception as exc:
        logger.warning("Failed to persist automation proposal card: %s", exc, exc_info=True)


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
        return await create_proposal(
            request, tenant_id, user_id, store=automation_proposal_store, tasks=automation_execution, source_message_id=source_message_id,
            force_llm=force_llm, analyze=automation_intent_analyzer.analyze,
            generate_content=automation_prompt_generator.generate_task_content,
            resolve_capabilities=resolve_agent_capabilities, prepare_conversation=_prepare_proposal_conversation,
            validate_schedule=_validate_schedule_policy, clock=_utcnow,
            persist_exchange=_persist_proposal_exchange if persist_conversation_exchange else None,
        )

    async def update_proposal(
        self,
        proposal_id: int,
        request: AutomationProposalPatchRequest,
        tenant_id: str,
        user_id: str,
    ) -> Dict[str, Any]:
        proposal = automation_proposal_store.get_proposal(proposal_id, tenant_id, user_id)
        editable_statuses = {
            AutomationProposalStatus.PENDING.value,
            AutomationProposalStatus.ACCEPTED.value,
        }
        if proposal and proposal["status"] == AutomationProposalStatus.EXPIRED.value:
            raise AutomationNotFoundError.expired_proposal()
        if not proposal or proposal["status"] not in editable_statuses:
            raise AutomationNotFoundError("Automation proposal does not exist or is not editable.")
        expires_at = proposal.get("expires_at")
        if (
            proposal["status"] == AutomationProposalStatus.PENDING.value
            and expires_at
            and _as_utc(expires_at) <= _utcnow()
        ):
            automation_proposal_store.update_proposal_status(
                proposal_id,
                tenant_id,
                user_id,
                AutomationProposalStatus.EXPIRED.value,
            )
            raise AutomationNotFoundError.expired_proposal()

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
            task = (automation_execution.get_task(receipt, tenant_id, user_id) if receipt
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
            "expires_at": _as_utc(expires_at).isoformat() if expires_at else None,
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
        return await confirm_proposal(
            proposal_id, request, tenant_id, user_id, store=automation_proposal_store, tasks=automation_execution,
            enrich_task=_enrich_task_with_agent_name, update_card=self._update_confirmed_card,
            resolve_capabilities=resolve_agent_capabilities, create_task=self.create_task, clock=_utcnow,
        )

    @staticmethod
    def _update_confirmed_card(proposal: dict, task: dict, user_id: str) -> None:
        try:
            automation_conversation_adapter.update_proposal(
                proposal["proposed_task"].get("_conversation_unit_id"),
                confirmed_card_payload(proposal, task),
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

        if confirming_proposal is None and automation_execution.get_task_by_conversation(conversation_id, user_id):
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
        task_data = build_task_record(
            request, tenant_id, user_id, conversation, resolution, bindings, next_fire_at,
        )
        try:
            if confirming_proposal is None:
                task = automation_execution.create_task(task_data, user_id)
            else:
                task = automation_proposal_store.create_task_from_proposal(task_data, confirming_proposal, user_id)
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
        task = automation_execution.get_task(task_id, tenant_id, user_id)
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
        task = automation_execution.get_task_by_conversation(conversation_id, user_id)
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
        updated = automation_execution.update_task(task_id, tenant_id, user_id, values)
        if not updated:
            raise AutomationNotFoundError("Automation task not found.")
        return _enrich_task_with_agent_name(updated, tenant_id, user_id)

    def pause_task(self, task_id: int, tenant_id: str, user_id: str) -> Dict[str, Any]:
        task = automation_execution.update_task(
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
            raise AutomationScheduleInvalidError(
                "Automation task has no future fire time.", details={"reason": "NO_FUTURE_FIRE_TIME"},
            )
        updated = automation_execution.update_task(task_id, tenant_id, user_id, {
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

    def get_run_result(self, run_id: int, tenant_id: str, user_id: str) -> dict[str, Any] | None:
        run = automation_execution.get_run(run_id, tenant_id, user_id)
        if not run:
            raise AutomationNotFoundError("Automation run not found.")
        task = self._get_owned_task(run["task_id"], tenant_id, user_id)
        if run["conversation_id"] != task["conversation_id"]:
            raise AutomationNotFoundError("Automation run not found.")
        message_id = run.get("assistant_message_id")
        if message_id is None:
            return None
        history = get_conversation_history_service(
            run["conversation_id"], user_id, assistant_message_id=message_id,
        )
        if history and history[0]["message"]:
            return history[0]["message"][0]
        return None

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
        def cancel_legacy(run, owner_tenant, owner_user):
            from management.services.automation.runner import agent_automation_runner

            task = self.get_task(run["task_id"], owner_tenant, owner_user)
            return agent_automation_runner.cancel_run_by_user(run, task)

        return prepare_run_cancellation(
            run_id, tenant_id, user_id, store=automation_execution, cancel_legacy=cancel_legacy,
        )

    def delete_run(self, run_id: int, tenant_id: str, user_id: str) -> bool:
        run = automation_execution.get_run(run_id, tenant_id, user_id)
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
        automation_execution.update_task(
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


def admitted_manual_run(task, run_id, tenant_id, user_id, source):
    from tools.automation.execution import automation_task_revision
    from contracts.errors.exceptions import AutomationCapabilityBindingInvalidError, AutomationNotFoundError

    admitted = automation_execution.get_run(run_id, tenant_id, user_id)
    if admitted is None or (admitted["trigger_type"], admitted["task_id"], admitted["conversation_id"]) != (
        "MANUAL", task["task_id"], task["conversation_id"],
    ):
        raise AutomationNotFoundError("Automation run not found.")
    if source is not None and (
        admitted.get("user_message_id") != source.message_id
        or automation_task_revision(task) != source.task_revision
    ):
        raise AutomationCapabilityBindingInvalidError("Automation preparation has changed.")
    return admitted
