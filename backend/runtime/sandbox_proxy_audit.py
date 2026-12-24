# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Correlate Squid transactions with verified Runtime attachments without recording URLs."""

import ipaddress
import logging
import re
from dataclasses import dataclass, field
from itertools import count
from time import monotonic
from typing import TYPE_CHECKING

from runtime.execution.identity import PROCESS_EPOCH

if TYPE_CHECKING:
    from runtime.sandbox_proxy import ProxySource

logger = logging.getLogger(__name__)
LOG_FORMAT = "logformat nexent %>p %rm %>rd %>rP %Ss %>Hs %tr %err_code"
_METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "CONNECT", "TRACE"}
_HOST = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}")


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
    configuration: int = 0
    dns_serial: int = 0
    remaining: int = -1
    resolution: str = "literal"
    evidence: str = "unknown"
    phase: str = "pending"

    def submitted(self) -> None:
        self.phase = "submitted"
        self.log("submit", f"{self.target} config={self.configuration} dns={self.dns_serial} "
                 f"resolution={self.resolution} remaining_ms={self.remaining} evidence={self.evidence}")

    def log(self, action: str, details: str) -> None:
        event(action, self.version, source=self.source,
              details=f"connection={self.connection} phase={self.phase} {details}")

    def set_target(self, method: bytes, host: str, port: int) -> None:
        name = method.decode("ascii")
        self.target = f"method={name if name in _METHODS else '-'} host={_host(host)} port={port}"

    def opened(self, status: int) -> None:
        # Squid reports CONNECT at close. Record the parsed switch before
        # relaying any tunnel bytes, even if the tunnel is later revoked.
        self.tunnel_open = True
        elapsed = int((monotonic() - self.started) * 1000)
        self.log("tunnel_open", f"decision=allow {self.target} status={status} elapsed_ms={elapsed}")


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

    def denied(self, source: "ProxySource", version: int, method: bytes, host: str, port: int) -> None:
        audit = ConnectionAudit(source, version, next(self._sequence))
        audit.log("connection", "state=verified")
        audit.set_target(method, host, port)
        audit.log("access", f"decision=deny reason=policy_denied {audit.target} status=403 elapsed_ms=0")

    def unavailable(self, source: "ProxySource", version: int, method: bytes, host: str, port: int) -> None:
        audit = ConnectionAudit(source, version, next(self._sequence))
        audit.log("connection", "state=verified")
        audit.set_target(method, host, port)
        audit.log("access", f"decision=deny reason=dns_unavailable {audit.target} status=503 elapsed_ms=0")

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
        if audit.revoked:
            return
        if method == "CONNECT" and audit.tunnel_open:
            audit.log("tunnel_closed", f"{target} status={status} elapsed_ms={elapsed}")
            return
        audit.log("access", f"decision={decision} reason={reason} {target} status={status} elapsed_ms={elapsed}")
