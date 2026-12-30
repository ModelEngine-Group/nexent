# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Verify deployed history protection without using real accounts or a live model."""

import hashlib
import json
import runpy
import sqlite3
import subprocess
import sys
import tracemalloc
from datetime import datetime
from pathlib import Path
from zipfile import ZipFile

import pytest
from sqlalchemy import JSON, Column, DateTime, Integer, String, create_engine
from sqlalchemy.orm import Session, declarative_base

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "infra/automation"))

from jiuwen_history import record_digest
from jiuwen_probe import copy_probe


class Unit(declarative_base()):
    __tablename__ = "units"
    conversation_id = Column(Integer, primary_key=True)
    unit_id = Column(Integer, primary_key=True)
    content = Column(JSON)
    created = Column(DateTime)
    delete_flag = Column(String)


@pytest.fixture
def history():
    class Cursor(sqlite3.Cursor):
        def fetchmany(self, size=1):
            batch = super().fetchmany(size)
            fetches.append(len(batch))
            return batch

    class Connection(sqlite3.Connection):
        def cursor(self):
            return super().cursor(factory=Cursor)

    fetches = []
    engine = create_engine("sqlite://", creator=lambda: sqlite3.connect(":memory:", factory=Connection))
    Unit.metadata.create_all(engine)
    with Session(engine) as db:
        db.add_all(Unit(conversation_id=cid, unit_id=i, delete_flag="Y" if i == 3 else "N",
                        created=datetime(2026, 12, 29, 1, 2, 3, 456),
                        content={"z": [None, "中文", i], "a": {"nested": True}})
                   for cid in (9, 7, 5) for i in reversed(range(7)))
        db.commit()
        yield db, fetches
    engine.dispose()


@pytest.mark.parametrize("ids", [[], [7], [9, 5]])
def test_snapshot_matches_legacy_json_including_composite_keys_and_empty_history(history, ids):
    db, fetches = history
    condition = Unit.conversation_id.in_(ids)
    rows = [{column.name: getattr(row, column.name) for column in Unit.__table__.columns}
            for row in db.query(Unit).filter(condition).order_by(*Unit.__table__.primary_key.columns)]
    expected = hashlib.sha256(json.dumps(rows, sort_keys=True, default=str).encode()).hexdigest()
    fetches.clear()
    assert record_digest(db, Unit, condition, batch_size=3) == expected
    assert sum(fetches) == len(rows)
    assert max(fetches, default=0) <= 3


def test_cleanup_detects_changes_to_originals_but_excludes_the_new_conversation(history):
    db, _ = history
    condition = Unit.conversation_id.in_([5, 7])
    before = record_digest(db, Unit, condition, batch_size=2)
    db.add(Unit(conversation_id=10, unit_id=1, content="new test"))
    db.commit()
    assert record_digest(db, Unit, condition) == before
    db.get(Unit, (7, 3)).content = "edited soft-deleted row"
    db.flush()
    assert record_digest(db, Unit, condition) != before
    db.rollback()
    db.delete(db.get(Unit, (5, 0)))
    db.flush()
    assert record_digest(db, Unit, condition) != before


def test_full_history_is_not_accumulated_between_fetches(history):
    db, _ = history
    # A few wide rows keep this test fast while exposing a list or a single JSON dump.
    db.query(Unit).update({Unit.content: "x" * (512 * 1024)})
    db.commit()
    tracing = tracemalloc.is_tracing()
    if not tracing:
        tracemalloc.start()
    try:
        before = tracemalloc.get_traced_memory()[0]
        tracemalloc.reset_peak()
        record_digest(db, Unit, Unit.conversation_id.in_([5, 7, 9]), batch_size=2)
        assert tracemalloc.get_traced_memory()[1] - before < 8 * 1024 * 1024
    finally:
        if not tracing:
            tracemalloc.stop()


@pytest.mark.parametrize("case", [
    "CONCURRENCY-D3", "AGENT-CREATOR-D4", "CREATOR-RESOURCES-D4",
    "SKILL-CREATOR-D4", "CLARIFICATION-D4", "WORKBENCH-HITL-D4",
])
def test_deployed_package_contains_only_probe_and_reader(case, monkeypatch):
    folder = ROOT / "cases" / f"JIUWEN-{case}-001"
    source = folder / ("fixture.py" if case.endswith("D4") else "deployed_probe.py")
    copied = []

    def docker(command, **kwargs):
        assert command[:2] == ["docker", "cp"] and command[3] == "test:/tmp/test.pyz"
        copied.append(Path(command[2]))
        with ZipFile(command[2]) as bundle:
            assert set(bundle.namelist()) == {"__main__.py", "jiuwen_history.py"}
            assert bundle.read("__main__.py") == source.read_bytes()
            for name in bundle.namelist():
                compile(bundle.read(name), name, "exec")

    monkeypatch.setattr(subprocess, "run", docker)
    copy_probe(source, "test", "/tmp/test.pyz")
    assert not copied[0].exists()


def test_concurrency_probe_removes_package_on_timeout(monkeypatch, tmp_path):
    case = ROOT / "cases/JIUWEN-CONCURRENCY-D3-001/test_deployed.py"
    config = tmp_path / "config.json"
    config.write_text('{"container":"test","fixture":"fake-secret"}', encoding="utf-8")
    monkeypatch.setenv("NEXENT_JIUWEN_CONCURRENCY_CONFIG", str(config))
    calls = []

    def docker(command, **kwargs):
        calls.append(command)
        if "-i" in command:
            assert "fake-secret" not in str(command)
            assert json.loads(kwargs["input"]) == {"fixture": "fake-secret"}
            raise subprocess.TimeoutExpired(command, 1000)
        return subprocess.CompletedProcess(command, 0, "true", "")

    monkeypatch.setattr(subprocess, "run", docker)
    with pytest.raises(subprocess.TimeoutExpired):
        runpy.run_path(str(case))["test_deployed_first_attempt_parallel_children"]()
    assert calls[1][3] == "test:" + calls[2][-1]
    assert calls[-1] == ["docker", "exec", "test", "rm", "-f", calls[2][-1]]
