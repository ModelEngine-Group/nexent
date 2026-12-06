# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Real PostgreSQL aggregation over rollback-only, privately owned fixture tables."""

import json
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from infrastructure.rdb.client import db_client
from ops.db.trajectory import queries
from ops.services.trajectory.access import Actor
from ops.services.trajectory.pg_collection import records

pytestmark = [
    pytest.mark.case_id("CHAT-TRAJECTORY-FILTERED-STATS-D3-001"),
    pytest.mark.stage("D3"),
]


@pytest.fixture
def catalog(monkeypatch):
    schema = "filtered_stats_" + uuid4().hex
    with db_client.engine.connect() as connection:
        transaction = connection.begin()
        try:
            connection.execute(text(f"CREATE SCHEMA {schema}"))
            connection.execute(text(f"""
                CREATE TABLE {schema}.conversation_record_t (
                    conversation_id integer, created_by varchar, conversation_title varchar, delete_flag varchar
                );
                CREATE TABLE {schema}.user_account_t (user_id varchar, user_email varchar, delete_flag varchar);
                CREATE TABLE {schema}.user_tenant_t (user_id varchar, tenant_id varchar, delete_flag varchar);
                CREATE TABLE {schema}.trajectory_execution_t (
                    trajectory_id uuid, conversation_id integer, turn_no integer, created_by varchar,
                    agent_id integer, agent_version_no integer, models varchar(100)[], status varchar,
                    started_at timestamptz, finished_at timestamptz, duration_ms double precision,
                    input_tokens bigint, output_tokens bigint, total_tokens bigint,
                    ttft_samples jsonb, delete_flag varchar
                )
            """))
            for user, tenant in [("u1", "t1"), ("u2", "t1"), ("foreign", "t2")]:
                connection.execute(
                    text(f"INSERT INTO {schema}.user_account_t VALUES (:u,:u,'N')"),
                    {"u": user},
                )
                connection.execute(
                    text(f"INSERT INTO {schema}.user_tenant_t VALUES (:u,:t,'N')"),
                    {"u": user, "t": tenant},
                )
            for number, user in [
                (1, "u1"),
                (2, "u1"),
                (3, "u2"),
                (4, "foreign"),
                (5, "u1"),
            ]:
                connection.execute(
                    text(
                        f"INSERT INTO {schema}.conversation_record_t VALUES (:c,:u,'Trace','N')"
                    ),
                    {"c": number, "u": user},
                )
            fixture = [
                (
                    1,
                    1,
                    "u1",
                    7,
                    100,
                    "success",
                    "a",
                    [{"model": "a", "ms": 0}, {"model": "a", "ms": 100}],
                ),
                (1, 2, "u1", 8, 900, "success", "b", [{"model": "b", "ms": 1000}]),
                (2, 1, "u1", 7, 3000, "success", "b", [{"model": "b", "ms": 400}]),
                (3, 1, "u2", 7, None, "error", "a", [{"model": "a", "ms": 50}]),
                (
                    4,
                    1,
                    "foreign",
                    7,
                    900000,
                    "success",
                    "a",
                    [{"model": "a", "ms": 900000}],
                ),
                (5, 0, "u1", None, None, "not_captured", "a", None),
            ]
            for index, (
                conv,
                turn,
                user,
                agent,
                duration,
                status,
                model,
                samples,
            ) in enumerate(fixture, 1):
                connection.execute(
                    text(f"""
                    INSERT INTO {schema}.trajectory_execution_t VALUES (
                        :id,:c,:turn,:u,:agent,1,ARRAY[:model]::varchar(100)[],:status,
                        CAST(:started AS timestamptz), '2026-12-02T00:00:02Z', :duration,
                        0,0,0,CAST(:samples AS jsonb),'N'
                    )
                """),
                    {
                        "id": str(UUID(int=index)),
                        "c": conv,
                        "turn": turn,
                        "u": user,
                        "agent": agent,
                        "model": model,
                        "status": status,
                        "duration": duration,
                        "started": (
                            "2026-12-02T00:00:00Z"
                            if turn == 2
                            else "2026-12-01T00:00:00Z"
                        ),
                        "samples": json.dumps(samples) if samples is not None else None,
                    },
                )

            class PrivateSession:
                def execute(self, statement, parameters=None):
                    # Keep the product SQL and expanding bind parameters; redirect only its namespace.
                    statement = text(
                        statement.text.replace("nexent.", schema + ".")
                    ).bindparams(*statement._bindparams.values())
                    return connection.execute(statement, parameters or {})

            @contextmanager
            def session():
                yield PrivateSession()

            monkeypatch.setattr(queries, "_session", session)
            yield queries.ExecutionCatalog(), connection, schema
        finally:
            transaction.rollback()
        assert (
            connection.execute(
                text("SELECT count(*) FROM pg_namespace WHERE nspname=:name"),
                {"name": schema},
            ).scalar()
            == 0
        )


