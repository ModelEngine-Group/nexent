# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Fold runtime timings into the pre-call summary without rewriting archived spans."""

from collections import Counter, defaultdict

from .primitives import finite_number

RUNTIME = "agent.runtime.prepare"
DETAILS = {
    "agent.execution.initialize": "initialize",
    "context.assemble": "context",
    "model.request.prepare": "request",
}
_PRIORITY = ("separate", *DETAILS.values(), "build")


def _partition(start, stop, intervals):
    """Count concurrent intervals once, reserving the union of separately visible steps."""
    events = defaultdict(list)
    events[start], events[stop] = [], []
    for begin, end, key in intervals:
        events[begin].append((key, 1))
        events[end].append((key, -1))
    active, totals = Counter(), Counter()
    previous = start
    for current in sorted(events):
        if current > previous:
            key = next((name for name in _PRIORITY if active[name]), "other")
            totals[key] += current - previous
        for key, delta in events[current]:
            active[key] += delta
            totals.setdefault(key, 0)
        previous = current
    return {key: value / 1e6 for key, value in totals.items()}


def group_runtime(nodes, step, start, stop, setup, details):
    """Remove only the runtime wrapper. Preserve nested phases, bodies and their navigation."""
    root_id = step["parent_id"]
    folded = set()
    intervals = []
    for node, begin, end in setup:
        if node["parent_id"] != root_id:
            continue
        if node["name"] == RUNTIME:
            folded.add(node["id"])
            intervals.append((begin, end, "build"))
        else:
            actual = nodes[node["id"]]
            actual["parent_id"] = step["id"]
            nodes[actual["id"]] = actual
            intervals.append((begin, end, "separate"))
    if folded:
        for node, begin, end in setup:
            if node["parent_id"] in folded:
                intervals.append((begin, end, "separate"))
        for node in nodes.values():
            if node["parent_id"] in folded:
                node["parent_id"] = step["id"]
                nodes[node["id"]] = node
        for identity in folded:
            del nodes[identity]

    for node, span in details:
        if node["parent_id"] != root_id and node["parent_id"] not in folded:
            continue
        begin = finite_number(span.get("startTimeUnixNano"), integer=True)
        end = finite_number(span.get("endTimeUnixNano"), integer=True)
        if begin is not None and end is not None and start <= begin <= end <= stop:
            intervals.append((begin, end, DETAILS[node["name"]]))
    if any(key != "separate" for _, _, key in intervals):
        step["attributes"]["nexent.runtime.timings_ms"] = _partition(start, stop, intervals)
