# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Transactional projections; conversation rows serialize execution registration."""

import json
from contextlib import contextmanager
from datetime import UTC, datetime
from hashlib import md5
from uuid import NAMESPACE_URL, uuid4, uuid5

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert

from infrastructure.rdb.account_record import UserTenant
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_record import ConversationRecord
from infrastructure.rdb.trajectory.models import TrajectoryExecution as Execution
from infrastructure.rdb.trajectory.models import TrajectoryStatistics as Statistics
from infrastructure.rdb.trajectory.models import TrajectoryStep as Step

STEP_INDEX_VERSION = 1
READABLE_STATUSES = ("success", "error", "cancelled", "partial")


def scope_uuid(kind, identity):
    return str(uuid5(NAMESPACE_URL, f"nexent:trajectory:{kind}:{identity}"))


def placeholder_uuid(conversation_id):
    from uuid import UUID

    return str(
        UUID(md5(f"trajectory:placeholder:{conversation_id}".encode()).hexdigest())
    )


def dirty(session, tenant_id):
    """Change counters survive restarts and are never replaced by computed values."""
    tenants = [tenant_id] if isinstance(tenant_id, str) else sorted(set(tenant_id))
    # Global statistics refresh on a timer; business transactions lock only their tenants.
    for kind, identity in [("tenant", value) for value in tenants]:
        stmt = insert(Statistics).values(
            statistics_id=scope_uuid(kind, identity),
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
        session.execute(
            stmt.on_conflict_do_update(
                index_elements=[Statistics.statistics_id],
                set_={
                    "source_revision": Statistics.source_revision + 1,
                    "updated_by": "trajectory",
                    "update_time": func.now(),
                },
            )
        )


def seed_conversation(session, conversation_id, owner, agent_id):
    inserted = session.execute(
        insert(Execution)
        .values(
            trajectory_id=placeholder_uuid(conversation_id),
            conversation_id=conversation_id,
            turn_no=0,
            agent_id=agent_id,
            models=[],
            status="not_captured",
            created_by=owner,
            updated_by=owner,
            delete_flag="N",
        )
        .on_conflict_do_nothing(index_elements=[Execution.trajectory_id])
    )
    if inserted.rowcount == 0:
        return
    tenants = (
        session.execute(
            select(UserTenant.tenant_id).where(
                UserTenant.user_id == owner,
                UserTenant.delete_flag == "N",
            )
        )
        .scalars()
        .all()
    )
    if tenants:
        dirty(session, sorted(set(tenants)))


def delete_summaries(session, conversation_ids, user_id):
    """Participate in the caller's conversation deletion transaction."""
    session.execute(
        update(Execution)
        .where(
            Execution.conversation_id.in_(conversation_ids),
            Execution.delete_flag == "N",
        )
        .values(delete_flag="Y", updated_by=user_id, update_time=func.now())
    )
    tenants = (
        session.execute(
            select(UserTenant.tenant_id).where(
                UserTenant.user_id.in_(
                    select(ConversationRecord.created_by).where(
                        ConversationRecord.conversation_id.in_(conversation_ids)
                    )
                ),
                UserTenant.delete_flag == "N",
            )
        )
        .scalars()
        .all()
    )
    if tenants:
        dirty(session, sorted(set(tenants)))


def detach_owner(session, user_id, old_tenant, new_tenant):
    """Revoke fixed archive identities atomically with a tenant membership change."""
    session.execute(
        update(Execution)
        .where(Execution.created_by == user_id, Execution.delete_flag == "N")
        .values(delete_flag="Y", updated_by="trajectory", update_time=func.now())
    )
    # Reuse the stable placeholder, including when a previous run replaced it.
    session.execute(
        text("""INSERT INTO nexent.trajectory_execution_t
          (trajectory_id,conversation_id,turn_no,agent_id,models,status,created_by,updated_by,delete_flag)
          SELECT md5('trajectory:placeholder:' || c.conversation_id)::uuid,
            c.conversation_id,0,c.agent_id,'{}','not_captured',c.created_by,'trajectory','N'
          FROM nexent.conversation_record_t c WHERE c.created_by=:owner AND c.delete_flag='N'
          ON CONFLICT (trajectory_id) DO UPDATE
          SET delete_flag='N',updated_by='trajectory',update_time=(CURRENT_TIMESTAMP AT TIME ZONE 'UTC')"""),
        {"owner": user_id},
    )
    dirty(session, sorted({old_tenant, new_tenant}))


class ExecutionRepository:
    @staticmethod
    def latest_for_run(conversation_id, user_id, run_id):
        """One segment identifies the entire reply, including any resumed execution."""
        with get_db_session() as session:
            return session.execute(select(Execution.trajectory_id, Execution.agent_id).where(
                Execution.conversation_id == conversation_id, Execution.created_by == user_id,
                Execution.source_run_id == run_id, Execution.delete_flag == "N",
            ).order_by(Execution.turn_no.desc()).limit(1)).first()

    @staticmethod
    def _owner(session, identity, *, allow_missing=False):
        session.execute(text("SET LOCAL lock_timeout = '2s'"))
        session.execute(text("SET LOCAL statement_timeout = '30000ms'"))
        row = session.execute(
            select(ConversationRecord)
            .where(
                ConversationRecord.conversation_id == int(identity.conversation_id),
                ConversationRecord.created_by == identity.owner_user_id,
                ConversationRecord.delete_flag == "N",
            )
            .with_for_update()
        ).scalar_one_or_none()
        member = session.execute(
            select(UserTenant.user_id)
            .where(
                UserTenant.user_id == identity.owner_user_id,
                UserTenant.tenant_id == identity.tenant_id,
                UserTenant.delete_flag == "N",
            )
            .with_for_update(read=True)
        ).first()
        if row is None or member is None:
            if allow_missing:
                return None
            raise PermissionError("Trajectory owner is no longer authorized")
        return row

    @contextmanager
    def initialize(self, identity):
        with get_db_session() as session:
            session.execute(text("SET LOCAL lock_timeout = '2s'"))
            self._owner(session, identity)
            yield

    def begin(
        self,
        identity,
        trajectory_id,
        *,
        agent_version_no=None,
        capturing=True,
        prior_turn=0,
        source_run_id=None,
    ):
        with get_db_session() as session:
            self._owner(session, identity)
            previous = session.get(Execution, trajectory_id)
            if previous is not None:
                if (previous.conversation_id, previous.created_by) != (
                    int(identity.conversation_id),
                    identity.owner_user_id,
                ) or previous.delete_flag != "N":
                    raise PermissionError("Execution identity differs")
                return previous.turn_no
            turn = (
                session.execute(
                    select(func.max(Execution.turn_no)).where(
                        Execution.conversation_id == int(identity.conversation_id),
                    )
                ).scalar()
                or 0
            ) + 1
            turn = max(turn, prior_turn + 1)
            session.execute(
                update(Execution)
                .where(
                    Execution.conversation_id == int(identity.conversation_id),
                    Execution.turn_no == 0,
                )
                .values(
                    delete_flag="Y",
                    updated_by=identity.owner_user_id,
                    update_time=func.now(),
                )
            )
            session.add(
                Execution(
                    trajectory_id=trajectory_id,
                    conversation_id=int(identity.conversation_id),
                    turn_no=turn,
                    source_run_id=source_run_id,
                    agent_id=int(identity.root_agent_id)
                    if identity.root_agent_id
                    else None,
                    agent_version_no=agent_version_no
                    if type(agent_version_no) is int
                    and 0 <= agent_version_no <= 2147483647
                    else None,
                    models=[],
                    status="unarchived" if capturing else "not_captured",
                    started_at=datetime.now(UTC),
                    created_by=identity.owner_user_id,
                    updated_by=identity.owner_user_id,
                    delete_flag="N",
                )
            )
            dirty(session, identity.tenant_id)
            return turn

    def link_legacy_replies(self, identity, receipts, *, apply=False):
        """Fill empty display references only for unique historical business turns."""
        if not receipts:
            return 0
        # Either the archived user ID or the committed projection receipt pins one side
        # of the chat turn. Reject any ambiguous slot, including soft-deleted retries.
        candidates = """
            SELECT b.trajectory_id, q.message_id AS question_id, m.message_id AS answer_id
            FROM jsonb_to_recordset(CAST(:receipts AS jsonb))
                 AS r(tid uuid, turn_no integer, question_id integer, run_id text)
            JOIN nexent.trajectory_execution_t b ON b.trajectory_id=r.tid AND b.turn_no=r.turn_no
            LEFT JOIN nexent.conversation_projection_receipt_t p
              ON p.run_id=r.run_id AND p.tenant_id=:tenant AND p.created_by=:owner AND p.delete_flag='N'
            JOIN nexent.conversation_message_t m
              ON m.conversation_id=b.conversation_id AND m.created_by=b.created_by
             AND (r.run_id IS NULL OR m.message_id=p.message_id)
            JOIN nexent.conversation_message_t q
              ON q.conversation_id=b.conversation_id AND q.created_by=b.created_by
             AND (r.question_id IS NULL OR q.message_id=r.question_id)
             AND q.message_index >= 0 AND (q.message_index & 1)=0 AND m.message_index=q.message_index+1
            WHERE (r.question_id IS NULL) <> (r.run_id IS NULL)
              AND b.conversation_id=:cid AND b.created_by=:owner AND b.delete_flag='N'
              AND b.source_run_id IS NULL AND b.legacy_tenant_id IS NULL
              AND b.legacy_user_message_id IS NULL AND b.legacy_assistant_message_id IS NULL
              AND b.status IN ('success','error','partial','cancelled')
              AND q.message_role='user' AND q.message_source='CHAT' AND q.status='completed' AND q.delete_flag='N'
              AND m.message_role='assistant' AND m.message_source='CHAT' AND m.status='completed' AND m.delete_flag='N'
              AND m.source_run_id IS NULL AND m.source_user_message_id IS NULL AND m.reply_revision=1
              AND NOT EXISTS (
                  SELECT 1 FROM nexent.conversation_message_t other
                  WHERE other.conversation_id=m.conversation_id AND other.message_role IN ('user','assistant')
                    AND other.message_index IN (q.message_index, m.message_index)
                    AND other.message_id NOT IN (q.message_id, m.message_id)
              )
              AND EXISTS (
                  SELECT 1 FROM nexent.user_account_t u WHERE u.user_id=:owner AND u.delete_flag='N'
              )
        """
        params = {"receipts": json.dumps(receipts), "cid": int(identity.conversation_id),
                  "owner": identity.owner_user_id, "tenant": identity.tenant_id}
        with get_db_session() as session:
            if self._owner(session, identity, allow_missing=True) is None:
                return 0
            if not apply:
                return session.scalar(text(f"SELECT count(*) FROM ({candidates}) eligible"), params)
            result = session.execute(text(f"""
                WITH eligible AS ({candidates} FOR UPDATE OF b FOR SHARE OF q, m)
                UPDATE nexent.trajectory_execution_t e
                SET legacy_tenant_id=:tenant, legacy_user_message_id=v.question_id,
                    legacy_assistant_message_id=v.answer_id, updated_by='trajectory', update_time=(CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
                FROM eligible v WHERE e.trajectory_id=v.trajectory_id
            """), params)
            return result.rowcount

    def indexed_steps(self, identity, ids):
        """Consult persistent progress even when the process-local summary cache is warm."""
        with get_db_session() as session:
            rows = session.execute(
                select(Execution.trajectory_id, Execution.publication_no, Execution.confirmed_sha256)
                .where(
                    Execution.trajectory_id.in_(ids),
                    Execution.conversation_id == int(identity.conversation_id),
                    Execution.created_by == identity.owner_user_id,
                    Execution.delete_flag == "N",
                    Execution.step_index_state == "ready",
                    Execution.index_version == STEP_INDEX_VERSION,
                    Execution.status.in_(READABLE_STATUSES),
                )
            )
            return {key: (version, checksum) for key, version, checksum in rows}

    def replace_steps(self, identity, trajectory_id, publication_no, checksum, rows):
        """Replace one published execution atomically under the caller's manifest lock."""
        with get_db_session() as session:
            if self._owner(session, identity, allow_missing=True) is None:
                return
            current = session.get(Execution, trajectory_id, with_for_update=True)
            if (not current or current.delete_flag != "N" or current.status not in READABLE_STATUSES
                    or current.conversation_id != int(identity.conversation_id)
                    or current.created_by != identity.owner_user_id
                    or current.step_index_state in {"revoking", "excluded"}
                    or current.publication_no != publication_no or current.confirmed_sha256 != checksum
                    or (current.step_index_state == "ready" and current.index_version == STEP_INDEX_VERSION)):
                return
            session.execute(delete(Step).where(
                Step.tenant_id == identity.tenant_id, Step.trajectory_id == trajectory_id,
            ))
            if rows is not None:
                if len({r["node_id"] for r in rows}) != len(rows):
                    raise ValueError("Duplicate trajectory step")
                for start in range(0, len(rows), 500):
                    session.execute(Step.__table__.insert(), [
                        dict(row, step_id=str(uuid4()), tenant_id=identity.tenant_id, trajectory_id=trajectory_id,
                             created_by=identity.owner_user_id, updated_by="trajectory", delete_flag="N")
                        for row in rows[start:start + 500]
                    ])
            session.execute(
                update(Execution).where(Execution.trajectory_id == trajectory_id).values(
                    step_index_state="ready" if rows is not None else "failed",
                    index_version=STEP_INDEX_VERSION, indexed_at=func.now() if rows is not None else None,
                    updated_by="trajectory", update_time=func.now(),
                )
            )

    def revoke_steps(self, identity, ids):
        """Block reads before marking the archive expired. Recovery must keep this fence closed."""
        if not ids:
            return
        with get_db_session() as session:
            session.execute(text("SET LOCAL lock_timeout = '2s'"))
            session.execute(update(Execution).where(
                Execution.trajectory_id.in_(ids),
                Execution.created_by == identity.owner_user_id,
                Execution.conversation_id == int(identity.conversation_id),
                Execution.status != "expired", Execution.delete_flag == "N",
            ).values(step_index_state="revoking", updated_by="trajectory", update_time=func.now()))

    def sync(self, identity, values):
        """Idempotent compensation cannot revive deleted or logically expired rows."""
        with get_db_session() as session:
            # Deleted conversations and revoked memberships are expected during catch-up.
            # Return normally so the transaction manager does not log a database failure.
            if self._owner(session, identity, allow_missing=True) is None:
                return
            current = session.get(Execution, values["trajectory_id"])
            if current is not None and (
                current.delete_flag != "N" or current.status == "expired"
            ):
                return
            if current is not None and values["status"] == "expired":
                # Archive expiry changes readability, not the persisted execution facts.
                values = {"trajectory_id": values["trajectory_id"], "status": "expired",
                          "capture_status": "expired", "step_index_state": "excluded"}
            elif values["status"] not in READABLE_STATUSES:
                if not current or current.step_index_state != "revoking":
                    values = dict(values, step_index_state="excluded")
            elif not current or (current.step_index_state != "revoking" and (
                current.step_index_state in (None, "excluded")
                or current.publication_no != values.get("publication_no")
                or current.confirmed_sha256 != values.get("confirmed_sha256")
                or current.capture_status != values.get("capture_status")
            )):
                values = dict(values, step_index_state="pending", index_version=None, indexed_at=None)
            values = {
                **values,
                "updated_by": identity.owner_user_id,
                "update_time": func.now(),
            }
            if current is not None:
                if (
                    current.conversation_id != int(identity.conversation_id)
                    or current.created_by != identity.owner_user_id
                ):
                    raise PermissionError("Execution identity differs")
                # The ingress allocation is authoritative across capture outages.
                values["turn_no"] = current.turn_no
                if all(
                    getattr(current, k) == v
                    for k, v in values.items()
                    if k not in {"update_time", "updated_by"}
                ):
                    return
                session.execute(
                    update(Execution)
                    .where(Execution.trajectory_id == current.trajectory_id)
                    .values(**values)
                )
            else:
                session.add(
                    Execution(
                        **values, created_by=identity.owner_user_id, delete_flag="N"
                    )
                )
            session.execute(
                update(Execution)
                .where(
                    Execution.conversation_id == int(identity.conversation_id),
                    Execution.turn_no == 0,
                )
                .values(
                    delete_flag="Y",
                    updated_by=identity.owner_user_id,
                    update_time=func.now(),
                )
            )
            dirty(session, identity.tenant_id)

    def expire(self, identity, ids):
        if not ids:
            return
        with get_db_session() as session:
            result = session.execute(
                update(Execution)
                .where(
                    Execution.trajectory_id.in_(ids),
                    Execution.created_by == identity.owner_user_id,
                    Execution.conversation_id == int(identity.conversation_id),
                    Execution.delete_flag == "N",
                    Execution.status != "expired",
                )
                .values(
                    status="expired", capture_status="expired", step_index_state="excluded",
                    updated_by="trajectory", update_time=func.now()
                )
                .returning(Execution.trajectory_id)
            )
            expired = result.scalars().all()
            if expired:
                session.execute(delete(Step).where(
                    Step.tenant_id == identity.tenant_id, Step.trajectory_id.in_(expired),
                ))
                dirty(session, identity.tenant_id)

    def placeholders(self, limit=1000):
        """Bounded catch-up for conversations created while this worker was down."""
        with get_db_session() as session:
            missing = (
                ~select(Execution.trajectory_id)
                .where(
                    Execution.conversation_id == ConversationRecord.conversation_id,
                )
                .exists()
            )
            rows = (
                session.execute(
                    select(ConversationRecord)
                    .where(
                        ConversationRecord.delete_flag == "N",
                        missing,
                    )
                    .order_by(ConversationRecord.conversation_id)
                    .limit(limit)
                    .with_for_update(skip_locked=True)
                )
                .scalars()
                .all()
            )
            owners = {row.created_by for row in rows}
            tenants = (
                session.execute(
                    select(UserTenant.user_id, UserTenant.tenant_id).where(
                        UserTenant.user_id.in_(owners),
                        UserTenant.delete_flag == "N",
                    )
                ).all()
                if owners
                else []
            )
            for row in rows:
                session.execute(
                    insert(Execution)
                    .values(
                        trajectory_id=placeholder_uuid(row.conversation_id),
                        conversation_id=row.conversation_id,
                        turn_no=0,
                        agent_id=row.agent_id,
                        models=[],
                        status="not_captured",
                        created_by=row.created_by,
                        updated_by="trajectory",
                        delete_flag="N",
                    )
                    .on_conflict_do_nothing(index_elements=[Execution.trajectory_id])
                )
            if tenants:
                dirty(session, sorted({t for _, t in tenants}))
            return len(rows)

    def compact(self, limit=1000):
        """Reclaim soft-deleted rows; active conversations retain every execution summary."""
        with get_db_session() as session:
            session.execute(text("SET LOCAL statement_timeout = '2000ms'"))
            ids = (
                session.execute(
                    text("""SELECT e.trajectory_id FROM nexent.trajectory_execution_t e
              WHERE e.update_time < (CURRENT_TIMESTAMP AT TIME ZONE 'UTC') - INTERVAL '7 days'
              AND e.delete_flag='Y'
              ORDER BY e.update_time,e.trajectory_id LIMIT :limit FOR UPDATE SKIP LOCKED"""),
                    {"limit": limit},
                )
                .scalars()
                .all()
            )
            if ids:
                session.execute(delete(Step).where(Step.trajectory_id.in_(ids)))
                session.execute(
                    delete(Execution).where(Execution.trajectory_id.in_(ids))
                )
            return len(ids)
