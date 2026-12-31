# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Regression tests for live transactions during sandbox allowlist changes."""

import asyncio
import errno
import ipaddress
import logging
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import h11
import pytest

from contracts.system.configuration import SandboxAllowlist, SandboxAllowlistRule
from runtime.sandbox_proxy import ProxySource, SandboxProxyGate
from runtime.sandbox_proxy_http import Target, destination
from runtime.sandbox_proxy_process import SquidPolicyProcess, render_squid_policy

SOURCE = ProxySource("sandbox-a", "10.100.0.2", "10.100.0.3")
A, B = "192.168.44.10", "192.168.44.11"


def policy(version, *hosts):
    return SandboxAllowlist(version=version, rules=[
        SandboxAllowlistRule(type="ip" if host in (A, B) else "domain", address=host, port=443)
        for host in hosts
    ])


class Socket:
    def __init__(self, peer, port):
        self.reader = asyncio.StreamReader()
        self.writer = Mock()
        self.writer.get_extra_info.return_value = (peer, port)
        self.writer.drain = AsyncMock()
        self.writer.wait_closed = AsyncMock()
        self.payload = bytearray()
        self.writer.write.side_effect = self.payload.extend

    async def received(self, data):
        async with asyncio.timeout(1):
            while data not in self.payload:
                await asyncio.sleep(0)


@pytest.fixture
async def relay(mocker):
    gate = SandboxProxyGate(proxy_port=34567, lease_seconds=10)
    listener = Mock()
    listener.wait_closed = AsyncMock()
    gate._sources[SOURCE] = listener
    upstreams = []

    async def connect(*_):
        upstream = Socket("127.0.0.1", 45000 + len(upstreams))
        upstreams.append(upstream)
        return upstream.reader, upstream.writer

    mocker.patch("runtime.sandbox_proxy.asyncio.open_connection", new=connect)

    def accept():
        client = Socket(SOURCE.sandbox_ip, 50000)
        gate._accept(SOURCE, client.reader, client.writer)
        return client

    yield gate, accept, upstreams
    await gate.close()


async def tunnel(relay, host):
    _, accept, upstreams = relay
    before = len(upstreams)
    client = accept()
    client.reader.feed_data(f"CONNECT {host}:443 HTTP/1.0\r\n\r\n".encode())
    async with asyncio.timeout(1):
        while len(upstreams) == before or b"CONNECT " not in upstreams[-1].payload:
            await asyncio.sleep(0)
    peer = upstreams[-1]
    peer.reader.feed_data(b"HTTP/1.1 200 Connection established\r\n\r\n")
    await client.received(b"200 ")
    return client, peer


@pytest.mark.asyncio
@pytest.mark.parametrize("half", ["client", "origin"])
async def test_connect_half_close_drains_reverse_reply(relay, half):
    gate, _, _ = relay
    await gate.reconcile(AsyncMock(return_value=policy(1, A)), AsyncMock())
    client, origin = await tunnel(relay, A)
    source, peer = (client, origin) if half == "client" else (origin, client)
    source.reader.feed_eof()
    await asyncio.sleep(0.03)
    assert gate._connections
    origin.writer.write_eof.assert_not_called()
    peer.reader.feed_data(b"late reply")
    peer.reader.feed_eof()
    await source.received(b"late reply")
    async with asyncio.timeout(1):
        while gate._connections:
            await asyncio.sleep(0)
    client.writer.write_eof.assert_called_once()
    origin.writer.write_eof.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("stop", ["timeout", "revoke", "reset"])
async def test_half_closed_tunnel_does_not_outlive_timeout_reset_or_revocation(relay, mocker, stop, caplog):
    caplog.set_level(logging.INFO)
    gate, _, _ = relay
    if stop == "timeout":
        mocker.patch("runtime.sandbox_proxy_http._HALF_CLOSE_SECONDS", 0.05)
    await gate.reconcile(AsyncMock(return_value=policy(1, A)), AsyncMock())
    client, origin = await tunnel(relay, A)
    client.reader.feed_eof()
    async with asyncio.timeout(1):
        await asyncio.sleep(0)
        origin.writer.write_eof.assert_not_called()
        if stop == "revoke":
            gate.revoke()
        elif stop == "reset":
            origin.reader.set_exception(ConnectionResetError())
        while gate._connections:
            await asyncio.sleep(0)
    if stop == "revoke":
        client.writer.transport.abort.assert_called()
        origin.writer.transport.abort.assert_called()
        assert caplog.text.count("event=revoke ") == 1
    assert "event=admission " not in caplog.text
    if stop == "reset":
        assert "decision=error reason=upstream_error" in caplog.text
    else:
        assert "decision=error" not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["drain", "write", "fin", "disconnected", "io", "read", "upstream", "mixed"])
