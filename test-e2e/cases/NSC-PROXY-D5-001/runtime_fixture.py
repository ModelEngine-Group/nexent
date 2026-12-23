# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Processes used only inside the disposable proxy acceptance containers."""

import asyncio
import json
import logging
import sys
from contextlib import suppress
from pathlib import Path

TARGET_PORT = 39490
AUTHORITY_PORT = 15432

KERNEL_PROBE = """
import http.client
import errno
import socket
import json
import os
from urllib.parse import urlsplit

assigned = urlsplit(os.environ["HTTPS_PROXY"]).hostname
proxy_port = urlsplit(os.environ["HTTPS_PROXY"]).port
kernel_marker = "retained"

def connect(peer, destination, marker):
    connection = http.client.HTTPConnection(peer, proxy_port, timeout=2)
    connection.set_tunnel(*destination)
    try:
        connection.connect()
    except OSError as error:
        connection.close()
        if "Tunnel connection failed: 403" in str(error):
            return "policy-denied", None
        if isinstance(error, (TimeoutError, ConnectionError)) or error.errno in (errno.ENETUNREACH, errno.EHOSTUNREACH):
            return "transport-denied", None
        raise
    connection.sock.sendall(marker.encode() + b"\\n")
    with connection.sock.makefile("rb") as reader:
        echoed = reader.readline().decode().strip()
    assert echoed == marker, (echoed, marker)
    return "allowed", connection

def check(peer, destination, marker):
    outcome, connection = connect(peer, destination, marker)
    if connection is not None:
        connection.close()
    return outcome

def half_close(destination):
    outcome, connection = connect(assigned, destination, "before-fin")
    assert outcome == "allowed"
    try:
        connection.sock.sendall(b"after-fin\\n")
        connection.sock.shutdown(socket.SHUT_WR)
        with connection.sock.makefile("rb") as reader:
            return reader.read().decode().strip()
    finally:
        connection.close()

def http_probe(destination, method):
    connection = http.client.HTTPConnection(assigned, proxy_port, timeout=4)
    try:
        url = "http://%s:%s/private-path?q=private-query" % tuple(destination)
        headers = {"Authorization": "Bearer private-auth", "Cookie": "key=private-cookie"}
        connection.request(method, url, body=b"private-body" if method == "POST" else None, headers=headers)
        response = connection.getresponse()
        response.read()
        return response.status
    finally:
        connection.close()

def retain(destination):
    global retained, session, original
    outcome, retained = connect(assigned, destination, "retained-first")
    assert outcome == "allowed"
    session = http.client.HTTPConnection(assigned, proxy_port, timeout=6)
    session.connect()
    original = session.sock
    return transfer("retained-start")

def transfer(marker):
    retained.sock.sendall(marker.encode() + b"\\n")
    with retained.sock.makefile("rb") as reader:
        return reader.readline().decode().strip()

def request(destination, path):
    session.request("GET", "http://%s:%s/" % tuple(destination) + path)
    response = session.getresponse()
    assert session.sock is original
    return response

def reuse(destination):
    result = request(destination, "private-reused")
    result.read()
    return result.status

def stream(destination):
    global pending
    pending = request(destination, "private-stream")
    assert pending.status == 200
    return pending.read(8192) == b"a" * 8192

def start_other(destination):
    global other, partial
    other = http.client.HTTPConnection(assigned, proxy_port, timeout=6)
    other.request("GET", "http://%s:%s/private-stream" % tuple(destination))
    partial = other.getresponse()
    return partial.status == 200 and partial.read(8192) == b"a" * 8192

def truncated():
    other.sock.settimeout(1)
    try:
        partial.read()
    except (http.client.IncompleteRead, ConnectionError):
        return True
    finally:
        other.close()
    return False

def finish():
    assert pending.read() == b"b" * 8192
    return transfer("retained-end")

def release():
    session.close()
    retained.close()
    return True

def hold(destination, marker):
    global tunnel
    outcome, tunnel = connect(assigned, destination, marker)
    return outcome

def closed(timeout):
    tunnel.sock.settimeout(timeout)
    try:
        return tunnel.sock.recv(1) == b""
    except ConnectionError:
        return True
    except TimeoutError:
        return False
    finally:
        tunnel.close()
"""


