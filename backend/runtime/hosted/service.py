# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Run durable hosted deployment operations and primary chat tasks."""

import asyncio
import logging
import time
from contextlib import asynccontextmanager

import docker
import httpx
from contracts.constants import environment
from contracts.hosted_agent import HostedDeploymentCommand
from nexent.core.concurrency import run_blocking
from runtime.hosted.protocol import (
    HostedClient,
    HostedEventsExpired,
    HostedProtocolError,
    HostedUnconfirmed,
    follow_task,
)
from runtime.hosted.worker import (
    ImageInUse,
    ensure_instance,
    find_running_instance,
    reclaim_image_tag,
    release_instances,
)
from sqlalchemy.exc import SQLAlchemyError

from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.rdb import hosted_health
from infrastructure.rdb import hosted_runtime as store
from infrastructure.rdb.agent_execution import mark_running, stop_requested
from infrastructure.rdb.hosted_agent_access import resolve_hosted_binding

logger = logging.getLogger(__name__)
_DEPLOYMENT_FAILURES = (docker.errors.DockerException, httpx.HTTPError, TimeoutError, OSError, ValueError, KeyError,
                        RuntimeError, SQLAlchemyError, HostedProtocolError, HostedUnconfirmed)


async def io(name, function, *args, **kwargs):
    lane = "hosted-node" if function is store.worker_change else "control-io"
    return await run_blocking("hosted-" + name, function, *args, lane=lane, owner="runtime", **kwargs)


@asynccontextmanager
async def ready_instance(spec, actor, purpose="user", run_id=None):
    instance = await io("instance", store.worker_change, actor.tenant_id, ensure_instance, spec, actor, purpose=purpose,
                        run_id=run_id, cache_digest=spec.image_id)
    async with HostedClient(instance) as client:
        # The probe only checks this scoped endpoint, including on container reuse.
        deadline = time.monotonic() + 60
        while True:
            try:
                await client.ready()
                break
            except (httpx.TransportError, httpx.HTTPStatusError, TimeoutError):
                if time.monotonic() >= deadline:
                    raise
                await asyncio.sleep(0.5)
        yield client


async def hosted_conversation(payload, actor, identity, append):
    spec = payload.deployment
    # Re-check the signed release against the stored binding before admitting any image or model access.
    current = await io("authorize-release", resolve_hosted_binding, spec.agent_id, spec.version_no, actor.user_id, actor.tenant_id)
    if current is None or type(spec).model_validate(current) != spec:
        raise PermissionError("Hosted version binding is no longer authorized")
    versions = {"mode": "hosted", "agent_id": spec.agent_id, "agent_version_no": spec.version_no,
                "deployment_id": spec.deployment_id}
    if not await io("mark-running", mark_running, identity, versions):
        return "stopped"
    context_id, pending, previous_task = await io("pin", store.pin_session, identity.conversation_id, actor, spec)

    async def stopping():
        return await io("stop-requested", stop_requested, identity)

    async def emit(event):
        if event.kind == "answer":
            await append({"type": "final_answer", "content": event.text or ""})
        else:
            await append({"type": "tool", "tool_name": event.name or "tool", "content": event.status or ""})

    async with ready_instance(spec, actor, run_id=identity.run_id) as client:
        if pending:
            previous_task = previous_task or await client.lookup(context_id, pending)
            if previous_task is None or await client.terminal_status(previous_task) is None:
                raise HostedUnconfirmed("A previous task is awaiting reconciliation")
        if await stopping():
            return "stopped"
        await io("reserve-message", store.update_message, identity.conversation_id, actor, pending, identity.run_id, None)
        task = await client.submit(context_id, identity.run_id, payload.input.trace_query)
        await io("accepted-message", store.update_message, identity.conversation_id, actor, identity.run_id, identity.run_id, task)
        try:
            status = await follow_task(client, task, emit, stopping)
        except HostedEventsExpired:
            outcome = await client.terminal_status(task)
            notice = "托管服务的部分过程事件已过期。" if payload.language == "zh" else "Some hosted task events have expired."
            await append({"type": "error", "content": notice, "code": "HOSTED_EVENTS_EXPIRED"})
            if outcome is None:
                await client.cancel(task)
                raise
            status = "stopped" if outcome == "stopped" else "failed"
        except asyncio.CancelledError:
            # Leave the receipt for reconciliation, even when shutdown interrupts remote cancellation.
            try:
                await client.cancel(task)
            except (httpx.HTTPError, TimeoutError):
                pass
            raise
        await io("settle-message", store.update_message, identity.conversation_id, actor, identity.run_id, None, None)
        return status


