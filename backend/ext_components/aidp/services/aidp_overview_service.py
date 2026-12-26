# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Ephemeral, user-scoped full graph builds. Workers never retain a decoded page."""

from __future__ import annotations

import asyncio
import gzip
import json
import logging
import struct
import tempfile
import threading
import time
import uuid
from array import array
from dataclasses import dataclass, field

from nexent.core.concurrency import ManagedTaskSpec

from ext_components.aidp.services.aidp_canvas_service import EDGES_PAGE_LIMIT, _graph_request
from management.thread_management import config_thread_manager


logger = logging.getLogger(__name__)
LANE = "aidp-graph-overview"
RETENTION = 900
Owner = tuple[str, str, str]


@dataclass
class Job:
    owner: Owner
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    stage: str = "queued"
    rows: int = 0
    total: int | None = None
    nodes: int = 0
    error: str | None = None
    created: float = field(default_factory=time.monotonic)
    timings: dict = field(default_factory=lambda: dict(http=0.0, json=0.0, ingest=0.0))
    files: dict = field(default_factory=dict)
    execution_id: str = ""

    def status(self):
        return dict(
            job_id=self.id,
            stage=self.stage,
            rows=self.rows,
            total=self.total,
            nodes=self.nodes,
            error=self.error,
            seconds=self.timings.copy(),
        )


class Graph:
    def __init__(self):
        self.indices = {}
        self.names = []
        self.kinds = bytearray()
        self.documents = {}
        self.docs = array("i")
        self.relations = {}
        self.edge_ids = set()
        self.ends = array("I")
        self.types = array("I")

    def node(self, node):
        key = node["id"]
        i = self.indices.get(key)
        if i is not None:
            return i
        kind = {"entity": 0, "event": 1, "original_text": 2}[node["node_type"]]
        name = node.get("name") or ""
        self.names.append(name if not kind else name[:64])
        self.kinds.append(kind)
        doc = (node.get("attrs") or {}).get("doc_id") if kind == 2 else None
        self.docs.append(self.documents.setdefault(doc, len(self.documents)) if doc else -1)
        self.indices[key] = i = len(self.indices)
        return i

    def ingest(self, rows):
        for row in rows:
            edge = row["edge"]
            key = edge["id"]
            if key in self.edge_ids:
                continue
            self.edge_ids.add(key)
            self.ends.append(self.node(row["head"]))
            self.ends.append(self.node(row["tail"]))
            self.types.append(self.relations.setdefault(edge["relation"], len(self.relations)))

    def read(self, job, server, key, stop):
        while not stop.is_set():
            offset = job.rows
            start = time.monotonic()
            data = _graph_request(
                server,
                key,
                "edges_query",
                job.owner[2],
                {
                    "edge_limit_begin": offset,
                    "edge_limit_count": EDGES_PAGE_LIMIT,
                    "contains_count": not offset,
                },
                timings=job.timings,
            )
            received = time.monotonic()
            rows = data["edges"]
            if not offset:
                job.total = data.get("total_count")
                if job.total is None and rows:
                    job.total = rows[0].get("total_count")
            length = len(rows)
            self.ingest(rows)
            del rows, data
            job.rows += length
            job.nodes = len(self.indices)
            elapsed = time.monotonic() - received
            job.timings["ingest"] += elapsed
            logger.info(
                "overview job=%s offset=%d rows=%d request_decode=%.3fs ingest=%.3fs",
                job.id,
                offset,
                length,
                received - start,
                elapsed,
            )
            if len(self.edge_ids) != job.rows:
                raise ValueError(f"Duplicate edges at offset {offset}")
            if job.total is not None:
                if job.rows == job.total:
                    break
                if not length or job.rows > job.total:
                    raise ValueError(f"Incomplete Edges response at offset {offset}")
            elif length < EDGES_PAGE_LIMIT:
                job.total = job.rows
                break
        self.edge_ids.clear()

    def parts(self, job, stop):
        import numpy as np

        from ext_components.aidp.services.aidp_overview_layout import layout

        job.stage = "layout"
        start = time.monotonic()
        kinds = np.frombuffer(self.kinds, dtype="u1")
        ends = np.frombuffer(self.ends, dtype=np.uint32).reshape(-1, 2)
        types = np.frombuffer(self.types, dtype=np.uint32)
        xy, degree, region, labels = layout(
            kinds,
            ends,
            types,
            list(self.relations),
            np.asarray(self.docs),
            job.id,
        )
        job.timings["layout"] = time.monotonic() - start
        if stop.is_set():
            return
        job.stage = "packing"
        yield (
            "overview",
            {"labels": [[i, self.names[i]] for i in labels]},
            {
                "xy": xy,
                "degree": degree,
                "region": region,
                "kind": kinds,
            },
        )
        yield (
            "topology",
            {"relations": list(self.relations)},
            {
                "ends": ends.astype("<u4", copy=False),
                "types": types.astype("<u4", copy=False),
            },
        )
        yield "lookup", {"ids": list(self.indices), "names": self.names}, {}


