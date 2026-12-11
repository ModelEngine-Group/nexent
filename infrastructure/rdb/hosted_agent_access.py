# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Scoped storage records for hosted image agents and Runtime admission."""

from typing import ClassVar

from contracts.constants import environment
from contracts.constants.constants import CAN_EDIT_ALL_USER_ROLES
from contracts.errors.exceptions import AgentNotFoundError, ForbiddenError
from contracts.roles import has_any_role
from sqlalchemy import TIMESTAMP, BigInteger, Column, Integer, String, select, text
from sqlalchemy.dialects.postgresql import JSONB

from infrastructure.rdb.account_access import (
    get_user_role_by_tenant,
    query_group_ids_by_user_in_tenant,
)
from infrastructure.rdb.agent_record import AgentInfo, AgentVersion
from infrastructure.rdb.base import SCHEMA, TableBase
from infrastructure.rdb.client import get_db_session


def lock_hosted_image_digest(session, image_id):
    """Serialize archive sealing, cache imports and last-reference removal across tenants."""
    session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))"),
                    {"scope": "hosted-image-cache:" + image_id})


class HostedImage(TableBase):
    __tablename__ = "ag_hosted_image_t"
    __table_args__: ClassVar = {"schema": SCHEMA}

    artifact_id = Column(String(32), primary_key=True, comment="Opaque upload reservation and sealed artifact identifier")
    tenant_id = Column(String(100), nullable=False, comment="Tenant owning this private archive")
    agent_id = Column(Integer, nullable=False, comment="Draft owning the upload reservation")
    filename = Column(String(255), nullable=False, comment="Display-only client filename")
    size_bytes = Column(BigInteger, nullable=False, comment="Reserved and verified raw archive byte length")
    status = Column(String(30), nullable=False, comment="Upload and verification state")
    expires_at = Column(TIMESTAMP, nullable=False, comment="UTC expiration of an unfinished upload")
    writer_id = Column(String(32), comment="Fencing token for the current upload attempt")
    archive_sha256 = Column(String(64), comment="Digest of the sealed raw archive bytes")
    image_id = Column(String(71), comment="Docker image configuration digest")
    architecture = Column(String(30), comment="Verified Linux target architecture")
    declared_contract_version = Column(String(30), comment="Hosted protocol version declared in image labels")
    error = Column(String(100), comment="Sanitized upload or validation failure category")


class HostedOperation(TableBase):
    __tablename__ = "ag_hosted_operation_t"
    __table_args__: ClassVar = {"schema": SCHEMA}

    operation_id = Column(String(32), primary_key=True, comment="Stable deployment command and receipt identifier")
    tenant_id = Column(String(100), nullable=False, comment="Owning tenant")
    agent_id = Column(Integer, nullable=False, comment="Target agent identifier")
    idempotency_key = Column(String(128), nullable=False, comment="Caller-provided submission key scoped to this agent and user")
    request_digest = Column(String(64), nullable=False, comment="Hash of the normalized request")
    action = Column(String(30), nullable=False, comment="Deployment, release, or test action")
    status = Column(String(30), nullable=False, comment="Durable action status")
    expected_revision = Column(Integer, nullable=False, comment="Draft revision when the operation was accepted")
    expected_version = Column(Integer, nullable=False, comment="Current publication when the operation was accepted")
    version_no = Column(Integer, comment="Result or target version")
    operation_config = Column(JSONB, nullable=False, comment="Frozen executable configuration and user-requested action parameters")
    error = Column(String(100), comment="Sanitized operation failure category")
    retry_at = Column(TIMESTAMP, nullable=False, comment="UTC time when reconciliation is next due")
    attempt_id = Column(String(32), comment="Fencing token of the active reconciler")


def hosted_accessible(draft, user_id, tenant_id, *, edit=False):
    roles = get_user_role_by_tenant(user_id, tenant_id)
    if not roles or draft.tenant_id != tenant_id:
        return False
    if has_any_role(roles, CAN_EDIT_ALL_USER_ROLES) or draft.created_by == user_id:
        return True
    permission = draft.ingroup_permission
    if permission not in ({"EDIT"} if edit else {"READ_ONLY", "EDIT"}):
        return False
    groups = {int(i) for i in (draft.group_ids or "").split(",") if i.isdigit()}
    return bool(groups.intersection(query_group_ids_by_user_in_tenant(user_id, tenant_id)))


def require_hosted_visibility(agent_id, user_id, tenant_id):
    with get_db_session() as session:
        draft = session.scalar(select(AgentInfo).where(
            AgentInfo.agent_id == agent_id, AgentInfo.tenant_id == tenant_id, AgentInfo.version_no == 0,
            AgentInfo.execution_mode == "hosted", AgentInfo.delete_flag == "N"))
        if draft is None or not hosted_accessible(draft, user_id, tenant_id):
            raise AgentNotFoundError("Agent not found")


def resolve_hosted_binding(agent_id, version_no, user_id, tenant_id):
    """Return the authorized immutable release binding, including its effective version."""
    with get_db_session() as session:
        rows = select(AgentInfo).where(AgentInfo.agent_id == agent_id, AgentInfo.tenant_id == tenant_id,
                                       AgentInfo.delete_flag == "N")
        draft = session.scalar(rows.where(AgentInfo.version_no == 0))
        if draft is None or draft.execution_mode != "hosted":
            return None
        if not environment.HOSTED_AGENTS_ENABLED or not hosted_accessible(draft, user_id, tenant_id):
            raise ForbiddenError("Hosted agent is unavailable")
        version = version_no or draft.current_version_no
        snapshot = session.scalar(rows.where(AgentInfo.version_no == version)) if version else None
        release = session.scalar(select(AgentVersion.status).where(
            AgentVersion.agent_id == agent_id, AgentVersion.tenant_id == tenant_id,
            AgentVersion.version_no == version, AgentVersion.delete_flag == "N"))
        if not draft.enabled or not snapshot or release != "RELEASED":
            raise AgentNotFoundError("Hosted agent version unavailable")
        binding = snapshot.hosted_binding or {}
        if binding.get("status") != "ready":
            raise AgentNotFoundError("Hosted deployment unavailable")
        return {**binding["deployment"], "version_no": version}
