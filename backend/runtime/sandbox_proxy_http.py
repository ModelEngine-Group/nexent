# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Frame one HTTP transaction per Squid connection, retaining the client socket."""

import asyncio
import errno
import ipaddress
import re
from collections.abc import Callable
from dataclasses import dataclass

import h11

from runtime.sandbox_proxy_audit import ConnectionAudit

_AUTHORITY = re.compile(rb"(\[[a-fA-F0-9:.]+\]|[a-zA-Z0-9.-]{1,254})(?::([0-9]{1,5}))?")
_ABSOLUTE = re.compile(rb"(?i:http)://([^/?#\\]+)([/?][^#]*)?")
_HOP = {b"connection", b"proxy-connection", b"keep-alive", b"upgrade", b"te",
        b"proxy-authorization", b"proxy-authenticate"}
_LIMIT = 64 * 1024
_HALF_CLOSE_SECONDS = 5


class AdmissionExpired(Exception):
    """The request is still local and has written no bytes."""


class ClientDisconnected(ConnectionError):
    """A socket operation failed on the sandbox side of the relay."""


@dataclass(frozen=True)
class Target:
    kind: str
    host: str
    port: int

    @classmethod
    def parse(cls, raw: bytes, *, tunnel: bool = False) -> "Target":
        match = _AUTHORITY.fullmatch(raw)
        if not match or (tunnel and not match[2]):
            raise ValueError("Invalid proxy authority")
        port = int(match[2] or b"80")
        if not 1 <= port <= 65535:
            raise ValueError("Invalid destination port")
        host = match[1].decode("ascii").lower()
        if host.startswith("["):
            address = ipaddress.IPv6Address(host[1:-1])
            return cls("ip", str(address.ipv4_mapped or address), port)
        host = host.removesuffix(".")
        try:
            return cls("ip", str(ipaddress.IPv4Address(host)), port)
        except ValueError:
            return cls("domain", host, port)

    def authority(self) -> bytes:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"{host}:{self.port}".encode("ascii")


def _headers(headers) -> list[tuple[bytes, bytes]]:
    excluded = _HOP.copy()
    for name, value in headers:
        if name in (b"connection", b"proxy-connection"):
            excluded.update(item.strip().lower() for item in value.split(b","))
    if excluded.intersection({b"host", b"content-length", b"transfer-encoding"}):
        raise ValueError("Invalid connection options")
    return [(name, value) for name, value in headers if name not in excluded]


def destination(request: h11.Request) -> tuple[Target, h11.Request]:
    """Normalize and reserialize the same authority for both Squid and the gate."""
    headers = dict(request.headers)
    if b"upgrade" in headers or (b"content-length" in headers and b"transfer-encoding" in headers):
        raise ValueError("Unsupported upgrade or ambiguous framing")
    if request.method == b"CONNECT":
        if b"transfer-encoding" in headers or headers.get(b"content-length", b"0") != b"0":
            raise ValueError("Unexpected CONNECT body")
        target = Target.parse(request.target, tunnel=True)
        uri = target.authority()
    else:
        match = _ABSOLUTE.fullmatch(request.target)
        if not match:
            raise ValueError("Expected an absolute HTTP URL")
        target = Target.parse(match[1])
        suffix = match[2] or b"/"
        uri = b"http://" + target.authority() + (b"/" if suffix.startswith(b"?") else b"") + suffix
    if b"host" in headers and Target.parse(headers[b"host"]) != target:
        raise ValueError("Conflicting proxy authorities")
    outgoing = [(name, value) for name, value in _headers(request.headers) if name != b"host"]
    outgoing.append((b"host", target.authority()))
    return target, h11.Request(method=request.method, target=uri, headers=outgoing)


