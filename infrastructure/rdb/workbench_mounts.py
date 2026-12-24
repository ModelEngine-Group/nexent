# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Load Skill mount settings scoped to an authorized conversation or automation run."""

from sqlalchemy import select

from contracts.agent.requests import WorkbenchSessionConfig
from agentos.protocol import WorkbenchSkillLookup, WorkbenchSkillMounts
from infrastructure.rdb.agent_admission import ConversationRunAdmission
from infrastructure.rdb.automation_ownership import AgentAutomationRun, AgentAutomationTask
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_record import ConversationRecord
from infrastructure.rdb.conversation_state import tenant_membership_matches
from infrastructure.workbench_credentials import conversation_mount_scope, open_workbench_config


WORKBENCH_EXECUTION_KEY = "_workbench_execution"


def workbench_execution_config(
    runtime_snapshot: dict | None, conversation_config: dict | None, conversation_version: int | None,
) -> dict | None:
    """Prefer the confirmed configuration; older tasks use the owned conversation."""
    saved = (runtime_snapshot or {}).get(WORKBENCH_EXECUTION_KEY)
    if saved is not None:
        return saved
    if conversation_config is None:
        return None
    return {"config": conversation_config, "version": conversation_version}


def read_running_workbench_execution(
    session, run_id: str, conversation_id: int, agent_id: int, user_id: str, tenant_id: str,
) -> dict | None:
    """Find the configuration of a scoped automation with a prepared projection."""
    run, task, conversation = AgentAutomationRun, AgentAutomationTask, ConversationRecord
    row = session.execute(select(
        task.runtime_snapshot, conversation.workbench_config, conversation.workbench_config_version,
    ).select_from(run).join(task, task.task_id == run.task_id).join(
        conversation, conversation.conversation_id == run.conversation_id,
    ).where(
        run.runtime_run_id == run_id, run.conversation_id == conversation_id,
        run.tenant_id == tenant_id, run.user_id == user_id, run.delete_flag == "N",
        run.status == "RUNNING", run.projection_message_index.is_not(None),
        run.user_message_id.is_not(None),
        task.conversation_id == conversation_id, task.agent_id == agent_id,
        task.tenant_id == tenant_id, task.user_id == user_id, task.delete_flag == "N",
        conversation.created_by == user_id, conversation.delete_flag == "N",
        conversation.workbench_config.is_not(None),
    )).one_or_none()
    return workbench_execution_config(*row) if row is not None else None


def read_automation_workbench_mounts(session, lookup, user_id, tenant_id):
    execution = read_running_workbench_execution(
        session, lookup.run_id, lookup.conversation_id, lookup.agent_id, user_id, tenant_id,
    )
    if execution is None or execution["version"] != lookup.workbench_version:
        return None
    config = open_workbench_config(execution["config"], conversation_mount_scope(user_id, lookup.conversation_id))
    return WorkbenchSessionConfig.model_validate(config).skill_mounts


def read_workbench_skill_mounts(
    lookup: WorkbenchSkillLookup, user_id: str, tenant_id: str,
) -> WorkbenchSkillMounts | None:
    """Read only the overrides owned by a staged or confirmed Workbench turn."""
    admission, conversation = ConversationRunAdmission, ConversationRecord
    with get_db_session() as session:
        if not tenant_membership_matches(session, user_id, tenant_id):
            return None
        row = session.execute(select(
            admission.status, admission.prepared_user_turn, conversation.workbench_config,
            conversation.workbench_config_version,
        ).join(conversation, conversation.conversation_id == admission.conversation_id).where(
            admission.run_id == lookup.run_id, admission.conversation_id == lookup.conversation_id,
            admission.created_by == user_id, admission.tenant_id == tenant_id,
            admission.delete_flag == "N", admission.prepared_message_index.is_not(None),
            conversation.created_by == user_id, conversation.delete_flag == "N",
        )).one_or_none()
        if row is None:
            mounts = read_automation_workbench_mounts(session, lookup, user_id, tenant_id)
            if mounts is None:
                return None
            return WorkbenchSkillMounts(mounts=[mount.model_dump(mode="json") for mount in mounts])
        state = row.prepared_user_turn or {}
        if state.get("workbench_skill_root") != {"agent_id": lookup.agent_id, "version_no": lookup.agent_version}:
            return None
        config = None
        if row.status == "admitted" and row.workbench_config_version == lookup.workbench_version:
            config = row.workbench_config
        elif row.status == "dispatching":
            staged = state.get("workbench_update") or {}
            expected = lookup.workbench_version if state.get("new_conversation") else staged.get("expected_version")
            if staged.get("version") == lookup.workbench_version and row.workbench_config_version == expected:
                config = staged.get("config")
        if config is None:
            return None
        restored = open_workbench_config(config, conversation_mount_scope(user_id, lookup.conversation_id))
        mounts = WorkbenchSessionConfig.model_validate(restored).skill_mounts
        return WorkbenchSkillMounts(mounts=[mount.model_dump(mode="json") for mount in mounts])
