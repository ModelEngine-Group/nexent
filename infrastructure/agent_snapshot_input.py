# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Build AgentOS input with tenant-authorized attachment references."""

from contracts.agentos import RunAttachment, RunAttachmentHistory, RunHistoryMessage, RunInput
from infrastructure.agent_attachments import _build_internal_s3_url, validate_attachment_references
from nexent.multi_modal.utils import parse_s3_url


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
