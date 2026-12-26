# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import gzip
import io
import json
import struct
import threading

import numpy as np
import pytest

from ext_components.aidp.services import aidp_overview_service as svc


def row(source, target, relation, total=2):
    head = dict(id=source, node_type="entity", name="same")
    tail = dict(id=target, node_type="entity", name="same")
    return dict(head=head, tail=tail, total_count=total,
                edge=dict(id=f"{source}__{relation}__{target}", relation=relation))


def test_page_contract_and_binary_roundtrip(monkeypatch):
    calls = []
    pages = [[row("a", "b", "uses")], [row("a", "b", "supports")]]
    def fetch(*args, **kwargs):
        calls.append(args[4])
        return {"edges": pages.pop(0)}
    monkeypatch.setattr(svc, "_graph_request", fetch)
    job, graph = svc.Job(("u", "t", "k")), svc.Graph()
    graph.read(job, "", "", threading.Event())
    assert calls == [
        {"contains_count": True, "edge_limit_count": 10000, "edge_limit_begin": 0},
        {"contains_count": False, "edge_limit_count": 10000, "edge_limit_begin": 1},
    ]
    assert job.nodes == job.rows == 2
    parts = {}
    for name, meta, columns in graph.parts(job, threading.Event()):
        data = io.BytesIO()
        svc._write(data, meta, columns)
        buf = gzip.decompress(data.getvalue())
        end = 4 + struct.unpack("<I", buf[:4])[0]
        header = json.loads(buf[4:end])
        assert header["version"] == 1 and end % 4 == 0
        parts[name] = header
        for key, (dtype, size, offset) in header["columns"].items():
            header[key] = np.frombuffer(buf, dtype, size, end + offset).tolist()
    assert parts["overview"]["degree"] == [2, 2]
    assert parts["lookup"]["ids"] == ["a", "b"]
    assert parts["topology"]["ends"] == [0, 1, 0, 1]
    assert parts["topology"]["types"] == [0, 1]


@pytest.mark.parametrize("last_page", [[], [row("a", "b", "uses")]])
def test_bad_page_never_published(monkeypatch, last_page):
    pages = [[row("a", "b", "uses")], last_page]
    monkeypatch.setattr(svc, "_graph_request", lambda *a, **kw: {"edges": pages.pop(0)})
    job = svc.Job(("u", "t", "k"))
    svc._run(threading.Event(), job, "", "")
    assert job.stage == "failed" and not job.files


def test_owner_and_cleanup(monkeypatch):
    job = svc.Job(("u", "t", "k"), stage="ready")
    stream = io.BytesIO(b"part")
    job.files["lookup"] = stream
    monkeypatch.setitem(svc._jobs, job.id, job)
    for other in [("v", "t", "k"), ("u", "a", "k"), ("u", "t", "q")]:
        assert svc.get_status(other, job.id) is None
        assert svc.get_part(other, job.id, "lookup") is None
        svc.release(other, job.id)
    assert svc.get_part(job.owner, job.id, "lookup") == b"part"
    svc.release(job.owner, job.id)
    assert stream.closed and svc.get_status(job.owner, job.id) is None


def test_empty_and_multi_source_events():
    job, graph = svc.Job(("u", "t", "k")), svc.Graph()
    assert len(list(graph.parts(job, threading.Event()))) == 3
    for e, c in [("one", "c1"), ("multi", "c1"), ("multi", "c2")]:
        item = row(e, c, "event_2_chunk")
        item["head"]["node_type"] = "event"
        item["tail"]["node_type"] = "original_text"
        graph.ingest([item])
    _, _, cols = next(graph.parts(job, threading.Event()))
    assert np.isfinite(cols["xy"]).all()
    assert len(np.unique(cols["xy"], axis=0)) == 4
    assert cols["degree"].tolist() == [1, 2, 2, 1]
