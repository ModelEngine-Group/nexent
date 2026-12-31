# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Runtime-local DNS evidence. Only the Gate can submit a transaction to Squid."""

import asyncio
import ipaddress
import logging
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from itertools import count
from pathlib import Path
from time import monotonic

import dns.asyncresolver
import dns.exception
import dns.rdatatype

from contracts.system.configuration import SandboxAllowlist

logger = logging.getLogger(__name__)
RECHECK_SECONDS = 2.0


class InvalidAnswer(ValueError):
    """A single domain has no usable, authorized answer."""


@dataclass(frozen=True)
class Snapshot:
    addresses: frozenset[str]
    serial: int
    expires: float
    single: bool = False
    static: bool = False
    positive_deadline: float = float("inf")

    def usable(self) -> bool:
        if self.single:
            # A private zero-TTL result remains bounded by the request budget
            # and by any positive sibling chain in the same transaction.
            return monotonic() < min(self.expires + RECHECK_SECONDS, self.positive_deadline)
        return self.reusable()

    def remaining_ms(self) -> int:
        return -1 if self.static else max(0, int((self.expires - monotonic()) * 1000))

    def reusable(self) -> bool:
        return not self.single and monotonic() < self.expires


def read_sources() -> tuple[dict[str, set[str]], dns.asyncresolver.Resolver]:
    """Read deployment sources on the managed I/O lane, without public fallbacks."""
    hosts: dict[str, set[str]] = {}
    path = (Path(os.environ["SystemRoot"]) / "System32/drivers/etc/hosts"
            if os.name == "nt" else Path("/etc/hosts"))
    for line in path.read_bytes().decode("ascii", "replace").splitlines():
        fields = line.partition("#")[0].split()
        for name in fields[1:]:
            hosts.setdefault(name.lower().rstrip("."), set()).add(fields[0])
    return hosts, dns.asyncresolver.Resolver()


async def resolve(resolver: dns.asyncresolver.Resolver, host: str, serial: int,
                  validate: Callable[[frozenset[str]], None]) -> Snapshot:
    """Date each positive chain at receipt, before waiting for its sibling."""
    async def family(kind):
        answer = await resolver.resolve(host + ".", kind, search=False, raise_on_no_answer=False,
                                        lifetime=RECHECK_SECONDS)
        received = monotonic()
        if answer.rrset is None:
            if any(rr.rdtype == dns.rdatatype.NS for rr in answer.response.authority):
                raise InvalidAnswer("Incomplete DNS referral")
            return (), float("inf"), False
        ttl = answer.chaining_result.minimum_ttl
        records = set()
        for record in answer:
            address = ipaddress.ip_address(record.address)
            records.add(str(getattr(address, "ipv4_mapped", None) or address))
        # A prohibited answer is conclusive even when the sibling query stalls.
        try:
            validate(frozenset(records))
        except ValueError as exc:
            raise InvalidAnswer("Prohibited DNS answer") from exc
        return records, received + ttl, ttl == 0

    async with asyncio.TaskGroup() as group:
        queries = [group.create_task(family(kind)) for kind in ("A", "AAAA")]
    results = [query.result() for query in queries]
    addresses = frozenset(ip for records, _, _ in results for ip in records)
    if not addresses:
        raise InvalidAnswer("No positive DNS answers")
    # A zero-TTL family never overrides the other family's positive deadline.
    single = any(zero for _, _, zero in results)
    expires = min(end for _, end, _ in results)
    positive = min((end for _, end, zero in results if not zero), default=float("inf"))
    if monotonic() >= positive:
        raise InvalidAnswer("DNS answer expired during resolution")
    return Snapshot(addresses, serial, expires, single, positive_deadline=positive)


@dataclass
class _Domain:
    snapshot: Snapshot
    pending: asyncio.Task | None = None
    refresh: asyncio.TimerHandle | None = None
    cutoff: asyncio.TimerHandle | None = None
    blocked: bool = False

    def disarm(self) -> None:
        for timer in (self.refresh, self.cutoff):
            if timer is not None:
                timer.cancel()


