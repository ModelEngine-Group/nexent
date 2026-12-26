# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""CPU-only graph projection. No layout operation changes the directed edge table."""

import logging
import time

import igraph as ig
import numpy as np
from scipy import sparse


logger = logging.getLogger(__name__)
GOLDEN_ANGLE = np.pi * (3 - np.sqrt(5))


def _partition(matrix, resolution, iterations):
    upper = sparse.triu(matrix, 1, format="coo")
    graph = ig.Graph(matrix.shape[0], np.column_stack((upper.row, upper.col)))
    groups = graph.community_leiden(
        objective_function="modularity",
        weights=upper.data.tolist(),
        resolution=resolution,
        n_iterations=iterations,
    )
    return np.asarray(groups.membership, dtype=np.int32)


def _normalize(matrix):
    mass = np.maximum(1, np.asarray(matrix.sum(axis=1)).ravel())
    return sparse.diags(1 / mass) @ matrix


def _groups(matrix, mass):
    """Small components keep their own area. Split only the large components."""
    count, comp = sparse.csgraph.connected_components(matrix, directed=False)
    if mass.sum() < 400:
        return comp
    split = _partition(matrix, 1.17, 3)
    big = np.bincount(comp, weights=mass)[comp] >= 400
    group = np.where(big, split + count, comp)
    # Absorb tiny communities into their strongest connected neighbour.
    size = np.bincount(group, weights=mass)
    small = (size[group] < 100) & big
    for _ in range(5):
        idx = np.flatnonzero(small)
        if not len(idx):
            break
        votes = matrix[idx] @ sparse.csr_matrix(
            ((~small).astype(np.float32), (np.arange(len(group)), group)),
            shape=(len(group), len(size)),
        )
        valid = votes.sum(axis=1).A1 > 0
        group[idx[valid]] = votes[valid].argmax(axis=1).A1
        small[idx[valid]] = False
    return np.unique(group, return_inverse=True)[1].ravel()


def _centers(radius, macro):
    """Pack large communities by affinity, then place small islands outside them."""
    order = np.argsort(-radius)
    main = order[: min(96, (radius >= 8).sum())]
    centers = np.zeros((len(radius), 2))
    if len(main):
        r = radius[main]
        phi = GOLDEN_ANGLE * np.arange(len(r))
        p = np.column_stack((np.cos(phi), np.sin(phi))) * np.sqrt(np.cumsum(r * r))[:, None] * 1.55
        weight = macro[main][:, main].toarray()
        np.fill_diagonal(weight, 0)
        weight /= np.maximum(1, weight.sum(axis=1, keepdims=True))
        minimum = r[:, None] + r + 4
        for step in range(150):
            if step < 100:
                p += (weight @ p - p) * (100 - step) * 0.0009
            delta = p[:, None] - p
            dist = np.maximum(np.linalg.norm(delta, axis=2), 0.001)
            push = np.maximum(0, minimum - dist) / dist
            p += (delta * push[:, :, None]).sum(axis=1) * 0.43
        centers[main] = p
    # Shelf packing for disconnected tails avoids quadratic component comparisons.
    tail = order[len(main) :]
    if len(tail):
        width = max(np.sqrt(np.sum((radius[tail] * 2 + 4) ** 2)), 2 * radius[tail[0]] + 4)
        x, y, height = 0, 0, 0
        if len(main):
            y = np.max(centers[main, 1] + radius[main]) + 6
        for i in tail:
            side = 2 * radius[i] + 4
            if x + side > width:
                x, y, height = 0, y + height, 0
            centers[i] = (x + side / 2 - width / 2, y + side / 2)
            x += side
            height = max(height, side)
    return centers


