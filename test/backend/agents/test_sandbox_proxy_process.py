# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Squid process boundaries, generation confirmation and fail-closed reloads."""

import asyncio
import ipaddress
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from contracts.system.configuration import SandboxAllowlist, SandboxAllowlistRule
from runtime import sandbox_proxy_process as process


@pytest.fixture
async def squid(mocker, tmp_path):
    proxy = process.SquidPolicyProcess(
        executable=tmp_path / "squid", uid=42, gid=43, port=19092,
        platform_networks=(ipaddress.ip_network("10.0.0.0/8"),),
    )
    io = mocker.patch.object(process, "os")
    io.pipe.return_value = (801, 802)
    signals = mocker.patch.object(process, "signal", SIGHUP=1, SIGKILL=9)
    loop = asyncio.get_running_loop()
    mocker.patch.object(loop, "add_reader")
    mocker.patch.object(loop, "remove_reader")
    child = mocker.Mock(pid=707, returncode=None, wait=AsyncMock())
    spawn = mocker.patch.object(asyncio, "create_subprocess_exec", return_value=child)
    try:
        yield SimpleNamespace(proxy=proxy, io=io, child=child, spawn=spawn, signals=signals)
    finally:
        await proxy.close()


async def test_process_reloads_only_changed_pins_after_generation_confirmation(squid, mocker):
    proxy = squid.proxy
    desired = SandboxAllowlist(rules=[SandboxAllowlistRule(type="domain", address="api.example", port=443)])
    first = await proxy.compile(desired, {"api.example": frozenset({"192.0.2.1"})})
    next_policy = await proxy.compile(desired, {"api.example": frozenset({"192.0.2.2"})})
    mocker.patch.object(process, "token_hex", side_effect=["first", "second"])
    writer = mocker.Mock(drain=AsyncMock())
    writer.get_extra_info.return_value = ("127.0.0.1", 45000)
    reader = mocker.Mock()
    previous = proxy._path / "hosts.gfirst"

    async def answer():
        expected = "gfirst" if not squid.child.send_signal.called else "gsecond"
        if expected == "gsecond":
            assert previous.is_file()
            assert not proxy.has_policy(next_policy)
        config = (proxy._path / "squid.conf").read_text(encoding="ascii")
        assert f"hosts_file {proxy._path / ('hosts.' + expected)}\n" in config
        assert f"logformat nexent {expected} " in config
        assert writer.write.call_args.args[0].startswith(f"GET http://{expected}.localhost/ ".encode())
        squid.io.read.return_value = f"{expected} 45000 GET {expected}.localhost 80 TCP_DENIED 403 1 -\n".encode()
        proxy._read_access()
        return b"HTTP/1.1 403 Forbidden\r\n"

    reader.readline = AsyncMock(side_effect=answer)
    connect = mocker.patch.object(asyncio, "open_connection", return_value=(reader, writer))
    await proxy.apply(first)
    assert proxy.has_policy(first)
    assert previous.read_text(encoding="ascii") == "192.0.2.1 api.example\n"
    args, options = squid.spawn.call_args
    assert "--no-new-privs" in args
    assert (options["user"], options["group"], options["extra_groups"]) == (42, 43, ())
    assert options["start_new_session"] and options["close_fds"]
    assert options["stdout"] == 802
    squid.io.fchown.assert_called_once_with(802, 42, 43)
    squid.io.close.assert_called_once_with(802)
    await proxy.apply(first)
    connect.assert_awaited_once_with("127.0.0.1", 19092)
    squid.child.send_signal.assert_not_called()

    await proxy.apply(next_policy)
    squid.spawn.assert_awaited_once()
    squid.child.send_signal.assert_called_once_with(squid.signals.SIGHUP)
    assert not previous.exists()
    current = proxy._path / "hosts.gsecond"
    assert current.read_text(encoding="ascii") == "192.0.2.2 api.example\n"
    assert proxy.has_policy(next_policy) and not proxy.has_policy(first)
    assert writer.close.call_count == 2
    await proxy.stop()
    assert not current.exists() and not proxy.has_policy(next_policy)
    squid.child.wait.assert_awaited_once()
    squid.io.killpg.assert_called_once_with(707, squid.signals.SIGKILL)
    squid.io.close.assert_called_with(801)


@pytest.mark.parametrize("failure", ["refused", "unexpected_status", "exited_after_denial"])
async def test_unconfirmed_generation_cannot_remain_active(squid, mocker, failure):
    proxy = squid.proxy
    files = await proxy.compile(SandboxAllowlist(), {})
    writer = mocker.Mock(drain=AsyncMock())
    writer.get_extra_info.return_value = ("127.0.0.1", 45000)
    reader = mocker.Mock()

    async def reply():
        if failure == "exited_after_denial":
            squid.child.returncode = 1
            proxy._confirmed.set()
            return b"HTTP/1.1 403 Forbidden\r\n"
        return b"HTTP/1.1 200 OK\r\n"

    async def exit_child(_):
        squid.child.returncode = 1

    reader.readline = AsyncMock(side_effect=reply)
    mocker.patch.object(asyncio, "sleep", side_effect=exit_child)
    connect = mocker.patch.object(asyncio, "open_connection", return_value=(reader, writer))
    if failure == "refused":
        connect.side_effect = ConnectionRefusedError()
    with pytest.raises(RuntimeError, match="did not confirm"):
        await proxy.apply(files)
    assert not proxy.has_policy(files)
    assert not list(proxy._path.glob("hosts.*"))
    squid.child.wait.assert_awaited_once()
    if failure != "refused":
        writer.close.assert_called_once()


async def test_access_log_distinguishes_temporary_backpressure_from_broken_pipe(squid, mocker):
    proxy = squid.proxy
    await proxy._start(proxy._path / "squid.conf")
    proxy.on_failure = mocker.Mock()
    proxy.record_access = mocker.Mock()
    line = b"45001 CONNECT api.example 443 TCP_TUNNEL 200 1 -"
    squid.io.read.side_effect = [
        BlockingIOError(), b"malformed\n" + b"x" * 4097, b"g1 " + line + b"\n", OSError(),
    ]
    for _ in range(3):
        proxy._read_access()
    proxy.record_access.assert_called_once_with(line)
    proxy.on_failure.assert_not_called()
    proxy._read_access()
    proxy._read_access()
    proxy.on_failure.assert_called_once_with()
    assert squid.io.read.call_count == 4


@pytest.mark.parametrize("address", ["2002:c000:0201::1", "2001:0000::1", "fe80::2%eth0", "::ffff:10.0.0.2"])
async def test_transition_scoped_or_protected_address_invalidates_the_whole_answer(squid, address):
    with pytest.raises(ValueError, match="ineligible"):
        squid.proxy.validate(frozenset({"192.0.2.1", address}))


def test_squid_requires_unprivileged_identity_and_protected_networks(tmp_path):
    with pytest.raises(ValueError, match="unprivileged"):
        process.SquidPolicyProcess(executable=tmp_path / "squid", uid=0, gid=0, port=19092,
                                   platform_networks=(ipaddress.ip_network("10.0.0.0/8"),))