async def test_transfer_failure_keeps_original_identity_and_does_not_deny(relay, caplog, failure):
    caplog.set_level(logging.INFO)
    gate, _, _ = relay
    await gate.reconcile(AsyncMock(return_value=policy(7, A)), AsyncMock())
    client, origin = await tunnel(relay, A)
    origin.reader.feed_data(b"complete response")
    await client.received(b"complete response")
    await gate.reconcile(AsyncMock(return_value=policy(8, A, B)), AsyncMock())
    caplog.clear()
    if failure in ("read", "mixed"):
        client.reader.set_exception(ConnectionResetError("private-client"))
    else:
        client.reader.feed_eof()
    if failure in ("upstream", "mixed"):
        origin.reader.set_exception(ConnectionResetError("private-proxy"))
    elif failure in ("fin", "disconnected", "io"):
        client.writer.write_eof.side_effect = {
            "fin": BrokenPipeError("private-fin"),
            "disconnected": OSError(errno.ENOTCONN, "private-fin"),
            "io": OSError(errno.EIO, "private-io"),
        }[failure]
        origin.reader.feed_eof()
    elif failure in ("write", "drain"):
        getattr(client.writer, failure).side_effect = ConnectionResetError("private-tail")
        origin.reader.feed_data(b"private-tail")
    async with asyncio.timeout(1):
        while gate._connections:
            await asyncio.sleep(0)
    assert "event=admission " not in caplog.text and "decision=deny" not in caplog.text
    assert "private-" not in caplog.text
    records = [r.message for r in caplog.records if "event=exchange " in r.message]
    assert len(records) == 1
    assert "sandbox=sandbox-a source=10.100.0.2 version=7 connection=1 phase=transferring" in records[0]
    assert f"method=CONNECT host={A} port=443" in records[0]
    if failure in ("upstream", "mixed"):
        assert "decision=error reason=upstream_error" in records[0]
    elif failure == "io":
        assert "decision=error reason=exchange_error" in records[0]
    else:
        assert "reason=client_disconnected" in records[0] and "decision=" not in records[0]


@pytest.mark.asyncio
async def test_proxy_failure_before_reply_is_an_error_not_a_policy_denial(relay, caplog):
    gate, accept, upstreams = relay
    caplog.set_level(logging.INFO)
    await gate.reconcile(AsyncMock(return_value=policy(3, A)), AsyncMock())
    client = accept()
    client.reader.feed_data(f"GET http://{A}:443/private-path HTTP/1.0\r\n\r\n".encode())
    async with asyncio.timeout(1):
        while not upstreams:
            await asyncio.sleep(0)
        await upstreams[0].received(b"GET")
        upstreams[0].reader.set_exception(ConnectionResetError("private-error"))
        while gate._connections:
            await asyncio.sleep(0)
    assert "version=3 connection=1 phase=submitted decision=error reason=upstream_error" in caplog.text
    assert "decision=deny" not in caplog.text and "private-" not in caplog.text


@pytest.mark.parametrize("literal", [b"[::ffff:192.168.44.10]", b"[::ffff:c0a8:2c0a]"])
@pytest.mark.parametrize("method", [b"GET", b"CONNECT"])
def test_mapped_ip_and_host_share_one_canonical_authority(literal, method):
    authority = literal + b":443"
    raw = authority if method == b"CONNECT" else b"http://" + authority + b"/path"
    request = h11.Request(method=method, target=raw, headers=[(b"host", A.encode() + b":443")])
    target, outgoing = destination(request)
    assert target == Target("ip", A, 443)
    assert dict(outgoing.headers)[b"host"] == A.encode() + b":443"
    assert literal not in outgoing.target