def publish(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value), encoding="utf-8")
    temporary.replace(path)


class OwnedDNS(asyncio.DatagramProtocol):
    """Serve only the fixture name inside a disposable Runtime network namespace."""

    def __init__(self, control, address):
        self.control = control
        self.address = address
        self.delay = 0
        self.forwarders = set()
        self.original = next(line.split()[1] for line in Path("/etc/resolv.conf").read_text().splitlines()
                             if line.startswith("nameserver "))

    def connection_made(self, transport):
        self.transport = transport

    async def docker_query(self, query, peer):
        import dns.asyncquery
        import dns.exception

        with suppress(dns.exception.DNSException, OSError):
            reply = await dns.asyncquery.udp(query, self.original, timeout=1)
            self.transport.sendto(reply.to_wire(), peer)

    def datagram_received(self, data, peer):
        import dns.message
        import dns.rdatatype
        import dns.rrset

        query = dns.message.from_wire(data)
        reply = dns.message.make_response(query)
        question = query.question[0]
        if question.name.to_text() == "missing.nsc.test." and not (self.control / "recovered").exists():
            import dns.rcode
            reply.set_rcode(dns.rcode.NXDOMAIN)
            self.transport.sendto(reply.to_wire(), peer)
            return
        if question.name.to_text() not in {"rotate.nsc.test.", "missing.nsc.test."}:
            # Keep the original Docker resolver for the sandbox control channel.
            task = asyncio.create_task(self.docker_query(query, peer))
            self.forwarders.add(task)
            task.add_done_callback(self.forwarders.discard)
            return
        elif question.rdtype == dns.rdatatype.A:
            reply.answer.append(dns.rrset.from_text(question.name, 2, "IN", "A", self.address))
            if self.delay:
                (self.control / "renewing").touch()
        asyncio.get_running_loop().call_later(self.delay, self.transport.sendto, reply.to_wire(), peer)


