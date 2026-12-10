# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Build AgentOS input with tenant-authorized attachment references."""

import json

from contracts.agentos import (
    PreparedConversationHistory,
    PreparedHistoryCheckpoint,
    RunAttachment,
    RunAttachmentHistory,
    RunHistoryMessage,
    RunInput,
)
from nexent.multi_modal.utils import parse_s3_url

from infrastructure.agent_attachments import (
    _build_internal_s3_url,
    validate_attachment_references,
)


def _export_attachments(files):
    refs = []
    for file in (files or []):
        if not isinstance(file, dict) or not file.get("name") or not (url := _build_internal_s3_url(file)):
            continue
        bucket, key = parse_s3_url(url)
        refs.append(RunAttachment(
            name=file["name"], url=f"s3://{bucket}/{key}", presign=bool(file.get("presigned_url")),
        ))
    return refs


def build_evaluation_input(query, minio_files, history, user_id, tenant_id) -> RunInput:
    turns = []
    for item in history or []:
        refs = _export_attachments(item.minio_files)
        if item.role in {"user", "assistant"}:
            turns.append(RunHistoryMessage(role=item.role, content=item.content, attachment_refs=refs))
        elif refs:
            turns.append(RunAttachmentHistory(role="attachment", attachment_refs=refs))
    request = RunInput(
        query=query, attachment_refs=_export_attachments(minio_files),
        history=turns,
    )
    urls = {file.url for file in request.attachment_refs}
    urls.update(file.url for message in request.history for file in message.attachment_refs)
    validate_attachment_references(list(urls), user_id, tenant_id)
    return request


def export_conversation_history(history, user_id, tenant_id, *, validate_attachments=validate_attachment_references) -> PreparedConversationHistory:
    summary = history.get("history_summary")
    checkpoint = None
    if summary is not None:
        checkpoint = PreparedHistoryCheckpoint.model_validate({
            name: summary[name] for name in PreparedHistoryCheckpoint.model_fields if name in summary
        })

    turns = []
    for turn in history["conversation_turns"]:
        attachments = turn.get("attachments")
        if isinstance(attachments, str):
            try:
                attachments = json.loads(attachments)
            except ValueError:
                attachments = None
        refs = _export_attachments(attachments if isinstance(attachments, list) else None)
        turns.append({key: value for key, value in turn.items() if key != "attachments"} | {"attachment_refs": refs})
    snapshot = PreparedConversationHistory(
        history_summary=checkpoint, conversation_turns=turns,
        display_previous_summary=history.get("display_previous_summary"),
        pending_history_summary_message_id=history.get("pending_history_summary_message_id"),
    )
    urls = {ref.url for turn in snapshot.conversation_turns for ref in turn.attachment_refs}
    validate_attachments(list(urls), user_id, tenant_id)
    return snapshot
