# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Management-owned authorization, image reservations, and hosted Agent drafts."""

import hashlib
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from contracts.constants import environment
from management.db.agent.repository import _enforce_tenant_agent_limit
from management.services.agent.hosted.archive import (
    ImageArchiveError,
    inspect_docker_archive,
)
from permissions.rbac import has_permission
from sqlalchemy import func, insert, or_, select, text

from infrastructure.object_storage.hosted_images import hosted_image_store
from infrastructure.rdb.account_access import (
    filter_tenant_group_ids,
    get_user_role_by_tenant,
)
from infrastructure.rdb.agent_record import AgentInfo
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.hosted_agent_access import (
    HostedImage,
    HostedOperation,
    hosted_accessible,
    lock_hosted_image_digest,
)
from infrastructure.rdb.model_record import ModelRecord


def utc_now():
    """Return UTC for Nexent's timestamp-without-time-zone columns."""
    return datetime.now(UTC).replace(tzinfo=None)


class HostedError(ValueError):
    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code


def capable(user_id, tenant_id):
    allowed = environment.HOSTED_AGENT_PUBLISHER_TENANTS
    return (environment.HOSTED_AGENTS_ENABLED and ("*" in allowed or tenant_id in allowed)
            and has_permission(get_user_role_by_tenant(user_id, tenant_id), "agent:create"))


def require_publisher(user_id, tenant_id):
    if not capable(user_id, tenant_id):
        raise HostedError(403, "hosted_publishing_disabled")


def draft_row(session, agent_id, user_id, tenant_id, *, lock=False):
    require_publisher(user_id, tenant_id)
    query = select(AgentInfo).where(
        AgentInfo.agent_id == agent_id, AgentInfo.version_no == 0, AgentInfo.tenant_id == tenant_id,
        AgentInfo.execution_mode == "hosted", AgentInfo.delete_flag == "N",
    )
    draft = session.scalar(query.with_for_update() if lock else query)
    if draft is None or not hosted_accessible(draft, user_id, tenant_id, edit=True):
        raise HostedError(404, "hosted_draft_not_found")
    return draft


def check_display_name(session, tenant_id, name, except_id=None):
    session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:scope))"), {"scope": f"hosted-name:{tenant_id}"})
    query = select(AgentInfo.agent_id).where(AgentInfo.tenant_id == tenant_id, AgentInfo.version_no == 0,
                                             AgentInfo.display_name == name, AgentInfo.delete_flag == "N")
    if except_id is not None:
        query = query.where(AgentInfo.agent_id != except_id)
    if session.scalar(query.limit(1)) is not None:
        raise HostedError(409, "hosted_agent_name_in_use")


def create_draft(user_id, tenant_id, name, description):
    require_publisher(user_id, tenant_id)
    with get_db_session() as session:
        _enforce_tenant_agent_limit(session, tenant_id)
        check_display_name(session, tenant_id, name)
        agent_id = session.scalar(insert(AgentInfo).values(
            version_no=0, name="hosted_" + uuid4().hex, display_name=name, description=description, author=user_id,
            enabled=True, is_main_agent=True, is_new=True, ingroup_permission="PRIVATE", execution_mode="hosted",
            tenant_id=tenant_id, created_by=user_id, updated_by=user_id, enable_memory=False, model_ids=[],
            hosted_binding={"draft_revision": 1, "resource_profile": "small", "workspace_policy": "private"},
        ).returning(AgentInfo.agent_id))
        return {"agent_id": agent_id, "draft_revision": 1}


def artifact_view(row):
    return {key: getattr(row, key) for key in (
        "artifact_id", "filename", "size_bytes", "image_id", "archive_sha256", "architecture",
        "declared_contract_version", "status", "error")}


def artifact_row(session, agent_id, tenant_id, artifact_id, *, lock=False):
    query = select(HostedImage).where(HostedImage.artifact_id == artifact_id, HostedImage.agent_id == agent_id,
                                      HostedImage.tenant_id == tenant_id, HostedImage.delete_flag == "N")
    image = session.scalar(query.with_for_update() if lock else query)
    if image is None:
        raise HostedError(404, "hosted_upload_not_found")
    return image


def config_view(session, draft):
    binding = draft.hosted_binding
    image = artifact_row(session, draft.agent_id, draft.tenant_id, binding["artifact_id"]) if binding.get("artifact_id") else None
    return {
        "agent_id": draft.agent_id, "draft_revision": binding["draft_revision"], "name": draft.display_name,
        "description": draft.description or "", "group_ids": [int(i) for i in (draft.group_ids or "").split(",") if i],
        "ingroup_permission": draft.ingroup_permission or "PRIVATE", "artifact_id": binding.get("artifact_id"),
        "artifact": artifact_view(image) if image else None, "resource_profile": binding["resource_profile"],
        "workspace_policy": "private", "model_id": binding.get("model_id"), "current_version_no": draft.current_version_no or 0,
    }


