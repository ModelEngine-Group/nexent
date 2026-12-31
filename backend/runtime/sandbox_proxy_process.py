# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Manage the loopback-only proxy process used by a Runtime proxy gate."""

import asyncio
import ipaddress
import os
import signal
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from secrets import token_hex
from tempfile import TemporaryDirectory
from types import MappingProxyType

from contracts.system.configuration import SandboxAllowlist
from infrastructure.system_configuration.database import configuration_database
from infrastructure.system_configuration.repository import SystemConfigurationRepository
from infrastructure.system_configuration.sandbox_proxy_status import acknowledge_proxy_policy
from runtime.sandbox_proxy import SandboxProxyGate, Targets
from runtime.sandbox_proxy_audit import LOG_FORMAT
from runtime.sandbox_proxy_dns import DomainPins, Snapshot
from runtime.sandbox_proxy_http import Target

_IP = ipaddress.IPv4Address | ipaddress.IPv6Address
_NETWORK = ipaddress.IPv4Network | ipaddress.IPv6Network


def _normalize_ip(raw: str) -> _IP:
    address = ipaddress.ip_address(raw)
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        return address.ipv4_mapped
    return address


def _allowed_ip(address: _IP, platform_networks: tuple[_NETWORK, ...]) -> bool:
    if isinstance(address, ipaddress.IPv6Address) and (address.sixtofour or address.teredo or address.scope_id):
        return False
    return not (
        address.is_loopback or address.is_link_local or address.is_multicast or address.is_unspecified
        or address.is_reserved or any(address in network for network in platform_networks)
    )


@dataclass(frozen=True)
class CompiledPolicy:
    config: str
    hosts: str
    targets: Targets
    # Receipt metadata alone must not trigger a Squid reload.
    literals_complete: bool = field(default=True, compare=False)


async def render_squid_policy(
    desired: SandboxAllowlist,
    *,
    port: int,
    hosts_path: Path,
    resolved: dict[str, frozenset[str]],
    platform_networks: tuple[_NETWORK, ...],
) -> CompiledPolicy:
    """Require a permitted destination and pin the addresses used by the proxy."""
    lines = [
        f"http_port 127.0.0.1:{port}", "workers 1", "max_filedescriptors 1024",
        "visible_hostname nexent-sandbox-proxy",
        "pid_filename none", "shutdown_lifetime 0 seconds", "cache deny all",
        "server_persistent_connections off",
        LOG_FORMAT, "access_log stdio:/dev/stdout nexent",
        "cache_log /dev/null", "forwarded_for delete", "client_db off", "host_verify_strict on",
        f"hosts_file {hosts_path}", "dns_nameservers 127.0.0.1", "http_access deny manager",
    ]
    targets: dict[Target, frozenset[str]] = {}
    pins: dict[str, tuple[_IP, ...]] = {}
    rules = sorted(desired.rules, key=lambda rule: (rule.type, rule.address, rule.port))
    literals_complete = True
    for rule in rules:
        if rule.type == "domain":
            if rule.address not in pins:
                pins[rule.address] = tuple(sorted({_normalize_ip(ip) for ip in resolved[rule.address]}, key=str))
            addresses = pins[rule.address]
        else:
            addresses = (_normalize_ip(rule.address),)
        if not addresses or any(not _allowed_ip(address, platform_networks) for address in addresses):
            if rule.type == "ip":
                # A deployment-specific exclusion denies only this literal. Never
                # weaken validation of a mixed DNS answer or mask compiler errors.
                literals_complete = False
                continue
            raise ValueError("An allowlisted destination resolves to an ineligible address")
        prefix = f"rule_{len(targets)}"
        targets[Target(rule.type, rule.address, rule.port)] = frozenset(map(str, addresses))
        lines.append(f"acl {prefix}_port port {rule.port}")
        lines.append(f"acl {prefix}_ip dst " + " ".join(map(str, addresses)))
        # The declared destination and connection address must both match.
        # dstdomain without a leading dot matches only the listed authority.
        lines.append(f"acl {prefix}_host dstdomain -n {rule.address}")
        lines.append(f"http_access allow {prefix}_port {prefix}_host {prefix}_ip")
    lines.append("http_access deny all")
    hosts = [f"{address} {host}" for host, addresses in pins.items() for address in addresses]
    return CompiledPolicy("\n".join(lines) + "\n", "\n".join(hosts) + "\n", MappingProxyType(targets),
                          literals_complete=literals_complete)


