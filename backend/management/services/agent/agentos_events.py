# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Present public AgentOS responses with Management's artifact signer."""

from collections.abc import Sequence

from starlette.responses import StreamingResponse

from contracts.agentos import AgentResume
from contracts.constants.environment import NEXENT_AGENT_CORE
from infrastructure.agent_output import agentos_events
from infrastructure.agent_output.agentos_events import (
    active_run_error_response as active_run_error_response,
    debug_preparation_events as debug_preparation_events,
    iter_sse_frames as iter_sse_frames,
    knowledge_scope_event_content as knowledge_scope_event_content,
    present_legacy_journal as present_legacy_journal,
)
from management.services.agent.artifacts import enrich_file_uploads_with_presigned_urls
from nexent.core.concurrency import run_blocking


async def _sign_outputs(task, artifacts):
    return await run_blocking(
        task, enrich_file_uploads_with_presigned_urls, artifacts, lane="control-io", owner="management",
    )


def present_ephemeral_stream(
    response: StreamingResponse, user_id: str, run_id: str, *, opening_events: Sequence[dict] = (),
) -> StreamingResponse:
    return agentos_events.present_ephemeral_stream(
        response, user_id, run_id, sign_outputs=_sign_outputs, opening_events=opening_events,
    )


def present_public_resume(
    response: StreamingResponse, request: AgentResume, user_id: str, *,
    on_terminal=None, created=False, include_journal_controls=True, opening_events=(), complete_answer=False,
    replay_from_start=None,
) -> StreamingResponse:
    return agentos_events.present_public_resume(
        response, request, user_id, on_terminal=on_terminal, created=created,
        include_journal_controls=include_journal_controls, opening_events=opening_events,
        complete_answer=complete_answer, replay_from_start=replay_from_start,
        sign_outputs=_sign_outputs, agent_core=NEXENT_AGENT_CORE,
    )
