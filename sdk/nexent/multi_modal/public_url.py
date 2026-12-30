# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Resolve untrusted web downloads once and connect only to a checked IP."""

import socket
from ipaddress import IPv6Address, ip_address

from yarl import URL


def resolve_public_url(value: str) -> tuple[str, str, str]:
    """Return the pinned URL, HTTP Host header and TLS server name."""
    url = URL(value)
    host = url.raw_host
    if url.scheme not in ("http", "https") or not host or url.raw_user is not None:
        raise ValueError("Expected an HTTP(S) URL without credentials")

    answers = socket.getaddrinfo(host, url.port, type=socket.SOCK_STREAM)
    if not answers:
        raise ValueError("Missing download address")
    addresses = [ip_address(answer[4][0]) for answer in answers]
    for address in addresses:
        if isinstance(address, IPv6Address):
            if address.is_site_local:
                raise ValueError("Expected a public download address")
            address = address.ipv4_mapped or address
        if not address.is_global or address.is_multicast or address.is_reserved:
            raise ValueError("Expected a public download address")

    # Keep the original authority for virtual hosting and certificate checks.
    return str(url.with_host(str(addresses[0]))), url.raw_authority, host
