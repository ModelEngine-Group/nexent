# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Durable two-phase hosted publication and reconciliation across AgentOS."""

import asyncio
import hashlib
import json
import logging
from datetime import timedelta
from uuid import NAMESPACE_URL, uuid4, uuid5

from contracts.constants import environment
from contracts.errors.exceptions import (
    RuntimeServiceTimeoutError,
    RuntimeServiceUnavailableError,
    RuntimeUpstreamError,
)
from contracts.hosted_agent import HEALTH_QUERY_LIMIT, HostedDeploymentCommand, HostedHealthObservation, HostedHealthQuery
from management.db.agent.version import get_next_version_no
from management.services.agent.hosted.catalog import (
    HostedError,
    artifact_row,
    deployment_spec,
    draft_row,
    list_deployments,
    operation_view,
    utc_now,
)
from nexent.core.concurrency import run_blocking
from sqlalchemy import insert, select

from backend.http.client import create_httpx_client
from infrastructure.agentos_client import AgentOSClient
from infrastructure.rdb.agent_record import AgentInfo, AgentVersion
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.hosted_agent_access import HostedImage, HostedOperation

logger = logging.getLogger(__name__)
PENDING = ("pending", "running", "cleaning")
RETENTION_ACTIONS = ("purge", "reclaim_image")
PUBLIC_DRAFT_FIELDS = ("name", "display_name", "description", "author", "group_ids", "ingroup_permission",
                       "enabled", "is_main_agent", "enable_memory", "greeting_message", "example_questions", "icon_url")
REMOTE_ACTION = {"publish": "prepare", "rollback": "start", "test": "test", "start": "start", "stop": "stop",
                 "purge": "purge", "reclaim_image": "reclaim_image"}


def snapshot_row(session, draft, version):
    snapshot = session.scalar(select(AgentInfo).where(
        AgentInfo.tenant_id == draft.tenant_id, AgentInfo.agent_id == draft.agent_id, AgentInfo.version_no == version,
        AgentInfo.execution_mode == "hosted", AgentInfo.delete_flag == "N",
    ))
    if snapshot is None or "deployment" not in (snapshot.hosted_binding or {}):
        raise HostedError(404, "hosted_version_not_found")
    return snapshot


def submit(agent_id, user_id, tenant_id, request, key):
    data = request.model_dump(exclude_none=True)
    digest = hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    with get_db_session() as session:
        draft = draft_row(session, agent_id, user_id, tenant_id, lock=True)
        scoped = select(HostedOperation).where(HostedOperation.agent_id == agent_id,
                                               HostedOperation.tenant_id == tenant_id, HostedOperation.delete_flag == "N")
        prior = session.scalar(scoped.where(HostedOperation.idempotency_key == key, HostedOperation.created_by == user_id))
        if prior is not None:
            if prior.request_digest != digest:
                raise HostedError(409, "hosted_submission_conflict")
            return operation_view(prior)
        revision = draft.hosted_binding["draft_revision"]
        if revision != request.draft_revision:
            raise HostedError(409, "hosted_draft_changed")
        if request.action == "test":
            if not (request.prompt or "").strip():
                raise HostedError(422, "hosted_prompt_required")
            active = scoped.where(HostedOperation.status.in_(PENDING), HostedOperation.action == "test",
                                  HostedOperation.created_by == user_id)
        else:
            active = scoped.where(HostedOperation.status.in_(PENDING), HostedOperation.action.not_in(("test", *RETENTION_ACTIONS)))
        if session.scalar(active.limit(1)):
            raise HostedError(409, "hosted_operation_in_progress")
        op_id = uuid4().hex
        expected = draft.current_version_no or 0
        if request.action in {"publish", "test"}:
            artifact_id = draft.hosted_binding.get("artifact_id")
            if not artifact_id:
                raise HostedError(422, "hosted_image_required")
            image = artifact_row(session, agent_id, tenant_id, artifact_id)
            if image.status != "ready":
                raise HostedError(409, "hosted_image_unavailable")
            version = get_next_version_no(agent_id, tenant_id, db_session=session) if request.action == "publish" else 0
            deployment = deployment_spec(draft, image, op_id, version)
        else:
            version = request.target_version_no or expected
            if not version or (request.action == "rollback" and not request.target_version_no):
                raise HostedError(422, "hosted_version_required")
            target = snapshot_row(session, draft, version)
            deployment = target.hosted_binding["deployment"]
        row = HostedOperation(
            operation_id=op_id, agent_id=agent_id, tenant_id=tenant_id, action=request.action,
            status="pending", idempotency_key=key, request_digest=digest, expected_revision=revision,
            expected_version=expected, version_no=version, operation_config={"request": data, "deployment": deployment},
            created_by=user_id, updated_by=user_id, delete_flag="N", retry_at=utc_now(),
        )
        session.add(row)
        return operation_view(row)


