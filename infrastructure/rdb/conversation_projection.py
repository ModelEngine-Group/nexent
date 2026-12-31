# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Transactional conversation projections shared by Runtime and Management."""

import json
import logging
import re
from typing import Any, Dict, List, Optional

from sqlalchemy import desc, func, insert, select, update
from sqlalchemy.exc import SQLAlchemyError

from agentos.protocol import RUN_ID_PATTERN
from contracts.constants.constants import HISTORY_SUMMARY_UNIT_TYPE
from contracts.conversation.messages import MessageSource
from contracts.errors.exceptions import HistorySummaryPersistenceError
from infrastructure.rdb import conversation_projection_receipt
from infrastructure.rdb.audit_fields import add_creation_tracking
from infrastructure.rdb.automation_proposal import AgentAutomationProposal
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_message_write import touch_conversation_activity
from infrastructure.rdb.conversation_projection_receipt import ConversationProjectionReceipt
from infrastructure.rdb.conversation_record import ConversationMessage, ConversationMessageUnit, ConversationRecord
from agentos.knowledge.protocol import validate_knowledge_source_reference
from infrastructure.rdb.conversation_source import ConversationSourceImage, ConversationSourceSearch
from infrastructure.rdb.conversation_state import tenant_membership_matches

logger = logging.getLogger(__name__)


def serialize_unit_content(content: Any) -> str:
    """Serialize structured unit content for the text database column."""
    if isinstance(content, str):
        return content
    return json.dumps(content, ensure_ascii=False)


def _compact_native_thinking_units(units):
    """Coalesce Jiuwen text by step and block, retaining the first unit index."""
    compacted = []
    groups = {}
    for unit in units:
        kind = unit.get("unit_type")
        if kind not in {"model_output", "model_output_deep_thinking"}:
            compacted.append(unit)
            continue
        payload = unit.get("unit_content")
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except ValueError:
                compacted.append(unit)
                continue
        if (not isinstance(payload, dict) or payload.get("type") != kind
                or payload.get("schema_version") != 1 or payload.get("runtime_mode") != "native_agent"
                or payload.get("agent_core") != "jiuwen" or not isinstance(payload.get("content"), str)):
            compacted.append(unit)
            continue

        turn_id, step_id, block_id = (payload.get(field) for field in ("turn_id", "step_id", "block_id"))
        key = (kind, turn_id, step_id, block_id, unit.get("invocation_id"), payload.get("attempt_id"))
        if not turn_id or not (step_id or block_id) or any(value is not None and not isinstance(value, str) for value in key):
            compacted.append(unit)
            continue
        if key not in groups:
            stored_kind = "model_output_thinking" if kind == "model_output" else kind
            envelope = {**payload, "type": stored_kind}
            groups[key] = (envelope, [])
            compacted.append({**unit, "unit_type": stored_kind, "unit_content": envelope})
        groups[key][1].append(payload["content"])

    for envelope, fragments in groups.values():
        envelope["content"] = "".join(fragments)
    return compacted


def parse_history_summary_content(content: Any) -> Optional[Dict[str, Any]]:
    """Return a valid summary payload, or ``None`` for malformed/stale units."""
    try:
        payload = json.loads(content) if isinstance(content, str) else content
        if not isinstance(payload, dict) or not isinstance(payload.get("summary"), dict):
            return None
        boundary = payload.get("covered_through_message_id")
        if isinstance(boundary, bool) or int(boundary) <= 0:
            return None
        payload["covered_through_message_id"] = int(boundary)
        return payload
    except (TypeError, ValueError, json.JSONDecodeError):
        return None


def _lock_projection_conversation(session, conversation_id: int, user_id: str) -> None:
    conversation = session.scalar(
        select(ConversationRecord.conversation_id).where(
            ConversationRecord.conversation_id == conversation_id,
            ConversationRecord.created_by == user_id,
            ConversationRecord.delete_flag == "N",
        ).with_for_update()
    )
    if conversation is None:
        raise ValueError("Conversation does not exist or is not accessible")