@pytest.mark.asyncio
async def test_superseded_receipt_keeps_authorized_socket_and_pauses_admission(relay):
    from infrastructure.system_configuration.sandbox_proxy_status import PolicySuperseded

    gate, _, _ = relay
    old, new = policy(1, A, B), policy(3, A)
    await gate.reconcile(AsyncMock(return_value=old), AsyncMock())
    kept, peer = await tunnel(relay, A)
    removed, _ = await tunnel(relay, B)
    deadline = gate._deadline
    seen = []

    async def read():
        if not seen:
            return old
        assert gate.applied_version is None
        assert gate._deadline == deadline
        return new

    async def acknowledge(version, deadline):
        seen.append(version)
        if version == 1:
            raise PolicySuperseded(2)
        removed.writer.transport.abort.assert_called()
        kept.writer.transport.abort.assert_not_called()

    assert await gate.reconcile(read, AsyncMock(), acknowledge=acknowledge) == 3
    assert seen == [1, 3]
    peer.reader.feed_data(b"survived")
    await kept.received(b"survived")


@pytest.mark.asyncio
async def test_update_keeps_authorized_tunnel_and_revokes_only_removed_peer_before_ack(relay):
    gate, _, _ = relay
    read = AsyncMock(side_effect=[policy(1, A), policy(2, A, B), policy(3, A)])
    assert await gate.reconcile(read, AsyncMock()) == 1
    client, origin = await tunnel(relay, A)
    assert await gate.reconcile(read, AsyncMock()) == 2
    client.writer.transport.abort.assert_not_called()
    other, removed = await tunnel(relay, B)

    async def check(version, deadline):
        assert version == 3
        other.writer.transport.abort.assert_called()
        removed.writer.transport.abort.assert_called()
        origin.reader.feed_data(b"continued")
        await client.received(b"continued")

    assert await gate.reconcile(read, AsyncMock(), acknowledge=check) == 3
    client.reader.feed_data(b"still here")
    await origin.received(b"still here")
    client.writer.transport.abort.assert_not_called()


@pytest.mark.asyncio
async def test_same_version_dns_contraction_closes_only_ambiguous_tunnel(relay):
    gate, _, _ = relay
    gate.dns = Mock(permit=AsyncMock(), current=Mock(return_value=True))
    domain = "data.example"
    authority = AsyncMock(return_value=policy(1, A, domain))

    async def pins(*ips):
        targets = {Target("domain", domain, 443): frozenset(ips), Target("ip", A, 443): frozenset([A])}
        assert await gate.reconcile(authority, AsyncMock(), compile_targets=AsyncMock(return_value=targets)) == 1

    await pins(A)
    original, _ = await tunnel(relay, domain)
    await pins(A, B)
    ambiguous, peer = await tunnel(relay, domain)
    direct, _ = await tunnel(relay, A)
    await pins(A)
    original.writer.transport.abort.assert_not_called()
    direct.writer.transport.abort.assert_not_called()
    ambiguous.writer.transport.abort.assert_called()
    peer.writer.transport.abort.assert_called()
    await pins(B)
    original.writer.transport.abort.assert_called()
    direct.writer.transport.abort.assert_not_called()


@pytest.mark.asyncio
async def test_lease_loss_during_install_cannot_resurrect_or_ack(relay):
    gate, _, _ = relay
    read = AsyncMock(side_effect=[policy(1, A), policy(2, A, B)])
    assert await gate.reconcile(read, AsyncMock()) == 1
    client, peer = await tunnel(relay, A)
    ack = AsyncMock()

    async def expire(_):
        gate.revoke("lease_expired")

    assert await gate.reconcile(read, expire, acknowledge=ack) is None
    ack.assert_not_awaited()
    assert gate.applied_version is None
    client.writer.transport.abort.assert_called()
    peer.writer.transport.abort.assert_called()


def get(host):
    return f"GET http://{host}:443/private HTTP/1.1\r\nHost: {host}:443\r\n\r\n".encode()


