# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Manage the loopback-only proxy process used by a Runtime proxy gate."""

import asyncio
import ipaddress
import os
import signal
import socket
from collections.abc import Awaitable, Callable
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory

from contracts.configuration import SandboxAllowlist
from runtime.sandbox_proxy import SandboxProxyGate
from runtime.sandbox_proxy_audit import LOG_FORMAT

from infrastructure.system_configuration.database import configuration_database
from infrastructure.system_configuration.repository import SystemConfigurationRepository
from infrastructure.system_configuration.sandbox_proxy_status import acknowledge_proxy_policy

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


async def render_squid_policy(
    desired: SandboxAllowlist,
    *,
    port: int,
    hosts_path: Path,
    platform_networks: tuple[_NETWORK, ...],
) -> tuple[str, str]:
    """Require a permitted destination and pin the addresses used by the proxy."""
    lines = [
        f"http_port 127.0.0.1:{port}", "workers 1", "max_filedescriptors 1024",
        "visible_hostname nexent-sandbox-proxy",
        "pid_filename none", "shutdown_lifetime 0 seconds", "cache deny all",
        LOG_FORMAT, "access_log stdio:/dev/stdout nexent",
        "cache_log /dev/null", "forwarded_for delete", "client_db off", "host_verify_strict on",
        f"hosts_file {hosts_path}", "dns_nameservers 127.0.0.1", "http_access deny manager",
    ]
    loop = asyncio.get_running_loop()
    pins: dict[str, tuple[_IP, ...]] = {}
    for index, rule in enumerate(desired.rules):
        if rule.type == "domain":
            if rule.address not in pins:
                result = await loop.getaddrinfo(rule.address + ".", rule.port, type=socket.SOCK_STREAM)
                pins[rule.address] = tuple(sorted({_normalize_ip(item[4][0]) for item in result}, key=str))
            addresses = pins[rule.address]
        else:
            addresses = (_normalize_ip(rule.address),)
        if not addresses or any(not _allowed_ip(address, platform_networks) for address in addresses):
            raise ValueError("An allowlisted destination resolves to an ineligible address")
        prefix = f"rule_{index}"
        lines.append(f"acl {prefix}_port port {rule.port}")
        lines.append(f"acl {prefix}_ip dst " + " ".join(map(str, addresses)))
        # The declared destination and connection address must both match.
        # dstdomain without a leading dot matches only the listed authority.
        lines.append(f"acl {prefix}_host dstdomain -n {rule.address}")
        lines.append(f"http_access allow {prefix}_port {prefix}_host {prefix}_ip")
    lines.append("http_access deny all")
    hosts = [f"{address} {host}" for host, addresses in pins.items() for address in addresses]
    return "\n".join(lines) + "\n", "\n".join(hosts) + "\n"


class SquidPolicyProcess:
    """Apply one proxy generation at a time, closing the previous process first."""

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
        self.record_access: Callable[[bytes], None] | None = None
        self._log_fd: int | None = None
        self._partial = b""
        self._directory = TemporaryDirectory(prefix="nexent-sandbox-proxy-")
        self._path = Path(self._directory.name)
        self._path.chmod(0o755)
        self._process: asyncio.subprocess.Process | None = None
        self._applied_files: tuple[str, str] | None = None

    async def compile(self, desired: SandboxAllowlist) -> tuple[str, str]:
        return await render_squid_policy(
            desired, port=self._port, hosts_path=self._path / "hosts", platform_networks=self._platform_networks,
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
        if self.record_access is not None:
            for record in records:
                self.record_access(record)
        if len(self._partial) > 4096:
            self._partial = b""

    def _close_access(self) -> None:
        if self._log_fd is not None:
            asyncio.get_running_loop().remove_reader(self._log_fd)
            os.close(self._log_fd)
            self._log_fd = None
            self._partial = b""

    async def apply(self, files: tuple[str, str]) -> None:
        await self.stop()
        config, hosts = files
        config_path = self._path / "squid.conf"
        (self._path / "hosts").write_text(hosts, encoding="ascii")
        config_path.write_text(config, encoding="ascii")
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
            async with asyncio.timeout(3):
                while self._process.returncode is None:
                    try:
                        _, writer = await asyncio.open_connection("127.0.0.1", self._port)
                    except ConnectionError:
                        await asyncio.sleep(0.05)
                        continue
                    writer.close()
                    await writer.wait_closed()
                    if self._process.returncode is None and self._log_fd is not None:
                        self._applied_files = files
                        return
            raise RuntimeError("Squid exited before its restricted listener was ready")
        except BaseException:
            await self.stop()
            raise
        finally:
            os.close(write_fd)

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

    async def close(self) -> None:
        await self.stop()
        self._directory.cleanup()

    def has_policy(self, files: tuple[str, str] | None) -> bool:
        return (self._process is not None and self._process.returncode is None
                and self._log_fd is not None and self._applied_files == files)


class SandboxProxyRuntime:
    """Refresh proxy rules from the authoritative store on the managed Runtime I/O lane."""

    def __init__(self, gate: SandboxProxyGate, proxy: SquidPolicyProcess) -> None:
        self.gate = gate
        self._proxy = proxy
        self._proxy.record_access = gate.audit.record
        self._repository = SystemConfigurationRepository()
        self._lock = asyncio.Lock()

    def read_policy(self) -> SandboxAllowlist:
        with configuration_database.session() as session:
            return self._repository.load_sandbox_allowlist(session, read_only=True)

    async def refresh(
        self, run_configuration_io: Callable[[Callable], Awaitable], *, owner_id: str | None = None,
    ) -> int | None:
        compiled = None

        async def read():
            nonlocal compiled
            desired = await run_configuration_io(self.read_policy)
            compiled = await self._proxy.compile(desired)
            return desired

        async def apply(_desired):
            if compiled is None:
                raise RuntimeError("No compiled proxy policy is available")
            await self._proxy.apply(compiled)

        async def acknowledge(version):
            await run_configuration_io(lambda: acknowledge_proxy_policy(owner_id, version))

        async with self._lock:
            version = await self.gate.reconcile(
                read, apply, is_proxy_current=lambda: self._proxy.has_policy(compiled),
                acknowledge=acknowledge if owner_id is not None else None,
            )
            if version is None:
                await self._proxy.stop()
            return version

    async def close(self) -> None:
        async with self._lock:
            try:
                await self.gate.close()
            finally:
                await self._proxy.close()
