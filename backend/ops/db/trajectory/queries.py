# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""PG-only list projection; no filesystem dependencies are permitted here."""

from datetime import UTC

from sqlalchemy import String, bindparam, text

# isort: split
from contracts.errors.trajectory import QueryError
from contracts.system.trajectory import filter_values
from ops.db.trajectory.catalog import _session

from infrastructure.rdb.agent_record import AgentInfo
from infrastructure.rdb.trajectory.models import TrajectoryStatistics
from infrastructure.rdb.trajectory.repository import scope_uuid

READABLE = "('success','error','cancelled','partial')"
METRIC_STATUSES = "('success','error','cancelled','partial','expired')"
EXECUTIONS = "nexent.trajectory_execution_t"
CONVERSATION_SCOPE = """
SELECT c.conversation_id, c.created_by AS user_id, c.conversation_title,
       u.user_email AS user_name, ut.tenant_id
FROM nexent.conversation_record_t c
JOIN nexent.user_tenant_t ut ON ut.user_id=c.created_by AND ut.delete_flag='N'
JOIN nexent.user_account_t u ON u.user_id=c.created_by AND u.delete_flag='N'
WHERE c.delete_flag='N' AND ut.tenant_id IN :tenants
"""
BASE = f"""
SELECT e.*, s.user_id, s.conversation_title, s.user_name, s.tenant_id
FROM {EXECUTIONS} e JOIN ({CONVERSATION_SCOPE}) s USING (conversation_id)
WHERE e.delete_flag='N'
"""


def strict_sum(column):
    return f"CASE WHEN count(*) FILTER (WHERE status IN {METRIC_STATUSES}) = count({column}) FILTER (WHERE status IN {METRIC_STATUSES}) THEN sum({column}) FILTER (WHERE status IN {METRIC_STATUSES}) END"


def _contains_pattern(value):
    return "%" + value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _statement(sql):
    # An empty global scope must expand to a varchar subquery on PostgreSQL.
    return text(sql).bindparams(bindparam("tenants", expanding=True, type_=String(100)))


def _iso(value):
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z") if value else None


def _page_order(alias, sort_order, view):
    direction = "DESC" if sort_order == "desc" else "ASC"
    readable = f"{alias}.readable, " if view == "execution" else ""
    return (
        f'{alias}.sort_value {direction} NULLS LAST, {alias}.tenant_id COLLATE "C", '
        f'{alias}.user_id COLLATE "C", {alias}.conversation_id, '
        f"{readable}{alias}.trajectory_id"
    )


def _conversation_page(match, status, sort_by):
    # Match historical executions without restricting the latest row or cumulative metrics.
    matches = "" if match == "TRUE" else f"""
        AND EXISTS (SELECT 1 FROM {EXECUTIONS} b
                    WHERE b.conversation_id=s.conversation_id AND b.delete_flag='N' AND ({match}))
    """
    # Carry only the selected sort key through the materialized candidate set.
    started = ", l.started_at AS sort_value" if sort_by == "started_at" else ""
    eligible = f"""
        SELECT s.*, l.trajectory_id{started}
        FROM scope s
        CROSS JOIN LATERAL (
            SELECT b.trajectory_id, b.started_at, b.status
            FROM {EXECUTIONS} b
            WHERE b.conversation_id=s.conversation_id AND b.delete_flag='N'
            ORDER BY b.turn_no DESC, b.trajectory_id LIMIT 1
        ) l
        WHERE TRUE {status} {matches}
    """
    if sort_by == "started_at":
        candidates = eligible
    else:
        metric = {"duration_ms": "duration_ms", "total_tokens": "total_tokens"}[sort_by]
        candidates = f"""
            SELECT eligible.*, ranking.sort_value
            FROM ({eligible}) eligible
            CROSS JOIN LATERAL (
                SELECT {strict_sum(metric)} AS sort_value FROM {EXECUTIONS} b
                WHERE b.conversation_id=eligible.conversation_id AND b.delete_flag='N'
            ) ranking
        """
    fields = f"""
        g.cumulative_duration_ms, g.cumulative_input_tokens, g.cumulative_output_tokens,
        g.cumulative_total_tokens, g.execution_count, g.matching_execution_count, g.runs,
        ARRAY(SELECT DISTINCT unnest(b.models) FROM {EXECUTIONS} b
              WHERE b.conversation_id=p.conversation_id AND b.delete_flag='N') AS all_models
    """
    enrichment = f"""
        LEFT JOIN LATERAL (
            SELECT {strict_sum('duration_ms')} AS cumulative_duration_ms,
                {strict_sum('input_tokens')} AS cumulative_input_tokens,
                {strict_sum('output_tokens')} AS cumulative_output_tokens,
                {strict_sum('total_tokens')} AS cumulative_total_tokens,
                max(b.turn_no) AS execution_count,
                count(*) FILTER (WHERE b.turn_no>0 AND ({match})) AS matching_execution_count,
                jsonb_agg(jsonb_build_object('id', b.trajectory_id, 'status', b.status)) AS runs
            FROM {EXECUTIONS} b
            WHERE b.conversation_id=p.conversation_id AND b.delete_flag='N'
        ) g ON p.trajectory_id IS NOT NULL
    """
    return candidates, fields, enrichment


