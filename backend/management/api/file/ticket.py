# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Redeem a download ticket through StorageInterface and the owned file stream."""

from http import HTTPStatus
from time import monotonic
from uuid import uuid4

from fastapi import HTTPException
from infrastructure.object_storage.file_reads import file_read_ports
from nexent.core.concurrency import run_blocking
from nexent.storage.errors import DeadlineExceeded, NotFound, StorageError
from nexent.storage.models import ObjectRef, OperationContext

from contracts.constants import environment
from contracts.errors.exceptions import NotFoundException
from contracts.file.tickets import InvalidObjectTicket, SourceBinding, issue_download_url, open_object_ticket
from management.api.file.http import (
    ObjectStreamingResponse,
    _parse_range_header,
    build_content_disposition_header,
)
from management.services.file.download import open_preview


async def redeem_source_ticket(ticket, download, object_name, binding: SourceBinding | None, request):
    """Compare the current authorization with the issuer before any metadata or range read."""
    try:
        if binding is None or download != "stream" or open_object_ticket(
            ticket, secret=environment.JWT_SECRET, binding=binding,
        ) != object_name:
            raise InvalidObjectTicket()
    except InvalidObjectTicket:
        raise HTTPException(HTTPStatus.FORBIDDEN, "Invalid or expired file ticket") from None
    response = await download_authorized_object_response(object_name, request)
    response.headers["Cache-Control"] = "private, no-store"
    return response


def source_download_info(object_name, expires, binding: SourceBinding, *, northbound=False):
    try:
        url = issue_download_url(object_name, expires, binding=binding, northbound=northbound)
    except InvalidObjectTicket:
        raise HTTPException(HTTPStatus.BAD_REQUEST, "Invalid file link request") from None
    return {"success": True, "object_name": object_name, "expires_in": expires, "url": url}


def _stat_download(key):
    context = OperationContext(f'file-ticket-stat-{uuid4().hex}', monotonic() + 5)
    with file_read_ports(key, context=context) as store:
        return store.stat(ObjectRef('files', key), context=context)


async def download_ticket_response(ticket, request):
    try:
        key = open_object_ticket(ticket, secret=environment.JWT_SECRET)
    except InvalidObjectTicket:
        raise HTTPException(HTTPStatus.FORBIDDEN, 'Invalid or expired file ticket') from None
    return await download_authorized_object_response(key, request)


async def download_authorized_object_response(key, request):
    try:
        meta = await run_blocking('file-ticket-stat', _stat_download, key, lane='data-process', owner='management.file')
        headers = {
            'Accept-Ranges': 'bytes',
            'Content-Disposition': build_content_disposition_header(key.rsplit('/', 1)[-1]),
            'Content-Length': str(meta.size),
        }
        status, start, end = HTTPStatus.OK, None, None
        if value := request.headers.get('range'):
            selection = _parse_range_header(value, meta.size)
            if selection is None:
                raise HTTPException(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE, 'Range not satisfiable',
                                    headers={'Content-Range': f'bytes */{meta.size}'})
            start, end = selection
            status = HTTPStatus.PARTIAL_CONTENT
            headers['Content-Range'] = f'bytes {start}-{end}/{meta.size}'
            headers['Content-Length'] = str(end - start + 1)
        stream = await open_preview(key, request, start, end, version=meta.ref.version)
    except (NotFound, NotFoundException):
        raise HTTPException(HTTPStatus.BAD_GATEWAY, 'Failed to fetch file from storage, status: 404') from None
    except DeadlineExceeded:
        raise HTTPException(HTTPStatus.GATEWAY_TIMEOUT, 'Timeout fetching file from storage') from None
    except StorageError:
        raise HTTPException(HTTPStatus.BAD_GATEWAY, 'Failed to fetch file from storage') from None
    return ObjectStreamingResponse(stream, status_code=status, headers=headers, media_type=meta.content_type)
