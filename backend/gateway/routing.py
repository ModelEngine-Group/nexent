# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Fixed upstream selection and proxy header policy."""

import re
from urllib.parse import parse_qs, urlsplit

from starlette.exceptions import HTTPException

from gateway.exposure.registry import Exposure, default_registry
_HOP_HEADERS = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailer", "transfer-encoding", "upgrade",
}
_UNTRUSTED_HEADERS = {
    "forwarded", "x-forwarded-for", "x-forwarded-host", "x-forwarded-proto",
    "x-real-ip", "x-user-id", "x-tenant-id", "x-internal-token",
    "x-authenticated-user", "x-authenticated-tenant",
}


def select_upstream(method: str, path: str, *, transport="http") -> str | None:
    """Resolve only a declared public method/path/transport to a fixed service."""
    match = default_registry().match(method, path, transport=transport)
    return match.target if match else None


def exposure_target(match: Exposure, query: bytes) -> str:
    """Keep the two shared directory URLs while routing only trajectory reads to Ops."""
    if (match.method == "GET" and match.transport == "http" and match.path in {
        "/api/conversation/agent_groups",
        "/api/conversation/agent_groups/{group_key}/conversations",
    } and parse_qs(query.decode("latin-1"), keep_blank_values=True).get("view") == ["trajectory"]):
        return "ops"
    return match.target


def agent_card_public_base(connection) -> str:
    """Bind the advertised entry to the actual Host, including any external port."""
    hosts = connection.headers.getlist("host")
    if len(hosts) != 1 or not re.fullmatch(r"(?:[A-Za-z0-9_.-]+|\[[0-9A-Fa-f:.]+\])(?::[0-9]{1,5})?", hosts[0]):
        raise HTTPException(400, "Invalid Host for Agent Card")
    host = hosts[0]
    try:
        # urlsplit validates bracketed IPv6 and its port property checks the range.
        if urlsplit("//" + host).port == 0:
            raise ValueError("Zero port")
    except ValueError:
        raise HTTPException(400, "Invalid Host for Agent Card") from None
    if not connection.scope.get("gateway.web_card"):
        return f"{connection.scope['scheme']}://{host}"
    bases = connection.headers.getlist("x-nexent-web-base")
    entry = re.fullmatch(r"(https?)://([^/]+)((?:/[A-Za-z0-9_~-]+)*)", bases[0]) if len(bases) == 1 else None
    if not entry or entry[2].lower() != host.lower():
        raise HTTPException(400, "Invalid Web entry for Agent Card")
    return f"{entry[1]}://{host}{entry[3]}"


def filtered_headers(headers, *, request=False):
    """Preserve duplicate headers while removing hop and untrusted identity fields."""
    headers = list(headers)
    blocked = set(_HOP_HEADERS)
    for name, value in headers:
        if name.lower() == "connection":
            blocked.update(item.strip().lower() for item in value.split(","))
    if request:
        blocked.update(_UNTRUSTED_HEADERS)
    return [(name, value) for name, value in headers if name.lower() not in blocked
            and not (request and (name.lower().startswith("x-internal-") or name.lower().startswith("x-nexent-")))]
