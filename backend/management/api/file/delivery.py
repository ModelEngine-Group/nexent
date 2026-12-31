# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Shared file responses for authenticated Web and northbound requests."""

import base64
from http import HTTPStatus

from fastapi import HTTPException
from fastapi.responses import JSONResponse, RedirectResponse
from nexent.storage.errors import Unavailable

from contracts.file.tickets import InvalidObjectTicket, SourceBinding
from management.api.file.http import ObjectStreamingResponse, _build_object_etag, build_content_disposition_header
from management.services.file.access import read_file_grants
from management.services.file.download import open_download, read_download
from management.services.file.service import get_file_url_impl


PRIVATE_CACHE = "private, no-store"


def cache_policy(binding: SourceBinding | None) -> str:
    return PRIVATE_CACHE if binding is not None else "public, max-age=3600"


async def require_file_read(object_name, user_id, tenant_id) -> SourceBinding | None:
    try:
        grants = await read_file_grants([object_name], user_id, tenant_id)
    except Unavailable:
        raise HTTPException(HTTPStatus.SERVICE_UNAVAILABLE, "File service unavailable") from None
    if object_name not in grants:
        raise HTTPException(HTTPStatus.FORBIDDEN, "You don't have permission to access this file")
    return grants[object_name]


async def download_file_response(request, object_name, user_id, tenant_id, *, download, expires, filename, ticket,
                                 northbound=False):
    binding = await require_file_read(object_name, user_id, tenant_id)
    if ticket is not None:
        from management.api.file.ticket import redeem_source_ticket

        return await redeem_source_ticket(ticket, download, object_name, binding, request)

    if download == "stream":
        stream, content_type = await open_download(object_name, request)
        return ObjectStreamingResponse(
            stream, media_type=content_type,
            headers={
                "Content-Disposition": build_content_disposition_header(filename or object_name.rsplit("/", 1)[-1]),
                "Cache-Control": PRIVATE_CACHE if northbound else cache_policy(binding),
                "ETag": _build_object_etag(object_name),
            },
        )
    if download == "base64":
        data, content_type = await read_download(object_name, request)
        return JSONResponse(
            headers={"Cache-Control": PRIVATE_CACHE},
            content={
                "success": True,
                "base64": base64.b64encode(data).decode("ascii"),
                "content_type": content_type,
                "object_name": object_name,
            },
        )

    try:
        result = await get_file_url_impl(
            object_name=object_name, expires=expires, binding=binding, northbound=northbound,
        )
    except InvalidObjectTicket:
        raise HTTPException(HTTPStatus.BAD_REQUEST, "Invalid file link request") from None
    if download == "redirect":
        return RedirectResponse(url=result["url"], headers={"Cache-Control": PRIVATE_CACHE})
    return result