class SquidPolicyProcess:
    """Reload a single unprivileged process and verify the new listener policy."""

    def __init__(
        self, *, executable: Path, uid: int, gid: int, port: int, platform_networks: tuple[_NETWORK, ...],
    ) -> None:
        if not executable.is_absolute() or uid <= 0 or gid <= 0 or not 1 <= port <= 65535 or not platform_networks:
            raise ValueError("Squid requires a trusted binary, unprivileged identity and platform networks")
        self._executable = executable
        self._uid = uid
        self._gid = gid
        self._port = port
        self._platform_networks = platform_networks
        self.on_failure: Callable[[], None] | None = None
        self.record_access: Callable[[bytes], None] | None = None
        self._log_fd: int | None = None
        self._partial = b""
        self._directory = TemporaryDirectory(prefix="nexent-sandbox-proxy-")
        self._path = Path(self._directory.name)
        self._path.chmod(0o755)
        self._process: asyncio.subprocess.Process | None = None
        self._applied_files: CompiledPolicy | None = None
        self._hosts: Path | None = None
        self._probe: tuple[bytes, bytes, bytes] | None = None
        self._confirmed = asyncio.Event()

    def validate(self, addresses: frozenset[str]) -> None:
        if not addresses or any(not _allowed_ip(_normalize_ip(ip), self._platform_networks) for ip in addresses):
            raise ValueError("An allowlisted destination resolves to an ineligible address")

    async def compile(self, desired: SandboxAllowlist, resolved: dict[str, frozenset[str]]) -> CompiledPolicy:
        return await render_squid_policy(
            desired, resolved=resolved, port=self._port, hosts_path=self._path / "hosts",
            platform_networks=self._platform_networks,
        )

    def _read_access(self) -> None:
        if self._log_fd is None:
            return
        try:
            chunk = os.read(self._log_fd, 65536)
        except BlockingIOError:
            return
        except OSError:
            self._close_access()
            return
        if not chunk:
            self._close_access()
            return
        *records, self._partial = (self._partial + chunk).split(b"\n")
        for record in records:
            marker, _, line = record.partition(b" ")
            fields = line.split()
            if len(fields) != 8:
                continue
            client, method, host, port, outcome, status, _, _ = fields
            if (self._probe == (marker, client, host) and method == b"GET" and port == b"80"
                    and outcome.startswith(b"TCP_DENIED") and status == b"403"):
                self._confirmed.set()
            elif self.record_access is not None and not host.endswith(b".localhost"):
                self.record_access(line)
        if len(self._partial) > 4096:
            self._partial = b""

    def _close_access(self) -> None:
        if self._log_fd is not None:
            asyncio.get_running_loop().remove_reader(self._log_fd)
            os.close(self._log_fd)
            self._log_fd = None
            self._partial = b""
            if self._process is not None and self.on_failure is not None:
                self.on_failure()

    async def _start(self, config_path: Path) -> None:
        self._log_fd, write_fd = os.pipe()
        try:
            # Squid reopens /dev/stdout under its unprivileged identity.
            os.fchown(write_fd, self._uid, self._gid)
            os.set_blocking(self._log_fd, False)
            asyncio.get_running_loop().add_reader(self._log_fd, self._read_access)
            self._process = await asyncio.create_subprocess_exec(
                "/usr/bin/setpriv", "--no-new-privs", "/usr/bin/prlimit", "--nofile=1024:1024", "--",
                str(self._executable), "-N", "-f", str(config_path),
                stdin=asyncio.subprocess.DEVNULL, stdout=write_fd, stderr=asyncio.subprocess.DEVNULL,
                user=self._uid, group=self._gid, extra_groups=(), close_fds=True,
                start_new_session=True, cwd="/", env={"PATH": "/usr/bin:/bin"},
            )
        finally:
            os.close(write_fd)

    async def _confirm(self, marker: str) -> None:
        # A listening port alone can still belong to the previous generation.
        # This reserved host is never an eligible allowlist entry.
        host = f"{marker}.localhost".encode("ascii")
        request = b"GET http://" + host + b"/ HTTP/1.1\r\nHost: " + host + b"\r\nConnection: close\r\n\r\n"
        async with asyncio.timeout(3):
            while self._process.returncode is None and self._log_fd is not None:
                writer = None
                try:
                    async with asyncio.timeout(0.25):
                        reader, writer = await asyncio.open_connection("127.0.0.1", self._port)
                        port = str(writer.get_extra_info("sockname")[1]).encode("ascii")
                        self._confirmed.clear()
                        self._probe = (marker.encode("ascii"), port, host)
                        writer.write(request)
                        await writer.drain()
                        status = (await reader.readline()).split()
                        if len(status) >= 2 and status[1] == b"403":
                            await self._confirmed.wait()
                            if self._process.returncode is None and self._log_fd is not None:
                                return
                except (ConnectionError, TimeoutError):
                    pass
                finally:
                    self._probe = None
                    if writer is not None:
                        writer.close()
                await asyncio.sleep(0.03)
        raise RuntimeError("Squid did not confirm its restricted policy")

    async def apply(self, files: CompiledPolicy) -> None:
        if self.has_policy(files):
            return
        marker = "g" + token_hex(12)
        config_path = self._path / "squid.conf"
        hosts = self._path / f"hosts.{marker}"
        config = files.config.replace(f"hosts_file {self._path / 'hosts'}\n", f"hosts_file {hosts}\n")
        config = config.replace(LOG_FORMAT, LOG_FORMAT.replace("nexent ", f"nexent {marker} "))
        try:
            hosts.write_text(files.hosts, encoding="ascii")
            temporary = self._path / "squid.new"
            temporary.write_text(config, encoding="ascii")
            temporary.replace(config_path)
            if self._process is None:
                await self._start(config_path)
            else:
                self._process.send_signal(signal.SIGHUP)
            await self._confirm(marker)
            if self._hosts is not None:
                self._hosts.unlink(missing_ok=True)
            self._hosts = hosts
            self._applied_files = files
        except BaseException:
            await self.stop()
            hosts.unlink(missing_ok=True)
            raise

    async def stop(self) -> None:
        self._applied_files = None
        process = self._process
        if process is not None:
            if process.returncode is None:
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
            await process.wait()
            self._process = None
        self._close_access()
        if self._hosts is not None:
            self._hosts.unlink(missing_ok=True)
            self._hosts = None

    async def close(self) -> None:
        await self.stop()
        self._directory.cleanup()

    def has_policy(self, files: CompiledPolicy | None) -> bool:
        return (self._process is not None and self._process.returncode is None
                and self._log_fd is not None and self._applied_files == files)


