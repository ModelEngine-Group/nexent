# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Admit and present a conversation opened at Runtime."""

import logging

from starlette.responses import Response

from backend.http.client import create_httpx_client
from contracts.agentos import (
    AgentResume,
    AgentRunReference,
    CompatibilityConversationRun,
)
from contracts.constants.environment import MANAGEMENT_AGENTOS_URL, NEXENT_AGENT_CORE
from contracts.errors.exceptions import (
    RuntimeServiceTimeoutError,
    RuntimeServiceUnavailableError,
    RuntimeUpstreamError,
)
from infrastructure.agent_output.agentos_events import present_public_resume
from infrastructure.agent_output.artifacts import (
    enrich_file_uploads_with_presigned_urls,
)
from infrastructure.agentos_client import AgentOSClient
from infrastructure.agentos_identity import ServicePrincipal
from nexent.core.concurrency import run_blocking
from runtime.agentos.prepared_run import start_prepared_run
from runtime.agentos.resume import resume_run

logger = logging.getLogger(__name__)


async def sign_outputs(task, artifacts):
    return await run_blocking(
        task, enrich_file_uploads_with_presigned_urls, artifacts, lane="control-io", owner="runtime",
    )


async def open_conversation(payload: CompatibilityConversationRun, actor: ServicePrincipal) -> Response:
    manager = AgentOSClient(MANAGEMENT_AGENTOS_URL, create_httpx_client)
    staged = await manager.prepare_conversation_ingress(payload, actor.user_id, actor.tenant_id)
    if isinstance(staged, Response):
        return staged

    snapshot = staged.snapshot
    reference = AgentRunReference(conversation_id=snapshot.conversation_id, run_id=snapshot.run_id)
    admitted = await start_prepared_run(snapshot, actor)
    if admitted != reference:
        raise RuntimeServiceUnavailableError("Runtime admitted a different conversation run")

    confirmed = await manager.confirm_conversation_ingress(reference, actor.user_id, actor.tenant_id)
    if confirmed != reference:
        raise RuntimeServiceUnavailableError("Management confirmed a different conversation run")

    cursor = AgentResume(**reference.model_dump())
    upstream = await resume_run(cursor, actor)

    async def on_terminal():
        try:
            await manager.project_conversation_ingress(reference, actor.user_id, actor.tenant_id)
        except (RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, RuntimeUpstreamError) as exc:
            logger.warning("Deferred terminal conversation projection run_id=%s error=%s",
                           reference.run_id, type(exc).__name__)
            return False
        return True

    response = present_public_resume(
        upstream, cursor, actor.user_id, on_terminal=on_terminal, created=staged.created,
        opening_events=staged.opening_events, sign_outputs=sign_outputs, agent_core=NEXENT_AGENT_CORE,
    )
    response.headers["conversation_id"] = str(reference.conversation_id)
    response.headers["run_id"] = reference.run_id
    response.headers["Cache-Control"] = "no-store"
    if staged.workbench_version is not None:
        response.headers["X-Workbench-Config-Version"] = str(staged.workbench_version)
    if snapshot.runtime_metadata_version is not None:
        response.headers["X-Runtime-Metadata-Version"] = str(snapshot.runtime_metadata_version)
    return response