def _claim():
    now = utc_now()
    with get_db_session() as session:
        op = session.scalar(select(HostedOperation).where(
            HostedOperation.status.in_(PENDING), HostedOperation.delete_flag == "N", HostedOperation.retry_at <= now
        ).order_by(HostedOperation.retry_at).limit(1).with_for_update(skip_locked=True))
        if op is None:
            return None
        if op.action == "reclaim_image" and not op.operation_config.get("received"):
            retained = session.scalar(select(HostedImage.artifact_id).where(
                HostedImage.tenant_id == op.tenant_id, HostedImage.delete_flag == "N", HostedImage.status == "ready",
                HostedImage.image_id == op.operation_config["deployment"]["image_id"]).limit(1))
            if retained is not None:
                op.retry_at = now + timedelta(minutes=5)
                return None
        if op.status == "pending":
            if op.action not in RETENTION_ACTIONS:
                try:
                    draft_row(session, op.agent_id, op.created_by, op.tenant_id)
                except HostedError as exc:
                    op.status, op.error = "failed", exc.code
                    return None
            op.status = "running"
        op.attempt_id = uuid4().hex
        op.retry_at = now + timedelta(seconds=90)
        action = REMOTE_ACTION[op.action]
        remote_id = op.operation_id
        if op.operation_config.get("received") and op.status != "cleaning":
            action = "test_stop" if op.operation_config.get("stopping") else "status"
        generation = op.operation_config.get("cleanup_generation", 0)
        if op.status == "cleaning":
            action = "stop"
            remote_id = uuid5(NAMESPACE_URL, f"hosted-compensate:{remote_id}:{generation}").hex
        elif op.action in RETENTION_ACTIONS and generation:
            remote_id = uuid5(NAMESPACE_URL, f"hosted-reclaim:{remote_id}:{generation}").hex
        payload = HostedDeploymentCommand(
            operation_id=remote_id, deployment=op.operation_config["deployment"], action=action,
            prompt=op.operation_config["request"].get("prompt") if action == "test" else None)
        return op.operation_id, op.attempt_id, op.created_by, op.tenant_id, payload


def _activate(session, op, draft):
    now = utc_now()
    version = op.version_no
    config = dict(draft.hosted_binding)
    if op.action == "publish":
        values = {key: getattr(draft, key) for key in PUBLIC_DRAFT_FIELDS}
        binding = {**config, "status": "ready", "deployment": op.operation_config["deployment"]}
        session.execute(insert(AgentInfo).values(
            **values, agent_id=op.agent_id, version_no=version, tenant_id=op.tenant_id, execution_mode="hosted",
            created_by=draft.created_by, updated_by=op.created_by, hosted_binding=binding, model_ids=[],
        ))
        request = op.operation_config["request"]
        session.execute(insert(AgentVersion).values(
            tenant_id=op.tenant_id, agent_id=op.agent_id, version_no=version, version_name=request.get("version_name"),
            release_note=request.get("release_note"), source_type="NORMAL", status="RELEASED",
            created_by=op.created_by, updated_by=op.created_by,
        ))
        draft.current_version_no = version
    else:
        target = snapshot_row(session, draft, version)
        target.hosted_binding = {**target.hosted_binding, "status": "stopped" if op.action == "stop" else "ready"}
        target.updated_by = op.created_by
        if op.action in {"start", "stop"}:
            return
        if op.action == "rollback":
            for key in PUBLIC_DRAFT_FIELDS:
                setattr(draft, key, getattr(target, key))
            config = {key: value for key, value in target.hosted_binding.items() if key not in {"deployment", "status"}}
            draft.current_version_no = version
    draft.hosted_binding = {**config, "draft_revision": op.expected_revision + 1}
    draft.update_time, draft.updated_by = now, op.created_by


