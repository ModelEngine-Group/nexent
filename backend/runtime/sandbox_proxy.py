# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Fence each Runtime-owned proxy connection by its source and policy lease."""

import asyncio
import ipaddress
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from time import monotonic

import h11

from contracts.system.configuration import SandboxAllowlist
from infrastructure.system_configuration.sandbox_proxy_status import PolicySuperseded
from runtime.sandbox_proxy_audit import ConnectionAudit, ProxyAudit, event
from runtime.sandbox_proxy_dns import DomainPins
from runtime.sandbox_proxy_http import AdmissionExpired, ClientDisconnected, HttpRelay, Target

logger = logging.getLogger(__name__)
_ADMISSION_SECONDS = 3.0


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


Targets = Mapping[Target, frozenset[str]]


def _exchange_failed(audit: ConnectionAudit, exc: Exception) -> None:
    """Keep the original transaction identity even if the policy changed during I/O."""
    if audit.revoked:
        return
    # TaskGroup may report both pumps together. A client disconnect must
    # never mask an upstream or protocol failure in the same group.
    errors = exc if isinstance(exc, ExceptionGroup) else ExceptionGroup("exchange", [exc])
    _, remaining = errors.split(ClientDisconnected)
    if remaining is None:
        audit.log("exchange", f"reason=client_disconnected {audit.target}")
        return
    _, other = remaining.split(ConnectionError)
    reason = "upstream_error" if other is None else "exchange_error"
    cause = other or remaining
    while isinstance(cause, ExceptionGroup):
        cause = cause.exceptions[0]
    audit.log("exchange", f"decision=error reason={reason} {audit.target} error={type(cause).__name__}")


@dataclass
class _Connection:
    source: ProxySource
    client: asyncio.StreamWriter
    upstream: asyncio.StreamWriter | None = None
    audit: ConnectionAudit | None = None
    target: Target | None = None
    candidates: frozenset[str] = frozenset()
    established: bool = False
    revoked: bool = False

    def connected(self) -> None:
        self.established = True
        if self.audit is not None:
            self.audit.phase = "transferring"

    def remains_allowed(self, targets: Targets) -> bool:
        if self.target is None:
            # Idle clients cannot write to Squid until their next admission.
            return True
        current = targets.get(self.target)
        if not current or not self.candidates or not self.candidates <= current:
            return False
        if not self.established:
            # The first response has not arrived. Squid could still select
            # an address from the configuration being installed.
            self.candidates = current
        return True

    def abort(self, task: asyncio.Task, reason: str) -> None:
        if self.revoked:
            return
        self.revoked = True
        if self.audit is not None:
            self.audit.revoked = True
            self.audit.log("revoke", f"reason={reason} {self.audit.target}")
        self.client.transport.abort()
        if self.upstream is not None:
            self.upstream.transport.abort()
        task.cancel()