async def run_runtime(name, control):
    from contracts.system.configuration import SandboxAllowlistUpdate
    from infrastructure.system_configuration.sandbox_proxy_status import PROXY_LEASE_SECONDS
    from nexent.core.agents.sandbox import execution as sandbox
    from nexent.core.concurrency import LanePolicy, ManagedTaskSpec, ThreadManager
    from ops.services.system.configuration import read_sandbox_allowlist, save_sandbox_allowlist
    from runtime.adapters.nexent.sandbox import resolve_deployed_sandbox
    from runtime.execution.identity import PROCESS_EPOCH
    from runtime.sandbox_proxy_lifecycle import start_sandbox_proxy, stop_sandbox_proxy

    logging.basicConfig()
    logging.getLogger("runtime.sandbox_proxy_audit").setLevel(logging.INFO)
    sandbox.SANDBOX_CONTAINER_NAME = name + "-sandbox"
    sandbox.SANDBOX_NETWORK_NAME = name + "-control"
    log = logging.getLogger("proxy-d5")
    manager = ThreadManager(name, {
        lane: LanePolicy(name=lane, max_workers=4, max_queue_size=12)
        for lane in ("control-io", "sandbox")
    })
    manager.start()
    pool = sandbox.SandboxPoolManager()
    executor = None
    dns_transport = None

    async def run(lane, function, *args):
        return await manager.run(lane, ManagedTaskSpec(task_name="proxy-d5", owner=name), function, *args)

    async def configuration_io(function):
        if (getattr(function, "__name__", "") == "write_receipt"
                and (control / "conflict").exists() and not (control / "before-receipt").exists()):
            # Stop only A's replacement write before entering its database transaction.
            (control / "before-receipt").touch()
            async with asyncio.timeout(7):
                while not (control / "allow-receipt").exists():
                    await asyncio.sleep(0.025)
        try:
            result = await run("control-io", function)
        except ValueError:
            if (control / "observed").exists():
                (control / "conflict").touch()
            raise
        # Suspend only after the transaction has released its database locks.
        if getattr(function, "__name__", "") == "read_policy" and (control / "pause").exists():
            (control / "pause").unlink()
            (control / "observed").write_text(str(result.version))
            async with asyncio.timeout(6):
                while not (control / "resume").exists():
                    await asyncio.sleep(0.025)
        return result

    try:
        proxy = start_sandbox_proxy(configuration_io)
        assert proxy is not None, "The Runtime fixture image must contain the packaged Squid and proxy user"
        async with asyncio.timeout(25):
            while proxy._controller.gate.applied_version is None:
                await asyncio.sleep(0.1)

        config = resolve_deployed_sandbox({"level": "docker", "scope": "system", "network_mode": "restricted"})
        executor = await run("sandbox", pool.acquire, config, log)
        remote = getattr(executor, "remote", None) or executor

        async def evaluate(expression):
            result = await run("sandbox", executor.run_code_raise_errors, f"print(json.dumps({expression}))")
            return json.loads(result.logs)

        def identity():
            remote.container.reload()
            return {"container": remote.container.id, "kernel": remote.kernel_id,
                    "running": remote.container.status == "running"}

        await run("sandbox", executor.run_code_raise_errors, KERNEL_PROBE)
        publish(control / "ready.json", {**identity(), "proxy": await evaluate("assigned"),
                                        "process_epoch": PROCESS_EPOCH, "lease_seconds": PROXY_LEASE_SECONDS})
        sequence = 0
        while True:
            sequence += 1
            request = control / f"{sequence}.request.json"
            while not request.is_file():
                await asyncio.sleep(0.05)
            command, argument = json.loads(request.read_text(encoding="utf-8"))
            if command == "kernel":
                result = await evaluate(argument)
            elif command == "dns":
                # Only this case-owned container's resolver file is changed.
                dns_transport, server = await asyncio.get_running_loop().create_datagram_endpoint(
                    lambda address=argument: OwnedDNS(control, address), local_addr=("127.0.0.53", 53))
                Path("/etc/resolv.conf").write_text("nameserver 127.0.0.53\n", encoding="ascii")
                result = True
            elif command == "rotate":
                server.address = argument
                server.delay = 1.0
                result = True
            elif command == "unassigned":
                destination, port = argument
                result = await reject_unassigned(await evaluate("assigned"), await evaluate("proxy_port"),
                                                 destination, port)
            elif command == "identity":
                result = {**identity(), "marker": await evaluate("kernel_marker")}
            elif command == "status":
                result = await run("control-io", read_sandbox_allowlist)
            elif command == "save":
                update = SandboxAllowlistUpdate.model_validate(argument)
                result = await configuration_io(lambda update=update: save_sandbox_allowlist(update, actor="proxy-d5"))
            else:
                assert command == "stop"
                break
            publish(control / f"{sequence}.reply.json", result)
    finally:
        if dns_transport is not None:
            await asyncio.gather(*server.forwarders, return_exceptions=True)
            dns_transport.close()
        try:
            if executor is not None:
                await run("sandbox", pool.release, executor, log)
        finally:
            try:
                await run("control-io", pool.shutdown, log)
            finally:
                try:
                    await stop_sandbox_proxy()
                finally:
                    await manager.shutdown(timeout=15)


async def reject_unassigned(address, port, destination, destination_port):
    """Reach the actual TCP listener from the Runtime instead of its assigned sandbox."""
    async with asyncio.timeout(3):
        reader, writer = await asyncio.open_connection(address, port)
        try:
            authority = f"{destination}:{destination_port}"
            writer.write(f"CONNECT {authority} HTTP/1.1\r\nHost: {authority}\r\n\r\n".encode("ascii"))
            await writer.drain()
            return await reader.read(1) == b""
        except ConnectionError:
            return True
        finally:
            writer.close()
            with suppress(ConnectionError):
                await writer.wait_closed()


