# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Commit, claim, and complete automatic title jobs independently of live chats."""

from dataclasses import dataclass
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import Column, DateTime, Integer, String, func, select, update
from sqlalchemy.dialects.postgresql import insert

from contracts.constants.constants import DEFAULT_EN_TITLE, DEFAULT_ZH_TITLE
from infrastructure.rdb.base import SCHEMA, SimpleTableBase
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_record import ConversationMessage, ConversationRecord
from infrastructure.rdb.conversation_state import tenant_membership_matches


TITLE_MAX_ATTEMPTS = 3
TITLE_DEFAULTS = {DEFAULT_EN_TITLE, DEFAULT_ZH_TITLE}


class ConversationTitleJob(SimpleTableBase):
    __tablename__ = "conversation_title_job_t"
    __table_args__ = {"schema": SCHEMA}

    conversation_id = Column(Integer, primary_key=True)
    first_message_id = Column(Integer, nullable=False)
    user_id = Column(String(100), nullable=False)
    tenant_id = Column(String(100), nullable=False)
    language = Column(String(2), nullable=False)
    available_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    attempts = Column(Integer, nullable=False, server_default="0")
    lease_token = Column(String(32))


@dataclass(frozen=True)
class ClaimedTitle:
    conversation_id: int
    user_id: str
    tenant_id: str
    language: str
    question: str
    attempt: int
    lease_token: str


def enqueue_conversation_title(session, conversation_id, first_message_id, actor, language):
    session.execute(insert(ConversationTitleJob).values(
        conversation_id=conversation_id, first_message_id=first_message_id,
        user_id=actor.user_id, tenant_id=actor.tenant_id, language="en" if language == "en" else "zh",
    ).on_conflict_do_nothing(index_elements=[ConversationTitleJob.conversation_id]))


def _eligible_title(conversation_id, user_id):
    record = ConversationRecord
    return (
        record.conversation_id == conversation_id, record.created_by == user_id,
        record.delete_flag == "N", record.title_version == 0, record.conversation_title.in_(TITLE_DEFAULTS),
    )


def _first_question(session, job):
    if not tenant_membership_matches(session, job.user_id, job.tenant_id):
        return None
    message = ConversationMessage
    return session.scalar(select(message.message_content).join(
        ConversationRecord, ConversationRecord.conversation_id == message.conversation_id,
    ).where(
        *_eligible_title(job.conversation_id, job.user_id), message.message_id == job.first_message_id,
        message.created_by == job.user_id, message.message_role == "user",
        message.message_index == 0, message.delete_flag == "N",
    ))


def claim_conversation_titles(limit):
    job = ConversationTitleJob
    with get_db_session() as session:
        rows = session.scalars(select(job).where(job.available_at <= func.now()).order_by(
            job.available_at, job.conversation_id,
        ).limit(limit).with_for_update(skip_locked=True))
        claimed = []
        for row in rows:
            question = (_first_question(session, row) or "").strip()
            if not question:
                session.delete(row)
                continue
            row.attempts += 1
            row.lease_token = uuid4().hex
            row.available_at = func.now() + timedelta(seconds=90)
            claimed.append(ClaimedTitle(
                row.conversation_id, row.user_id, row.tenant_id, row.language, question, row.attempts, row.lease_token,
            ))
        return claimed


def settle_conversation_title(job, *, title=None, retry=False):
    """Fence expired workers and commit the title with job completion."""
    with get_db_session() as session:
        row = session.scalar(select(ConversationTitleJob).where(
            ConversationTitleJob.conversation_id == job.conversation_id,
            ConversationTitleJob.lease_token == job.lease_token,
        ).with_for_update())
        if row is None:
            return
        if retry:
            row.lease_token = None
            row.available_at = func.now() + timedelta(seconds=2 ** job.attempt)
            return
        if title and tenant_membership_matches(session, job.user_id, job.tenant_id):
            session.execute(update(ConversationRecord).where(
                *_eligible_title(job.conversation_id, job.user_id),
            ).values(conversation_title=title[:100], title_version=1, updated_by=job.user_id))
        session.delete(row)
