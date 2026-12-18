# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Authorize and write ordinary Agent Creator draft fields in PostgreSQL."""

from contextlib import contextmanager

from contracts.constants.constants import (
    ASSET_OWNER_ROLE,
    ASSET_OWNER_TENANT_ID,
    CAN_EDIT_ALL_USER_ROLES,
    PERMISSION_EDIT,
)
from contracts.errors.exceptions import AgentDraftEditError
from contracts.access.roles import has_any_role
from sqlalchemy import func, select, text

from infrastructure.nl2agent_draft_fields import AgentDraftFields
from infrastructure.nl2agent_draft_validation import (
    Nl2AgentDraftSaveError,
    ordered_updated_fields,
    validate_draft_completion,
    validate_draft_patch,
)
from infrastructure.rdb.account_access import get_user_role_by_tenant
from infrastructure.rdb.agent_record import AgentInfo
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_state import tenant_membership_matches
from infrastructure.rdb.orm import as_dict


def _owned_editable_draft(session, agent_id: int, tenant_id: str, user_id: str, *, for_update: bool = False):
    if not tenant_membership_matches(session, user_id, tenant_id):
        raise AgentDraftEditError("agent_read_only")
    own_agent = (AgentInfo.agent_id == agent_id, AgentInfo.tenant_id == tenant_id)
    statement = select(AgentInfo).where(*own_agent, AgentInfo.version_no == 0)
    row = session.scalar(statement.with_for_update() if for_update else statement)
    if row is None:
        exists = session.scalar(select(AgentInfo.agent_id).where(*own_agent).limit(1)) is not None
        raise AgentDraftEditError("agent_not_draft" if exists else "agent_not_found")
    if row.delete_flag == "Y":
        raise AgentDraftEditError("agent_deleted")
    role = get_user_role_by_tenant(user_id, tenant_id, session_factory=lambda: get_db_session(session))
    if not can_edit_draft(as_dict(row), user_id, role):
        raise AgentDraftEditError("agent_read_only")
    return row


def can_edit_draft(agent: dict, user_id: str, role) -> bool:
    if agent.get("tenant_id") == ASSET_OWNER_TENANT_ID and not has_any_role(role, {ASSET_OWNER_ROLE}):
        return False
    return (
        has_any_role(role, CAN_EDIT_ALL_USER_ROLES)
        or str(agent.get("created_by")) == user_id
        or agent.get("ingroup_permission") == PERMISSION_EDIT
    )


def save_creator_draft_fields(agent_id: int, fields: AgentDraftFields, tenant_id: str, user_id: str) -> dict:
    """Lock the selected draft and validate permissions and immutable fields before updating it."""
    if "prompt" in fields.model_fields_set:
        raise Nl2AgentDraftSaveError("invalid_agent_fields")
    with get_db_session() as session:
        try:
            row = _owned_editable_draft(session, agent_id, tenant_id, user_id, for_update=True)
        except AgentDraftEditError as exc:
            raise Nl2AgentDraftSaveError(exc.code) from exc

        def name_taken(name):
            session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": f"agent-draft-name:{tenant_id}"},
            )
            return session.scalar(select(AgentInfo.agent_id).where(
                AgentInfo.tenant_id == tenant_id, AgentInfo.version_no == 0, AgentInfo.delete_flag != "Y",
                AgentInfo.agent_id != agent_id, AgentInfo.name == name,
            ).limit(1)) is not None

        for key, value in validate_draft_patch(as_dict(row), fields, name_taken).items():
            setattr(row, key, value)
    return {
        "status": "success", "agent_id": agent_id, "created": False, "updated_fields": ordered_updated_fields(fields),
    }


def validate_creator_draft_completion(agent_id: int, tenant_id: str, user_id: str) -> None:
    with get_db_session() as session:
        row = _owned_editable_draft(session, agent_id, tenant_id, user_id)
        validate_draft_completion(as_dict(row))


@contextmanager
def agent_draft_operation_lock(agent_id: int, tenant_id: str, operation: str, *, sessions=get_db_session):
    """Serialize recoverable Creator writes across processes without waiting."""
    with sessions() as session:
        acquired = session.execute(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
            {"lock_key": f"agent-draft:{tenant_id}:{agent_id}:{operation}"},
        ).scalar()
        yield bool(acquired)


def write_creator_prompt(agent_id: int, tenant_id: str, user_id: str, value: str, expected: str | None) -> int:
    """Apply only the approved prompt and recheck ownership under the target row lock."""
    with get_db_session() as session:
        row = _owned_editable_draft(session, agent_id, tenant_id, user_id, for_update=True)
        if row.prompt != expected:
            return 0
        row.prompt = value
        row.updated_by = user_id
        row.update_time = func.now()
        return 1


def authorize_creator_draft(agent_id: int, tenant_id: str, user_id: str) -> None:
    with get_db_session() as session:
        _owned_editable_draft(session, agent_id, tenant_id, user_id)
