# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Own the restricted proxy for a Runtime process and bridge trusted SDK attachment calls."""

import asyncio
import ipaddress
import logging
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import suppress
from pathlib import Path
from time import monotonic

from contracts.constants import environment
from runtime.sandbox.deployment import validate_restricted_deployment
from infrastructure.system_configuration.sandbox_proxy_status import PROXY_LEASE_SECONDS, retire_proxy_policy
from nexent.core.agents.sandbox_contracts import SANDBOX_PROXY_PORT, SandboxBackendUnavailableError
from runtime.execution.identity import PROCESS_EPOCH
from runtime.sandbox_proxy import ProxySource, SandboxProxyGate
from runtime.sandbox_proxy_process import SandboxProxyRuntime, SquidPolicyProcess

logger = logging.getLogger(__name__)
_SQUID_PORT = 19092
_current = None


class RuntimeSandboxProxy:
    def __init__(self, controller, run_io, run_source_io=None):
        self._controller = controller
        self._run_io = run_io
        self._run_source_io = run_source_io or run_io
        self._loop = asyncio.get_running_loop()
        self._task = self._loop.create_task(self._refresh(), name="sandbox-proxy-policy-refresh")

    async def _refresh(self):
        while True:
            started = monotonic()
            try:
                await self._controller.refresh(self._run_io, owner_id=PROCESS_EPOCH)
            except Exception as exc:  # noqa: BLE001 - forwarding must close even if process cleanup fails
                self._controller.gate.revoke("renewal_failed")
                logger.warning("Sandbox proxy policy renewal stopped forwarding: %s", type(exc).__name__)
            # Schedule from the read, just like the lease, not from completion.
            await asyncio.sleep(max(0, started + 2 - monotonic()))

    def _wait(self, operation):
        if not self._loop.is_running():
            operation.close()
            raise SandboxBackendUnavailableError("Runtime sandbox proxy is stopping")
        try:
            future = asyncio.run_coroutine_threadsafe(operation, self._loop)
        except RuntimeError as exc:
            operation.close()
            raise SandboxBackendUnavailableError("Runtime sandbox proxy is stopping") from exc
        try:
            return future.result(timeout=5)
        except (FutureTimeout, OSError, ValueError) as exc:
            future.cancel()
            raise SandboxBackendUnavailableError("Cannot verify the sandbox proxy attachment") from exc

    def attach(self, resource_uid: str, sandbox_ip: str, runtime_ip: str, *, verify=None):
        source = ProxySource(resource_uid, sandbox_ip, runtime_ip)
        gate = self._controller.gate

        async def bind():
            if await gate.wait_ready() is None:
                raise SandboxBackendUnavailableError("Restricted sandbox proxy has no current allowlist lease")

            async def verify_source():
                await self._run_source_io(verify)

            await gate.bind(source, SANDBOX_PROXY_PORT, verify=verify_source if verify is not None else None)

        self._wait(bind())
        return lambda: self._wait(gate.unbind(source))

    async def close(self):
        self._controller.gate.revoke()
        self._task.cancel()
        with suppress(asyncio.CancelledError):
            await self._task
        await self._controller.close()
        try:
            async with asyncio.timeout(2):
                await self._run_io(lambda: retire_proxy_policy(PROCESS_EPOCH))
        except Exception as exc:  # noqa: BLE001 - the database lease still expires automatically
            logger.warning("Cannot retire stopped sandbox proxy receipt: %s", type(exc).__name__)


def start_sandbox_proxy(run_io, *, run_source_io=None):
    global _current
    validate_restricted_deployment()
    if environment.NEXENT_SANDBOX_NETWORK_MODE != "restricted" or not environment.NEXENT_SANDBOX_RESTRICTED_VERIFIED:
        return None
    try:
        import pwd

        protected = tuple(ipaddress.ip_network(item.strip()) for item in
                          environment.NEXENT_SANDBOX_PROXY_PROTECTED_CIDRS.split(",") if item.strip())
        executable = Path("/usr/sbin/squid")
        account = pwd.getpwnam("proxy")
        if not executable.is_file() or not protected:
            raise ValueError("Restricted sandbox proxy requires Squid and protected deployment CIDRs")
        gate = SandboxProxyGate(proxy_port=_SQUID_PORT, lease_seconds=PROXY_LEASE_SECONDS)
        process = SquidPolicyProcess(executable=executable, uid=account.pw_uid, gid=account.pw_gid,
                                     port=_SQUID_PORT, platform_networks=protected)
    except (ImportError, KeyError, OSError, ValueError) as exc:
        logger.error("Restricted sandbox proxy cannot start: %s", type(exc).__name__)
        return None
    _current = RuntimeSandboxProxy(SandboxProxyRuntime(gate, process), run_io, run_source_io)
    return _current


def get_sandbox_proxy():
    return _current


async def stop_sandbox_proxy():
    global _current
    proxy, _current = _current, None
    if proxy is not None:
        await proxy.close()