def get_prepared_projection_receipt(
    *, projection_run_id: str, conversation_id: int, message_index: int,
    message_source: MessageSource, user_id: str, tenant_id: str,
) -> tuple[int, str] | None:

    receipt = ConversationProjectionReceipt
    with get_db_session() as session:
        if not tenant_membership_matches(session, user_id, tenant_id):
            return None
        row = session.execute(
            select(receipt.message_id, ConversationMessage.status)
            .join(ConversationMessage, ConversationMessage.message_id == receipt.message_id)
            .join(ConversationRecord, ConversationRecord.conversation_id == ConversationMessage.conversation_id)
            .where(
                receipt.run_id == projection_run_id, receipt.tenant_id == tenant_id,
                receipt.created_by == user_id, receipt.delete_flag == "N",
                ConversationMessage.conversation_id == conversation_id, ConversationMessage.created_by == user_id,
                ConversationMessage.message_role == "assistant", ConversationMessage.delete_flag == "N",
                ConversationMessage.message_index == message_index,
                ConversationMessage.message_source == MessageSource(message_source).value,
                ConversationRecord.created_by == user_id, ConversationRecord.delete_flag == "N",
            )
        ).one_or_none()
        return (row.message_id, row.status) if row is not None else None


def persist_prepared_assistant_projection(
    *, projection_run_id: str, conversation_id: int, message_index: int, message_source: MessageSource,
    user_id: str, tenant_id: str, assistant_message_id: int | None = None, memory_agent_id: int | None = None,
    memory_source_message_id: int | None = None, **batch,
) -> int:
    """Create or replay a remote projection in the same transaction as its receipt."""

    if not isinstance(projection_run_id, str) or not re.fullmatch(RUN_ID_PATTERN, projection_run_id):
        raise ValueError("Invalid assistant projection run ID")
    with get_db_session() as session:
        if not tenant_membership_matches(session, user_id, tenant_id):
            raise ValueError("Conversation does not exist or is not accessible")
        _lock_projection_conversation(session, conversation_id, user_id)
        receipt = ConversationProjectionReceipt
        existing = session.execute(
            select(receipt.message_id, receipt.created_by, receipt.tenant_id, ConversationMessage.conversation_id,
                   ConversationMessage.message_index, ConversationMessage.message_source)
            .join(ConversationMessage, ConversationMessage.message_id == receipt.message_id)
            .where(receipt.run_id == projection_run_id, receipt.delete_flag == "N")
        ).first()
        source = MessageSource(message_source).value
        if existing is not None:
            if (existing.created_by, existing.tenant_id, existing.conversation_id) != (user_id, tenant_id, conversation_id):
                raise ValueError("Conversation does not exist or is not accessible")
            if (existing.message_index, existing.message_source) != (message_index, source):
                raise ValueError("Assistant projection conflicts with the original message index or source")
            message_id = existing.message_id
            if assistant_message_id is not None and assistant_message_id != message_id:
                raise ValueError("Assistant projection does not match the reserved message")
        elif assistant_message_id is not None:
            message_id = session.scalar(select(ConversationMessage.message_id).where(
                ConversationMessage.message_id == assistant_message_id,
                ConversationMessage.conversation_id == conversation_id,
                ConversationMessage.created_by == user_id, ConversationMessage.delete_flag == "N",
                ConversationMessage.message_role == "assistant", ConversationMessage.message_source == source,
                ConversationMessage.message_index == message_index, ConversationMessage.streaming_owner == "management",
            ))
            if message_id is None:
                raise ValueError("Assistant projection does not match the reserved message")
        else:
            message_id = session.scalar(insert(ConversationMessage).values(
                conversation_id=conversation_id, message_index=message_index, message_role="assistant",
                message_source=source, message_content="", status="streaming",
                created_by=user_id, updated_by=user_id, delete_flag="N",
            ).returning(ConversationMessage.message_id))
        persist_assistant_run_batch(
            message_id, conversation_id, user_id=user_id, tenant_id=tenant_id,
            projection_run_id=projection_run_id, db_session=session, **batch,
        )
        if memory_agent_id is not None:
            from infrastructure.rdb.conversation_memory_completion import enqueue, read_omitted_memory_query

            if (source == MessageSource.AUTOMATION.value and memory_source_message_id is None
                    and read_omitted_memory_query(session, projection_run_id, conversation_id, message_id,
                                                 user_id, tenant_id, memory_agent_id, source) is None):
                raise ValueError("Automation Memory completion requires its original prompt message")
            enqueue(session, projection_run_id, memory_agent_id, user_id,
                    batch["terminal_status"], batch["message_content"] or "", source_message_id=memory_source_message_id)
        return message_id