class ExecutionCatalog:
    def list_records(self, tenants, filters, *, view, limit, offset=0, sort_by, sort_order):
        where, params = [], {"tenants": tenants, "limit": limit, "offset": offset}
        for name, column in (
            ("target_user_id", "user_id"),
            ("conversation_id", "conversation_id"),
        ):
            if filters.get(name):
                where.append(f"b.{column} = :{name}")
                params[name] = (
                    int(filters[name]) if name == "conversation_id" else filters[name]
                )
        query = filters.get("id_query", "").strip()
        if query:
            where.append(
                "CAST(b.conversation_id AS varchar) LIKE :id_query ESCAPE '\\'"
            )
            params["id_query"] = _contains_pattern(query)
        if query := filters.get("conversation_query"):
            where.append(
                "(b.conversation_title ILIKE :conversation_query ESCAPE '\\' "
                "OR CAST(b.conversation_id AS varchar) LIKE :conversation_query ESCAPE '\\')"
            )
            params["conversation_query"] = _contains_pattern(query)
        predicates = []
        for name, expression in (
            ("agent_id", "b.agent_id = :agent_id"),
            ("model", "b.models && CAST(:model AS varchar[])"),
            ("started_from", "b.started_at >= :started_from"),
            ("started_to", "b.started_at <= :started_to"),
        ):
            value = filters.get(name)
            if name == "model":
                value = filter_values(value)
            if value:
                predicates.append(expression)
                params[name] = int(value) if name == "agent_id" else value
        match = " AND ".join(predicates) or "TRUE"
        conditions = " AND ".join(where) or "TRUE"
        scope = f"""
            SELECT b.conversation_id, b.user_id, b.tenant_id
            FROM ({CONVERSATION_SCOPE}) b WHERE {conditions}
        """
        status = ""
        if filters.get("status"):
            alias = "l" if view == "conversation" else "b"
            status = f" AND {alias}.status = ANY(CAST(:status AS varchar[]))"
            params["status"] = filter_values(filters["status"])
        if view == "conversation":
            candidates, fields, enrichment = _conversation_page(match, status, sort_by)
            if len(tenants) > 1:
                # A legacy overlapping membership must still yield a single conversation row.
                scope = f"""
                    SELECT DISTINCT ON (s.conversation_id) s.* FROM ({scope}) s
                    ORDER BY s.conversation_id, s.tenant_id COLLATE "C"
                """
            else:
                # Probe the conversation/turn index in key order before sorting the final page.
                scope += " ORDER BY b.conversation_id"
        else:
            sort_column = {
                "started_at": "started_at", "duration_ms": "duration_ms", "total_tokens": "total_tokens",
            }[sort_by]
            candidates = f"""
                SELECT s.*, b.trajectory_id, b.{sort_column} AS sort_value,
                       b.status IN {READABLE} AS readable
                FROM scope s JOIN {EXECUTIONS} b USING (conversation_id)
                WHERE b.delete_flag='N' AND ({match}) {status}
            """
            fields = "jsonb_build_array(jsonb_build_object('id', e.trajectory_id, 'status', e.status)) AS runs"
            enrichment = ""
        extra_ctes = ""
        if filters.get("include_replies"):
            from ops.db.trajectory.replies import reply_projection

            extra_ctes, restriction, reply_fields = reply_projection(filters, params, CONVERSATION_SCOPE)
            candidates = f"SELECT v.* FROM ({candidates}) v {restriction}"
            fields += reply_fields
        # A left join preserves the total on empty pages. Both come from one PG statement.
        sql = f"""
            WITH scope AS ({scope}), {extra_ctes}
            candidates AS MATERIALIZED ({candidates}),
            page AS MATERIALIZED (
                SELECT c.* FROM candidates c ORDER BY {_page_order('c', sort_order, view)}
                LIMIT :limit OFFSET :offset
            ),
            totals AS (SELECT count(*) AS total FROM candidates)
            SELECT totals.total, p.user_id, p.tenant_id, u.user_email AS user_name, c.conversation_title,
                   e.trajectory_id, e.conversation_id, e.agent_id, e.agent_version_no, e.models, e.status,
                   e.started_at, e.finished_at, e.duration_ms, e.input_tokens, e.output_tokens, e.total_tokens,
                   {fields}
            FROM totals LEFT JOIN page p ON TRUE
            LEFT JOIN {EXECUTIONS} e ON e.trajectory_id=p.trajectory_id
            LEFT JOIN nexent.conversation_record_t c ON c.conversation_id=p.conversation_id
            LEFT JOIN nexent.user_account_t u ON u.user_id=p.user_id
            {enrichment}
            ORDER BY {_page_order('p', sort_order, view)}
        """
        with _session() as session:
            # Compiling this one-off paged query can consume most of its two-second budget.
            session.execute(text("SET LOCAL jit = off"))
            rows = session.execute(_statement(sql), params).mappings().all()
        total = rows[0]["total"]
        items = [self._dto(dict(row), view) for row in rows if row["trajectory_id"] is not None]
        if filters.get("include_replies"):
            return items, total, {
                "matched_reply_count": rows[0]["total_replies"],
                "independent_execution_count": rows[0]["total_independent"],
                "agent_version_options": rows[0]["agent_version_options"],
            }
        return items, total

    @staticmethod
    def _dto(row, view):
        status = row["status"]
        known = status in {"success", "error", "cancelled", "partial"}
        prefix = "cumulative_" if view == "conversation" else ""
        tokens = {
            key: row.get(prefix + key + "_tokens")
            for key in ("input", "output", "total")
        }
        # PostgreSQL SUM(BIGINT) yields NUMERIC/Decimal; JSON token counts stay integers.
        tokens = {key: int(value) if value is not None else None for key, value in tokens.items()}
        usage = {**tokens, "complete": all(v is not None for v in tokens.values())}
        result = {
            "tenant_id": row["tenant_id"],
            "tenant_name": None,
            "user_id": row["user_id"],
            "user_name": row["user_name"] or row["user_id"],
            "conversation_id": str(row["conversation_id"]),
            "conversation_title": row["conversation_title"],
            "trajectory_id": str(row["trajectory_id"]) if known else None,
            "root_agent_id": str(row["agent_id"])
            if row["agent_id"] is not None
            else None,
            "root_agent_name": None,
            "root_agent_version_no": row["agent_version_no"],
            "root_agent_version_name": None,
            "models": sorted(row.get("all_models", row["models"])),
            "status": status if status in {"success", "error", "cancelled"} else None,
            "business_status": None,
            "availability": "available" if status in {"success", "error", "cancelled"} else status,
            "started_at": _iso(row["started_at"]),
            "finished_at": _iso(row["finished_at"]),
            "duration_ms": row.get("cumulative_duration_ms", row["duration_ms"]),
            "usage": usage,
            "coverage": {"complete": False, "reasons": [], "scope": view},
            "cleanup_reason": None,
            "_runs": row["runs"],
        }
        if "matched_replies" in row:
            replies = row["matched_replies"] or []
            result.update(matched_replies=replies, matched_reply_count=len(replies),
                          independent_executions=row["independent_executions"] or [])
        if view == "conversation":
            result.update(
                round_count=row["execution_count"],
                execution_count=row["execution_count"],
                matching_execution_count=row["matching_execution_count"],
            )
        return result

    def validate(self, tenants, members):
        """Check that the executions contributing to the page are still authorized."""
        expected = {
            (run["id"], member["tenant_id"], member["user_id"]): run["status"]
            for member in members
            for run in member["_runs"]
        }
        if not expected:
            return
        base = BASE.replace("e.delete_flag='N'", "(e.delete_flag='N' OR e.turn_no=0)")
        stmt = _statement(
            f"WITH base AS ({base}) SELECT trajectory_id,tenant_id,user_id,status FROM base WHERE trajectory_id IN :ids"
        ).bindparams(bindparam("ids", expanding=True))
        with _session() as session:
            rows = session.execute(
                stmt, {"tenants": tenants, "ids": sorted({identity[0] for identity in expected})}
            ).all()
        current = {(str(run_id), tenant, owner): status for run_id, tenant, owner, status in rows}
        if any(
            identity not in current
            or current[identity] in {"expired", "corrupt"} and status not in {"expired", "corrupt"}
            for identity, status in expected.items()
        ):
            raise QueryError("snapshot_reset", 409)

    def statistics(self, tenants, *, global_scope=False):
        kind, identity = (
            ("global", "global") if global_scope else ("tenant", tenants[0])
        )
        with _session() as session:
            row = session.get(TrajectoryStatistics, scope_uuid(kind, identity))
            data = (
                {
                    c.name: getattr(row, c.name)
                    for c in TrajectoryStatistics.__table__.columns
                }
                if row
                else {}
            )

        def metric(prefix):
            return {
                **{f"p{p}_ms": data.get(f"{prefix}_p{p}_ms") for p in (50, 90, 99)},
                "sample_count": data.get(prefix + "_sample_count", 0),
            }

        return {
            "scope_type": kind,
            "scope_id": identity,
            "computed_at": _iso(data.get("computed_at")),
            "source_revision": data.get("source_revision", 0),
            "computed_revision": data.get("computed_revision", 0),
            "complete": data.get("complete", False),
            "conversation_count": data.get("conversation_count"),
            "execution_count": data.get("execution_count"),
            "duration": {**metric("duration"), "mean_ms": data.get("duration_mean_ms")},
            "conversation_duration": metric("conversation_duration"),
            "ttft": metric("ttft"),
            "coverage": {
                "complete": data.get("complete", False),
                "execution_count": data.get("execution_count", 0),
            },
        }

    def facets(self, tenants, filters, facet, search, after, limit):
        column = {
            "agents": "agent_id",
            "conversations": "conversation_id",
            "models": "model",
        }[facet]
        params = {
            "tenants": tenants,
            "limit": limit + 1,
            "search": _contains_pattern(search),
        }
        conditions = ["TRUE"]
        if filters.get("target_user_id"):
            conditions.append("user_id=:owner")
            params["owner"] = filters["target_user_id"]
        if filters.get("agent_id"):
            conditions.append("agent_id=:agent")
            params["agent"] = int(filters["agent_id"])
        extra = ", unnest(models) AS model" if facet == "models" else ""
        label = (
            "max(conversation_title)"
            if facet == "conversations"
            else f"CAST({column} AS varchar)"
        )
        sql = f"WITH base AS ({BASE}) SELECT tenant_id,CAST({column} AS varchar) AS id,{label} AS name FROM base {extra} WHERE {' AND '.join(conditions)} AND {column} IS NOT NULL GROUP BY tenant_id,{column}"
        if facet == "agents":
            from contracts.constants.constants import ASSET_OWNER_TENANT_ID

            params["shared"] = ASSET_OWNER_TENANT_ID
            sql = f"""SELECT tenant_id,id,(SELECT coalesce(a.display_name,a.name)
              FROM {AgentInfo.__table__.fullname} a WHERE a.agent_id=CAST(options.id AS integer)
              AND a.version_no=0 AND a.delete_flag='N' AND a.tenant_id IN (options.tenant_id,:shared)
              ORDER BY CASE WHEN a.tenant_id=options.tenant_id THEN 0 ELSE 1 END LIMIT 1) AS name
              FROM ({sql}) options"""
        sql = f"SELECT * FROM ({sql}) options WHERE (id ILIKE :search ESCAPE '\\' OR name ILIKE :search ESCAPE '\\')"
        if after:
            sql = f"SELECT * FROM ({sql}) options WHERE (tenant_id,id) > (:after_tenant,:after_id)"
            params.update(after_tenant=after[0], after_id=after[1])
        sql += " ORDER BY tenant_id,id LIMIT :limit"
        with _session() as session:
            return [
                dict(r)
                for r in session.execute(_statement(sql), params).mappings().all()
            ]