def _settle(op_id, attempt, remote):
    state = remote.get("status")
    with get_db_session() as session:
        op = session.scalar(select(HostedOperation).where(HostedOperation.operation_id == op_id).with_for_update())
        if op.attempt_id != attempt or op.status not in PENDING:
            return
        op.retry_at = utc_now() + timedelta(seconds=2)
        if state == "failed" and (op.status == "cleaning" or op.action in RETENTION_ACTIONS):
            # The previous command has a terminal receipt. A fresh cleanup generation may safely retry.
            generation = op.operation_config.get("cleanup_generation", 0) + 1
            op.operation_config = {**op.operation_config, "received": False, "cleanup_generation": generation}
            op.retry_at = utc_now() + timedelta(seconds=min(3600, 30 * generation))
            return
        if op.status == "cleaning":
            if state in {"succeeded", "stopped"}:
                op.status = "conflict"
            return
        if state in {"pending", "running"}:
            op.operation_config = {**op.operation_config, "received": True}
            return
        if state == "stopped" and op.action == "test":
            op.status = "stopped"
            return
        if state not in {"succeeded", "stopped"}:
            op.status, op.error = "failed", "hosted_runtime_failure"
            return
        if op.action == "test" or op.action in RETENTION_ACTIONS:
            op.status = "succeeded"
            return
        try:
            if op.action in {"start", "stop"}:
                # The target was authorized at admission. Persist its observed state even if the draft changed.
                draft = session.scalar(select(AgentInfo).where(
                    AgentInfo.agent_id == op.agent_id, AgentInfo.tenant_id == op.tenant_id,
                    AgentInfo.version_no == 0, AgentInfo.delete_flag == "N").with_for_update())
                if draft is None:
                    raise HostedError(409, "hosted_draft_changed")
            else:
                draft = draft_row(session, op.agent_id, op.created_by, op.tenant_id, lock=True)
            if op.action in {"publish", "rollback"} and ((draft.current_version_no or 0) != op.expected_version or
                    draft.hosted_binding.get("draft_revision") != op.expected_revision):
                raise HostedError(409, "hosted_draft_changed")
            _activate(session, op, draft)
        except HostedError as exc:
            op.error = exc.code
            op.status = "cleaning" if op.action == "publish" else "conflict"
            return
        op.status = "succeeded"


def client():
    return AgentOSClient(environment.RUNTIME_SERVICE_URL, create_httpx_client)


async def blocking(name, function, *args, lane="control-io"):
    return await run_blocking("hosted-" + name, function, *args, lane=lane, owner="management.hosted")


async def deployments_with_health(agent_id, user_id, tenant_id):
    listing = await blocking("list-deployments", list_deployments, agent_id, user_id, tenant_id)
    items = listing["items"]
    unknown = HostedHealthObservation()
    observations = {}
    for start in range(0, len(items), HEALTH_QUERY_LIMIT):
        ids = [item["deployment_id"] for item in items[start:start + HEALTH_QUERY_LIMIT]]
        query = HostedHealthQuery(agent_id=agent_id, deployment_ids=ids)
        try:
            result = await client().hosted_health(query, user_id, tenant_id)
        except (RuntimeServiceUnavailableError, RuntimeServiceTimeoutError, RuntimeUpstreamError) as exc:
            logger.warning("Hosted deployment observations unavailable (%s)", type(exc).__name__)
            break
        observations.update({deployment_id: result.items[deployment_id] for deployment_id in ids
                             if deployment_id in result.items})
    for item in items:
        item.update(observations.get(item["deployment_id"], unknown).model_dump())
    return listing


