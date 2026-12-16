# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Fence each Runtime-owned proxy connection by its source and policy lease."""

import asyncio
import ipaddress
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from time import monotonic

from contracts.configuration import SandboxAllowlist
from runtime.sandbox_proxy_audit import ConnectionAudit, ProxyAudit, event

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProxySource:
    """Trusted sandbox attachment from Docker or Kubernetes inspection."""

    resource_uid: str
    sandbox_ip: str
    runtime_ip: str

    def __post_init__(self) -> None:
        sandbox = ipaddress.ip_address(self.sandbox_ip)
        runtime = ipaddress.ip_address(self.runtime_ip)
        if (
            not self.resource_uid or sandbox.version != runtime.version or sandbox == runtime
            or any(address.is_unspecified or address.is_multicast or address.is_loopback for address in (sandbox, runtime))
        ):
            raise ValueError("Proxy source requires distinct sandbox and Runtime addresses")
        object.__setattr__(self, "sandbox_ip", str(sandbox))
        object.__setattr__(self, "runtime_ip", str(runtime))


class SandboxProxyGate:
    """Relay authorized traffic to this Runtime's loopback-only HTTP proxy."""

    def __init__(self, *, proxy_port: int, lease_seconds: float, connection_limit: int = 128) -> None:
        if not 1 <= proxy_port <= 65535 or not 0 < lease_seconds < float("inf") or connection_limit <= 0:
            raise ValueError("Invalid sandbox proxy limits")
        self._proxy_port = proxy_port
        self._lease_seconds = lease_seconds
        self._connection_limit = connection_limit
        self._sources: dict[ProxySource, asyncio.AbstractServer] = {}
        self._connections: dict[asyncio.Task, tuple[ProxySource, asyncio.StreamWriter]] = {}
        self.audit = ProxyAudit()
        self._audits: dict[asyncio.Task, ConnectionAudit] = {}
        self._refresh_lock = asyncio.Lock()
        self._expiry: asyncio.TimerHandle | None = None
        self._deadline = 0.0
        self._applied: SandboxAllowlist | None = None
        self._observed: SandboxAllowlist | None = None
        self._revision_floor = -1
        self._generation = 0
        self._closed = False

    @property
    def applied_version(self) -> int | None:
        if self._applied is None or self._closed or monotonic() >= self._deadline:
            return None
        return self._applied.version

    async def reconcile(
        self,
        read_authority: Callable[[], Awaitable[SandboxAllowlist]],
        apply_proxy: Callable[[SandboxAllowlist], Awaitable[None]],
        *,
        is_proxy_current: Callable[[], bool] | None = None,
        acknowledge: Callable[[int], Awaitable[None]] | None = None,
    ) -> int | None:
        """Fence old traffic before applying changed rules; only a fresh read can renew access."""
        async with self._refresh_lock:
            if self._closed:
                return None
            deadline = monotonic() + self._lease_seconds
            phase = "authority"
            try:
                async with asyncio.timeout(self._lease_seconds):
                    desired = await read_authority()
                    if monotonic() >= deadline:
                        self.revoke("lease_expired")
                        return None
                    if desired.version < self._revision_floor or (
                        desired.version == self._revision_floor and desired != self._observed
                    ):
                        self.revoke("stale_revision")
                        return None
                    self._revision_floor = desired.version
                    self._observed = desired.model_copy(deep=True)
                    if (self._applied != desired or self.applied_version is None
                            or (is_proxy_current is not None and not is_proxy_current())):
                        self.revoke("policy_changed")
                        phase = "install"
                        await apply_proxy(desired)
                    if acknowledge is not None and monotonic() < deadline:
                        phase = "acknowledge"
                        await acknowledge(desired.version)
            except asyncio.CancelledError:
                self.revoke("cancelled")
                raise
            except Exception as exc:  # noqa: BLE001 - errors from either authority or proxy must close the gate
                self.revoke(f"{phase}_failed")
                logger.warning("Sandbox proxy policy refresh failed phase=%s error=%s", phase, type(exc).__name__)
                return None
            if self._closed or monotonic() >= deadline:
                self.revoke("lease_expired")
                return None
            if self._expiry is not None:
                self._expiry.cancel()
            if self._applied is None:
                event("policy", desired.version, details="state=active")
            self._applied = desired.model_copy(deep=True)
            self._deadline = deadline
            self._expiry = asyncio.get_running_loop().call_later(
                max(0, deadline - monotonic()), self.revoke, "lease_expired",
            )
            return desired.version

    async def bind(self, source: ProxySource, port: int, *, verify: Callable[[], Awaitable[None]] | None = None) -> int:
        """Listen only on an inspected Runtime attachment, for its matching sandbox."""
        if self._closed or source in self._sources:
            raise ValueError("Sandbox proxy source cannot be registered")
        listener = await asyncio.start_server(
            lambda reader, writer: self._accept(source, reader, writer, verify), source.runtime_ip, port,
            start_serving=False,
        )
        if self._closed or source in self._sources:
            listener.close()
            await listener.wait_closed()
            raise ValueError("Sandbox proxy source cannot be registered")
        self._sources[source] = listener
        try:
            await listener.start_serving()
            return listener.sockets[0].getsockname()[1]
        except BaseException:
            await self.unbind(source)
            raise

    async def unbind(self, source: ProxySource) -> None:
        listener = self._sources.pop(source, None)
        if listener is not None:
            listener.close()
        closing = []
        for task, (owner, writer) in self._connections.items():
            if owner == source:
                self._log_revocation(task, "source_detached")
                writer.transport.abort()
                task.cancel()
                closing.append(task)
        if closing:
            await asyncio.gather(*closing, return_exceptions=True)
        if listener is not None:
            await listener.wait_closed()

    def _log_revocation(self, task: asyncio.Task, reason: str) -> None:
        audit = self._audits.pop(task, None)
        if audit is not None and not task.done():
            audit.revoked = True
            audit.log("revoke", f"reason={reason} {audit.target}")

    def revoke(self, reason: str = "shutdown") -> None:
        """Close current relay streams and prevent any new forwarding."""
        previous = self._applied
        self._generation += 1
        self._applied = None
        self._deadline = 0.0
        if self._expiry is not None:
            self._expiry.cancel()
            self._expiry = None
        if previous is not None:
            event("policy", previous.version, details=f"state=closed reason={reason}")
        for task, (_, writer) in self._connections.items():
            self._log_revocation(task, reason)
            writer.transport.abort()
            task.cancel()

    async def close(self) -> None:
        self._closed = True
        self.revoke()
        for source in list(self._sources):
            await self.unbind(source)

    def _accept(self, source: ProxySource, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, verify=None) -> None:
        peer = writer.get_extra_info("peername")
        address = str(ipaddress.ip_address(peer[0])) if peer else "-"
        version = self.applied_version
        if source not in self._sources or address != source.sandbox_ip:
            reason = "source_mismatch"
        elif version is None:
            reason = "no_lease"
        elif len(self._connections) >= self._connection_limit:
            reason = "connection_limit"
        else:
            reason = None
        if reason is not None:
            writer.transport.abort()
            event("admission", version, peer=address, details=f"decision=deny reason={reason}")
            return
        task = asyncio.create_task(self._relay(source, self._generation, reader, writer, verify))
        self._connections[task] = (source, writer)
        # Done callbacks also run when a task is revoked before its coroutine starts.
        task.add_done_callback(lambda completed: self._connection_done(completed, writer))

    def _connection_done(self, task: asyncio.Task, writer: asyncio.StreamWriter) -> None:
        self._connections.pop(task, None)
        self._audits.pop(task, None)
        writer.transport.abort()
        if not task.cancelled() and task.exception() is not None:
            logger.debug("Sandbox proxy connection closed: %s", type(task.exception()).__name__)

    async def _relay(self, source, generation: int, reader, writer, verify) -> None:
        upstream = None
        pumps = []
        audit = None
        phase = "source_verification"
        try:
            async with asyncio.timeout(2):
                if verify is not None:
                    await verify()
                version = self.applied_version
                if source not in self._sources or generation != self._generation or version is None:
                    event("admission", version, peer=source.sandbox_ip, details="decision=deny reason=stale_binding")
                    return
                phase = "proxy_connect"
                upstream_reader, upstream = await asyncio.open_connection("127.0.0.1", self._proxy_port)
            port = upstream.get_extra_info("sockname")[1]
            audit = self.audit.register(port, source, version)
            self._audits[asyncio.current_task()] = audit
            pumps = [asyncio.create_task(self._copy(generation, reader, upstream, audit)),
                     asyncio.create_task(self._copy(generation, upstream_reader, writer, audit, response=True))]
            await asyncio.wait(pumps, return_when=asyncio.FIRST_COMPLETED)
        except Exception as exc:
            event("admission", self.applied_version, peer=source.sandbox_ip,
                  details=f"decision=deny reason={phase}_failed error={type(exc).__name__}")
            if not isinstance(exc, (ConnectionError, TimeoutError)):
                raise
        finally:
            if upstream is not None:
                upstream.transport.abort()
            writer.transport.abort()
            for pump in pumps:
                pump.cancel()
            if pumps:
                await asyncio.gather(*pumps, return_exceptions=True)
            if audit is not None:
                # Allow the final Squid log record to arrive after the socket closes.
                asyncio.get_running_loop().call_later(1, self.audit.release, port, audit)

    async def _copy(self, generation: int, reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
                    audit: ConnectionAudit | None = None, *, response: bool = False) -> None:
        while chunk := await reader.read(64 * 1024):
            if generation != self._generation or self.applied_version is None:
                return
            if audit is not None:
                audit.observe(chunk, response=response)
            writer.write(chunk)
            await writer.drain()
