# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Execute the batched Runtime stop and ownership predicates across mixed runs."""

from dataclasses import replace

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from infrastructure.rdb import agent_execution as ledger


def test_one_lease_query_filters_cancelled_expired_deleted_and_foreign_runs(monkeypatch):
    engine = create_engine("sqlite://", execution_options={"schema_translate_map": {"nexent": None}})
    now = "2026-01-01 01:00:00"
    future = "2026-01-01 01:00:20"
    past = "2026-01-01 00:59:40"
    event.listen(engine, "connect", lambda db, _: db.create_function("clock_timestamp", 0, lambda: now))
    sessions = sessionmaker(engine)
    monkeypatch.setattr(ledger, "get_db_session", sessions.begin)
    first = ledger.RunIdentity("tenant", "user", 42, "0" * 32)
    records = []
    for index, (status, cancelled, owner, expiry, deleted) in enumerate([
        ("running", False, ledger.OWNER_ID, future, "N"),
        ("starting", False, ledger.OWNER_ID, future, "N"),
        ("running", True, ledger.OWNER_ID, future, "N"),
        ("running", False, "foreign-owner", future, "N"),
        ("running", False, ledger.OWNER_ID, past, "N"),
        ("completed", False, ledger.OWNER_ID, future, "N"),
        ("running", False, ledger.OWNER_ID, future, "Y"),
    ]):
        records.append((f"{index:032x}", 42, "tenant", "user", owner, expiry, status, cancelled, deleted))
    runs = [replace(first, run_id=row[0]) for row in records]
    for cid in (43, 44, 45):
        run = replace(first, conversation_id=cid, run_id=f"{cid:032x}")
        runs.append(run)
        records.append((run.run_id, cid, "tenant", "user", ledger.OWNER_ID, future, "running", False, "N"))

    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE agent_execution_t (run_id TEXT, conversation_id INTEGER, tenant_id TEXT, "
            "created_by TEXT, owner_id TEXT, lease_until TIMESTAMP, status TEXT, cancellation_requested BOOLEAN, "
            "delete_flag TEXT)"
        )
        connection.exec_driver_sql("INSERT INTO agent_execution_t VALUES (?,?,?,?,?,?,?,?,?)", records)
        connection.exec_driver_sql(
            "CREATE TABLE conversation_record_t (conversation_id INTEGER, created_by TEXT, delete_flag TEXT)"
        )
        connection.exec_driver_sql("INSERT INTO conversation_record_t VALUES (?,?,?)", [
            (42, "user", "N"), (43, "user", "Y"), (44, "another", "N"),
        ])
    queries = []
    event.listen(engine, "before_cursor_execute", lambda *args: queries.append(args[2]))
    try:
        assert ledger.active_execution_leases(()) == {}
        assert not queries
        foreign = (
            replace(first, tenant_id="other"), replace(first, user_id="other"), replace(first, conversation_id=43),
        )
        assert ledger.active_execution_leases((*runs, *foreign)) == {runs[0]: 20.0, runs[1]: 20.0}
        assert len(queries) == 1
        assert ledger.active_execution_leases(foreign) == {}
    finally:
        engine.dispose()
