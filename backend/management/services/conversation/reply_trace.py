# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Resolve one authorized business reply and its durable native OTLP segments."""

import json
import os
from datetime import UTC, datetime

from contracts.constants import environment
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from contracts.reply_trace import ReplySource
from contracts.roles import has_any_role
from infrastructure.rdb.client import get_db_session
from infrastructure.trace.trajectory_io import TrajectoryConflict, TrajectoryCorrupt, prefix_hash
from infrastructure.trace.trajectory_reader import JSONReader, TrajectoryReadBudgetExceeded
from infrastructure.trace.trajectory_runtime import authorize_capture
from infrastructure.trace.trajectory_store import CaptureIdentity, TrajectoryFileStore, uuid_string
from management.db.conversation.trace_source import actor_roles, admitted_epoch, resolve_source
from nexent.monitor.local_content import local_content_value


def is_current_epoch(source: dict, user_id: str, tenant_id: str, epoch: int) -> bool:
    """Recheck just before storing an automatically generated suggestion."""
    with get_db_session() as session:
        return epoch is not None and admitted_epoch(session, source, user_id, tenant_id) == epoch


def _safe_body(body):
    if not body:
        return None
    try:
        value = json.loads(body)
    except (ValueError, TypeError):
        value = str(body)
    return local_content_value(value, redact_json_strings=True)


def _evidence(span, trajectory_id):
    attrs = {str(field["key"]): next(iter(field["value"].values()), None)
             for field in span.get("attributes", [])}
    if attrs.get("nexent.trajectory_id") != trajectory_id:
        return None
    semantic = str(attrs.get("openinference.span.kind", "")).upper()
    kind = {"AGENT": "agent", "TOOL": "tool", "LLM": "model"}.get(semantic)
    if attrs.get("nexent.trajectory.root"):
        kind = "agent"
    elif attrs.get("tool.name"):
        kind = "tool"
    if attrs.get("nexent.skill.id") and not kind:
        kind = "tool"
    if not kind:
        return None
    started = int(span.get("startTimeUnixNano", 0))
    code = (span.get("status") or {}).get("code")
    # Record references and actual tool I/O, never raw model prompts, reasoning or provider bodies.
    return {
        "kind": kind, "trajectory_id": trajectory_id, "span_id": str(span["spanId"]),
        "parent_span_id": str(span.get("parentSpanId", "")), "root": bool(attrs.get("nexent.trajectory.root")),
        "name": str(attrs.get("tool.name") or attrs.get("agent.name") or span.get("name", "")),
        "status": "error" if code in (2, "STATUS_CODE_ERROR") else "success",
        "started_at": datetime.fromtimestamp(started / 1e9, UTC).isoformat(),
        "agent_id": attrs.get("agent.id"), "tool_name": attrs.get("tool.name"),
        "skill_id": attrs.get("nexent.skill.id"), "skill_name": attrs.get("nexent.skill.name"),
        "workbench_version": attrs.get("nexent.workbench_version"),
        "input": _safe_body(attrs.get("input.value")) if kind == "tool" else None,
        "output": _safe_body(attrs.get("output.value")) if kind == "tool" else None,
    }


def _segment_nodes(directory, run):
    trajectory_id = uuid_string(run["trajectory_id"])
    fd = directory.open(f"{trajectory_id}.otlp.jsonl", os.O_RDONLY)
    nodes = []
    try:
        size = run["confirmed_bytes"]
        if os.fstat(fd).st_size != size or prefix_hash(fd, size).hexdigest() != run["confirmed_sha256"]:
            raise TrajectoryCorrupt("Execution content changed")
        for request in JSONReader(fd, size).requests():
            for resource in request.get("resourceSpans", []):
                for scope in resource.get("scopeSpans", []):
                    for span in scope.get("spans", []):
                        node = _evidence(span, trajectory_id)
                        if node:
                            nodes.append(node)
    finally:
        os.close(fd)
    if not any(node["root"] for node in nodes):
        raise TrajectoryCorrupt("Missing root execution")
    return sorted(nodes, key=lambda node: node["started_at"])


def _unavailable():
    return AppException(ErrorCode.AGENT_EVOLUTION_INVALID, "No complete reply trace is available",
                        {"reason": "trace_unavailable"})


def read_segments(reply, *, include_nodes):
    identity = CaptureIdentity(
        reply["tenant_id"], reply["user_id"], str(reply["source"]["conversation_id"]),
        str(reply["agent_id"]) if reply["agent_id"] else None,
    )
    nodes = []
    try:
        store = TrajectoryFileStore(environment.TRAJECTORY_ROOT_DIR, authorize=authorize_capture,
                                    storage_mode=environment.TRAJECTORY_STORAGE_MODE, initialize_storage=False)
        with store._session(identity, read_only=True) as directory:
            manifest = directory.read_json("meta.json")
            runs = {run["trajectory_id"]: run for run in manifest["runs"]}
            total = 0
            for trajectory_id in reply["executions"]:
                run = runs.get(trajectory_id)
                if not run or not run.get("publication_no") or run.get("cleanup_reason"):
                    raise _unavailable()
                if run["capture_state"] not in {"ready", "incomplete"}:
                    raise _unavailable()
                if include_nodes:
                    total += run["confirmed_bytes"]
                    if total > environment.TRAJECTORY_QUERY_MAX_BYTES:
                        raise _unavailable()
                    nodes.extend(_segment_nodes(directory, run))
            first = runs[reply["executions"][0]]
            if first.get("root_agent_id") is not None:
                reply["agent_id"] = int(first["root_agent_id"])
            if first.get("root_agent_version_no") is not None:
                reply["agent_version_no"] = first["root_agent_version_no"]
            reply["agent_name"] = first.get("root_agent_name")
            reply["core"] = first.get("core_type")
            reply["business_status"] = run["business_status"]
    except (OSError, TrajectoryCorrupt, TrajectoryConflict, TrajectoryReadBudgetExceeded) as exc:
        raise _unavailable() from exc
    return nodes


def load_reply_trace(source: dict, user_id: str, tenant_id: str, *, automatic=False) -> dict:
    source = ReplySource.model_validate(source).model_dump()
    with get_db_session() as session:
        roles = actor_roles(session, user_id, tenant_id)
        epoch = None
        if automatic:
            epoch = admitted_epoch(session, source, user_id, tenant_id)
            if epoch is None:
                raise AppException(ErrorCode.AGENT_EVOLUTION_CONFLICT, "Consent no longer active",
                                   {"reason": "epoch_changed"})
        elif not has_any_role(roles, {"OPS", "SU"}) or not environment.TRAJECTORY_READ_ENABLED:
            raise AppException(ErrorCode.COMMON_FORBIDDEN, "Trajectory access required",
                               {"reason": "trajectory_forbidden"})
        reply = resolve_source(session, source, user_id, tenant_id, roles)
    reply["nodes"] = read_segments(reply, include_nodes=True)
    reply["epoch"] = epoch
    reply.pop("minio_files")
    root = next(node for node in reply["nodes"] if node["root"])
    reply["workbench_version"] = int(root["workbench_version"]) if root.get("workbench_version") else None
    config = reply.pop("workbench_config") or {}
    reply["skill_mounts"] = config.get("skill_mounts", [])
    reply["agent_name"] = reply.get("agent_name") or root["name"]
    reply["started_at"] = reply["started_at"].isoformat() if reply["started_at"] else None
    for field in ("question", "answer", "comment"):
        reply[field] = local_content_value(reply[field], redact_json_strings=True)
    return reply
