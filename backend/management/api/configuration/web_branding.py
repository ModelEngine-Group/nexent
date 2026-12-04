# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Public branding assets and the super-administrator project settings form."""

import json
import logging

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from starlette.datastructures import UploadFile

from nexent.core.concurrency import run_blocking

from contracts.errors.exceptions import UnauthorizedError
from management.services.configuration.web_branding import (
    BrandingConflict,
    BrandingStore,
    configured_store,
)
from management.services.permission.identity.session import get_current_user_context


router = APIRouter(tags=["Project branding"])
logger = logging.getLogger(__name__)


def _is_super_admin(authorization: str | None = Header(None)) -> bool:
    try:
        _, _, roles = get_current_user_context(authorization)
    except UnauthorizedError:
        return False
    return tuple(roles) == ("SU",)


@router.api_route("/web_branding/assets/{asset_path:path}", methods=["GET", "HEAD"])
def read_branding(asset_path: str, rev: str | None = None, store: BrandingStore = Depends(configured_store)):
    try:
        asset = store.asset(asset_path, rev)
    except FileNotFoundError:
        return PlainTextResponse("Not found", status_code=404, headers={"Cache-Control": "no-store"})
    return FileResponse(asset.path, media_type=asset.media_type,
                        headers={"Cache-Control": "no-store", "ETag": f'"{asset.revision}"'})


@router.post("/config/project-config")
async def update_branding(request: Request, authorized: bool = Depends(_is_super_admin),
                          store: BrandingStore = Depends(configured_store)):
    if not authorized:
        return JSONResponse({"message": "Super admin access required"}, status_code=403)
    try:
        async with request.form() as form:
            locales = {lang: json.loads(form[field]) for lang, field in (("zh", "configZh"), ("en", "configEn"))}
            uploads = {}
            for key in ("logo", "logo2", "homeLogo", "tabLogo"):
                item = form.get(key)
                if item is not None:
                    if not isinstance(item, UploadFile):
                        raise ValueError("Expected an image upload")
                    uploads[key] = item.file
            revision = await run_blocking(
                "publish-web-branding", store.publish, locales, uploads,
                lane="control-io", owner=__name__,
                remove_home=form.get("removeHomeLogo") == "true" or form.get("removeTabLogo") == "true",
                if_match=request.headers.get("if-match"),
            )
    except BrandingConflict:
        return JSONResponse({"message": "Project configuration changed. Reload and try again."}, status_code=412)
    except OSError:
        logger.exception("Could not publish the project branding snapshot")
        return JSONResponse({"message": "Project configuration storage is unavailable."}, status_code=503,
                            headers={"Cache-Control": "no-store"})
    except (KeyError, ValueError, TypeError):
        return PlainTextResponse("Request failed", status_code=400)
    return JSONResponse({"message": "success update"}, headers={"ETag": f'"{revision}"', "Cache-Control": "no-store"})