def get_config(agent_id, user_id, tenant_id):
    with get_db_session() as session:
        return config_view(session, draft_row(session, agent_id, user_id, tenant_id))


def save_config(agent_id, user_id, tenant_id, data):
    with get_db_session() as session:
        draft = draft_row(session, agent_id, user_id, tenant_id, lock=True)
        current = draft.hosted_binding
        if data.draft_revision != current["draft_revision"]:
            raise HostedError(409, "hosted_draft_changed")
        if data.artifact_id is not None and artifact_row(session, agent_id, tenant_id, data.artifact_id, lock=True).status != "ready":
            raise HostedError(409, "hosted_image_unavailable")
        if data.model_id is not None:
            # Only read the authorized reference, never long-lived provider credentials.
            model = session.scalar(select(ModelRecord.model_id).where(
                ModelRecord.model_id == data.model_id, ModelRecord.tenant_id == tenant_id,
                ModelRecord.model_type.in_(("llm", "chat")), ModelRecord.delete_flag == "N",
            ))
            if model is None:
                raise HostedError(422, "hosted_model_unavailable")
        if data.name is not None and data.name != draft.display_name:
            check_display_name(session, tenant_id, data.name, except_id=agent_id)
            draft.display_name = data.name
        if data.description is not None:
            draft.description = data.description
        if data.group_ids is not None:
            if set(filter_tenant_group_ids(data.group_ids, tenant_id)) != set(data.group_ids):
                raise HostedError(422, "hosted_invalid_groups")
            draft.group_ids = ",".join(str(i) for i in sorted(set(data.group_ids)))
        if data.ingroup_permission is not None:
            draft.ingroup_permission = data.ingroup_permission
        previous = current.get("artifact_id")
        if previous and previous != data.artifact_id:
            artifact_row(session, agent_id, tenant_id, previous, lock=True).update_time = utc_now()
        draft.updated_by = user_id
        draft.hosted_binding = {
            "draft_revision": data.draft_revision + 1, "artifact_id": data.artifact_id,
            "resource_profile": data.resource_profile, "workspace_policy": "private", "model_id": data.model_id,
        }
        return config_view(session, draft)


def object_key(tenant_id, artifact_id):
    return f"hosted-agents/{hashlib.sha256(tenant_id.encode()).hexdigest()}/{artifact_id}.tar"


def reserve_quota(session, tenant_id, size_bytes, now):
    session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:scope))"), {"scope": f"hosted-upload:{tenant_id}"})
    in_flight = HostedImage.status.in_(("reserved", "uploading", "validating")) & (HostedImage.expires_at > now)
    used, reserved = session.execute(select(
        func.sum(HostedImage.size_bytes), func.count(HostedImage.artifact_id).filter(in_flight),
    ).where(HostedImage.tenant_id == tenant_id, HostedImage.delete_flag == "N",
            or_(HostedImage.status == "ready", in_flight))).one()
    if (used or 0) + size_bytes > environment.HOSTED_AGENT_TENANT_BYTES or reserved >= environment.HOSTED_AGENT_UPLOAD_SLOTS:
        raise HostedError(429, "hosted_storage_quota")


def reserve(agent_id, user_id, tenant_id, filename, size_bytes):
    if not filename.lower().endswith(".tar") or "/" in filename or "\\" in filename:
        raise HostedError(422, "hosted_invalid_filename")
    if size_bytes > environment.HOSTED_AGENT_UPLOAD_BYTES:
        raise HostedError(413, "hosted_upload_too_large")
    with get_db_session() as session:
        draft_row(session, agent_id, user_id, tenant_id)
        now = utc_now()
        reserve_quota(session, tenant_id, size_bytes, now)
        image = HostedImage(artifact_id=uuid4().hex, agent_id=agent_id, tenant_id=tenant_id, filename=filename,
                            size_bytes=size_bytes, status="reserved", expires_at=now + timedelta(hours=2),
                            created_by=user_id, updated_by=user_id, delete_flag="N")
        session.add(image)
        return upload_view(image)


def upload_view(image):
    payload = artifact_view(image)
    if image.status in {"reserved", "uploading", "validating"} and image.expires_at <= utc_now():
        payload["status"] = "expired"
    return {**payload, "upload_id": image.artifact_id, "artifact_id": image.artifact_id if image.status == "ready" else None,
            "max_bytes": environment.HOSTED_AGENT_UPLOAD_BYTES, "expires_at": image.expires_at.isoformat() + "Z"}