async def reconcile():
    """Claim durable commands independently of browser polling; retries use the same operation ID."""
    from management.services.agent.hosted.retention import collect_unused_image

    next_gc = 0.0
    loop = asyncio.get_running_loop()
    while True:
        try:
            if loop.time() >= next_gc:
                next_gc = loop.time() + 30
                await blocking("collect-image", collect_unused_image)
            work = await blocking("claim-operation", _claim)
            if work is None:
                await asyncio.sleep(1)
                continue
            op_id, attempt, actor, tenant, payload = work
            try:
                response = await client().hosted_operation(payload, actor, tenant)
            except RuntimeUpstreamError as exc:
                if exc.status_code not in {400, 403, 404, 409, 422}:
                    raise
                response = {"status": "failed"}
            await blocking("finish-operation", _settle, op_id, attempt, response)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - a failed tick must not stop durable reconciliation.
            logger.warning("Hosted operation reconciliation deferred (%s)", type(exc).__name__)
            await asyncio.sleep(2)


def lookup(agent_id, user_id, tenant_id, op_id, test=False):
    with get_db_session() as session:
        draft_row(session, agent_id, user_id, tenant_id)
        row = session.scalar(select(HostedOperation).where(
            HostedOperation.operation_id == op_id, HostedOperation.agent_id == agent_id,
            HostedOperation.tenant_id == tenant_id, HostedOperation.created_by == user_id, HostedOperation.delete_flag == "N"))
        if not row or (test and row.action != "test"):
            raise HostedError(404, "hosted_operation_not_found")
        return operation_view(row), row.operation_config["deployment"]


def mark_test_stop(agent_id, user_id, tenant_id, test_id):
    with get_db_session() as session:
        draft_row(session, agent_id, user_id, tenant_id)
        row = session.scalar(select(HostedOperation).where(
            HostedOperation.operation_id == test_id, HostedOperation.agent_id == agent_id,
            HostedOperation.created_by == user_id, HostedOperation.tenant_id == tenant_id,
            HostedOperation.action == "test", HostedOperation.delete_flag == "N").with_for_update())
        if row is None:
            raise HostedError(404, "hosted_operation_not_found")
        if row.status == "pending":
            row.status = "stopped"
        elif row.status == "running":
            row.operation_config = {**row.operation_config, "stopping": True}
            if row.operation_config.get("received"):
                row.retry_at = utc_now()
        return {"status": row.status}


async def test_command(agent_id, user_id, tenant_id, test_id, action, after_seq=0):
    if action == "test_stop":
        return await blocking("stop-test", mark_test_stop, agent_id, user_id, tenant_id, test_id)
    state, spec = await blocking("read-test", lookup, agent_id, user_id, tenant_id, test_id, True)
    if state["status"] == "pending":
        return {"status": "pending", "events": []}
    try:
        return await client().hosted_operation(HostedDeploymentCommand(
            action=action, deployment=spec, operation_id=test_id, after_seq=after_seq,
        ), user_id, tenant_id)
    except RuntimeUpstreamError as exc:
        if exc.status_code == 404 and state["status"] in {"running", "stopped", "failed"}:
            return {"status": state["status"], "events": []}
        raise HostedError(503, "hosted_test_stream_unavailable") from exc
    except (RuntimeServiceTimeoutError, RuntimeServiceUnavailableError) as exc:
        raise HostedError(503, "hosted_test_stream_unavailable") from exc
