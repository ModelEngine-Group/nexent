# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Correlate Squid transactions with verified Runtime attachments without recording URLs."""

import ipaddress
import logging
import re
from dataclasses import dataclass, field
from itertools import count
from time import monotonic
from typing import TYPE_CHECKING

from runtime.identity import PROCESS_EPOCH

if TYPE_CHECKING:
    from runtime.sandbox_proxy import ProxySource

logger = logging.getLogger(__name__)
LOG_FORMAT = "logformat nexent %>p %rm %>rd %>rP %Ss %>Hs %tr %err_code"
_METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "CONNECT", "TRACE"}
_HOST = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}")
_CONNECT = re.compile(rb"CONNECT (\[[a-fA-F0-9:]+\]|[a-zA-Z0-9.-]+):([0-9]{1,5}) HTTP/1\.[01]\r?")


def _host(value: str) -> str:
    if _HOST.fullmatch(value):
        return value.lower()
    if ":" in value and "%" not in value:
        try:
            return str(ipaddress.IPv6Address(value.strip("[]")))
        except ValueError:
            pass
    return "-"


def event(action: str, version: int | None, *, source: "ProxySource | None" = None,
          peer: str = "-", details: str) -> None:
    uid = source.resource_uid if source else "-"
    logger.info(
        "sandbox_proxy event=%s mode=restricted runtime=%s sandbox=%s source=%s version=%s %s",
        action, PROCESS_EPOCH, uid if re.fullmatch(r"[a-zA-Z0-9_.-]{1,128}", uid) else "-",
        source.sandbox_ip if source else peer, version if version is not None else "-", details,
    )


@dataclass
class ConnectionAudit:
    source: "ProxySource"
    version: int
    connection: int
    started: float = field(default_factory=monotonic)
    target: str = "method=- host=- port=-"
    tunnel_open: bool = False
    revoked: bool = False
    _request: bytes | None = b""
    _response: bytes | None = b""

    def log(self, action: str, details: str) -> None:
        event(action, self.version, source=self.source, details=f"connection={self.connection} {details}")

    def observe(self, data: bytes, *, response: bool) -> None:
        # Squid completes a CONNECT transaction only at tunnel close. Observe just
        # the initial handshake so even a tunnel killed at revocation has a record.
        prefix = self._response if response else self._request
        if prefix is None:
            return
        line, end, _ = (prefix + data[:320]).partition(b"\n")
        pending = line if not end and len(line) < 320 else None
        if response:
            self._response = pending
            if end and self.target.startswith("method=CONNECT ") and re.match(rb"HTTP/1\.[01] 200 ", line):
                self.tunnel_open = True
                elapsed = int((monotonic() - self.started) * 1000)
                self.log("tunnel_open", f"decision=allow {self.target} status=200 elapsed_ms={elapsed}")
        else:
            self._request = pending
            if end and (match := _CONNECT.fullmatch(line)):
                host = _host(match[1].decode("ascii"))
                port = int(match[2])
                if host != "-" and 1 <= port <= 65535:
                    self.target = f"method=CONNECT host={host} port={port}"
            elif pending is None or not b"CONNECT ".startswith(line[:8]):
                self._request = self._response = None


class ProxyAudit:
    """Use the Runtime end of the loopback socket, never a client-supplied identity."""

    def __init__(self) -> None:
        self._connections: dict[int, ConnectionAudit] = {}
        self._sequence = count(1)

    def register(self, port: int, source: "ProxySource", version: int) -> ConnectionAudit:
        audit = ConnectionAudit(source, version, next(self._sequence))
        self._connections[port] = audit
        audit.log("connection", "state=verified")
        return audit

    def release(self, port: int, audit: ConnectionAudit) -> None:
        if self._connections.get(port) is audit:
            del self._connections[port]

    def record(self, line: bytes) -> None:
        try:
            client, method, host, port, outcome, status, elapsed, error = line.decode("ascii").split()
            audit = self._connections.get(int(client))
            port, status, elapsed = int(port), int(status), int(elapsed)
        except ValueError:
            return
        if audit is None or not (1 <= port <= 65535 and 0 <= status <= 599 and elapsed >= 0):
            return
        if outcome.startswith("TCP_DENIED") or error == "ERR_ACCESS_DENIED":
            decision, reason = "deny", "proxy_denied"
        elif error != "-" or status == 0 or not outcome.startswith("TCP_"):
            decision, reason = "error", "proxy_error"
        else:
            decision, reason = "allow", "forwarded"
        target = f"method={method if method in _METHODS else '-'} host={_host(host)} port={port}"
        if method == "CONNECT" and audit.tunnel_open:
            # Squid may finish reporting the old tunnel after the gate has
            # already revoked it. A close must never look like a new grant.
            if not audit.revoked:
                audit.log("tunnel_closed", f"{target} status={status} elapsed_ms={elapsed}")
            return
        # An idle HTTP connection may outlive a transaction and serve several
        # destinations. Only the last completed transaction is known at revoke.
        if method != "CONNECT":
            audit.target = f"target_scope=last_completed {target}"
        audit.log("access", f"decision={decision} reason={reason} {target} status={status} elapsed_ms={elapsed}")