async def _execute(command, actor, owner):
    spec = command.deployment

    async def stopping():
        return await io("operation-heartbeat", store.touch_operation, command.operation_id, owner)

    async def emit(event):
        await io("test-event", store.touch_operation, command.operation_id, owner, event={
            "seq": event.seq, "type": event.kind, "content": event.text or event.name or "",
        })

    if command.action == "reclaim_image":
        await io("purge-image-cache", store.worker_change, actor.tenant_id, reclaim_image_tag, spec, actor,
                 cache_digest=spec.image_id)
        return "succeeded"

    if command.action == "purge":
        if await io("retained-sessions", store.live_deployment_reference, actor.tenant_id, spec.deployment_id):
            raise ValueError("The deployment still has retained conversations")
        if await io("active-tasks", store.active_deployment_tasks, actor.tenant_id, spec.deployment_id):
            raise ValueError("The deployment still has live tasks")
        await io("purge", store.worker_change, actor.tenant_id, release_instances, spec.deployment_id, actor,
                 discard_volumes=True)
        return "succeeded"

    if command.action == "stop":
        await io("request-deployment-stop", store.request_deployment_stop, actor.tenant_id, spec.deployment_id)
        # Containers are drained by their own cancellation scopes before forced teardown.
        for _ in range(30):
            if not await io("active-tasks", store.active_deployment_tasks, actor.tenant_id, spec.deployment_id):
                break
            await stopping()
            await asyncio.sleep(1)
        await io("stop", store.worker_change, actor.tenant_id, release_instances, spec.deployment_id, actor)
        await io("clear-stopped-tasks", store.release_stopped_tasks, actor.tenant_id, spec.deployment_id)
        return "succeeded"

    if command.action == "test":
        purpose = "test-" + command.operation_id
        if await stopping():
            return "stopped"
        async with ready_instance(spec, actor, purpose) as client:
            task = await client.submit(command.operation_id, command.operation_id, command.prompt)
            result = await follow_task(client, task, emit, stopping, timeout=300)
        return "succeeded" if result == "completed" else result

    try:
        async with ready_instance(spec, actor, "probe") as client:
            if await client.lookup(command.operation_id, command.operation_id) is not None:
                raise ValueError("Probe identifier unexpectedly in use")
    except BaseException:
        await io("probe-cleanup", store.worker_change, actor.tenant_id, release_instances, spec.deployment_id, actor,
                 purpose="probe", discard_volumes=True)
        raise
    return "succeeded"


