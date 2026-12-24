# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
import logging
import os
import secrets
import ssl
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Dict, Optional
from xml.etree.ElementTree import Element

import defusedxml.ElementTree as ET
from defusedxml.common import DefusedXmlException

from contracts.constants.constants import DEFAULT_TENANT_ID
from contracts.constants.environment import (
    CAS_CA_BUNDLE,
    CAS_CALLBACK_BASE_URL,
    CAS_DEFAULT_ROLE,
    CAS_DEFAULT_TENANT_ID,
    CAS_EMAIL_ATTRIBUTE,
    CAS_ENABLED,
    CAS_HEARTBEAT_COOKIE_NAME,
    CAS_HEARTBEAT_INTERVAL_SECONDS,
    CAS_HEARTBEAT_URL,
    CAS_INTERNAL_SERVER_URL,
    CAS_LOGIN_MODE,
    CAS_LOGOUT_URL,
    CAS_RENEW_BEFORE_SECONDS,
    CAS_RENEW_TIMEOUT_SECONDS,
    CAS_ROLE_ATTRIBUTE,
    CAS_ROLE_MAP_JSON,
    CAS_SERVER_URL,
    CAS_SESSION_MAX_AGE_SECONDS,
    CAS_SSL_VERIFY,
    CAS_SYNTHETIC_EMAIL_DOMAIN,
    CAS_TENANT_ATTRIBUTE,
    CAS_USER_ATTRIBUTE,
    CAS_VALIDATE_PATH,
    LOCAL_SESSION_MAX_AGE_SECONDS,
)
from contracts.errors.exceptions import AccountConflictError
from contracts.access.roles import CUSTOM_ROLE_PATTERN, ORDINARY_ROLES, SPECIAL_ROLES, roles_from_record
from permission.authentication.session import (
    calculate_expires_at,
    generate_session_jwt,
    require_active_account,
)
from management.db.identity.account import create_account
from management.db.identity.cas_session import (
    create_cas_session,
    revoke_cas_session_by_index,
    revoke_cas_sessions_by_user_id,
)
from management.db.identity.oauth_account import get_oauth_account_by_provider
from infrastructure.rdb.membership import get_user_tenant_by_user_id
from management.db.identity.user_tenant import upsert_user_tenant
from management.services.identity.oauth import (
    create_or_update_oauth_account,
    find_account_user_id_by_email,
)
from management.services.skill.transfer import init_skill_list_for_tenant
from management.services.tool.configuration import init_tool_list_for_tenant

logger = logging.getLogger(__name__)

CAS_PROVIDER = "cas"
# Built-in roles CAS may map directly. Tenant custom roles (R<number>) are
# resolved against role_tenant_t after the tenant is known; special identities
# (SU, ASSET_OWNER) keep their own provisioning rules and are never CAS-mapped.
VALID_ROLES = frozenset(ORDINARY_ROLES)


class CasAuthenticationError(Exception):
    pass


@dataclass
class CasPrincipal:
    cas_user_id: str
    email: str
    username: str
    role: str
    tenant_id: str
    session_index: str
    expires_at: datetime


def get_cas_config() -> Dict[str, Any]:
    mode = CAS_LOGIN_MODE if CAS_LOGIN_MODE in {"button", "force", "disabled"} else "disabled"
    enabled = CAS_ENABLED and bool(CAS_SERVER_URL)
    if not enabled:
        mode = "disabled"
    return {
        "enabled": enabled,
        "login_mode": mode,
        "heartbeat_url": CAS_HEARTBEAT_URL,
        "heartbeat_interval_seconds": CAS_HEARTBEAT_INTERVAL_SECONDS,
        "heartbeat_cookie_name": CAS_HEARTBEAT_COOKIE_NAME,
        "renew_before_seconds": CAS_RENEW_BEFORE_SECONDS,
        "renew_timeout_seconds": CAS_RENEW_TIMEOUT_SECONDS,
        "display_name": "CAS",
    }


def build_login_url(redirect: str = "/") -> str:
    _ensure_enabled()
    service_url = _build_callback_url("/api/user/cas/callback", {"redirect": _normalize_redirect(redirect)})
    return f"{CAS_SERVER_URL}/login?service={service_url}"


def build_renew_url() -> str:
    _ensure_enabled()
    service_url = _build_callback_url("/api/user/cas/renew_callback", {})
    return f"{CAS_SERVER_URL}/login?service={service_url}&gateway=true"


