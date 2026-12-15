# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Translate a complete AgentOS journal to the shared assistant history format."""

import json
import logging
from contextlib import aclosing
from dataclasses import dataclass

import httpx

from contracts.agentos import AgentResume, AgentRunReference, CompletedTurnHistoryCheckpointCandidate, HistoryCheckpointCandidate
from contracts.errors.exceptions import RuntimeServiceUnavailableError, RuntimeUpstreamError
from contracts.turn_metrics import PENDING_TURN_METRICS
from infrastructure.agent_output.agentos_events import iter_sse_frames
from infrastructure.agent_output.artifacts import is_run_output_object, transform_skill_files_to_standard_format
from infrastructure.agent_output.stream import AssistantMessageProjection, canonicalize_assistant_units

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProjectedRun:
    assistant_message_id: int
    status: str
    chunks: int


@dataclass(frozen=True)
class AssistantHistoryOutput:
    projection: AssistantMessageProjection
    answer: str
    status: str
    chunks: int
    skill_files: list[dict]
    checkpoints: list[dict]


async def _frames(response):
    if response.status_code != 200:
        async with aclosing(response.body_iterator) as chunks:
            content = b"".join([chunk async for chunk in chunks])
            raise RuntimeUpstreamError(response.status_code, content, dict(response.headers))
    async with aclosing(iter_sse_frames(response)) as frames:
        async for frame in frames:
            if frame and not frame.startswith(b":"):
                yield frame


def _parse_frame(frame: bytes, expected: str):
    try:
        event_id, kind, data = frame.decode("utf-8").split("\n")
        if event_id != f"id: {expected}" or not kind.startswith("event: ") or not data.startswith("data: "):
            raise ValueError("Unexpected AgentOS event")
        data = data.removeprefix("data: ")
        payload = json.loads(data)
        if not isinstance(payload, dict):
            raise ValueError("Expected an AgentOS event object")
        return kind.removeprefix("event: "), data, payload
    except (TypeError, ValueError) as exc:
        raise RuntimeServiceUnavailableError("Invalid or missing AgentOS projection event") from exc


async def _consume_projection(resume, reference, user_id, tenant_id, projection, files, checkpoints):
    cursor = None
    index = 0
    facts = {}
    for _ in range(2):
        response = await resume(AgentResume(**reference.model_dump(), after_event_id=cursor), user_id, tenant_id)
        try:
            async with aclosing(_frames(response)) as frames:
                async for frame in frames:
                    index += 1
                    next_id = f"{reference.run_id}:{index}"
                    kind, data, payload = _parse_frame(frame, next_id)
                    if kind == "agentos_terminal" and payload.get("status") in ("completed", "failed", "stopped"):
                        return payload["status"], index - 1
                    if kind == "agentos_observer":
                        _project_event(projection, files, checkpoints, data, payload, reference.run_id, user_id)
                    elif kind == "agentos_execution_fact" and isinstance(payload.get("content"), str):
                        facts[index] = projection.record_execution_fact(payload)
                    elif kind == "agentos_execution_summary" and type(payload.get("fact_sequence")) is int:
                        unit = facts.get(payload["fact_sequence"])
                        summary = payload.get("summary")
                        view = payload.get("model_view")
                        if unit is not None and (isinstance(summary, str) or isinstance(view, dict)):
                            content = json.loads(unit["unit_content"])
                            if isinstance(summary, str):
                                content["summary"] = summary
                            if isinstance(view, dict) and "model_action" in content:
                                content["model_view"] = view
                            unit["content"] = unit["unit_content"] = json.dumps(content, ensure_ascii=False)
                    else:
                        raise RuntimeServiceUnavailableError("Unexpected AgentOS projection event")
                    cursor = next_id
        except httpx.TransportError:
            # The last full frame is safe to retain; an incomplete frame is read again.
            continue
    raise RuntimeServiceUnavailableError("AgentOS journal ended before its terminal event")


def _collect_checkpoint(checkpoints, content):
    try:
        content = json.loads(content) if isinstance(content, str) else content
        if (not isinstance(content, dict) or content.get("status") != "accepted"
                or content.get("provisional") is True):
            return
        if content.get("persist_status") != "not_configured":
            return
        contract = (CompletedTurnHistoryCheckpointCandidate if content.get("coverage_scope") == "current_completed_turn"
                    else HistoryCheckpointCandidate)
        candidate = contract.model_validate({name: content[name] for name in contract.model_fields if name in content})
        checkpoints.append(candidate.model_dump(exclude_none=True, exclude_unset=True))
    except (TypeError, ValueError):
        logger.warning("Ignoring invalid AgentOS history checkpoint")


def _project_event(projection, files, checkpoints, data, payload, run_id, user_id):
    if payload.get("type") == "execution_result":
        return
    if payload.get("type") == PENDING_TURN_METRICS:
        metrics = payload.get("content")
        if isinstance(metrics, dict) and metrics.get("run_id") == run_id:
            projection.project(json.dumps({
                "type": PENDING_TURN_METRICS, "content": json.dumps(metrics, ensure_ascii=False),
            }))
        return
    if payload.get("type") == "history_summary":
        _collect_checkpoint(checkpoints, payload.get("content"))
    if payload.get("type") == "skill_artifact":
        raise RuntimeServiceUnavailableError("Runtime must upload skill artifacts before projection")
    if payload.get("type") != "file_artifact":
        projection.project(data)
        return

    content = payload.get("content")
    try:
        content = json.loads(content) if isinstance(content, str) else content
        for artifact in content["artifacts"]:
            name = artifact["object_name"]
            if not is_run_output_object(name, user_id, run_id):
                raise ValueError("Artifact object reference is outside the run's output scope")
            # Replays must compare the stable object metadata, without expiring signatures.
            files[name] = {key: value for key, value in artifact.items() if key != "presigned_url"}
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeServiceUnavailableError("Invalid Runtime file artifact") from exc


async def read_assistant_projection(resume, reference: AgentRunReference, user_id: str, tenant_id: str) -> AssistantHistoryOutput:
    """Replay and validate terminal history before handing it to a storage writer."""
    projection = AssistantMessageProjection(persist_units=True)
    files, checkpoints = {}, []
    status, chunks = await _consume_projection(resume, reference, user_id, tenant_id, projection, files, checkpoints)
    answer, _ = canonicalize_assistant_units(projection.units)
    return AssistantHistoryOutput(
        projection, answer, status, chunks, transform_skill_files_to_standard_format(list(files.values())), checkpoints,
    )