def _write(stream, meta, columns):
    """Little-endian header size, padded JSON schema, then aligned typed columns."""
    schema = {}
    offset = 0
    for name, values in columns.items():
        schema[name] = [values.dtype.str, values.size, offset]
        offset += values.nbytes
    header = json.dumps(dict(version=1, columns=schema, **meta), ensure_ascii=False, separators=(",", ":")).encode()
    header += b" " * (-len(header) % 4)
    with gzip.GzipFile(fileobj=stream, mode="wb", compresslevel=2) as out:
        out.write(struct.pack("<I", len(header)))
        out.write(header)
        for values in columns.values():
            out.write(values.tobytes())


_jobs: dict[str, Job] = {}
_lock = threading.RLock()


def _run(stop, job, server, key):
    start = time.monotonic()
    job.timings["queue"] = start - job.created
    job.stage = "reading"
    files = {}
    try:
        graph = Graph()
        graph.read(job, server, key, stop)
        if stop.is_set():
            return
        for name, header, columns in graph.parts(job, stop):
            if stop.is_set():
                return
            before = time.monotonic()
            files[name] = tempfile.TemporaryFile()
            _write(files[name], header, columns)
            job.timings[name] = time.monotonic() - before
            logger.info("overview job=%s part=%s bytes=%d", job.id, name, files[name].tell())
        job.timings["total"] = time.monotonic() - job.created
        with _lock:
            if not stop.is_set() and job.id in _jobs:
                job.files, files = files, {}
                job.stage = "ready"
        logger.info("overview job=%s nodes=%s edges=%s seconds=%s", job.id, job.nodes, job.rows, job.timings)
    except Exception:
        logger.exception("overview failed job=%s stage=%s offset=%s", job.id, job.stage, job.rows)
        job.error = f"{job.stage} (offset={job.rows})"
        job.stage = "failed"
    finally:
        for stream in files.values():
            stream.close()


def _finished(job, loop):
    with _lock:
        if job.id not in _jobs:
            return
        if job.stage not in ("ready", "failed"):
            job.error, job.stage = job.stage, "failed"
    if not loop.is_closed():
        loop.call_soon_threadsafe(loop.call_later, RETENTION, release, job.owner, job.id)


def start_job(owner, server, key):
    loop = asyncio.get_running_loop()
    with _lock:
        for job in _jobs.values():
            if job.owner == owner and job.stage not in ("ready", "failed"):
                return job.status()
        job = Job(owner)
        _jobs[job.id] = job
        try:
            execution = config_thread_manager.submit(
                LANE,
                ManagedTaskSpec(
                    task_name=LANE,
                    owner=owner[0],
                    run_id=job.id,
                    deadline_monotonic=time.monotonic() + 3600,
                    pass_cancel_event=True,
                ),
                _run,
                job,
                server,
                key,
            )
            job.execution_id = execution.execution_id
            execution.future.add_done_callback(lambda _: _finished(job, loop))
        except Exception:
            _jobs.pop(job.id, None)
            raise
        return job.status()


def get_status(owner, job_id):
    with _lock:
        job = _jobs.get(job_id)
        return job.status() if job and job.owner == owner else None


def get_part(owner, job_id, name):
    with _lock:
        job = _jobs.get(job_id)
        if not job or job.owner != owner or name not in job.files:
            return None
        stream = job.files[name]
        stream.seek(0)
        return stream.read()


def release(owner, job_id):
    with _lock:
        job = _jobs.get(job_id)
        if not job or job.owner != owner:
            return
        _jobs.pop(job_id)
        for stream in job.files.values():
            stream.close()
    if job.stage not in ("ready", "failed"):
        config_thread_manager.cancel(
            job.execution_id, "overview released", wait_timeout=0, mark_stuck_on_timeout=False
        )