async def serve_target(audit):
    async def echo(reader, writer):
        with audit.open("a", encoding="utf-8") as stream:
            print("connected", file=stream)
        try:
            while line := await reader.readline():
                if line.startswith((b"GET ", b"POST ")):
                    size = 0
                    while header := await reader.readline():
                        if header == b"\r\n":
                            break
                        if header.lower().startswith(b"content-length:"):
                            size = int(header.split(b":")[1])
                    body = await reader.readexactly(size)
                    method = line.split()[0].decode("ascii")
                    if method == "POST" and body != b"private-body":
                        return
                    with audit.open("a", encoding="utf-8") as stream:
                        print("origin-" + method, file=stream)
                    if line.startswith(b"GET /private-stream "):
                        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 16384\r\n\r\n" + b"a" * 8192)
                        await writer.drain()
                        async with asyncio.timeout(30):
                            while not audit.with_name("release").exists():
                                await asyncio.sleep(0.05)
                        writer.write(b"b" * 8192)
                        await writer.drain()
                        return
                    status = b"403 Forbidden" if method == "GET" else b"200 OK"
                    writer.write(b"HTTP/1.1 " + status + b"\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                    await writer.drain()
                    return
                with audit.open("a", encoding="utf-8") as stream:
                    print(line.decode().strip(), file=stream)
                if line == b"after-fin\n":
                    await asyncio.sleep(0.1)
                    writer.write(line)
                    await writer.drain()
                    return
                writer.write(line)
                await writer.drain()
                if line == b"close-before-tail\n":
                    # The kernel closes after the echo. Later writes can race
                    # the client's TCP reset while the relay drains Squid.
                    with suppress(ConnectionError):
                        for _ in range(2):
                            await asyncio.sleep(0.15)
                            writer.write(b"private-tail")
                            await writer.drain()
                    return
        finally:
            writer.close()
            with suppress(ConnectionError):
                await writer.wait_closed()

    async with (
        await asyncio.start_server(echo, "0.0.0.0", TARGET_PORT) as server,
        await asyncio.start_server(echo, "0.0.0.0", TARGET_PORT + 1) as other,
    ):
        audit.touch()
        await asyncio.gather(server.serve_forever(), other.serve_forever())


async def serve_authority_relay(database):
    async def copy(reader, writer):
        while chunk := await reader.read(65536):
            writer.write(chunk)
            await writer.drain()

    async def forward(reader, writer):
        downstream = None
        tasks = []
        try:
            upstream, downstream = await asyncio.open_connection(database, 5432)
            tasks = [asyncio.create_task(copy(reader, downstream)), asyncio.create_task(copy(upstream, writer))]
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            writer.close()
            if downstream is not None:
                downstream.close()

    async with await asyncio.start_server(forward, "0.0.0.0", AUTHORITY_PORT) as server:
        await server.serve_forever()


def check_receipt_deadline():
    """Delay the real PostgreSQL commit after the writer's final deadline check."""
    from contextlib import contextmanager
    from time import monotonic, sleep
    from unittest.mock import patch

    from sqlalchemy import text

    from infrastructure.system_configuration import sandbox_proxy_status as status

    session = status.configuration_database.session

    @contextmanager
    def delayed_commit():
        with session() as db:
            yield db
            sleep(max(0, deadline - monotonic()) + 0.2)

    status.acknowledge_proxy_policy("healthy", 0, deadline=monotonic() + 12, complete=True)
    with session() as db:
        assert status.effective_proxy_policy(db, 0) == 0
    deadline = monotonic() + 2
    with patch.object(status.configuration_database, "session", delayed_commit):
        status.acknowledge_proxy_policy("late", 0, deadline=deadline, complete=True)
    with session() as db:
        assert db.scalar(text("""
            SELECT count(*) FROM nexent.sys_sandbox_proxy_lease_t
            WHERE expires_at > clock_timestamp() AND owner_id IN ('healthy', 'late')
        """)) == 2
        assert db.scalar(text("""
            SELECT owner_id FROM nexent.sys_sandbox_proxy_lease_t
            WHERE confirmed_until <= clock_timestamp()
        """)) == "late"
        assert status.effective_proxy_policy(db, 0) is None
    status.retire_proxy_policy("late")
    with session() as db:
        assert status.effective_proxy_policy(db, 0) == 0
    status.retire_proxy_policy("healthy")
    with session() as db:
        assert status.effective_proxy_policy(db, 0) is None


if __name__ == "__main__":
    operation, *arguments = sys.argv[1:]
    if operation == "runtime":
        asyncio.run(run_runtime(arguments[0], Path(arguments[1])))
    elif operation == "target":
        asyncio.run(serve_target(Path(arguments[0])))
    elif operation == "authority-relay":
        asyncio.run(serve_authority_relay(arguments[0]))
    elif operation == "receipts":
        check_receipt_deadline()