def build_logout_url() -> str:
    _ensure_enabled()
    configured_logout_url = CAS_LOGOUT_URL.strip()
    if not configured_logout_url:
        return ""

    parsed_config = urllib.parse.urlsplit(configured_logout_url)
    if parsed_config.scheme and parsed_config.netloc:
        logout_url = configured_logout_url
    else:
        logout_url = f"{CAS_SERVER_URL}/{configured_logout_url.lstrip('/')}"

    parsed = urllib.parse.urlsplit(logout_url)
    if parsed.query:
        return logout_url

    query = f"service={CAS_CALLBACK_BASE_URL}"
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, query, parsed.fragment))


async def login_with_ticket(ticket: str, redirect: str = "/") -> Dict[str, Any]:
    redirect = _normalize_redirect(redirect)
    service_url = _build_callback_url("/api/user/cas/callback", {"redirect": redirect})
    principal = validate_service_ticket(ticket, service_url)
    return await _create_project_session(principal, redirect=redirect)


async def renew_with_ticket(ticket: str) -> Dict[str, Any]:
    service_url = _build_callback_url("/api/user/cas/renew_callback", {})
    principal = validate_service_ticket(ticket, service_url)
    return await _create_project_session(principal, redirect="/", renew=True)


def validate_service_ticket(ticket: str, service_url: str) -> CasPrincipal:
    _ensure_enabled()
    if not ticket:
        raise CasAuthenticationError("CAS ticket is missing")

    validate_path = CAS_VALIDATE_PATH if CAS_VALIDATE_PATH.startswith("/") else f"/{CAS_VALIDATE_PATH}"
    validation_server_url = CAS_INTERNAL_SERVER_URL or CAS_SERVER_URL
    validate_url = f"{validation_server_url}{validate_path}"
    xml_text = _http_get_text(f"{validate_url}?service={service_url}&ticket={ticket}")
    logger.info("CAS serviceValidate response: %s", xml_text)
    return parse_service_validate_response(xml_text, fallback_session_index=ticket)


def parse_service_validate_response(xml_text: str, fallback_session_index: str = "") -> CasPrincipal:
    try:
        root = ET.fromstring(xml_text)
    except (ET.ParseError, DefusedXmlException) as exc:
        raise CasAuthenticationError("Invalid CAS validation response") from exc

    failure = _find_first(root, "authenticationFailure")
    if failure is not None:
        raise CasAuthenticationError((failure.text or "CAS authentication failed").strip())

    success = _find_first(root, "authenticationSuccess")
    if success is None:
        raise CasAuthenticationError("CAS authentication failed")

    user = _get_child_text(success, "user")
    attrs_node = _find_first(success, "attributes")
    attrs = _extract_attributes(attrs_node) if attrs_node is not None else {}

    cas_user_id = _attribute_or_default(attrs, CAS_USER_ATTRIBUTE, user) or user
    if not cas_user_id:
        raise CasAuthenticationError("CAS user id is missing")

    email = _attribute_or_default(attrs, CAS_EMAIL_ATTRIBUTE, "")
    username = attrs.get("displayName") or attrs.get("name") or cas_user_id
    default_tenant_id = CAS_DEFAULT_TENANT_ID or DEFAULT_TENANT_ID
    tenant_id = _attribute_or_default(attrs, CAS_TENANT_ATTRIBUTE, default_tenant_id) or default_tenant_id
    # Resolve the tenant first: custom role ids are only meaningful inside it.
    role = _map_role(_attribute_or_default(attrs, CAS_ROLE_ATTRIBUTE, ""), str(tenant_id))
    session_index = attrs.get("SessionIndex") or attrs.get("sessionIndex") or fallback_session_index
    expires_at = _resolve_expires_at(attrs)

    if not email:
        safe_user = "".join(c if c.isalnum() or c in ("-", "_", ".") else "_" for c in cas_user_id)
        email = f"{safe_user}{CAS_SYNTHETIC_EMAIL_DOMAIN}"

    return CasPrincipal(
        cas_user_id=str(cas_user_id),
        email=str(email).lower(),
        username=str(username),
        role=role,
        tenant_id=str(tenant_id),
        session_index=str(session_index or ""),
        expires_at=expires_at,
    )


def parse_logout_request(logout_request: str) -> Dict[str, str]:
    if not logout_request:
        return {"cas_user_id": "", "session_index": ""}
    try:
        root = ET.fromstring(logout_request)
    except (ET.ParseError, DefusedXmlException):
        logger.warning("Invalid CAS logoutRequest XML")
        return {"cas_user_id": "", "session_index": ""}

    session_index = _get_child_text(root, "SessionIndex")
    cas_user_id = (
        _get_child_text(root, "NameID")
        or _get_child_text(root, "nameID")
        or _get_child_text(root, "user")
        or _get_child_text(root, "casUserId")
    )
    return {"cas_user_id": cas_user_id or "", "session_index": session_index or ""}


