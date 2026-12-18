# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""The single identity dependency for internal and northbound routes.

    ctx: AuthenticatedIdentity = Depends(unified_identity)

The credential kind follows the gateway rule: ``/nb`` paths are API-Key
callers, everything else a browser session. API-Key calls are usage
accounted here, so business code never participates in accounting.
"""

import logging
from typing import Optional

from fastapi import Header, Request

from contracts.access.authentication import AuthenticatedIdentity, CredentialKind
from contracts.errors.exceptions import UnauthorizedError
from web.server.northbound import credential_kind_for_path, record_api_key_usage
from web.server.request_context import get_request_id

logger = logging.getLogger(__name__)


def _request_path(request: Request) -> str:
    scope_path = request.scope.get("path") if request is not None else ""
    return scope_path or (request.url.path if request is not None else "")


async def unified_identity(
    request: Request,
    authorization: Optional[str] = Header(None),
) -> AuthenticatedIdentity:
    """Resolve the principal via the gateway-bound identity, with a legacy
    self-verification fallback. Late imports keep module load light.
    """
    from permission.authentication.session import authenticate_identity

    path = _request_path(request)
    kind = credential_kind_for_path(path)
    principal = authenticate_identity(authorization, kind=kind, request=request)
    if not principal.user_id or not principal.tenant_id:
        raise UnauthorizedError("Authenticated principal is incomplete")

    request.state.authenticated_identity = principal
    request.state.request_id = get_request_id(request)
    if principal.kind == CredentialKind.API_KEY:
        # Managed-lane submit: the synchronous ledger write never runs on the
        # request event loop, and admission failure only drops the accounting.
        submit_api_key_usage(principal, request)
    return principal


def submit_api_key_usage(principal: AuthenticatedIdentity, request=None) -> None:
    """Queue best-effort accounting on a managed lane, never on the event loop.

    The ledger write is synchronous database I/O; running it inside the async
    identity dependency would stall every API-key request on a slow database.
    Admission failure (lane full, manager not running) drops the accounting
    with a warning: usage statistics must never block an authenticated call.
    """
    from management.thread_management import config_thread_manager
    from nexent.core.concurrency import ManagedTaskSpec

    try:
        config_thread_manager.submit(
            "control-io",
            ManagedTaskSpec(task_name="record-api-key-usage", owner="config"),
            record_api_key_usage, principal, request,
        )
    except Exception as exc:
        logging.warning("API key usage accounting dropped: %s", exc)