async def _run_operation(raw, user_id, tenant_id, owner, terminal_status=None):
    command = HostedDeploymentCommand.model_validate(raw)
    status, error = "failed", None

    async def renew():
        while True:
            await asyncio.sleep(30)
            await io("operation-heartbeat", store.touch_operation, command.operation_id, owner)

    actor = ServicePrincipal(user_id, tenant_id)

    async def execute_or_resume():
        if terminal_status is not None:
            return terminal_status
        return await _execute(command, actor, owner)

    job = asyncio.create_task(execute_or_resume())
    heartbeat = asyncio.create_task(renew())
    try:
        done, _ = await asyncio.wait((job, heartbeat), return_when=asyncio.FIRST_COMPLETED)
        if heartbeat in done:
            heartbeat.result()
        status = job.result()
    except ImageInUse:
        error = "HOSTED_IMAGE_IN_USE"
    except _DEPLOYMENT_FAILURES as exc:
        error = "HOSTED_OPERATION_FAILED"
        logger.warning("Hosted operation failed operation=%s reason=%s", command.operation_id, type(exc).__name__)
    finally:
        job.cancel()
        heartbeat.cancel()
        await asyncio.gather(job, heartbeat, return_exceptions=True)
    if command.action == "test":
        # Persist the execution outcome before destroying the only remote receipt. A recovered job then only cleans up.
        await io("test-settlement", store.touch_operation, command.operation_id, owner, terminal_status=status, error=error)
        await io("test-cleanup", store.worker_change, actor.tenant_id, release_instances, command.deployment.deployment_id,
                 actor, purpose="test-" + command.operation_id, discard_volumes=True)
    await io("operation-result", store.touch_operation, command.operation_id, owner, status=status, error=error)


async def reconcile_unconfirmed():
    rows = await io("unconfirmed", store.take_unconfirmed, 8)
    for tenant, user, conversation, deployment, context, message, task in rows:
        actor = ServicePrincipal(user, tenant)
        try:
            instance = await io("locate-unconfirmed", find_running_instance, deployment, actor)
            if instance is not None:
                async with HostedClient(instance) as client:
                    task = task or await client.lookup(context, message)
                    if task is None:
                        # No second submit is issued; a later user turn can start new work.
                        await client.ready()
                    elif await client.terminal_status(task) is None:
                        await client.cancel(task)
                        continue
            await io("release-unconfirmed", store.update_message, conversation, actor, message, None, None)
        except _DEPLOYMENT_FAILURES as exc:
            logger.warning("Hosted task reconciliation deferred run=%s reason=%s", message, type(exc).__name__)


async def check_deployment_health():
    claim = await io("due-health", hosted_health.next_observation)
    if claim is None:
        return
    raw, user_id, tenant = claim
    command = HostedDeploymentCommand.model_validate(raw)
    actor = ServicePrincipal(user_id, tenant)
    state = "unavailable"
    try:
        async with ready_instance(command.deployment, actor, "probe"):
            state = "ready"
    except _DEPLOYMENT_FAILURES as exc:
        logger.warning("Hosted probe unavailable operation=%s reason=%s", command.operation_id, type(exc).__name__)
    await io("observed-health", hosted_health.observed, command.deployment.deployment_id, command.operation_id, state)


async def recover_operations():
    active = set()
    next_recovery = time.monotonic()
    next_probe = time.monotonic()
    try:
        while True:
            for task in tuple(active):
                if task.done():
                    active.remove(task)
                    try:
                        task.result()
                    except _DEPLOYMENT_FAILURES as exc:
                        logger.warning("Hosted operation settlement delayed reason=%s", type(exc).__name__)
            if environment.HOSTED_AGENTS_ENABLED and len(active) < 4:
                try:
                    if time.monotonic() >= next_recovery:
                        active.add(asyncio.create_task(reconcile_unconfirmed(), name="hosted-task-reconciliation"))
                        next_recovery = time.monotonic() + 30
                    if time.monotonic() >= next_probe and len(active) < 3:
                        active.add(asyncio.create_task(check_deployment_health(), name="hosted-deployment-health"))
                        next_probe = time.monotonic() + 3
                    operations = await io("claim-operations", store.claim_operations, 4 - len(active))
                    for item in operations:
                        active.add(asyncio.create_task(_run_operation(*item), name="hosted-deployment-operation"))
                except _DEPLOYMENT_FAILURES as exc:
                    logger.warning("Hosted operation scan failed reason=%s", type(exc).__name__)
            await asyncio.sleep(1)
    finally:
        for task in active:
            task.cancel()
        await asyncio.gather(*active, return_exceptions=True)
