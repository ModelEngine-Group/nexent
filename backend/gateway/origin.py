# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Parse public HTTP origins and Host headers without accepting URL paths or credentials."""

import re
from ipaddress import IPv6Address
from typing import NamedTuple


DEFAULT_PORT = {"http": 80, "https": 443}
_AUTHORITY = re.compile(r"([A-Za-z0-9_.-]+|\[[0-9A-Fa-f:.]+\])(?::([0-9]{1,5}))?")


def parse_authority(value: str) -> tuple[str, int | None]:
    match = _AUTHORITY.fullmatch(value)
    if not match:
        raise ValueError("Invalid HTTP authority")
    host, port_text = match.groups()
    hostname = str(IPv6Address(host[1:-1])) if host.startswith("[") else host.lower()
    port = int(port_text) if port_text is not None else None
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("Invalid HTTP port")
    return hostname, port


class HttpOrigin(NamedTuple):
    scheme: str
    hostname: str
    port: int

    @classmethod
    def parse(cls, value: str) -> "HttpOrigin":
        scheme, separator, authority = value.partition("://")
        scheme = scheme.lower()
        if not separator or scheme not in DEFAULT_PORT:
            raise ValueError("Expected an HTTP or HTTPS origin")
        host, port = parse_authority(authority)
        return cls(scheme, host, port if port is not None else DEFAULT_PORT[scheme])