def _validate_projection_history_boundary(session, parent, tail_message_id, previous_summary_unit_id):
    """Check the completed prefix against the branch locked by the projection."""
    prior = session.scalar(select(ConversationMessage.message_id).where(
        ConversationMessage.conversation_id == parent.conversation_id,
        ConversationMessage.message_role == "assistant", ConversationMessage.delete_flag == "N",
        ConversationMessage.message_index < parent.message_index)
        .order_by(desc(ConversationMessage.message_index), desc(ConversationMessage.message_id)).limit(1))
    if prior != tail_message_id:
        raise HistorySummaryPersistenceError("projection history boundary changed")
    checkpoints = session.execute(select(ConversationMessageUnit.unit_id, ConversationMessageUnit.unit_content,
                                         ConversationMessage.message_id)
        .join(ConversationMessage, ConversationMessage.message_id == ConversationMessageUnit.message_id)
        .where(ConversationMessageUnit.conversation_id == parent.conversation_id,
            ConversationMessage.conversation_id == parent.conversation_id,
            ConversationMessageUnit.unit_type == HISTORY_SUMMARY_UNIT_TYPE,
            ConversationMessageUnit.unit_status == "completed", ConversationMessageUnit.delete_flag == "N",
            ConversationMessage.status == "completed", ConversationMessage.delete_flag == "N",
            ConversationMessage.message_index < parent.message_index)
        .order_by(desc(ConversationMessage.message_index), desc(ConversationMessageUnit.unit_index))).all()
    latest = next((row.unit_id for row in checkpoints
                   if (parsed := parse_history_summary_content(row.unit_content))
                   and parsed["covered_through_message_id"] == row.message_id), None)
    if latest != previous_summary_unit_id:
        raise HistorySummaryPersistenceError("projection previous checkpoint changed")

def _completed_turn_checkpoint(session, parent, checkpoint):
    """Resolve a Runtime proposal inside its authorized completed projection transaction."""
    from agentos.protocol import CompletedTurnHistoryCheckpointCandidate

    candidate = CompletedTurnHistoryCheckpointCandidate.model_validate(checkpoint)
    _validate_projection_history_boundary(session, parent, candidate.history_tail_message_id,
                                          candidate.previous_summary_unit_id)
    return {"summary": candidate.summary, "covered_through_message_id": parent.message_id,
            "previous_summary_unit_id": candidate.previous_summary_unit_id, "trigger": candidate.trigger,
            "display_in_next_turn": True,
            "history_tokens_before": candidate.history_tokens_before,
            "history_tokens_after": candidate.history_tokens_after}


