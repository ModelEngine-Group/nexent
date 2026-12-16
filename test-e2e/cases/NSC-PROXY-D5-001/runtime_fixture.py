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


async def run_runtime(name, control):
    from contracts.configuration import SandboxAllowlistUpdate
    from infrastructure.system_configuration.sandbox_proxy_status import PROXY_LEASE_SECONDS
    from nexent.core.agents.sandbox import execution as sandbox
    from nexent.core.concurrency import LanePolicy, ManagedTaskSpec, ThreadManager
    from ops.services.system_configuration import read_sandbox_allowlist, save_sandbox_allowlist
    from runtime.adapters.nexent.sandbox import resolve_deployed_sandbox
    from runtime.identity import PROCESS_EPOCH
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

    async def run(lane, function, *args):
        return await manager.run(lane, ManagedTaskSpec(task_name="proxy-d5", owner=name), function, *args)

    async def configuration_io(function):
        return await run("control-io", function)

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
                result = await configuration_io(lambda: save_sandbox_allowlist(update, actor="proxy-d5"))
            else:
                assert command == "stop"
                break
            publish(control / f"{sequence}.reply.json", result)
    finally:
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
                    status = b"403 Forbidden" if method == "GET" else b"200 OK"
                    writer.write(b"HTTP/1.1 " + status + b"\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                    await writer.drain()
                    return
                with audit.open("a", encoding="utf-8") as stream:
                    print(line.decode().strip(), file=stream)
                writer.write(line)
                await writer.drain()
        finally:
            writer.close()
            with suppress(ConnectionError):
                await writer.wait_closed()

    async with await asyncio.start_server(echo, "0.0.0.0", TARGET_PORT) as server:
        audit.touch()
        await server.serve_forever()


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


if __name__ == "__main__":
    operation, *arguments = sys.argv[1:]
    if operation == "runtime":
        asyncio.run(run_runtime(arguments[0], Path(arguments[1])))
    elif operation == "target":
        asyncio.run(serve_target(Path(arguments[0])))
    elif operation == "authority-relay":
        asyncio.run(serve_authority_relay(arguments[0]))