def _place(matrix, group, mass):
    sizes = np.bincount(group, weights=mass)
    radii = np.sqrt(sizes) * 3.2
    index = sparse.csr_matrix((np.ones(len(group)), (np.arange(len(group)), group)))
    centers = _centers(radii, (index.T @ matrix @ index).tocsr())
    links = matrix.tocoo()
    inside = group[links.row] == group[links.col]
    inner = sparse.csr_matrix((links.data[inside], (links.row[inside], links.col[inside])), shape=matrix.shape)
    normalized = _normalize(inner)
    # The second Leiden pass only sees intra-region edges. Diffusion puts adjacent
    # vertices into similar angular sectors without simulating every pair.
    rng = np.random.default_rng(42)
    field = rng.normal(size=(len(group), 2))
    if len(group) > 400:
        local = _partition(inner, 30, 2)
        field += rng.normal(size=(local.max() + 1, 2))[local] * 2
    for _ in range(6):
        field = field * 0.45 + normalized @ field * 0.55
    order = np.lexsort((np.arctan2(field[:, 1], field[:, 0]), group))
    rank = np.empty(len(group), dtype=float)
    rank[order] = np.cumsum(mass[order]) - (np.cumsum(sizes) - sizes)[group[order]]
    # Use the angular rank of local neighbours and a low discrepancy radial sequence.
    angle = rank / sizes[group] * 2 * np.pi
    dist = radii[group] * np.sqrt((rank * 0.61803398875) % 1)
    pos = np.column_stack((np.cos(angle), np.sin(angle))) * dist[:, None]
    small = sizes[group] < 32
    pos[small] = np.column_stack((np.cos(angle[small]), np.sin(angle[small]))) * radii[group[small], None] * 0.8
    strength = inner.sum(axis=1).A1
    pos[small & (strength >= (sizes[group] - 1)) & (sizes[group] > 2)] = 0
    for _ in range(3):
        pos[~small] += ((normalized @ pos - pos) * 0.19)[~small]
    # Leave room for horizontal labels on wide screens.
    if len(sizes) > 1:
        centers[:, 0] *= 1.45
    return centers[group] + pos


def _representatives(kind, region, degree, edges, owner, docs):
    entities = np.flatnonzero(kind == 0)
    a, b = edges.T
    # One vote per distinct document, then per distinct source. Multi-source
    # events stay independent and do not manufacture a single document owner.
    evid = (kind[a] == 0) & (kind[owner[b]] == 2)
    node, source = a[evid].astype(np.int64), owner[b[evid]]
    n = len(kind)

    def coverage(ids, values):
        return np.bincount(np.unique(ids * n + values) // n, minlength=n)

    chunks = coverage(node, source)
    doc = docs[source]
    valid = doc >= 0
    books = coverage(node[valid], doc[valid])
    score = np.log1p(books) * 3 + np.log1p(chunks) * 1.5 + np.log1p(degree) * 0.5
    ranked = entities[np.argsort(-score[entities], kind="stable")]
    _, first = np.unique(region[ranked], return_index=True)
    return np.unique(np.r_[first, np.arange(min(160, len(ranked)))])[:512], ranked


def layout(kind, edges, relations, relation_names, docs, job_id):
    start = time.monotonic()
    n = len(kind)
    degree = np.bincount(edges.ravel(), minlength=n).astype("<u4")
    loops = edges[:, 0] == edges[:, 1]
    if loops.any():
        degree -= np.bincount(edges[loops, 0], minlength=n).astype("<u4")
    if not n:
        return np.empty((0, 2), "<f4"), degree, degree, []
    a, b = edges.T
    owner = np.arange(n, dtype=np.int32)
    if "event_2_chunk" in relation_names:
        source = (relations == relation_names.index("event_2_chunk")) & (kind[a] == 1) & (kind[b] == 2)
        events, chunks = a[source], b[source]
        unique = np.bincount(events, minlength=n)[events] == 1
        owner[events[unique]] = chunks[unique]
    ids, back = np.unique(owner, return_inverse=True)
    back = back.ravel()
    mass = np.bincount(back)
    u, v = back[a], back[b]
    weights = np.where((kind[a] == 0) & (kind[b] == 0), 6, 1).astype(np.float32)
    matrix = sparse.csr_matrix((weights, (u, v)), shape=(len(ids), len(ids)))
    matrix = matrix + matrix.T
    matrix.setdiag(0)
    matrix.eliminate_zeros()
    compacted = time.monotonic()
    group = _groups(matrix, mass)
    partitioned = time.monotonic()
    xy = _place(matrix, group, mass)[back]
    events = np.flatnonzero(owner != np.arange(n))
    if events.size:
        order = events[np.argsort(owner[events], kind="stable")]
        rank = np.arange(len(order)) - np.repeat(np.cumsum(mass - 1) - (mass - 1), mass - 1)
        angle = rank * GOLDEN_ANGLE + owner[order]
        xy[order] += np.column_stack((np.cos(angle), np.sin(angle))) * np.sqrt(rank[:, None] + 1) * 1.25
    region = group[back].astype("<u4")
    placed = time.monotonic()
    first, ranked = _representatives(kind, region, degree, edges, owner, docs)
    logger.info(
        "overview job=%s contract=%.3fs partition=%.3fs layout=%.3fs labels=%.3fs regions=%d",
        job_id,
        compacted - start,
        partitioned - compacted,
        placed - partitioned,
        time.monotonic() - placed,
        int(group.max() + 1),
    )
    return xy.astype("<f4"), degree, region, ranked[first].tolist()