def revoke_from_logout_request(logout_request: str) -> Dict[str, Any]:
    parsed = parse_logout_request(logout_request)
    revoked = 0
    if parsed["cas_user_id"]:
        revoked = revoke_cas_sessions_by_user_id(parsed["cas_user_id"])
        logger.info(
            "CAS SLO revoke by cas_user_id: cas_user_id=%s revoked=%s",
            parsed["cas_user_id"],
            revoked,
        )
    if revoked == 0 and parsed["session_index"]:
        revoked = revoke_cas_session_by_index(parsed["session_index"])
        logger.info(
            "CAS SLO revoke by session_index: session_index=%s revoked=%s",
            parsed["session_index"],
            revoked,
        )
    if revoked == 0:
        logger.warning("CAS SLO did not revoke any session: %s", parsed)
    return {"revoked": revoked, **parsed}


async def _create_project_session(principal: CasPrincipal, redirect: str = "/", renew: bool = False) -> Dict[str, Any]:
    user_id = _resolve_project_user(principal)
    existing_tenant = get_user_tenant_by_user_id(user_id)
    user_tenant = upsert_user_tenant(
        user_id=user_id,
        tenant_id=principal.tenant_id,
        user_role=principal.role,
        user_email=principal.email,
    )
    if not existing_tenant:
        await init_tool_list_for_tenant(principal.tenant_id, user_id)
        await init_skill_list_for_tenant(principal.tenant_id, user_id)

    now = datetime.now()
    max_local_expiry = now + timedelta(seconds=LOCAL_SESSION_MAX_AGE_SECONDS)
    expires_at_dt = min(principal.expires_at, max_local_expiry)
    expires_in_seconds = max(1, int((expires_at_dt - now).total_seconds()))

    session_id = secrets.token_urlsafe(32)
    create_cas_session(
        session_id=session_id,
        user_id=user_id,
        cas_user_id=principal.cas_user_id,
        cas_session_index=principal.session_index,
        expires_at=expires_at_dt,
    )

    jwt_token = generate_session_jwt(user_id, expires_in=expires_in_seconds, session_id=session_id)

    return {
        "user": {
            "id": str(user_id),
            "email": principal.email,
            "role": user_tenant.get("user_role", principal.role),
            "roles": list(roles_from_record(user_tenant)),
        },
        "session": {
            "access_token": jwt_token,
            "refresh_token": "",
            "expires_at": calculate_expires_at(jwt_token),
            "expires_in_seconds": expires_in_seconds,
        },
        "redirect_url": redirect,
        "renew": renew,
    }


def _resolve_project_user(principal: CasPrincipal) -> str:
    existing = get_oauth_account_by_provider(CAS_PROVIDER, principal.cas_user_id)
    if existing:
        require_active_account(existing["user_id"])
        create_or_update_oauth_account(
            user_id=existing["user_id"],
            provider=CAS_PROVIDER,
            provider_user_id=principal.cas_user_id,
            email=principal.email,
            username=principal.username,
            tenant_id=principal.tenant_id,
        )
        return existing["user_id"]


    user_id = find_account_user_id_by_email(principal.email)
    if not user_id:
        try:
            user_id = create_account(principal.email)["user_id"]
        except AccountConflictError:
            # Another first login may have provisioned this email concurrently.
            user_id = find_account_user_id_by_email(principal.email)
            if not user_id:
                raise
    require_active_account(user_id)

    create_or_update_oauth_account(
        user_id=user_id,
        provider=CAS_PROVIDER,
        provider_user_id=principal.cas_user_id,
        email=principal.email,
        username=principal.username,
        tenant_id=principal.tenant_id,
    )
    return user_id


def _ensure_enabled() -> None:
    if not CAS_ENABLED or not CAS_SERVER_URL:
        raise CasAuthenticationError("CAS is not configured")


def _build_callback_url(path: str, params: Dict[str, str]) -> str:
    if not CAS_CALLBACK_BASE_URL:
        raise CasAuthenticationError("CAS callback base URL is not configured")
    query = _build_callback_query(params)
    suffix = f"?{query}" if query else ""
    return f"{CAS_CALLBACK_BASE_URL}{path}{suffix}"


def _build_callback_query(params: Dict[str, str]) -> str:
    return "&".join(f"{key}={value}" for key, value in params.items())