def get_upload(agent_id, user_id, tenant_id, upload_id):
    with get_db_session() as session:
        draft_row(session, agent_id, user_id, tenant_id)
        return upload_view(artifact_row(session, agent_id, tenant_id, upload_id))


def begin_upload(agent_id, user_id, tenant_id, upload_id):
    with get_db_session() as session:
        draft_row(session, agent_id, user_id, tenant_id)
        image = artifact_row(session, agent_id, tenant_id, upload_id, lock=True)
        if image.created_by != user_id:
            raise HostedError(404, "hosted_upload_not_found")
        if image.status == "ready":
            return None, image.size_bytes, image.archive_sha256
        if image.expires_at <= utc_now():
            raise HostedError(409, "hosted_upload_expired")
        if image.status not in {"reserved", "failed"}:
            raise HostedError(409, "hosted_upload_in_progress")
        if image.status == "failed":
            reserve_quota(session, tenant_id, image.size_bytes, utc_now())
        image.status, image.writer_id, image.error = "uploading", uuid4().hex, None
        return image.writer_id, image.size_bytes, None


def finish_upload(agent_id, user_id, tenant_id, upload_id, writer_id, path, digest):
    with get_db_session() as session:
        image = artifact_row(session, agent_id, tenant_id, upload_id, lock=True)
        if image.writer_id != writer_id or image.expires_at <= utc_now():
            raise HostedError(409, "hosted_upload_expired")
        image.status = "validating"
    with path.open("rb") as stream:
        try:
            metadata = inspect_docker_archive(stream, architecture=environment.HOSTED_AGENT_ARCHITECTURE,
                                              max_bytes=environment.HOSTED_AGENT_UPLOAD_BYTES,
                                              max_expanded_bytes=environment.HOSTED_AGENT_EXPANDED_BYTES)
        except ImageArchiveError as exc:
            raise HostedError(422, str(exc)) from exc
    with get_db_session() as session:
        draft_row(session, agent_id, user_id, tenant_id)
        image = artifact_row(session, agent_id, tenant_id, upload_id, lock=True)
        if image.writer_id != writer_id or image.expires_at <= utc_now():
            raise HostedError(409, "hosted_upload_expired")
        ok, _ = hosted_image_store().upload_file(str(path), object_key(tenant_id, upload_id))
        if not ok:
            raise HostedError(503, "hosted_storage_unavailable")
        lock_hosted_image_digest(session, metadata["image_id"])
        for key, value in metadata.items():
            setattr(image, key, value)
        image.archive_sha256, image.status, image.writer_id = digest, "ready", None
        return upload_view(image)


def fail_upload(agent_id, tenant_id, upload_id, writer_id, reason):
    with get_db_session() as session:
        image = artifact_row(session, agent_id, tenant_id, upload_id, lock=True)
        if image.writer_id == writer_id and image.status != "ready":
            image.writer_id, image.status, image.error = None, "failed", reason


def deployment_spec(draft, image, deployment_id, version_no):
    binding = draft.hosted_binding
    return {"deployment_id": deployment_id, "version_no": version_no, "agent_id": draft.agent_id,
            "artifact_id": image.artifact_id, "object_key": object_key(draft.tenant_id, image.artifact_id),
            "image_id": image.image_id, "archive_sha256": image.archive_sha256,
            "resource_profile": binding["resource_profile"], "model_id": binding.get("model_id"),
            "workspace_policy": "isolated"}


def operation_view(row):
    status = "running" if row.status == "cleaning" else row.status
    return {"operation_id": row.operation_id, "action": row.action, "status": status, "error": row.error,
            "version_no": row.version_no, "test_run_id": row.operation_id if row.action == "test" else None}


def list_deployments(agent_id, user_id, tenant_id):
    with get_db_session() as session:
        draft_row(session, agent_id, user_id, tenant_id)
        snapshots = session.scalars(select(AgentInfo).where(
            AgentInfo.tenant_id == tenant_id, AgentInfo.agent_id == agent_id, AgentInfo.version_no > 0,
            AgentInfo.delete_flag == "N").order_by(AgentInfo.version_no.desc()))
        items = []
        for snapshot in snapshots:
            binding = snapshot.hosted_binding or {}
            if "deployment" in binding:
                fields = {key: value for key, value in binding["deployment"].items()
                          if key not in {"object_key", "archive_sha256"}}
                items.append({**fields, "status": binding["status"]})
        operations = session.scalars(select(HostedOperation).where(
            HostedOperation.tenant_id == tenant_id, HostedOperation.agent_id == agent_id,
            HostedOperation.action.not_in(("purge", "reclaim_image")),
            HostedOperation.created_by == user_id, HostedOperation.delete_flag == "N"
        ).order_by(HostedOperation.create_time.desc()).limit(30))
        return {"items": items, "operations": [operation_view(row) for row in operations]}
