# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Project the intervals before and after physical calls without changing the original trace."""

from nexent.monitor.trajectory.reader import READ_CHECKPOINT

from .primitives import finite_number
from .runtime_preparation import group_runtime

PRE_CALL = "agent.before_first_call"
POST_CALL = "agent.after_last_call"


def _phase(root, name, status, started, finished, duration):
    identity = f"{root['id']}:{name.removeprefix('agent.')}"
    return {
        "id": identity, "parent_id": root["id"], "display_trace_id": identity,
        "kind": "phase", "name": name, "status": status,
        "started_at": started, "finished_at": finished, "duration_ms": duration,
        "agent_version_no": None, "agent_version_name": None, "model": None,
        "model_call_count": None, "tool_call_count": None, "direct_child_count": 0,
        "usage": None, "ttft_ms": None, "throughput": None,
        "attributes": {}, "source": root["source"], "_agent_id": None, "_bodies": {}, "_availability": {},
    }


def group_call_phases(nodes, root_id, spans, aliases, check, runtime_details, *, indexed=False):
    """Use complete physical boundaries before simplification or pagination can hide calls."""
    root = nodes[root_id]
    if root["kind"] != "agent" or not root["started_at"] or not root["finished_at"]:
        return nodes
    if root.get("tool_argument_rejection") and not root["_models"]:
        return nodes

    start = end = first = last = None
    valid_ends = True
    recorded, setup = set(), []
    for index, (key, (span, attrs)) in enumerate(spans.items()):
        if index and index % 256 == 0:
            yield READ_CHECKPOINT
        node = nodes.get(aliases[key])
        if node is None:
            continue
        check()
        begin = finite_number(span.get("startTimeUnixNano"), integer=True)
        finish = finite_number(span.get("endTimeUnixNano"), integer=True)
        if node["id"] == root_id:
            if span.get("name") != "agent.run" and not attrs.get("nexent.trajectory.root"):
                return nodes
            start, end = begin, finish
        elif node["kind"] in ("model", "tool"):
            if not begin or not node["started_at"]:
                return nodes
            if first is None or begin < first[0]:
                first = (begin, node["started_at"])
            if finish is None or finish < begin or not node["finished_at"]:
                valid_ends = False
            elif last is None or finish > last[0]:
                last = (finish, node["finished_at"])
        elif node["kind"] == "phase":
            if node["parent_id"] == root_id and node["name"] in (PRE_CALL, POST_CALL):
                recorded.add(node["name"])
            elif not node["_models"] and not node["_tools"] and begin is not None and finish is not None:
                if indexed:
                    check(retained=768 + 4 * (len(node["id"]) + len(node["name"]) + len(node["parent_id"] or "")))
                    node = {key: node[key] for key in ("id", "name", "parent_id")}
                setup.append((node, begin, finish))

    if start is None or end is None or end < start:
        return nodes
    if first is None:
        if root["status"] not in ("failed", "error", "cancelled"):
            return nodes
        stop, finished, duration = end, root["finished_at"], root["duration_ms"]
        status = root["status"]
    else:
        stop, finished = first
        if not start <= stop <= end:
            return nodes
        duration = (stop - start) / 1_000_000
        if root["duration_ms"] is not None and duration >= root["duration_ms"] + 1:
            return nodes
        status = "completed"

    step = _phase(root, PRE_CALL, status, root["started_at"], finished, duration)
    if PRE_CALL not in recorded and step["id"] not in nodes:
        if first is None and root.get("failure_reason"):
            step["failure_reason"] = root["failure_reason"]
            if run_id := root["attributes"].get("nexent.agent_run_id"):
                step["attributes"]["nexent.agent_run_id"] = run_id
        contained = [item for item in setup if start <= item[1] <= item[2] <= stop]
        group_runtime(nodes, step, start, stop, contained, runtime_details)
        if not indexed:
            nodes = {root_id: root, step["id"]: step, **nodes}
        else:
            nodes[step["id"]] = step

    if not valid_ends or last is None or last[0] >= end or POST_CALL in recorded:
        return nodes
    # Root durations are truncated to milliseconds. A larger clock jump makes the tail unreliable.
    if root["duration_ms"] is not None and (end - start) / 1e6 >= root["duration_ms"] + 1:
        return nodes
    # A failed model or tool does not imply that resource cleanup failed.
    status = "completed" if root["status"] in ("completed", "success") else "ended"
    tail = _phase(root, POST_CALL, status, last[1], root["finished_at"], (end - last[0]) / 1e6)
    nodes.setdefault(tail["id"], tail)
    return nodes