class DomainPins:
    """One in-flight lookup per host. Timers only recheck domains with active traffic."""

    def __init__(self, *, publish: Callable[..., Awaitable[bool]], active: Callable[[str], bool],
                 withdraw: Callable[[str, str], None], validate: Callable[[frozenset[str]], None],
                 restrict: Callable[[str, frozenset[str]], None]) -> None:
        self._publish = publish
        self._active = active
        self._withdraw = withdraw
        self._restrict = restrict
        self._validate = validate
        self._serial = count(1)
        self._limit = asyncio.Semaphore(8)
        self._domains: dict[str, _Domain] = {}
        self._missing: set[str] = set()
        self._tasks: set[asyncio.Task] = set()
        self._version: int | None = None
        self._resolver: dns.asyncresolver.Resolver | None = None

    def pins(self) -> dict[str, frozenset[str]]:
        return {host: entry.snapshot.addresses for host, entry in self._domains.items()}

    async def _query(self, host: str) -> Snapshot:
        async with asyncio.timeout(RECHECK_SECONDS), self._limit:
            return await resolve(self._resolver, host, next(self._serial), self._validate)

    def installation_current(self) -> bool:
        return all(not entry.blocked and entry.snapshot.usable() for entry in self._domains.values())

    @property
    def complete(self) -> bool:
        return not self._missing and not any(entry.blocked for entry in self._domains.values())

    def effective(self, desired: SandboxAllowlist) -> SandboxAllowlist:
        """Filter only classified lookup failures. Preserve the authority for revision checks."""
        if not self._missing:
            return desired
        return desired.model_copy(update={"rules": [
            rule for rule in desired.rules if rule.type != "domain" or rule.address not in self._missing
        ]})

    async def _lookup_for_install(self, name: str) -> Snapshot | None:
        # A/AAAA errors can arrive in an ExceptionGroup. Unexpected errors and
        # cancellation must still fail the entire installation.
        try:
            return await self._query(name)
        except* (dns.exception.DNSException, InvalidAnswer, TimeoutError) as exc:
            if name not in self._missing:
                logger.warning("Sandbox DNS target withheld error=%s", type(exc.exceptions[0]).__name__)
        return None

    async def prepare(self, policy: SandboxAllowlist, run_io: Callable) -> dict[str, frozenset[str]]:
        """Recheck missing domains on the normal renewal cadence, even for the same revision."""
        names = {rule.address for rule in policy.rules if rule.type == "domain"}
        hosts = {}
        resolver_changed = False
        if names:
            hosts, resolver = await run_io(read_sources)
            if self._resolver is not None and self._resolver.nameservers != resolver.nameservers:
                resolver_changed = True
            self._resolver = resolver
        entries = {}
        lookups = {}
        async with asyncio.TaskGroup() as group:
            for name in names:
                old = self._domains.get(name)
                if name in hosts:
                    addresses = frozenset(hosts[name])
                    self._validate(addresses)
                    if old and old.snapshot.static and old.snapshot.addresses == addresses:
                        entries[name] = old
                    else:
                        entries[name] = _Domain(Snapshot(addresses, next(self._serial), float("inf"), static=True))
                elif (old and not old.blocked and not old.snapshot.static and not resolver_changed
                      and (policy.version == self._version or old.snapshot.reusable())):
                    entries[name] = old
                else:
                    lookups[name] = group.create_task(self._lookup_for_install(name))
        for name, task in lookups.items():
            if (snapshot := task.result()) is not None:
                entries[name] = _Domain(snapshot)
        for name, old in self._domains.items():
            if entries.get(name) is not old:
                old.disarm()
        self._domains = entries
        self._missing = names - entries.keys()
        self._version = policy.version
        for name in lookups.keys() & entries.keys():
            self._arm(name, entries[name])
        return self.pins()

    async def revalidate_installation(self) -> None:
        """One bounded retry before acknowledging a slow initial/revision install."""
        async with asyncio.TaskGroup() as group:
            pending = {name: group.create_task(self._lookup_for_install(name)) for name, entry in self._domains.items()
                       if entry.blocked or not entry.snapshot.usable()}
        for name, task in pending.items():
            old = self._domains[name]
            old.disarm()
            if (snapshot := task.result()) is None:
                del self._domains[name]
                self._missing.add(name)
                continue
            self._domains[name] = _Domain(snapshot)
            self._arm(name, self._domains[name])

    def _arm(self, name: str, entry: _Domain) -> None:
        entry.disarm()
        loop = asyncio.get_running_loop()
        snapshot = entry.snapshot
        delay = snapshot.expires - monotonic()
        if snapshot.single:
            # Recheck ongoing streams without polling a zero TTL in a tight loop.
            delay += RECHECK_SECONDS / 2
        entry.refresh = loop.call_later(max(0, delay), self._due, name, entry)
        entry.cutoff = loop.call_later(max(0, snapshot.expires + RECHECK_SECONDS - monotonic()),
                                       self._expire, name, entry, snapshot)

    def _expire(self, name: str, entry: _Domain, snapshot: Snapshot) -> None:
        if self.owns(name, entry) and entry.snapshot is snapshot:
            self._withdraw(name, "dns_recheck_expired")

    def _due(self, name: str, entry: _Domain) -> None:
        if self.owns(name, entry) and self._active(name):
            self._start(name, entry)

    def owns(self, name: str, entry: _Domain) -> bool:
        return self._domains.get(name) is entry

    def _start(self, name: str, entry: _Domain) -> asyncio.Task:
        if entry.pending is None or entry.pending.done():
            task = asyncio.create_task(self._renew(name, entry), name="sandbox-proxy-dns")
            entry.pending = task
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        return entry.pending

    async def _renew(self, name: str, entry: _Domain) -> Snapshot | None:
        try:
            result = await self._query(name)
            if not self.owns(name, entry):
                return None
            if monotonic() >= entry.snapshot.expires + RECHECK_SECONDS:
                self._expire(name, entry, entry.snapshot)
            # A database read or another host's reload can occupy the publisher.
            # Withdraw known losses immediately, even while waiting for that lock.
            if not entry.snapshot.addresses <= result.addresses:
                self._restrict(name, result.addresses)
            if not await self._publish(name, entry, result):
                return None
            if not self.owns(name, entry):
                return None
            if monotonic() >= entry.snapshot.expires + RECHECK_SECONDS:
                self._expire(name, entry, entry.snapshot)
            entry.snapshot = result
            entry.blocked = False
            self._arm(name, entry)
            return result
        except Exception as exc:  # noqa: BLE001 - a failed check closes only this domain
            if self.owns(name, entry):
                entry.blocked = True
                entry.disarm()
                self._withdraw(name, "dns_unavailable")
                logger.warning("Sandbox DNS refresh failed error=%s", type(exc).__name__)
            return None

    async def permit(self, name: str) -> Snapshot | None:
        entry = self._domains.get(name)
        while entry is not None and self.owns(name, entry):
            if not entry.blocked and entry.snapshot.reusable():
                return entry.snapshot
            owner = entry.pending is None or entry.pending.done()
            result = await asyncio.shield(self._start(name, entry))
            if result is None:
                return None
            # Only the caller that initiated this lookup may use a zero TTL.
            if owner or not result.single:
                return result
        return None

    def current(self, name: str, permit: Snapshot) -> bool:
        entry = self._domains.get(name)
        return bool(entry and not entry.blocked and entry.snapshot is permit and permit.usable())

    def clear(self) -> None:
        for entry in self._domains.values():
            entry.disarm()
        self._domains.clear()
        self._missing.clear()
        self._version = None
        for task in self._tasks:
            if task is not asyncio.current_task():
                task.cancel()

    async def close(self) -> None:
        self.clear()
        await asyncio.gather(*self._tasks, return_exceptions=True)
