# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Authorize and reconstruct prepared evaluation attachment inputs."""

import hashlib
from contextlib import closing
from functools import cache
from pathlib import Path
from types import SimpleNamespace

from fastapi import HTTPException

from contracts.constants.environment import NORTHBOUND_EXTERNAL_URL
from infrastructure.agent_attachments import (
    _collect_run_minio_files, _convert_history_with_minio_files,
    render_query_with_attachments, validate_attachment_references,
)
from infrastructure.object_storage.read_access import build_attachment_proxy_url
from nexent.multi_modal.utils import parse_s3_url


def _attachment_text(ref, expected):
    """Read the authorized bytes at replay time and verify them against the frozen input."""
    from infrastructure.object_storage.client import minio_client

    bucket, key = parse_s3_url(ref.url)
    success, stream = minio_client.get_file_stream(key, bucket)
    if not success:
        raise HTTPException(status_code=409, detail={"code": "AGENTOS_ATTACHMENT_UNAVAILABLE"})
    inline = Path(ref.name).suffix.lower() in {".txt", ".csv", ".tsv", ".json", ".md"}
    checksum = hashlib.sha256()
    data = bytearray()
    with closing(stream):
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(chunk)
            if inline:
                data.extend(chunk)
    if checksum.hexdigest() != expected:
        raise HTTPException(status_code=409, detail={"code": "AGENTOS_ATTACHMENT_CHANGED"})
    if not inline:
        return ""
    return f"\n\n[{ref.name}]\n" + data.decode("utf-8-sig")


def materialize_evaluation_input(run_input, actor, language, *, include_history_in_query=True, attachment_digests=None):
    refs = [*run_input.attachment_refs, *(item for turn in run_input.history for item in turn.attachment_refs)]
    try:
        validate_attachment_references(list({file.url for file in refs}), actor.user_id, actor.tenant_id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail={"code": "AGENTOS_ATTACHMENT_FORBIDDEN"}) from exc

    @cache
    def sign(url):
        from infrastructure.object_storage.client import minio_client

        bucket, key = parse_s3_url(url)
        success, presigned_url = minio_client.get_file_url(key, bucket)
        if not success or not presigned_url:
            raise HTTPException(status_code=503, detail={"code": "AGENTOS_ATTACHMENT_LINK_UNAVAILABLE"})
        return build_attachment_proxy_url(presigned_url, NORTHBOUND_EXTERNAL_URL)

    def rebuild(files):
        return [
            {"name": file.name, "url": file.url, "presigned_url": sign(file.url) if file.presign else ""}
            for file in files
        ]

    if attachment_digests is not None and refs:
        run_input = run_input.model_copy(deep=True)
        content = {ref.url: _attachment_text(ref, attachment_digests.get(ref.url)) for ref in refs}
        run_input.query += "".join(content[ref.url] for ref in run_input.attachment_refs)
        for turn in run_input.history:
            if turn.role == "user":
                turn.content += "".join(content[ref.url] for ref in turn.attachment_refs)
    current = rebuild(run_input.attachment_refs)
    history = [
        SimpleNamespace(role=turn.role, content=turn.content, minio_files=rebuild(turn.attachment_refs))
        for turn in run_input.history
    ]
    effective = _collect_run_minio_files(current, history)
    return (
        render_query_with_attachments(
            current, run_input.query, history if include_history_in_query else None, language=language,
        ),
        _convert_history_with_minio_files([turn for turn in history if turn.role != "attachment"], language=language),
        effective,
    )
