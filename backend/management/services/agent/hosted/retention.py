# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Protect hosted release references and reclaim unreferenced private archives."""

from datetime import timedelta
from uuid import NAMESPACE_URL, uuid5

from contracts.constants import environment
from contracts.errors.exceptions import AgentRelationConflict, ForbiddenError
from contracts.hosted_agent import HostedDeploymentSpec
from management.services.agent.hosted.catalog import capable, object_key, utc_now
from sqlalchemy import or_, select

from infrastructure.object_storage.hosted_images import hosted_image_store
from infrastructure.rdb.agent_record import AgentInfo
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.hosted_agent_access import (
    HostedImage,
    HostedOperation,
    hosted_accessible,
    lock_hosted_image_digest,
)
from infrastructure.rdb.hosted_runtime import (
    active_deployment_tasks,
    live_deployment_reference,
)


def guard_deletion(session, draft, snapshots, user_id):
    if not capable(user_id, draft.tenant_id) or not hosted_accessible(draft, user_id, draft.tenant_id, edit=True):
        raise ForbiddenError("Hosted agent is unavailable")
    active = session.scalar(select(HostedOperation.operation_id).where(
        HostedOperation.tenant_id == draft.tenant_id, HostedOperation.agent_id == draft.agent_id,
        HostedOperation.status.in_(("pending", "running", "cleaning")), HostedOperation.action.not_in(("purge", "reclaim_image")),
        HostedOperation.delete_flag == "N").limit(1))
    if active:
        raise AgentRelationConflict("hosted_operation_in_progress")
    for snapshot in snapshots:
        if snapshot.version_no == 0:
            continue
        binding = snapshot.hosted_binding or {}
        deployment_id = binding.get("deployment", {}).get("deployment_id")
        if not deployment_id or binding.get("status") != "stopped":
            raise AgentRelationConflict("hosted_deployment_must_stop")
        if (live_deployment_reference(draft.tenant_id, deployment_id)
                or active_deployment_tasks(draft.tenant_id, deployment_id)):
            raise AgentRelationConflict("hosted_version_in_use")
        # Enqueue in the same transaction as the soft deletion. No user data is destroyed on request failure.
        op_id = uuid5(NAMESPACE_URL, "hosted-purge:" + deployment_id).hex
        if session.get(HostedOperation, op_id) is None:
            session.add(HostedOperation(
                operation_id=op_id, tenant_id=draft.tenant_id, agent_id=draft.agent_id,
                idempotency_key=op_id, request_digest=deployment_id, action="purge", status="pending",
                expected_revision=0, expected_version=0, version_no=snapshot.version_no,
                operation_config={"request": {}, "deployment": binding["deployment"]},
                retry_at=utc_now() + timedelta(seconds=environment.HOSTED_AGENT_RETENTION_SECONDS),
                created_by=user_id, updated_by=user_id, delete_flag="N",
            ))


def enqueue_image_reclamation(session, image, key, now):
    operation_id = uuid5(NAMESPACE_URL, "hosted-image-reclaim:" + image.artifact_id).hex
    deployment = HostedDeploymentSpec(deployment_id=operation_id, agent_id=image.agent_id,
                                      artifact_id=image.artifact_id, object_key=key,
                                      image_id=image.image_id, archive_sha256=image.archive_sha256)
    session.add(HostedOperation(
        operation_id=operation_id, tenant_id=image.tenant_id, agent_id=image.agent_id,
        idempotency_key=operation_id, request_digest=image.archive_sha256,
        action="reclaim_image", status="pending", expected_revision=0, expected_version=0,
        operation_config={"request": {}, "deployment": deployment.model_dump(mode="json")},
        retry_at=now, created_by="hosted-retention", updated_by="hosted-retention", delete_flag="N",
    ))


def collect_unused_image():
    """Collect one due artifact, serialized against binding it to an active draft."""
    with get_db_session() as session:
        now = utc_now()
        cutoff = now - timedelta(seconds=environment.HOSTED_AGENT_RETENTION_SECONDS)
        binding = select(AgentInfo.agent_id).where(
            AgentInfo.delete_flag == "N", AgentInfo.execution_mode == "hosted", AgentInfo.tenant_id == HostedImage.tenant_id,
            AgentInfo.hosted_binding["artifact_id"].astext == HostedImage.artifact_id).exists()
        # An accepted test or release may still use the prior revision after a draft edit.
        operation = select(HostedOperation.operation_id).where(
            HostedOperation.tenant_id == HostedImage.tenant_id, HostedOperation.delete_flag == "N",
            HostedOperation.status.in_(("pending", "running", "cleaning")),
            HostedOperation.operation_config["deployment"]["artifact_id"].astext == HostedImage.artifact_id).exists()
        image = session.scalar(select(HostedImage).where(
            HostedImage.delete_flag == "N", ~binding, ~operation,
            or_((HostedImage.status == "ready") & (HostedImage.update_time < cutoff),
                (HostedImage.status != "ready") & (HostedImage.expires_at < now))
        ).order_by(HostedImage.update_time).limit(1).with_for_update(skip_locked=True))
        if image is None:
            return
        key = object_key(image.tenant_id, image.artifact_id)
        sealed = image.status == "ready" and image.image_id and image.archive_sha256
        if sealed:
            lock_hosted_image_digest(session, image.image_id)
        ok, _ = hosted_image_store().delete_file(key)
        if not ok:
            return
        image.delete_flag, image.updated_by = "Y", "hosted-retention"
        if sealed:
            enqueue_image_reclamation(session, image, key, now)
