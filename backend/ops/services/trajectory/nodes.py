# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Apply Ops-only grouping and display folding to normalized execution nodes."""

from nexent.monitor.trajectory.trajectory_nodes import parse_nodes

from .code_nodes import simplify_code_nodes
from .pre_call import group_call_phases
from .runtime_preparation import DETAILS


def build_nodes(
    requests, *, conversation_id, complete=True, check=lambda **_: None,
    defer_previews=False, archived_bodies=False, run_core_type=None, original=False,
    on_original=None,
):
    context_details = {name: [] for name in DETAILS}
    nodes, spans, aliases, root_id, coverage = parse_nodes(
        requests, context_details=context_details, conversation_id=conversation_id, complete=complete, check=check,
        defer_previews=defer_previews, archived_bodies=archived_bodies, run_core_type=run_core_type,
    )
    for key, (_, attrs) in spans.items():
        node = nodes.get(aliases[key])
        if node is not None:
            truncated = [slot for slot in ("input", "output") if attrs.get(f"{slot}.truncated")]
            if truncated:
                node["truncated"] = truncated
    if on_original is not None:
        on_original(nodes, spans, aliases, root_id, coverage)
    if not original and root_id and coverage["complete"]:
        details = [detail for items in context_details.values() for detail in items]
        nodes = group_call_phases(nodes, root_id, spans, aliases, check, details)
    for node in nodes.values():
        for field in ("_models", "_tools", "_executors", "_totals", "_known"):
            node.pop(field, None)
    if not original:
        nodes = simplify_code_nodes(nodes, check=check)
    return list(nodes.values()), root_id, coverage