class SandboxProxyGate:
    """Relay authorized traffic to this Runtime's loopback-only HTTP proxy."""

    def __init__(self, *, proxy_port: int, lease_seconds: float, connection_limit: int = 128) -> None:
        if not 1 <= proxy_port <= 65535 or not 0 < lease_seconds < float("inf") or connection_limit <= 0:
            raise ValueError("Invalid sandbox proxy limits")
        self._proxy_port = proxy_port
        self._lease_seconds = lease_seconds
        self._connection_limit = connection_limit
        self._sources: dict[ProxySource, asyncio.AbstractServer] = {}
        self._connections: dict[asyncio.Task, _Connection] = {}
        self.audit = ProxyAudit()
        self.dns: DomainPins | None = None
        self._configuration = 0
        self._targets: Targets = {}
        self._ready = asyncio.Event()
        self._ready.set()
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
        if not self._ready.is_set() or not self._live():
            return None
        return self._applied.version

    def _live(self) -> bool:
        return self._applied is not None and not self._closed and monotonic() < self._deadline

    async def wait_ready(self) -> int | None:
        while not self._ready.is_set():
            await self._ready.wait()
        return self.applied_version

    def active_domain(self, name: str) -> bool:
        return self._live() and any(
            conn.target and conn.target.kind == "domain" and conn.target.host == name
            for conn in self._connections.values()
        )

    def withdraw_domain(self, name: str, reason: str) -> None:
        for task, conn in self._connections.items():
            if conn.target and conn.target.kind == "domain" and conn.target.host == name:
                conn.abort(task, reason)

    def restrict_domain(self, name: str, addresses: frozenset[str]) -> None:
        for task, conn in self._connections.items():
            if (conn.target and conn.target.kind == "domain" and conn.target.host == name
                    and not conn.candidates <= addresses):
                conn.abort(task, "dns_changed")

    async def rotate(self, name: str, addresses: frozenset[str], install: Callable) -> bool:
        """Publish DNS changes without issuing a policy acknowledgment or extending a lease."""
        async with self._refresh_lock:
            if not self._live():
                return False
            targets = {key: addresses if key.kind == "domain" and key.host == name else value
                       for key, value in self._targets.items()}
            generation = self._generation
            self._ready.clear()
            try:
                await self._withdraw(targets, "dns_changed")
                if generation != self._generation or not self._live():
                    return False
                await install(self._applied)
                if generation != self._generation or not self._live():
                    return False
                self._configuration += 1
                self._targets = targets
                return True
            except BaseException:
                self.revoke("dns_install_failed")
                raise
            finally:
                self._ready.set()

    async def _withdraw(self, targets: Targets, reason: str = "policy_changed") -> None:
        closing = []
        for task, conn in self._connections.items():
            if not conn.remains_allowed(targets):
                conn.abort(task, reason)
                closing.append(task)
        if closing:
            await asyncio.gather(*closing, return_exceptions=True)

    async def reconcile(
        self,
        read_authority: Callable[[], Awaitable[SandboxAllowlist]],
        apply_proxy: Callable[[SandboxAllowlist], Awaitable[None]],
        *,
        compile_targets: Callable[[SandboxAllowlist], Awaitable[Targets]] | None = None,
        is_proxy_current: Callable[[], bool] | None = None,
        revalidate: Callable[[SandboxAllowlist], Awaitable[Targets]] | None = None,
        acknowledge: Callable[[int, float], Awaitable[None]] | None = None,
    ) -> int | None:
        """Fence old traffic before applying changed rules; only a fresh read can renew access."""
        async with self._refresh_lock:
            if self._closed:
                return None
            deadline = monotonic() + self._lease_seconds
            generation = self._generation

            def stale() -> bool:
                return (self._closed or generation != self._generation or monotonic() >= deadline
                        or (self._applied is not None and not self._live()))

            phase = "authority"
            try:
                # A conflict cannot extend the original forwarding lease.
                limit = min(deadline, self._deadline) if self._applied is not None else deadline
                async with asyncio.timeout(max(0, limit - monotonic())):
                    while True:
                        phase = "authority"
                        desired = await read_authority()
                        if stale():
                            self.revoke("lease_expired")
                            return None
                        if desired.version < self._revision_floor or (
                            desired.version == self._revision_floor and self._observed is not None
                            and desired != self._observed
                        ):
                            self.revoke("stale_revision")
                            return None
                        self._revision_floor = desired.version
                        self._observed = desired.model_copy(deep=True)
                        revision_changed = self._applied != desired or not self._live()
                        keys = {Target(rule.type, rule.address, rule.port) for rule in desired.rules}
                        if revision_changed:
                            # Removed keys are already known. Do not wait for DNS of
                            # unrelated destinations to block those connections.
                            self._ready.clear()
                            await self._withdraw({k: v for k, v in self._targets.items() if k in keys})
                        phase = "compile"
                        if compile_targets is not None:
                            targets = await compile_targets(desired)
                        else:
                            targets = {k: frozenset([k.host]) for k in keys if k.kind == "ip"}
                        if stale():
                            self.revoke("lease_expired")
                            return None
                        changed = (revision_changed or targets != self._targets or
                                   (is_proxy_current is not None and not is_proxy_current()))
                        if changed:
                            self._ready.clear()
                            phase = "install"
                            await self._withdraw(targets)
                            await apply_proxy(desired)
                            if (revision_changed and not stale() and self.dns is not None and revalidate is not None
                                    and not self.dns.installation_current()):
                                targets = await revalidate(desired)
                                if stale():
                                    self.revoke("lease_expired")
                                    return None
                                await self._withdraw(targets, "dns_changed")
                                await apply_proxy(desired)
                                if not self.dns.installation_current():
                                    raise TimeoutError("Proxy installation outlived DNS evidence")
                            self._configuration += 1
                            self._targets = targets
                        if stale():
                            self.revoke("lease_expired")
                            return None
                        if acknowledge is not None:
                            phase = "acknowledge"
                            try:
                                # A renewal cannot certify beyond the previous lease until
                                # this round has actually returned to the local gate.
                                await acknowledge(desired.version, limit)
                            except PolicySuperseded as conflict:
                                if conflict.version <= desired.version:
                                    raise
                                self._ready.clear()
                                self._revision_floor = conflict.version
                                self._observed = None
                                if stale():
                                    self.revoke("lease_expired")
                                    return None
                                event("policy", desired.version, details="state=superseded")
                                continue
                        break
            except asyncio.CancelledError:
                self.revoke("cancelled")
                raise
            except Exception as exc:  # noqa: BLE001 - errors from either authority or proxy must close the gate
                self.revoke(f"{phase}_failed")
                logger.warning("Sandbox proxy policy refresh failed phase=%s error=%s", phase, type(exc).__name__)
                return None
            if stale():
                self.revoke("lease_expired")
                return None
            if self._expiry is not None:
                self._expiry.cancel()
            if changed:
                event("policy", desired.version, details="state=active")
            self._applied = desired.model_copy(deep=True)
            self._deadline = deadline
            self._ready.set()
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
        for task, conn in self._connections.items():
            if conn.source == source:
                conn.abort(task, "source_detached")
                closing.append(task)
        if closing:
            await asyncio.gather(*closing, return_exceptions=True)
        if listener is not None:
            await listener.wait_closed()

    def revoke(self, reason: str = "shutdown") -> None:
        """Close current relay streams and prevent any new forwarding."""
        previous = self._applied
        self._generation += 1
        if self.dns is not None:
            self.dns.clear()
        self._targets = {}
        self._ready.set()
        self._applied = None
        self._deadline = 0.0
        if self._expiry is not None:
            self._expiry.cancel()
            self._expiry = None
        if previous is not None:
            event("policy", previous.version, details=f"state=closed reason={reason}")
        for task, conn in self._connections.items():
            conn.abort(task, reason)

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
        elif not self._live():
            reason = "no_lease"
        elif len(self._connections) >= self._connection_limit:
            reason = "connection_limit"
        else:
            reason = None
        if reason is not None:
            writer.transport.abort()
            event("admission", version, peer=address, details=f"decision=deny reason={reason}")
            return
        conn = _Connection(source, writer)
        task = asyncio.create_task(self._relay(conn, self._generation, reader, verify))
        self._connections[task] = conn
        # Done callbacks also run when a task is revoked before its coroutine starts.
        task.add_done_callback(lambda completed: self._connection_done(completed, writer))

    def _connection_done(self, task: asyncio.Task, writer: asyncio.StreamWriter) -> None:
        self._connections.pop(task, None)
        writer.close()
        if not task.cancelled() and task.exception() is not None:
            logger.debug("Sandbox proxy connection closed: %s", type(task.exception()).__name__)

    async def _relay(self, conn: _Connection, generation: int, reader, verify) -> None:
        def valid() -> bool:
            return (not conn.revoked and self._live() and generation == self._generation
                    and conn.source in self._sources)

        phase = "source_verification"
        try:
            if verify is not None:
                async with asyncio.timeout(2):
                    await verify()
            relay = HttpRelay(reader, conn.client, valid)
            phase = "request"
            while valid() and (message := await relay.request()) is not None:
                target, request = message
                deadline = monotonic() + _ADMISSION_SECONDS
                while True:
                    try:
                        async with asyncio.timeout(max(0, deadline - monotonic())):
                            version = await self.wait_ready()
                    except TimeoutError:
                        if valid():
                            await relay.unavailable()
                        return
                    if version is None or not valid():
                        return
                    candidates = self._targets.get(target)
                    if not candidates:
                        self.audit.denied(conn.source, version, request.method, target.host, target.port)
                        await relay.deny()
                        break
                    if monotonic() >= deadline:
                        await relay.unavailable()
                        return
                    permit = None
                    if target.kind == "domain":
                        if self.dns is None:
                            raise ConnectionAbortedError
                        try:
                            async with asyncio.timeout(max(0, deadline - monotonic())):
                                permit = await self.dns.permit(target.host)
                        except TimeoutError:
                            permit = None
                        if not valid():
                            return
                        if self.applied_version != version:
                            continue
                        if permit is None or monotonic() >= deadline:
                            self.audit.unavailable(conn.source, version, request.method, target.host, target.port)
                            await relay.unavailable()
                            return
                        candidates = self._targets.get(target)
                        if not candidates or not self.dns.current(target.host, permit):
                            continue
                    # A reload may race the loopback connect. Never send a request
                    # on a stale socket, and never retry after any bytes were sent.
                    phase = "proxy_connect"
                    snapshot = self._targets
                    async with asyncio.timeout(min(2, max(0, deadline - monotonic()))):
                        remote, upstream = await asyncio.open_connection("127.0.0.1", self._proxy_port)

                    def can_submit(version=version, snapshot=snapshot, permit=permit, target=target,
                                   deadline=deadline) -> bool:
                        return (valid() and self.applied_version == version and self._targets is snapshot
                                and (permit is None or (monotonic() < deadline
                                     and self.dns.current(target.host, permit))))

                    if not can_submit():
                        upstream.transport.abort()
                        continue
                    phase = "exchange"
                    port = upstream.get_extra_info("sockname")[1]
                    audit = self.audit.register(port, conn.source, version)
                    audit.set_target(request.method, target.host, target.port)
                    conn.target, conn.candidates = target, candidates
                    conn.upstream, conn.audit = upstream, audit
                    conn.established = False
                    try:
                        audit.configuration = self._configuration
                        audit.evidence = "single_candidate" if len(candidates) == 1 else "unknown"
                        if permit is not None:
                            audit.dns_serial = permit.serial
                            audit.remaining = permit.remaining_ms()
                            audit.resolution = "static" if permit.static else "one_shot" if permit.single else "ttl"
                        await relay.exchange(request, remote, upstream, audit, conn.connected, can_submit)
                    except AdmissionExpired:
                        continue
                    except (OSError, ValueError, h11.ProtocolError, ExceptionGroup) as exc:
                        _exchange_failed(audit, exc)
                        return
                    finally:
                        upstream.transport.abort()
                        conn.upstream = conn.audit = conn.target = None
                        asyncio.get_running_loop().call_later(1, self.audit.release, port, audit)
                    break
                if not relay.reusable():
                    return
                phase = "request"
        except ClientDisconnected:
            # The client left before submitting a request or between transactions.
            return
        except (OSError, ValueError, h11.ProtocolError, ExceptionGroup) as exc:
            event("admission", self.applied_version, peer=conn.source.sandbox_ip,
                  details=f"decision=deny reason={phase}_failed error={type(exc).__name__}")
