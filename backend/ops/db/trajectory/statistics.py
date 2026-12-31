# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Short PG transactions around a session advisory lock; archive scans hold no MVCC snapshot."""

import hashlib
import json
import logging
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

from sqlalchemy import text, update
from sqlalchemy.dialects.postgresql import insert

# isort: split
from ops.db.trajectory.queries import METRIC_STATUSES, READABLE, _statement

from infrastructure.rdb.client import db_client, get_db_session
from infrastructure.rdb.trajectory.models import TrajectoryStatistics as Statistics
from infrastructure.rdb.trajectory.repository import dirty, scope_uuid

logger = logging.getLogger(__name__)


@contextmanager
def scope_lock(kind, identity):
    key = int.from_bytes(
        hashlib.sha256(scope_uuid(kind, identity).encode()).digest()[:8], signed=True
    )
    with db_client.engine.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    ) as connection:
        acquired = connection.execute(
            text("SELECT pg_try_advisory_lock(:key)"), {"key": key}
        ).scalar()
        try:
            yield acquired
        finally:
            if acquired:
                try:
                    connection.execute(
                        text("SELECT pg_advisory_unlock(:key)"), {"key": key}
                    )
                except Exception:
                    connection.invalidate()
                    raise


def read_scope(kind, identity):
    key = scope_uuid(kind, identity)
    with get_db_session() as session:
        session.execute(
            insert(Statistics)
            .values(
                statistics_id=key,
                scope_type=kind,
                scope_id=identity,
                source_revision=1,
                computed_revision=0,
                complete=False,
                definition_version=1,
                created_by="trajectory",
                updated_by="trajectory",
                delete_flag="N",
            )
            .on_conflict_do_nothing(index_elements=[Statistics.statistics_id])
        )
        row = session.get(Statistics, key)
        return {
            column.name: getattr(row, column.name)
            for column in Statistics.__table__.columns
        }


def scope_inputs(tenants):
    """Read tenant versions and effective member sets once per scheduler pass."""
    if not tenants:
        return {}
    with get_db_session() as session:
        session.execute(text("SET LOCAL statement_timeout = '30000ms'"))
        rows = session.execute(
            _statement("""
                SELECT ut.tenant_id, coalesce(s.source_revision, 0) AS revision,
                       md5(json_agg(u.user_id ORDER BY u.user_id)::text) AS members
                FROM nexent.user_tenant_t ut
                JOIN nexent.user_account_t u ON u.user_id=ut.user_id AND u.delete_flag='N'
                LEFT JOIN nexent.trajectory_statistics_t s
                    ON s.scope_type='tenant' AND s.scope_id=ut.tenant_id
                WHERE ut.delete_flag='N' AND ut.tenant_id IN :tenants
                GROUP BY ut.tenant_id, s.source_revision
            """),
            {"tenants": tenants},
        )
        return {row.tenant_id: (row.revision, row.members) for row in rows}


# Restrict aggregates by membership without multiplying executions of users in multiple tenants.
_ACTIVE = """
    FROM nexent.conversation_record_t c
    WHERE c.delete_flag='N' AND EXISTS (
        SELECT 1 FROM nexent.user_tenant_t ut
        JOIN nexent.user_account_t u ON u.user_id=ut.user_id AND u.delete_flag='N'
        WHERE ut.user_id=c.created_by AND ut.delete_flag='N' AND ut.tenant_id IN :tenants
    )
"""
_EXECUTIONS = f"""
    FROM nexent.trajectory_execution_t e
    JOIN (SELECT c.conversation_id {_ACTIVE}) a USING (conversation_id)
    WHERE e.delete_flag='N' AND e.create_time<=:asof AND e.update_time<=:asof
"""
_PERCENTILES = "percentile_cont(ARRAY[0.5,0.9,0.99]) WITHIN GROUP (ORDER BY duration_ms)"


def duration_statistics(tenants, asof):
    """Sort narrow duration rows once per distribution and compute all three percentiles together."""
    sql = f"""WITH valid AS MATERIALIZED (
        SELECT e.conversation_id, e.turn_no, e.duration_ms
        {_EXECUTIONS} AND e.status IN {METRIC_STATUSES}
    ), conversations AS (
        SELECT CASE WHEN count(*)=count(duration_ms) THEN sum(duration_ms) END AS duration_ms
        FROM valid GROUP BY conversation_id
    ), executions AS (
        SELECT count(*) FILTER (WHERE turn_no>0) AS execution_count, count(duration_ms) AS duration_sample_count,
               sum(duration_ms) AS duration_sum_ms, avg(duration_ms) AS duration_mean_ms, {_PERCENTILES} AS p
        FROM valid
    ), totals AS (
        SELECT count(duration_ms) AS conversation_duration_sample_count, {_PERCENTILES} AS p FROM conversations
    )
    SELECT execution_count, duration_sample_count, duration_sum_ms, duration_mean_ms,
           executions.p[1] AS duration_p50_ms, executions.p[2] AS duration_p90_ms, executions.p[3] AS duration_p99_ms,
           conversation_duration_sample_count, totals.p[1] AS conversation_duration_p50_ms,
           totals.p[2] AS conversation_duration_p90_ms, totals.p[3] AS conversation_duration_p99_ms,
           (SELECT count(*) {_ACTIVE} AND c.create_time<=:asof) AS conversation_count
    FROM executions CROSS JOIN totals"""
    return _aggregate(sql, tenants, asof)