class SandboxProxyRuntime:
    """Refresh proxy rules from the authoritative store on the managed Runtime I/O lane."""

    def __init__(self, gate: SandboxProxyGate, proxy: SquidPolicyProcess) -> None:
        self.gate = gate
        self._proxy = proxy
        self._proxy.record_access = gate.audit.record
        self._proxy.on_failure = lambda: gate.revoke("proxy_unavailable")
        self._repository = SystemConfigurationRepository()
        self._lock = asyncio.Lock()
        self._dns = DomainPins(publish=self._publish, active=gate.active_domain, withdraw=gate.withdraw_domain,
                               validate=proxy.validate, restrict=gate.restrict_domain)
        gate.dns = self._dns

    async def _publish(self, name: str, entry, result: Snapshot) -> bool:
        # Resolution runs outside the publisher lock. A superseded owner
        # cannot install a late reply, even after deletion and re-addition.
        async with self._lock:
            if not self._dns.owns(name, entry) or self.gate.applied_version is None:
                return False
            pins = self._dns.pins()
            if pins[name] == result.addresses:
                return True
            pins[name] = result.addresses

            async def install(desired):
                files = await self._proxy.compile(self._dns.effective(desired), pins)
                await self._proxy.apply(files)

            return await self.gate.rotate(name, result.addresses, install)

    def read_policy(self) -> SandboxAllowlist:
        with configuration_database.session() as session:
            return self._repository.load_sandbox_allowlist(session, read_only=True)

    async def refresh(
        self, run_configuration_io: Callable[[Callable], Awaitable], *, owner_id: str | None = None,
    ) -> int | None:
        compiled = None

        async def read():
            return await run_configuration_io(self.read_policy)

        async def compile_targets(desired):
            nonlocal compiled
            pins = await self._dns.prepare(desired, run_configuration_io)
            compiled = await self._proxy.compile(self._dns.effective(desired), pins)
            return compiled.targets

        async def revalidate(desired):
            nonlocal compiled
            await self._dns.revalidate_installation()
            compiled = await self._proxy.compile(self._dns.effective(desired), self._dns.pins())
            return compiled.targets

        async def apply(_desired):
            if compiled is None:
                raise RuntimeError("No compiled proxy policy is available")
            await self._proxy.apply(compiled)

        async def acknowledge(version, deadline):
            complete = self._dns.complete and compiled is not None and compiled.literals_complete

            def write_receipt():
                acknowledge_proxy_policy(owner_id, version, deadline=deadline, complete=complete)

            await run_configuration_io(write_receipt)

        async with self._lock:
            version = await self.gate.reconcile(
                read, apply, compile_targets=compile_targets, revalidate=revalidate,
                is_proxy_current=lambda: self._proxy.has_policy(compiled),
                acknowledge=acknowledge if owner_id is not None else None,
            )
            if version is None:
                self._dns.clear()
                await self._proxy.stop()
            return version

    async def close(self) -> None:
        async with self._lock:
            try:
                await self.gate.close()
                await self._dns.close()
            finally:
                await self._proxy.close()