def persist_assistant_run_batch(
    message_id: int,
    conversation_id: int,
    message_content: str,
    terminal_status: str,
    message_units: List[Dict[str, Any]],
    search_records: List[Dict[str, Any]],
    image_urls: List[str],
    skill_files: List[Dict[str, Any]],
    automation_proposals: List[Dict[str, Any]],
    user_id: str,
    tenant_id: str,
    projection_run_id: str | None = None,
    *, db_session=None, history_checkpoints: list[dict] | None = None,
) -> Dict[int, int]:
    """Persist one completed assistant stream in a single transaction.

    The assistant parent row is created before streaming starts. This function
    performs the only normal-path commit after streaming: it inserts all message
    units and sources, links automation proposal cards, attaches generated files,
    and moves the parent row to its terminal status.

    Returns:
        Mapping from unit_index to the generated unit_id.
    """
    if history_checkpoints and projection_run_id is None:
        raise ValueError("History checkpoints require a run projection receipt")
    if terminal_status not in {"completed", "failed", "stopped"}:
        raise ValueError(f"Unsupported assistant terminal status: {terminal_status}")

    message_id = int(message_id)
    conversation_id = int(conversation_id)

    payload_digest = None
    if projection_run_id is not None:
        if not re.fullmatch(RUN_ID_PATTERN, projection_run_id):
            raise ValueError("Invalid assistant projection run ID")

        digest_payload = {
            "message_content": message_content or "",
            "terminal_status": terminal_status,
            "message_units": message_units,
            "search_records": search_records,
            "image_urls": image_urls,
            "skill_files": skill_files,
            "automation_proposals": automation_proposals,
        }
        if history_checkpoints:
            digest_payload["history_checkpoints"] = history_checkpoints
        payload_digest = conversation_projection_receipt.projection_payload_digest(digest_payload)

    with (get_db_session() if db_session is None else get_db_session(db_session)) as session:
        if projection_run_id is not None and not tenant_membership_matches(session, user_id, tenant_id):
            raise ValueError("Conversation does not exist or is not accessible")
        # Match deletion's conversation-before-message lock order and reject
        # finalization if deletion committed while this locking read waited.
        _lock_projection_conversation(session, conversation_id, user_id)

        parent = session.execute(
            select(ConversationMessage)
            .where(
                ConversationMessage.message_id == message_id,
                ConversationMessage.conversation_id == conversation_id,
                ConversationMessage.message_role == "assistant",
                ConversationMessage.created_by == user_id,
                ConversationMessage.delete_flag == "N",
            )
            .with_for_update()
        ).scalar_one_or_none()
        if parent is None:
            raise ValueError("Assistant streaming message does not exist or is not accessible")
        if projection_run_id is not None:
            receipts = conversation_projection_receipt.find_projection_receipts(session, projection_run_id, message_id)
            if receipts:
                existing = receipts[0]
                if (
                    len(receipts) == 1
                    and existing.run_id == projection_run_id
                    and existing.message_id == message_id
                    and existing.tenant_id == tenant_id
                    and existing.created_by == user_id
                    and existing.payload_sha256 == payload_digest
                    and parent.status == terminal_status
                ):
                    return {int(index): unit_id for index, unit_id in existing.unit_ids.items()}
                raise ValueError("Assistant projection conflicts with a committed run")
        if parent.status != "streaming":
            raise ValueError(f"Assistant message is already finalized with status {parent.status}")

        # Receipts fingerprint the original projection so pre-upgrade runs can be replayed.
        stored_units = _compact_native_thinking_units(message_units)
        unit_rows: List[Dict[str, Any]] = []
        for unit in stored_units:
            unit_rows.append(
                add_creation_tracking(
                    {
                        "message_id": message_id,
                        "conversation_id": conversation_id,
                        "unit_index": int(unit["unit_index"]),
                        "unit_type": unit["unit_type"],
                        "unit_content": serialize_unit_content(unit.get("unit_content", "")),
                        "unit_status": "completed",
                        "tool_call_id": unit.get("tool_call_id"),
                        "invocation_id": unit.get("invocation_id"),
                        "delete_flag": "N",
                    },
                    user_id,
                )
            )

        unit_id_by_index: Dict[int, int] = {}
        if unit_rows:
            inserted_units = session.execute(
                insert(ConversationMessageUnit).returning(
                    ConversationMessageUnit.unit_id,
                    ConversationMessageUnit.unit_index,
                ),
                unit_rows,
            ).all()
            unit_id_by_index = {int(row.unit_index): int(row.unit_id) for row in inserted_units}

        source_rows: List[Dict[str, Any]] = []
        for record in search_records:
            unit_index = int(record["unit_index"])
            unit_id = unit_id_by_index.get(unit_index)
            if unit_id is None:
                raise ValueError(f"Search source references missing unit_index {unit_index}")
            source_rows.append(
                add_creation_tracking(
                    {
                        "message_id": message_id,
                        "conversation_id": conversation_id,
                        "unit_id": unit_id,
                        "source_type": record.get("source_type", ""),
                        "source_title": record.get("source_title", ""),
                        "source_location": record.get("source_location", ""),
                        "source_content": record.get("source_content", ""),
                        "score_overall": record.get("score_overall"),
                        "score_accuracy": record.get("score_accuracy"),
                        "score_semantic": record.get("score_semantic"),
                        "retrieval_highlight_terms": record.get("retrieval_highlight_terms"),
                        "aidp_metadata": record.get("aidp_metadata"),
                        "aidp_source_reference": record.get("aidp_source_reference"),
                        "knowledge_reference": validate_knowledge_source_reference(record.get("knowledge_reference")),
                        "published_date": record.get("published_date"),
                        "cite_index": record.get("cite_index"),
                        "search_type": record.get("search_type"),
                        "tool_sign": record.get("tool_sign", ""),
                        "delete_flag": "N",
                    },
                    user_id,
                )
            )
        if source_rows:
            session.execute(insert(ConversationSourceSearch), source_rows)

        unique_image_urls = list(dict.fromkeys(url for url in image_urls if url))
        if unique_image_urls:
            image_rows = [
                add_creation_tracking(
                    {
                        "message_id": message_id,
                        "conversation_id": conversation_id,
                        "image_url": image_url,
                        "delete_flag": "N",
                    },
                    user_id,
                )
                for image_url in unique_image_urls
            ]
            session.execute(insert(ConversationSourceImage), image_rows)

        for proposal_link in automation_proposals:
            unit_index = int(proposal_link["unit_index"])
            unit_id = unit_id_by_index.get(unit_index)
            if unit_id is None:
                raise ValueError(f"Automation proposal references missing unit_index {unit_index}")
            proposal = session.execute(
                select(AgentAutomationProposal)
                .where(
                    AgentAutomationProposal.proposal_id == int(proposal_link["proposal_id"]),
                    AgentAutomationProposal.tenant_id == tenant_id,
                    AgentAutomationProposal.user_id == user_id,
                    AgentAutomationProposal.delete_flag == "N",
                )
                .with_for_update()
            ).scalar_one_or_none()
            if proposal is None:
                raise ValueError("Automation proposal does not exist or is not accessible")
            proposed_task = dict(proposal.proposed_task or {})
            proposed_task["_conversation_message_id"] = message_id
            proposed_task["_conversation_unit_id"] = unit_id
            proposal.proposed_task = proposed_task
            proposal.updated_by = user_id
            proposal.update_time = func.current_timestamp()

        if skill_files:
            existing_files = parent.minio_files
            if isinstance(existing_files, str) and existing_files:
                try:
                    existing_files = json.loads(existing_files)
                except (TypeError, json.JSONDecodeError):
                    existing_files = []
            if not isinstance(existing_files, list):
                existing_files = []
            parent.minio_files = json.dumps(
                [*existing_files, *skill_files],
                ensure_ascii=False,
            )

        parent.message_content = message_content or ""
        parent.status = terminal_status
        parent.updated_by = user_id
        parent.update_time = func.current_timestamp()
        if history_checkpoints:
            session.flush()
        for checkpoint in history_checkpoints or ():
            try:
                with session.begin_nested():
                    whole_turn = checkpoint.get("coverage_scope") == "current_completed_turn"
                    recovery = checkpoint.get("trigger") == "provider_overflow_recovery"
                    if whole_turn or recovery:
                        if terminal_status != "completed" or any(
                                unit.get("unit_type") == "human_interaction" for unit in message_units):
                            continue
                        if whole_turn:
                            checkpoint = _completed_turn_checkpoint(session, parent, checkpoint)
                        else:
                            _validate_projection_history_boundary(session, parent,
                                checkpoint["covered_through_message_id"], checkpoint.get("previous_summary_unit_id"))
                    save_history_summary_in_session(
                        session, conversation_id, user_id, tenant_id, **checkpoint,
                    )
            except (HistorySummaryPersistenceError, SQLAlchemyError, ValueError) as exc:
                logger.warning("Unable to save history checkpoint conversation=%s error=%s",
                               conversation_id, type(exc).__name__)

        if message_content or any(
            unit.get("unit_type") not in {HISTORY_SUMMARY_UNIT_TYPE, "history_summary_candidate"}
            and unit.get("unit_content")
            for unit in message_units
        ):
            touch_conversation_activity(session, conversation_id, user_id)

        if projection_run_id is not None:
            session.add(ConversationProjectionReceipt(
                run_id=projection_run_id,
                message_id=message_id,
                tenant_id=tenant_id,
                payload_sha256=payload_digest,
                unit_ids={str(index): unit_id for index, unit_id in unit_id_by_index.items()},
                created_by=user_id,
                updated_by=user_id,
            ))

        return unit_id_by_index


