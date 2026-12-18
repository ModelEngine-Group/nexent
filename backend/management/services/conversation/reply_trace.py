# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Resolve one authorized business reply and its durable native OTLP segments."""

import json
import os

from contracts.constants import environment
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from contracts.reply_trace import ReplySource
from contracts.roles import has_any_role
from infrastructure.rdb.client import get_db_session
from infrastructure.trace.trajectory_io import TrajectoryConflict, TrajectoryCorrupt, prefix_hash
from infrastructure.trace.trajectory_nodes import parse_nodes
from infrastructure.trace.trajectory_reader import JSONReader, Text, TrajectoryReadBudgetExceeded, read_text
from infrastructure.trace.trajectory_runtime import authorize_capture
from infrastructure.trace.trajectory_store import CaptureIdentity, TrajectoryFileStore, uuid_string
from management.db.conversation.trace_source import actor_roles, admitted_epoch, resolve_execution, resolve_source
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


def project_execution(requests, trajectory_id, *, complete, archived_bodies=False, fd=None):
    """Project the original steps, never the Ops tree or raw model messages."""
    nodes, spans, aliases, _, coverage = parse_nodes(
        requests, conversation_id=None, trajectory_id=trajectory_id, complete=complete,
        archived_bodies=archived_bodies,
    )
    result = []
    for key, (span, attrs) in spans.items():
        node = nodes.get(aliases[key])
        if not node:
            continue
        facts = node["_facts"]
        tool = facts["dispatched"]
        bodies = node["_bodies"]
        truncated = [k for k in ("input", "output") if attrs.get(f"{k}.truncated") or k in node["_availability"] or
                     (isinstance(bodies.get(k), Text) and len(bodies[k]) < bodies[k].char_count)]
        step = {
            **facts, "kind": node["kind"], "trajectory_id": trajectory_id, "root": node["_root"],
            "name": node["name"], "parent_span_id": str(span.get("parentSpanId", "")),
            "status": "success" if facts["business_status"] in {"completed", "success"} else "error",
            "started_at": node["started_at"], "duration_ms": node["duration_ms"],
            "tool_name": node["name"] if tool else None,
            "skill_id": attrs.get("nexent.skill.id") if tool else None,
            "skill_name": attrs.get("nexent.skill.name") if tool else None,
            "script_skill_id": attrs.get("nexent.script_skill.id") if tool else None,
            "script_skill_name": attrs.get("nexent.script_skill.name") if tool else None,
            "workbench_version": attrs.get("nexent.workbench_version"),
            "truncated": truncated,
        }
        for slot in ("input", "output"):
            step[slot] = _safe_body(bodies.get(slot)) if (tool or node["_root"]) and slot not in truncated else None
        if node["kind"] == "agent":
            snapshot = attrs.get("nexent.run.snapshot")
            if isinstance(snapshot, Text) and len(snapshot) < snapshot.char_count:
                snapshot = read_text(fd, snapshot.start, snapshot.end)["text"] if fd is not None else None
            config = _safe_body(snapshot)
            if isinstance(config, dict):
                step["_agent_config"] = config.get("effective_config", {}).get("agent_config") or {}
        result.append(step)
    if not any(node["root"] for node in result):
        raise TrajectoryCorrupt("Missing root execution")
    return sorted(result, key=lambda n: n["order"]), coverage["complete"]


def _segment_nodes(directory, run):
    trajectory_id = uuid_string(run["trajectory_id"])
    fd = directory.open(f"{trajectory_id}.otlp.jsonl", os.O_RDONLY)
    try:
        size = run["confirmed_bytes"]
        if os.fstat(fd).st_size != size or prefix_hash(fd, size).hexdigest() != run["confirmed_sha256"]:
            raise TrajectoryCorrupt("Execution content changed")
        return project_execution(
            JSONReader(fd, size).requests(), trajectory_id, complete=run["capture_state"] == "ready",
            archived_bodies="body_blocks" in run, fd=fd,
        )
    finally:
        os.close(fd)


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
            reply["segments"] = []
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
                    steps, complete = _segment_nodes(directory, run)
                    root = next(n for n in steps if n["root"])
                    agent = run.get("root_agent_id") or root["agent_id"]
                    version = run.get("root_agent_version_no")
                    if version is None:
                        version = root["agent_version_no"]
                    elif root["agent_version_no"] not in (None, version):
                        version = None
                    for step in steps:
                        if step["agent_node_id"] == root["node_id"]:
                            step.update(agent_id=agent, agent_version_no=version)
                    nodes.extend(steps)
                    reply["segments"].append({
                        "trajectory_id": trajectory_id, "agent_id": agent, "agent_version_no": version,
                        "core": run.get("core_type"), "turn_no": run.get("turn_no"),
                        "business_status": run["business_status"], "capture_state": run["capture_state"],
                        "complete": complete,
                    })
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


def load_execution(source, user_id, tenant_id):
    with get_db_session() as session:
        roles = actor_roles(session, user_id, tenant_id)
        if not has_any_role(roles, {"OPS", "SU"}) or not environment.TRAJECTORY_READ_ENABLED:
            raise AppException(ErrorCode.COMMON_FORBIDDEN, "Trajectory access required")
        record = resolve_execution(session, source, tenant_id)
    record["nodes"] = read_segments(record, include_nodes=True)
    root = next(n for n in record["nodes"] if n["root"])
    record.update(question=root["input"], answer=root["output"])
    return record


def load_reply_trace(source: dict, user_id: str, tenant_id: str, *, automatic=False, owner_only=False) -> dict:
    source = ReplySource.model_validate(source).model_dump()
    with get_db_session() as session:
        roles = actor_roles(session, user_id, tenant_id)
        epoch = None
        if automatic:
            epoch = admitted_epoch(session, source, user_id, tenant_id)
            if epoch is None:
                raise AppException(ErrorCode.AGENT_EVOLUTION_CONFLICT, "Consent no longer active",
                                   {"reason": "epoch_changed"})
        elif owner_only:
            # A one-off request never inherits a staff member's broader read privileges.
            roles = []
        elif not has_any_role(roles, {"OPS", "SU"}) or not environment.TRAJECTORY_READ_ENABLED:
            raise AppException(ErrorCode.COMMON_FORBIDDEN, "Trajectory access required",
                               {"reason": "trajectory_forbidden"})
        reply = resolve_source(session, source, user_id, tenant_id, roles)
    reply["nodes"] = read_segments(reply, include_nodes=True)
    if automatic or owner_only:
        for node in reply["nodes"]:
            node.pop("_agent_config", None)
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
