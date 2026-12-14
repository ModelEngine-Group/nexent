# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Group preparation in the read view without adding spans to the original trace."""

from .primitives import finite_number

PRE_CALL = "agent.before_first_call"


def group_pre_call(nodes, root_id, spans, aliases, check):
    """Use physical starts before simplified wrappers or pagination can hide the first call."""
    root = nodes[root_id]
    if root["kind"] != "agent" or not root["started_at"] or not root["finished_at"]:
        return nodes
    identity = f"{root_id}:before_first_call"
    if identity in nodes or (root.get("tool_argument_rejection") and not root["_models"]):
        return nodes

    start = end = first = None
    setup = []
    for key, (span, attrs) in spans.items():
        node = nodes.get(aliases[key])
        if node is None:
            continue
        check()
        if node is root:
            if span.get("name") != "agent.run" and not attrs.get("nexent.trajectory.root"):
                return nodes
            start = finite_number(span.get("startTimeUnixNano"), integer=True)
            end = finite_number(span.get("endTimeUnixNano"), integer=True)
        elif node["kind"] in ("model", "tool"):
            stamp = finite_number(span.get("startTimeUnixNano"), integer=True)
            if not stamp or not node["started_at"]:
                return nodes
            if first is None or stamp < first[0]:
                first = (stamp, node["started_at"])
        elif node["kind"] == "phase" and node["parent_id"] == root_id:
            if node["name"] == PRE_CALL:
                return nodes
            if not node["_models"] and not node["_tools"]:
                setup.append((node, span))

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
        # The root uses a monotonic clock truncated to milliseconds. Reject larger wall clock jumps.
        if root["duration_ms"] is not None and duration >= root["duration_ms"] + 1:
            return nodes
        status = "completed"

    step = {
        "id": identity, "parent_id": root_id, "display_trace_id": identity,
        "kind": "phase", "name": PRE_CALL, "status": status,
        "started_at": root["started_at"], "finished_at": finished, "duration_ms": duration,
        "agent_version_no": None, "agent_version_name": None, "model": None,
        "model_call_count": None, "tool_call_count": None, "direct_child_count": 0,
        "usage": None, "ttft_ms": None, "throughput": None,
        "attributes": {}, "source": root["source"], "_agent_id": None, "_bodies": {}, "_availability": {},
    }
    if first is None and root.get("failure_reason"):
        step["failure_reason"] = root["failure_reason"]
        if run_id := root["attributes"].get("nexent.agent_run_id"):
            step["attributes"]["nexent.agent_run_id"] = run_id
    for child, span in setup:
        begin = finite_number(span.get("startTimeUnixNano"), integer=True)
        finish = finite_number(span.get("endTimeUnixNano"), integer=True)
        if begin is not None and finish is not None and start <= begin <= finish <= stop:
            child["parent_id"] = identity
    return {root_id: root, identity: step, **nodes}
