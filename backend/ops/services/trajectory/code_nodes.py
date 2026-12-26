# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Simplify successful execution wrappers after original subtree metrics are computed."""

from collections import defaultdict

from nexent.monitor.trajectory.reader import READ_CHECKPOINT


def _is_executor(node):
    return node["kind"] == "tool" and node["attributes"].get("nexent.tool.is_executor") is True


def simplify_code_nodes(nodes, *, check, indexed=False):
    """Use the existing parent index for large trees instead of building two more trees."""
    edges = defaultdict(list)
    protected, executors, codes = set(), set(), set()

    def remember(group, identity):
        if indexed:
            check(retained=128 + len(identity.encode()) * 4)
        group.add(identity)

    for ordinal, (identity, node) in enumerate(nodes.items()):
        if indexed and ordinal % 256 == 0:
            yield READ_CHECKPOINT
        check()
        if not indexed:
            edges[node["parent_id"]].append(identity)
        if _is_executor(node):
            remember(executors, identity)
        elif node["kind"] == "phase" and node["name"] == "code.execute":
            remember(codes, identity)
        if node["status"] not in {"completed", "success"}:
            # Keep diagnostic ancestors even if their own status was captured as successful.
            current = identity
            while current in nodes and current not in protected:
                remember(protected, current)
                current = nodes[current]["parent_id"]

    def children(identity):
        return nodes.children(identity) if indexed else iter(edges[identity])

    for ordinal, identity in enumerate(executors):
        if indexed and ordinal % 256 == 0:
            yield READ_CHECKPOINT
        node = nodes[identity]
        if identity in protected or node["_bodies"].get("output") is None:
            continue
        code_id = None
        for child in children(identity):
            check()
            if child in codes:
                if code_id is not None:
                    break
                code_id = child
            else:
                candidate = nodes[child]
                if candidate["kind"] != "phase" or candidate["name"] != "agent.sandbox.initialize":
                    break
        else:
            if code_id is not None and not any(children(code_id)):
                code = nodes[code_id]
                if "output" not in code["_bodies"] and "output" not in code["_availability"]:
                    # Keep the original Text coordinates for chunked historical reads.
                    code["_bodies"]["output"] = node["_bodies"]["output"]
                    nodes[code_id] = code

    removed = set()
    for ordinal, identity in enumerate(codes):
        if indexed and ordinal % 256 == 0:
            yield READ_CHECKPOINT
        if identity not in protected and nodes[identity]["parent_id"] in executors and any(children(identity)):
            removed.add(identity)

    def effective_children(identity):
        for child in children(identity):
            if child in removed:
                yield from children(child)
            else:
                yield child

    wrappers = set()
    for ordinal, identity in enumerate(executors):
        if indexed and ordinal % 256 == 0:
            yield READ_CHECKPOINT
        if identity in protected or nodes[identity]["parent_id"] not in nodes:
            continue
        found = False
        for child in effective_children(identity):
            check()
            found = True
            if child not in codes and nodes[child]["kind"] not in {"agent", "model", "tool"}:
                break
        else:
            if found:
                wrappers.add(identity)
    removed.update(wrappers)

    for ordinal, (identity, node) in enumerate(nodes.items()):
        if indexed and ordinal % 256 == 0:
            yield READ_CHECKPOINT
        check()
        if identity not in removed:
            parent = node["parent_id"]
            while parent in removed:
                parent = nodes[parent]["parent_id"]
            if parent != node["parent_id"]:
                node["parent_id"] = parent
                nodes[identity] = node
            node["direct_child_count"] = 0
    for identity in removed:
        del nodes[identity]
    if not indexed:
        for node in nodes.values():
            if node["parent_id"] in nodes:
                nodes[node["parent_id"]]["direct_child_count"] += 1
    return nodes