def _normalize_redirect(redirect: str) -> str:
    if not redirect or not redirect.startswith("/") or redirect.startswith("//"):
        return "/"
    return redirect


def _build_ssl_context() -> ssl.SSLContext:
    if CAS_CA_BUNDLE and os.path.isfile(CAS_CA_BUNDLE):
        return ssl.create_default_context(cafile=CAS_CA_BUNDLE)
    if not CAS_SSL_VERIFY:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    return ssl.create_default_context()


def _http_get_text(url: str) -> str:
    req = urllib.request.Request(url, headers={"Accept": "application/xml,text/xml,*/*"})
    with urllib.request.urlopen(req, timeout=15, context=_build_ssl_context()) as resp:
        return resp.read().decode("utf-8")


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _find_first(node: Element, name: str) -> Optional[Element]:
    for child in node.iter():
        if _local_name(child.tag) == name:
            return child
    return None


def _get_child_text(node: Element, name: str) -> str:
    found = _find_first(node, name)
    return (found.text or "").strip() if found is not None else ""


def _extract_attributes(attrs_node: Element) -> Dict[str, str]:
    attrs: Dict[str, str] = {}
    for child in list(attrs_node):
        value = (child.text or "").strip()
        if value:
            attrs[_local_name(child.tag)] = value
    return attrs


def _attribute_or_default(attrs: Dict[str, str], key: str, default: str) -> str:
    if key and key in attrs:
        return attrs[key]
    return default


def _map_role(raw_role: str, tenant_id: str) -> str:
    """Map a CAS role attribute to a project role inside the resolved tenant.

    Built-in ordinary roles map directly; custom R<number> ids are validated
    against role_tenant_t for this tenant. An explicit but invalid mapping is
    rejected loudly instead of silently downgrading the authorization result.
    Special identities (SU, ASSET_OWNER) are never granted through CAS.
    """
    configured_default_role = str(CAS_DEFAULT_ROLE or "").strip().upper()
    if configured_default_role and configured_default_role not in VALID_ROLES:
        logger.warning("CAS_DEFAULT_ROLE %s is not an ordinary built-in role; using USER", configured_default_role)
    default_role = configured_default_role if configured_default_role in VALID_ROLES else "USER"
    normalized_role = str(raw_role or "").strip()
    if not normalized_role:
        return default_role

    role = normalized_role
    try:
        role_map = json.loads(CAS_ROLE_MAP_JSON) if CAS_ROLE_MAP_JSON else {}
        role = str(role_map.get(normalized_role, role_map.get(role, role))).strip().upper()
    except Exception:
        logger.warning("Invalid CAS_ROLE_MAP_JSON; falling back to raw role")
    if role in VALID_ROLES:
        return role
    if role in SPECIAL_ROLES:
        raise CasAuthenticationError(f"CAS role mapping to special identity {role} is not allowed")
    if CUSTOM_ROLE_PATTERN.fullmatch(role):
        if _tenant_custom_role_exists(tenant_id, role):
            return role
        raise CasAuthenticationError(f"CAS role {role} does not exist in tenant {tenant_id}")
    raise CasAuthenticationError(f"Unknown CAS role mapping: {role}")


def _tenant_custom_role_exists(tenant_id: str, role_id: str) -> bool:
    """DB is the authority for custom role validity; fail closed on errors."""
    from infrastructure.rdb.client import get_db_session
    from management.db.identity.custom_role import tenant_role_exists

    try:
        with get_db_session() as session:
            return tenant_role_exists(session, tenant_id, role_id)
    except Exception:
        logger.exception("CAS custom role lookup failed for %s in tenant %s", role_id, tenant_id)
        raise CasAuthenticationError(f"Cannot verify CAS role {role_id} for tenant {tenant_id}")


def _resolve_expires_at(attrs: Dict[str, str]) -> datetime:
    for key in ("expiresAt", "expirationDate", "validUntil", "notOnOrAfter"):
        value = attrs.get(key)
        if not value:
            continue
        parsed = _parse_datetime(value)
        if parsed:
            return parsed
    return datetime.now() + timedelta(seconds=CAS_SESSION_MAX_AGE_SECONDS)


def _parse_datetime(value: str) -> Optional[datetime]:
    try:
        if value.isdigit():
            timestamp = int(value)
            if timestamp > 10_000_000_000:
                timestamp = timestamp / 1000
            return datetime.fromtimestamp(timestamp)
        normalized = value.replace("Z", "+00:00")
        parsed = datetime.fromisoformat(normalized)
        if parsed.tzinfo:
            parsed = parsed.astimezone().replace(tzinfo=None)
        return parsed
    except Exception:
        return None