def save_history_summary_in_session(
    session,
    conversation_id: int,
    user_id: str,
    tenant_id: str,
    summary: Dict[str, Any],
    covered_through_message_id: int,
    previous_summary_unit_id: Optional[int] = None,
    trigger: Optional[str] = None,
    history_tokens_before: Optional[int] = None,
    history_tokens_after: Optional[int] = None,
    compaction_attempts: Optional[int] = None,
    compaction_trigger_threshold_tokens: Optional[int] = None,
    compaction_target_tokens: Optional[int] = None,
    *, display_in_next_turn: bool = False,
) -> int:
    """Persist a validated checkpoint on its last covered assistant message."""
    if not user_id or not tenant_id or not isinstance(summary, dict):
        raise HistorySummaryPersistenceError("user_id, tenant_id and an object summary are required")
    conversation_id = int(conversation_id)
    covered_through_message_id = int(covered_through_message_id)
    owner = session.execute(
        select(ConversationRecord.conversation_id).where(
            ConversationRecord.conversation_id == conversation_id,
            ConversationRecord.created_by == user_id,
            ConversationRecord.delete_flag == "N",
        )
    ).first()
    if not owner:
        raise HistorySummaryPersistenceError("conversation is not accessible")

    covered = session.execute(
        select(
            ConversationMessage.message_id,
            ConversationMessage.message_index,
            ConversationMessage.message_role,
            ConversationMessage.status,
        ).where(
            ConversationMessage.message_id == covered_through_message_id,
            ConversationMessage.conversation_id == conversation_id,
            ConversationMessage.delete_flag == "N",
        )
    ).first()
    if not covered or covered.message_role != "assistant" or covered.status != "completed":
        raise HistorySummaryPersistenceError("coverage must end at a completed assistant message")

    previous_boundary_index = -1
    if previous_summary_unit_id is not None:
        previous = session.execute(
            select(
                ConversationMessageUnit.unit_content,
                ConversationMessage.message_index,
            )
            .join(ConversationMessage, ConversationMessage.message_id == ConversationMessageUnit.message_id)
            .where(
                ConversationMessageUnit.unit_id == int(previous_summary_unit_id),
                ConversationMessageUnit.conversation_id == conversation_id,
                ConversationMessageUnit.unit_type == HISTORY_SUMMARY_UNIT_TYPE,
                ConversationMessageUnit.unit_status == "completed",
                ConversationMessageUnit.delete_flag == "N",
                ConversationMessage.delete_flag == "N",
            )
        ).first()
        if not previous or not parse_history_summary_content(previous.unit_content):
            raise HistorySummaryPersistenceError("previous summary is invalid")
        previous_boundary_index = previous.message_index
        if previous_boundary_index >= covered.message_index:
            raise HistorySummaryPersistenceError("summary coverage must advance")

    incomplete_count = session.scalar(
        select(func.count())
        .select_from(ConversationMessage)
        .where(
            ConversationMessage.conversation_id == conversation_id,
            ConversationMessage.message_index > previous_boundary_index,
            ConversationMessage.message_index <= covered.message_index,
            ConversationMessage.status != "completed",
            ConversationMessage.delete_flag == "N",
        )
    )
    if incomplete_count:
        raise HistorySummaryPersistenceError("history summaries may cover completed messages only")

    max_index = session.scalar(
        select(func.max(ConversationMessageUnit.unit_index)).where(
            ConversationMessageUnit.message_id == covered_through_message_id,
            ConversationMessageUnit.delete_flag == "N",
        )
    )
    payload: Dict[str, Any] = {
        "summary": summary,
        "covered_through_message_id": covered_through_message_id,
    }
    if display_in_next_turn:
        payload["display_in_next_turn"] = True
    if previous_summary_unit_id is not None:
        payload["previous_summary_unit_id"] = int(previous_summary_unit_id)
    if trigger:
        payload["trigger"] = trigger
    for key, value in {
        "history_tokens_before": history_tokens_before,
        "history_tokens_after": history_tokens_after,
        "compaction_attempts": compaction_attempts,
        "compaction_trigger_threshold_tokens": compaction_trigger_threshold_tokens,
        "compaction_target_tokens": compaction_target_tokens,
    }.items():
        if value is not None:
            payload[key] = int(value)
    row = add_creation_tracking(
        {
            "message_id": covered_through_message_id,
            "conversation_id": conversation_id,
            "unit_index": (max_index if max_index is not None else -1) + 1,
            "unit_type": HISTORY_SUMMARY_UNIT_TYPE,
            "unit_content": json.dumps(payload, ensure_ascii=False),
            "unit_status": "completed",
            "delete_flag": "N",
        },
        user_id,
    )
    return session.execute(
        insert(ConversationMessageUnit).values(**row).returning(ConversationMessageUnit.unit_id)
    ).scalar_one()


def fail_unfinished_assistant_projection(message_id: int, status: str, user_id: str, *, tenant_id: str) -> None:
    """Preserve a committed projection if the sender lost the commit response."""
    with get_db_session() as session:
        if not tenant_membership_matches(session, user_id, tenant_id):
            return
        session.execute(
            update(ConversationMessage)
            .where(
                ConversationMessage.message_id == message_id,
                ConversationMessage.created_by == user_id,
                ConversationMessage.message_role == "assistant",
                ConversationMessage.status == "streaming",
                ConversationMessage.delete_flag == "N",
            )
            .values(status=status, updated_by=user_id, update_time=func.current_timestamp())
        )
