# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read Creator resource permissions and owned Workbench confirmations."""

from contextlib import nullcontext

from sqlalchemy import func, select

from contracts.agent.clarification import ClarificationResponse
from contracts.constants.constants import PERMISSION_EDIT
from contracts.conversation.messages import ConversationTarget

from infrastructure.rdb.account_access import get_user_role_by_tenant, query_group_ids_by_user_in_tenant
from infrastructure.rdb.account_record import RolePermission
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_record import ConversationMessage, ConversationMessageUnit, ConversationRecord
from infrastructure.rdb.conversation_state import tenant_membership_matches
from infrastructure.rdb.nl2agent_drafts import _owned_editable_draft
from infrastructure.rdb.orm import as_dict
from infrastructure.rdb.skill_execution_records import SkillInfo
from permission.authorization.workbench_skills import resolve_skill_permission


def may_create_resource(user_id: str, tenant_id: str, kind: str) -> bool:
    with get_db_session() as session:
        try:
            roles = get_user_role_by_tenant(user_id, tenant_id, session_factory=lambda: nullcontext(session))
        except ValueError:
            return False
        if not roles:
            return False
        permission = RolePermission
        return session.scalar(select(permission.role_permission_id).where(
            func.upper(permission.user_role).in_(roles),
            permission.permission_category == "RESOURCE",
            func.lower(permission.permission_type) == kind,
            func.lower(permission.permission_subtype) == "create",
        ).limit(1)) is not None


def has_agent_creation_confirmation(message_id: int, user_id: str, tenant_id: str) -> bool:
    """Require a Workbench confirmation stored for the current actor."""
    message, unit, conversation = ConversationMessage, ConversationMessageUnit, ConversationRecord
    with get_db_session() as session:
        if not tenant_membership_matches(session, user_id, tenant_id):
            return False
        saved = session.execute(select(unit.unit_content).join(
            message, message.message_id == unit.message_id,
        ).join(conversation, conversation.conversation_id == message.conversation_id).where(
            message.message_id == message_id, message.created_by == user_id,
            message.message_role == "user", message.delete_flag == "N",
            conversation.created_by == user_id, conversation.delete_flag == "N",
            unit.conversation_id == message.conversation_id,
            unit.unit_type == "clarification_response", unit.delete_flag == "N",
        )).scalar_one_or_none()
    if saved is None:
        return False
    try:
        response = ClarificationResponse.model_validate_json(saved)
    except ValueError:
        return False
    return len(response.answers) == 1 and (response.answers[0].questionId, response.answers[0].value) == (
        "workbench_creation_mode", "agent_create",
    )


def authorize_creator_target(target, user_id: str, tenant_id: str) -> dict:
    target = ConversationTarget.model_validate(target).model_dump()
    with get_db_session() as session:
        if target["type"] == "agent":
            draft = _owned_editable_draft(session, target["id"], tenant_id, user_id)
            if draft.agent_origin == "SYSTEM":
                raise PermissionError("A creator cannot edit a system Agent")
        else:
            skill = session.scalar(select(SkillInfo).where(
                SkillInfo.skill_id == target["id"], SkillInfo.tenant_id == tenant_id, SkillInfo.delete_flag != "Y",
            ))
            if skill is None or not tenant_membership_matches(session, user_id, tenant_id):
                raise PermissionError("Skill target is not editable")
            sessions = lambda: nullcontext(session)
            roles = get_user_role_by_tenant(user_id, tenant_id, session_factory=sessions)
            groups = set(query_group_ids_by_user_in_tenant(user_id, tenant_id, session_factory=sessions))
            if resolve_skill_permission(skill=as_dict(skill), user_id=user_id, user_role=roles,
                                        user_group_ids=groups) != PERMISSION_EDIT:
                raise PermissionError("Skill target is not editable")
    return target
