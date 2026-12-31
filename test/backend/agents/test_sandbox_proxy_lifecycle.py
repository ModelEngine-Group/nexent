# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Runtime lifecycle and SDK attachment checks across the event loop boundary."""

import asyncio
import ipaddress
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from runtime import sandbox_proxy_lifecycle as lifecycle


@pytest.fixture
def deployment(monkeypatch, mocker):
    monkeypatch.setattr(lifecycle, "_current", None)
    for name, value in {
        "NEXENT_SANDBOX_NETWORK_MODE": "restricted",
        "NEXENT_SANDBOX_ENABLED": True,
        "NEXENT_SANDBOX_PROVIDER": "docker",
        "NEXENT_SANDBOX_DEFAULT_LEVEL": "docker",
        "NEXENT_SANDBOX_RESTRICTED_VERIFIED": True,
        "NEXENT_SANDBOX_PROXY_PROTECTED_CIDRS": "10.0.0.0/8, fd00::/8",
    }.items():
        monkeypatch.setattr(lifecycle.environment, name, value)
    account = mocker.Mock(return_value=SimpleNamespace(pw_uid=42, pw_gid=43))
    monkeypatch.setitem(sys.modules, "pwd", SimpleNamespace(getpwnam=account))
    executable = mocker.patch.object(lifecycle, "Path").return_value
    executable.is_file.return_value = True
    process = mocker.patch.object(lifecycle, "SquidPolicyProcess")
    return account, executable, process


@pytest.mark.parametrize("missing", ["verification", "account", "cidrs", "binary", "invalid_cidr"])
def test_unverified_or_incomplete_deployment_never_publishes_proxy(deployment, monkeypatch, missing):
    account, executable, process = deployment
    if missing == "verification":
        monkeypatch.setattr(lifecycle.environment, "NEXENT_SANDBOX_RESTRICTED_VERIFIED", False)
    elif missing == "account":
        account.side_effect = KeyError("proxy")
    elif missing == "binary":
        executable.is_file.return_value = False
    else:
        monkeypatch.setattr(lifecycle.environment, "NEXENT_SANDBOX_PROXY_PROTECTED_CIDRS",
                            "" if missing == "cidrs" else "not-a-network")
    assert lifecycle.start_sandbox_proxy(AsyncMock()) is None
    assert lifecycle.get_sandbox_proxy() is None
    process.assert_not_called()


async def test_runtime_retires_its_receipt_and_removes_the_binding_on_shutdown(deployment, mocker):
    account, executable, process = deployment
    controller = mocker.patch.object(lifecycle, "SandboxProxyRuntime").return_value
    controller.refresh = AsyncMock()
    controller.close = AsyncMock()
    controller.gate.wait_ready = AsyncMock(return_value=7)
    controller.gate.bind = AsyncMock()
    controller.gate.unbind = AsyncMock()
    retire = mocker.patch.object(lifecycle, "retire_proxy_policy")

    async def run_io(operation):
        operation()

    proxy = lifecycle.start_sandbox_proxy(run_io)
    try:
        assert lifecycle.get_sandbox_proxy() is proxy
        account.assert_called_once_with("proxy")
        process.assert_called_once_with(
            executable=executable, uid=42, gid=43, port=19092,
            platform_networks=(ipaddress.ip_network("10.0.0.0/8"), ipaddress.ip_network("fd00::/8")),
        )
        source = lifecycle.ProxySource("pod", "10.1.0.2", "10.1.0.1")
        detach = await asyncio.to_thread(proxy.attach, "pod", source.sandbox_ip, source.runtime_ip)
        controller.gate.bind.assert_awaited_once_with(source, lifecycle.SANDBOX_PROXY_PORT, verify=None)
        await asyncio.to_thread(detach)
        controller.gate.unbind.assert_awaited_once_with(source)
        controller.gate.wait_ready.return_value = None
        with pytest.raises(lifecycle.SandboxBackendUnavailableError, match="no current allowlist lease"):
            await asyncio.to_thread(proxy.attach, "pod", source.sandbox_ip, source.runtime_ip)
        controller.gate.bind.assert_awaited_once()
    finally:
        await lifecycle.stop_sandbox_proxy()
    assert lifecycle.get_sandbox_proxy() is None
    await lifecycle.stop_sandbox_proxy()
    controller.close.assert_awaited_once_with()
    retire.assert_called_once_with(lifecycle.PROCESS_EPOCH)


async def test_refresh_failure_revokes_access_even_when_retirement_is_unavailable(mocker, caplog):
    revoked = asyncio.Event()
    controller = mocker.Mock(refresh=AsyncMock(side_effect=OSError("private endpoint")), close=AsyncMock())
    controller.gate.revoke.side_effect = lambda *args: revoked.set()
    proxy = lifecycle.RuntimeSandboxProxy(controller, AsyncMock(side_effect=OSError("private database")))
    try:
        await asyncio.wait_for(revoked.wait(), timeout=2)
        controller.gate.revoke.assert_called_once_with("renewal_failed")
    finally:
        await proxy.close()
    controller.close.assert_awaited_once()
    assert "Cannot retire" in caplog.text and "private" not in caplog.text


@pytest.mark.parametrize("failure", ["stopped", "stopping", "timeout", "verification"])
async def test_failed_attachment_closes_or_cancels_the_pending_operation(mocker, failure):
    controller = mocker.Mock(refresh=AsyncMock(), close=AsyncMock())
    proxy = lifecycle.RuntimeSandboxProxy(controller, AsyncMock())
    try:
        operation = mocker.Mock()
        if failure == "stopped":
            mocker.patch.object(proxy, "_loop", mocker.Mock(is_running=lambda: False))
        submit = mocker.patch.object(asyncio, "run_coroutine_threadsafe")
        if failure == "stopping":
            submit.side_effect = RuntimeError("loop closed")
        future = submit.return_value
        future.result.side_effect = TimeoutError() if failure == "timeout" else ValueError("invalid endpoint")
        with pytest.raises(lifecycle.SandboxBackendUnavailableError):
            proxy._wait(operation)
        if failure in ("stopped", "stopping"):
            operation.close.assert_called_once()
        else:
            future.result.assert_called_once_with(timeout=5)
            future.cancel.assert_called_once()
    finally:
        await proxy.close()