def test_filtered_statistics_real_postgres(catalog):
    repository, connection, schema = catalog
    summary = repository.statistics(["t1"], {}, view="conversation")
    assert summary["scope_type"] == "filtered" and summary["complete"] is True
    assert summary["conversation_count"] == 4
    assert summary["duration"]["sample_count"] == 3
    assert summary["duration"]["mean_ms"] == pytest.approx(4000 / 3)
    assert summary["duration"]["p90_ms"] == pytest.approx(2580)
    assert summary["duration"]["p99_ms"] == pytest.approx(2958)
    assert summary["ttft"]["sample_count"] == 5
    assert summary["ttft"]["p50_ms"] == 100

    by_agent = repository.statistics(["t1"], {"agent_id": "7"}, view="conversation")
    assert (
        by_agent["conversation_count"] == 3
    )  # Includes a matching historical run before the Agent changed.
    assert by_agent["duration"]["sample_count"] == 2
    assert by_agent["duration"]["mean_ms"] == 1550
    assert by_agent["duration"]["p90_ms"] == 2710
    assert by_agent["ttft"]["p50_ms"] == 75

    model = repository.statistics(
        ["t1"], {"target_user_id": "u1", "model": "a"}, view="conversation"
    )
    assert (
        model["conversation_count"] == 2
    )  # A not-captured placeholder can match, but supplies no samples.
    assert model["duration"]["mean_ms"] == 100 and model["ttft"]["sample_count"] == 2
    assert model["ttft"]["p50_ms"] == 50
    failed = repository.statistics(["t1"], {"status": "error"}, view="conversation")
    assert failed["conversation_count"] == 1
    assert (
        failed["duration"]["mean_ms"] is None
        and failed["duration"]["sample_count"] == 0
    )
    assert failed["ttft"]["p50_ms"] == 50
    execution = repository.statistics(["t1"], {"model": "a"}, view="execution")
    assert (
        execution["conversation_count"] == 3
        and execution["duration"]["sample_count"] == 1
    )
    assert execution["ttft"]["p50_ms"] == 50
    zero_scope = repository.statistics([], {}, view="execution", global_scope=True)
    assert (
        zero_scope["conversation_count"] == 0
        and zero_scope["duration"]["p90_ms"] is None
    )

    date = repository.statistics(
        ["t1"], {"started_from": "2026-12-02T00:00:00Z"}, view="conversation"
    )
    assert date["conversation_count"] == 1 and date["duration"]["mean_ms"] == 900
    for filters in (
        {"conversation_id": "4"},
        {"target_user_id": "foreign"},
        {"id_query": "absent"},
    ):
        empty = repository.statistics(["t1"], filters, view="conversation")
        assert empty["conversation_count"] == 0
        for metric in ("duration", "ttft"):
            assert (
                empty[metric]["sample_count"] == 0 and empty[metric]["p99_ms"] is None
            )

    authority = Mock()
    authority.actor_active.return_value = True
    authority.tenants.return_value = ["t1"]
    authority.names.return_value = {}
    authority.agent_names.return_value = {}
    authority.builtin_agent_ids.return_value = set()
    service = SimpleNamespace(
        catalog=authority, execution_catalog=repository, max_candidates=100
    )
    actor = Actor("admin", "t1", "OPS")
    pages = [
        records(service, actor, {}, view="conversation", page=page, page_size=1)
        for page in (1, 2, 10)
    ]
    assert [page["total"] for page in pages] == [4, 4, 4]
    assert pages[-1]["items"] == []
    for page in pages:
        assert page["summary"]["conversation_count"] == 4
        assert page["summary"]["duration"] == summary["duration"]
        assert page["summary"]["ttft"] == summary["ttft"]

    connection.execute(
        text(
            f"UPDATE {schema}.trajectory_execution_t SET duration_ms=0 WHERE conversation_id=3"
        )
    )
    zero = repository.statistics(["t1"], {"target_user_id": "u2"}, view="conversation")
    assert zero["duration"]["mean_ms"] == zero["duration"]["p99_ms"] == 0
    connection.execute(
        text(
            f"UPDATE {schema}.trajectory_execution_t SET status='expired' WHERE conversation_id=2"
        )
    )
    expired = repository.statistics(
        ["t1"], {"conversation_id": "2"}, view="conversation"
    )
    assert (
        expired["duration"]["mean_ms"] == 3000 and expired["ttft"]["sample_count"] == 0
    )
    connection.execute(
        text(
            f"UPDATE {schema}.trajectory_execution_t SET status='success' WHERE conversation_id=2"
        )
    )

    # Overlapping memberships cannot multiply executions or TTFT samples.
    connection.execute(
        text(f"INSERT INTO {schema}.user_tenant_t VALUES ('u1','t2','N')")
    )
    combined = repository.statistics(
        ["t1", "t2"], {}, view="conversation", global_scope=True
    )
    assert (
        combined["conversation_count"] == 5
        and combined["duration"]["sample_count"] == 5
    )
    assert combined["ttft"]["sample_count"] == 6

    # Missing projections are reported explicitly rather than presented as a measured zero.
    connection.execute(
        text(
            f"UPDATE {schema}.trajectory_execution_t SET ttft_samples=NULL WHERE conversation_id=1"
        )
    )
    pending = repository.statistics(
        ["t1"], {"conversation_id": "1"}, view="conversation"
    )
    assert pending["coverage"]["reasons"] == ["ttft_projection_pending"]
    assert pending["ttft"]["sample_count"] == 0 and pending["ttft"]["p99_ms"] is None