def ttft_statistics(tenants, asof):
    """Expand only verified model samples. Expired runs retain durations but no longer contribute TTFT."""
    sql = f"""SELECT n AS ttft_sample_count, p[1] AS ttft_p50_ms, p[2] AS ttft_p90_ms, p[3] AS ttft_p99_ms
        FROM (
            SELECT count(*) AS n, percentile_cont(ARRAY[0.5,0.9,0.99]) WITHIN GROUP (ORDER BY sample) AS p
            FROM (SELECT e.ttft_samples {_EXECUTIONS} AND e.status IN {READABLE}) runs
            CROSS JOIN LATERAL unnest(runs.ttft_samples) AS samples(sample)
            WHERE sample >= 0 AND sample < 'Infinity'::double precision
        ) ttft"""
    return _aggregate(sql, tenants, asof)


def _aggregate(sql, tenants, asof):
    with get_db_session() as session:
        session.execute(text("SET LOCAL statement_timeout = '30000ms'"))
        params = {"tenants": tenants, "asof": asof.replace(tzinfo=None)}
        return dict(session.execute(_statement(sql), params).mappings().one())


def archive_rows(tenants, asof, batch=1000):
    """Page only pending historical runs, releasing the connection before opening any files."""
    after = "00000000-0000-0000-0000-000000000000"
    while True:
        with get_db_session() as session:
            session.execute(text("SET LOCAL statement_timeout = '30000ms'"))
            rows = session.execute(
                _statement(f"""
                    SELECT e.trajectory_id, e.conversation_id, e.agent_id, e.update_time,
                           c.created_by AS user_id, ut.tenant_id
                    FROM nexent.trajectory_execution_t e
                    JOIN nexent.conversation_record_t c ON c.conversation_id=e.conversation_id
                        AND c.created_by=e.created_by AND c.delete_flag='N'
                    JOIN nexent.user_tenant_t ut ON ut.user_id=c.created_by AND ut.delete_flag='N'
                    JOIN nexent.user_account_t u ON u.user_id=c.created_by AND u.delete_flag='N'
                    WHERE e.delete_flag='N' AND e.ttft_samples IS NULL AND ut.tenant_id IN :tenants
                    AND e.status IN {READABLE} AND e.update_time<=:asof
                    AND e.create_time<=:asof AND e.trajectory_id>:after
                    ORDER BY e.trajectory_id LIMIT :limit
                """),
                {"tenants": tenants, "asof": asof.replace(tzinfo=None), "after": after, "limit": batch},
            ).mappings()
            rows = [dict(row) for row in rows]
        yield from rows
        if len(rows) < batch:
            return
        after = str(rows[-1]["trajectory_id"])


def save_samples(tenant, pending):
    """Compare-and-set a bounded batch; never overwrite concurrent cleanup or a newer projection."""
    if not pending:
        return 0
    payload = json.dumps(pending, allow_nan=False, default=str)
    with get_db_session() as session:
        session.execute(text("SET LOCAL statement_timeout = '30000ms'"))
        result = session.execute(
            text(f"""UPDATE nexent.trajectory_execution_t e
                SET ttft_samples=b.samples, updated_by='trajectory',
                    update_time=CURRENT_TIMESTAMP AT TIME ZONE 'UTC'
                FROM jsonb_to_recordset(CAST(:payload AS jsonb)) AS b(
                    trajectory_id uuid, conversation_id integer, user_id varchar,
                    update_time timestamp, samples double precision[]
                )
                WHERE e.trajectory_id=b.trajectory_id AND e.conversation_id=b.conversation_id
                AND e.created_by=b.user_id AND e.update_time=b.update_time
                AND e.ttft_samples IS NULL AND e.delete_flag='N' AND e.status IN {READABLE}
                AND EXISTS (
                    SELECT 1 FROM nexent.conversation_record_t c
                    JOIN nexent.user_tenant_t ut ON ut.user_id=c.created_by AND ut.delete_flag='N'
                    JOIN nexent.user_account_t u ON u.user_id=c.created_by AND u.delete_flag='N'
                    WHERE c.conversation_id=b.conversation_id AND c.created_by=b.user_id
                    AND c.delete_flag='N' AND ut.tenant_id=:tenant
                )"""),
            {"payload": payload, "tenant": tenant},
        )
        if result.rowcount:
            dirty(session, tenant)
        return result.rowcount


def publish(kind, identity, tenants, asof, revision, values, *, retry=False):
    """Cleanup or ownership changes invalidate a scan; new runs leave it dirty for the next refresh."""
    with get_db_session() as session:
        session.execute(text("SET LOCAL statement_timeout = '30000ms'"))
        params = {"tenants": tenants, "asof": asof.replace(tzinfo=None)}
        invalid = session.execute(
            _statement("""SELECT EXISTS (
          SELECT 1 FROM nexent.trajectory_execution_t e
          JOIN nexent.user_tenant_t ut ON ut.user_id=e.created_by
          WHERE e.create_time<=:asof
          AND ut.tenant_id IN :tenants
          AND ((e.update_time>:asof AND (e.status IN ('expired','corrupt') OR e.delete_flag='Y'))
               OR ut.update_time>:asof)
        )"""),
            params,
        ).scalar()
        if invalid:
            logger.info(
                "trajectory.statistics_publish_skipped scope_type=%s scope_id=%s reason=scope_changed",
                kind, identity,
            )
            return False
        session.execute(
            update(Statistics)
            .where(Statistics.statistics_id == scope_uuid(kind, identity))
            .values(
                **values,
                computed_revision=revision,
                computed_at=datetime.now(UTC),
                next_refresh_at=datetime.now(UTC) + (timedelta(seconds=60) if retry else timedelta(days=1)),
                complete=True,
                definition_version=1,
                updated_by="trajectory",
                update_time=datetime.now(UTC).replace(tzinfo=None),
            )
        )
        return True