@pytest.mark.asyncio
async def test_http_pipeline_is_not_forwarded_across_reload_or_replayed(relay):
    gate, accept, upstreams = relay
    read = AsyncMock(side_effect=[policy(1, A, B), policy(2, A)])
    assert await gate.reconcile(read, AsyncMock()) == 1
    client = accept()
    client.reader.feed_data(get(A) + get(B) + get(A))
    async with asyncio.timeout(1):
        while not upstreams:
            await asyncio.sleep(0)
    first = upstreams[0]
    await first.received(A.encode())
    assert B.encode() not in first.payload
    first.reader.feed_data(b"HTTP/1.1 200 OK\r\nContent-Length: 6\r\nConnection: close\r\n\r\none")
    await client.received(b"one")

    async def install(_):
        first.reader.feed_data(b"two")
        await client.received(b"two")
        assert len(upstreams) == 1 and b"403" not in client.payload

    assert await gate.reconcile(read, install) == 2
    await client.received(b"403")
    async with asyncio.timeout(1):
        while len(upstreams) < 2:
            await asyncio.sleep(0)
    await upstreams[1].received(A.encode())
    assert B.encode() not in upstreams[1].payload
    assert len(upstreams) == 2
    client.writer.transport.abort.assert_not_called()


@pytest.mark.asyncio
async def test_revoked_http_transfer_stops_body_and_queued_request(relay):
    gate, accept, upstreams = relay
    read = AsyncMock(side_effect=[policy(1, A, B), policy(2, A)])
    assert await gate.reconcile(read, AsyncMock()) == 1
    client = accept()
    client.reader.feed_data(get(B) + get(A))
    async with asyncio.timeout(1):
        while not upstreams:
            await asyncio.sleep(0)
    peer = upstreams[0]
    await peer.received(B.encode())
    peer.reader.feed_data(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n3\r\none\r\n")
    await client.received(b"one")
    assert await gate.reconcile(read, AsyncMock()) == 2
    peer.reader.feed_data(b"3\r\ntwo\r\n0\r\n\r\n")
    await asyncio.sleep(0)
    assert len(upstreams) == 1 and b"two" not in client.payload and A.encode() not in peer.payload
    client.writer.transport.abort.assert_called()


@pytest.mark.asyncio
async def test_chunked_upload_continue_and_response_split_across_reads(relay):
    gate, accept, upstreams = relay
    assert await gate.reconcile(AsyncMock(return_value=policy(1, A)), AsyncMock()) == 1
    client = accept()
    request = (f"POST http://{A}:443/ HTTP/1.1\r\nHost: {A}:443\r\n"
               "Expect: 100-continue\r\nTransfer-Encoding: chunked\r\n\r\n").encode()
    for byte in request:
        client.reader.feed_data(bytes([byte]))
        await asyncio.sleep(0)
    async with asyncio.timeout(1):
        while not upstreams:
            await asyncio.sleep(0)
    peer = upstreams[0]
    await peer.received(b"POST")
    peer.reader.feed_data(b"HTTP/1.1 100 Continue\r\n\r\n")
    await client.received(b"100 Continue")
    client.reader.feed_data(b"4\r\ndata\r\n0\r\n\r\n")
    await peer.received(b"data\r\n0\r\n\r\n")
    peer.reader.feed_data(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\no")
    peer.reader.feed_data(b"k\r\n0\r\n\r\n")
    await client.received(b"ok\r\n0\r\n\r\n")


@pytest.mark.parametrize("target,host", [
    (b"http://a.test/", b"b.test"),
    (b"http://a.test:8080/", b"a.test"),
    (b"http://a.test@b.test/", b"b.test"),
    (b"http://a.test\\@b.test/", b"b.test"),
    (b"http://a.test:65536/", b"a.test"),
    (b"https://a.test/", b"a.test"),
])
def test_refuse_ambiguous_or_unsupported_authority(target, host):
    request = h11.Request(method=b"GET", target=target, headers=[(b"Host", host)])
    with pytest.raises(ValueError):
        destination(request)


def test_canonical_target_is_the_only_authority_sent_to_squid():
    request = h11.Request(method=b"GET", target=b"http://A.Test./q", headers=[(b"Host", b"a.test:80")])
    target, outgoing = destination(request)
    assert target == Target("domain", "a.test", 80)
    assert outgoing.target == b"http://a.test:80/q"
    assert dict(outgoing.headers)[b"host"] == b"a.test:80"
    assert Target.parse(b"[2001:0db8::1]:443", tunnel=True) == Target("ip", "2001:db8::1", 443)


@pytest.mark.asyncio
async def test_known_deletion_precedes_dns_and_failed_reload_fences_survivors(relay):
    gate, _, _ = relay
    read = AsyncMock(side_effect=[policy(1, A, B), policy(2, A, "data.example")])
    assert await gate.reconcile(read, AsyncMock()) == 1
    survivor, _ = await tunnel(relay, A)
    removed, _ = await tunnel(relay, B)
    observed = []

    async def resolve(_):
        removed.writer.transport.abort.assert_called()
        survivor.writer.transport.abort.assert_not_called()
        observed.append(gate.applied_version)
        return {Target("ip", A, 443): frozenset([A]), Target("domain", "data.example", 443): frozenset([B])}

    ack = AsyncMock()
    install = AsyncMock(side_effect=TimeoutError())
    assert await gate.reconcile(read, install, compile_targets=resolve, acknowledge=ack) is None
    assert observed == [None]
    install.assert_awaited_once()
    ack.assert_not_awaited()
    survivor.writer.transport.abort.assert_called()
    assert gate.applied_version is None


@pytest.mark.asyncio
async def test_candidate_order_rule_order_and_remark_do_not_rotate_squid(tmp_path, mocker):
    answers = iter([(A, B), (B, A)])
    first = policy(1, A, "data.example")
    second = policy(2, "data.example", A)
    second.rules[0].remark = "updated"

    async def compile_rules(rules):
        return await render_squid_policy(rules, resolved={"data.example": frozenset(next(answers))},
                                         port=12345, hosts_path=tmp_path / "hosts",
                                         platform_networks=(ipaddress.ip_network("10.0.0.0/8"),))

    compiled = await compile_rules(first)
    assert compiled == await compile_rules(second)
    assert compiled.targets[Target("domain", "data.example", 443)] == frozenset([A, B])


@pytest.mark.asyncio
async def test_probe_requires_config_marker_client_host_and_denial_and_fences_on_log_loss(mocker):
    proxy = SquidPolicyProcess(executable=Path.cwd() / "squid", uid=1, gid=1, port=12345,
                               platform_networks=(ipaddress.ip_network("10.0.0.0/8"),))
    proxy.on_failure = Mock()
    proxy.record_access = Mock()
    proxy._log_fd = 998
    proxy._process = Mock()
    proxy._process.returncode = 1
    proxy._process.wait = AsyncMock()
    proxy._probe = (b"g2", b"45000", b"g2.localhost")
    line = b"g2 45000 GET g2.localhost 80 TCP_DENIED 403 1 ERR_ACCESS_DENIED\n"
    invalid = [line.replace(b"g2 ", b"g1 "), line.replace(b"45000", b"45001"),
               line.replace(b"g2.localhost", b"g1.localhost"), line.replace(b"403", b"200"),
               line.replace(b"TCP_DENIED", b"TCP_MISS")]
    module = "runtime.sandbox_proxy_process"
    io = mocker.patch(module + ".os")
    io.read.side_effect = [b"".join(invalid) + line[:12], line[12:], b""]
    mocker.patch.object(asyncio.get_running_loop(), "remove_reader")
    try:
        proxy._read_access()
        assert not proxy._confirmed.is_set()
        proxy._read_access()
        assert proxy._confirmed.is_set()
        proxy.record_access.assert_not_called()
        proxy._read_access()
        proxy.on_failure.assert_called_once()
        assert not proxy.has_policy(None)
    finally:
        await proxy.close()


@pytest.mark.asyncio
async def test_detaching_one_owner_cannot_interrupt_the_other(relay):
    gate, _, _ = relay
    assert await gate.reconcile(AsyncMock(return_value=policy(1, A)), AsyncMock()) == 1
    original, _ = await tunnel(relay, A)
    alternate = ProxySource("sandbox-b", "10.101.0.2", "10.101.0.3")
    gate._sources[alternate] = AsyncMock()
    gate._sources[alternate].close = Mock()

    def accept():
        client = Socket(alternate.sandbox_ip, 51345)
        gate._accept(alternate, client.reader, client.writer)
        return client

    other, peer = await tunnel((gate, accept, relay[2]), A)
    await gate.unbind(SOURCE)
    original.writer.transport.abort.assert_called()
    peer.reader.feed_data(b"alive")
    await other.received(b"alive")
    other.writer.transport.abort.assert_not_called()


@pytest.mark.asyncio
async def test_partial_handshake_is_reauthorized_and_revoked_tunnel_never_resumes(relay):
    gate, accept, upstreams = relay
    read = AsyncMock(side_effect=[policy(1, A, B), policy(2, A), policy(3, A, B)])
    assert await gate.reconcile(read, AsyncMock()) == 1
    pending = accept()
    pending.reader.feed_data(f"CONNECT {B}:443 HTTP/1.0\r\n\r\n".encode())
    async with asyncio.timeout(1):
        while not upstreams:
            await asyncio.sleep(0)
    old = upstreams[0]
    await old.received(b"CONNECT")
    old.reader.feed_data(b"HTTP/1.1 2")
    partial = accept()
    partial.reader.feed_data(f"CONNECT {B}".encode())
    await asyncio.sleep(0)

    async def install(_):
        partial.reader.feed_data(b":443 HTTP/1.0\r\n\r\n")
        old.reader.feed_data(b"00 OK\r\n\r\nold data")
        await asyncio.sleep(0)
        assert not partial.payload and not pending.payload

    assert await gate.reconcile(read, install) == 2
    await partial.received(b"403")
    assert len(upstreams) == 1
    pending.writer.transport.abort.assert_called()
    old.writer.transport.abort.assert_called()
    assert await gate.reconcile(read, AsyncMock()) == 3
    _, new = await tunnel(relay, B)
    assert new is not old
    assert not pending.payload


@pytest.mark.asyncio
async def test_blocked_upload_is_cancelled_before_ack_without_writing_buffered_tail(relay):
    gate, accept, upstreams = relay
    read = AsyncMock(side_effect=[policy(1, A, B), policy(2, A)])
    assert await gate.reconcile(read, AsyncMock()) == 1
    client = accept()
    client.reader.feed_data(f"POST http://{B}:443/ HTTP/1.1\r\nHost: {B}:443\r\nContent-Length: 8\r\n\r\n".encode())
    async with asyncio.timeout(1):
        while not upstreams:
            await asyncio.sleep(0)
    peer = upstreams[0]
    await peer.received(b"POST")
    blocked = asyncio.Event()
    peer.writer.drain.side_effect = blocked.wait
    client.reader.feed_data(b"part")
    await peer.received(b"part")
    client.reader.feed_data(b"tail")

    async def ack(_, deadline):
        peer.writer.transport.abort.assert_called()
        blocked.set()
        await asyncio.sleep(0)
        assert b"tail" not in peer.payload

    assert await gate.reconcile(read, AsyncMock(), acknowledge=ack) == 2
    assert peer.payload.count(b"POST") == 1
    client.writer.transport.abort.assert_called()


@pytest.mark.asyncio
async def test_new_arrivals_wait_for_ack_and_close_on_failure(relay):
    gate, accept, upstreams = relay
    read = AsyncMock(side_effect=[policy(1, A), policy(2, A, B)])
    assert await gate.reconcile(read, AsyncMock()) == 1
    first, _ = await tunnel(relay, A)
    waiting = []
    before_failure = []

    async def ack(_, deadline):
        waiting.append(accept())
        waiting[0].reader.feed_data(get(B))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        before_failure.append((len(upstreams), first.writer.transport.abort.called,
                               waiting[0].writer.transport.abort.called))
        raise ValueError("revision changed")

    assert await gate.reconcile(read, AsyncMock(), acknowledge=ack) is None
    assert before_failure == [(1, False, False)]
    assert len(upstreams) == 1 and gate.applied_version is None
    first.writer.transport.abort.assert_called()
    waiting[0].writer.transport.abort.assert_called()


@pytest.mark.asyncio
async def test_http_eof_after_complete_request_does_not_discard_close_delimited_response(relay):
    gate, accept, upstreams = relay
    assert await gate.reconcile(AsyncMock(return_value=policy(1, A)), AsyncMock()) == 1
    client = accept()
    client.reader.feed_data(get(A))
    client.reader.feed_eof()
    async with asyncio.timeout(1):
        while not upstreams:
            await asyncio.sleep(0)
    peer = upstreams[0]
    await peer.received(b"GET")
    peer.reader.feed_data(b"HTTP/1.0 200 OK\r\n\r\nhello")
    peer.reader.feed_eof()
    await client.received(b"hello\r\n0\r\n\r\n")
    assert client.payload.count(b"hello") == 1