class HttpRelay:
    """Keep h11's buffered pipeline on the client side until the next admission."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, valid: Callable[[], bool]):
        self.reader = reader
        self.writer = writer
        self.valid = valid
        self.client = h11.Connection(h11.SERVER, max_incomplete_event_size=_LIMIT)

    async def _read(self, reader: asyncio.StreamReader) -> bytes:
        try:
            return await reader.read(_LIMIT)
        except ConnectionError as exc:
            if reader is self.reader:
                raise ClientDisconnected from exc
            raise

    async def _next(self, protocol: h11.Connection, reader: asyncio.StreamReader):
        while (item := protocol.next_event()) is h11.NEED_DATA:
            protocol.receive_data(await self._read(reader))
        if item is h11.PAUSED:
            raise ValueError("Unexpected HTTP state")
        return item

    async def _write(self, writer: asyncio.StreamWriter, data: bytes, *, eof: bool = False) -> None:
        if not self.valid():
            raise ConnectionAbortedError
        try:
            if eof:
                writer.write_eof()
            elif data:
                writer.write(data)
            else:
                return
            await writer.drain()
        except OSError as exc:
            # shutdown(SHUT_WR) can race the peer closing an already drained socket.
            if writer is self.writer and (isinstance(exc, ConnectionError) or (eof and exc.errno == errno.ENOTCONN)):
                raise ClientDisconnected from exc
            raise

    async def request(self) -> tuple[Target, h11.Request] | None:
        async with asyncio.timeout(60):
            request = await self._next(self.client, self.reader)
        if isinstance(request, h11.ConnectionClosed):
            return None
        return destination(request)

    async def deny(self) -> None:
        # A bodyless denied request can still be followed by another request.
        # Never wait for an untrusted body (e.g. Expect: 100-continue).
        headers = [(b"content-length", b"0")]
        if not isinstance(self.client.next_event(), h11.EndOfMessage):
            headers.append((b"connection", b"close"))
        await self._write(self.writer, self.client.send(h11.Response(
            status_code=403, reason=b"Forbidden", headers=headers,
        )) + self.client.send(h11.EndOfMessage()))

    async def unavailable(self) -> None:
        await self._write(self.writer, self.client.send(h11.Response(
            status_code=503, reason=b"Service Unavailable",
            headers=[(b"content-length", b"0"), (b"connection", b"close")],
        )) + self.client.send(h11.EndOfMessage()))

    def reusable(self) -> bool:
        if self.client.our_state is h11.DONE and self.client.their_state is h11.DONE:
            self.client.start_next_cycle()
            return True
        return False

    async def _upload(self, proxy: h11.Connection, upstream: asyncio.StreamWriter) -> None:
        while True:
            item = await self._next(self.client, self.reader)
            await self._write(upstream, proxy.send(item))
            if isinstance(item, h11.EndOfMessage):
                return

    async def _response(self, proxy, reader, audit, connected) -> None:
        while True:
            item = await self._next(proxy, reader)
            if isinstance(item, (h11.Response, h11.InformationalResponse)):
                if item.status_code == 101:
                    raise ValueError("Unsupported upgrade")
                if isinstance(item, h11.Response):
                    connected()
                item = type(item)(status_code=item.status_code, reason=item.reason, headers=_headers(item.headers))
            data = self.client.send(item)
            if proxy.their_state is h11.SWITCHED_PROTOCOL:
                audit.opened(item.status_code)
                await self._write(self.writer, data)
                return
            await self._write(self.writer, data)
            if isinstance(item, h11.EndOfMessage):
                return

    async def _copy(self, reader, writer, initial: bytes) -> bool:
        await self._write(writer, initial)
        while chunk := await self._read(reader):
            await self._write(writer, chunk)
        if not self.valid():
            return False
        # Squid closes both CONNECT directions on a client FIN, even with
        # half_closed_clients enabled. Drain its reply before closing upstream.
        if writer is not self.writer:
            return True
        if not writer.can_write_eof():
            return False
        await self._write(writer, b"", eof=True)
        return True

    async def exchange(self, request, reader, upstream, audit: ConnectionAudit, connected: Callable[[], None],
                       can_submit: Callable[[], bool] | None = None) -> None:
        proxy = h11.Connection(h11.CLIENT, max_incomplete_event_size=_LIMIT)
        data = proxy.send(request)
        if not self.valid() or (can_submit is not None and not can_submit()):
            raise AdmissionExpired
        upstream.write(data)
        audit.submitted()
        await upstream.drain()
        if request.method == b"CONNECT":
            await self._upload(proxy, upstream)
            await self._response(proxy, reader, audit, connected)
            if proxy.their_state is h11.SWITCHED_PROTOCOL:
                # Never parse TLS or lose bytes coalesced with the handshake.
                async with asyncio.TaskGroup() as group:
                    pumps = [group.create_task(self._copy(self.reader, upstream, self.client.trailing_data[0])),
                             group.create_task(self._copy(reader, self.writer, proxy.trailing_data[0]))]
                    done, pending = await asyncio.wait(pumps, return_when=asyncio.FIRST_COMPLETED)
                    # A FIN ends only the sender's half of the tunnel. Revocation
                    # and socket errors still cancel the entire task group.
                    if pending and all(task.result() for task in done):
                        _, pending = await asyncio.wait(pending, timeout=_HALF_CLOSE_SECONDS)
                    for task in pending:
                        task.cancel()
            return
        # Receive 100 Continue and early final responses without buffering bodies.
        async with asyncio.TaskGroup() as group:
            upload = group.create_task(self._upload(proxy, upstream))
            await self._response(proxy, reader, audit, connected)
            upload.cancel()
