# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Drive the hosted A2A contract using a pinned internal instance endpoint."""

import asyncio
import json
from dataclasses import dataclass
from typing import Literal, NamedTuple
from uuid import uuid4

import httpx
from pydantic import BaseModel, ConfigDict, Field


class HostedProtocolError(Exception):
    """The remote instance failed to satisfy its declared protocol."""


class HostedEventsExpired(HostedProtocolError):
    """The instance retained its task outcome but not the complete event prefix."""


class HostedUnconfirmed(Exception):
    """An accepted or possibly accepted task has no confirmed terminal state."""


@dataclass(frozen=True)
class Instance:
    url: str
    token: str


class HostedEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    seq: int = Field(gt=0)
    kind: Literal["answer", "tool", "terminal"]
    text: str | None = Field(default=None, max_length=65536)
    name: str | None = Field(default=None, max_length=256)
    status: str | None = Field(default=None, max_length=64)


class EventPage(NamedTuple):
    events: list[HostedEvent]
    terminal: bool


async def _bounded_body(response, limit):
    body = bytearray()
    async for chunk in response.aiter_bytes():
        body.extend(chunk)
        if len(body) > limit:
            raise HostedProtocolError("Hosted response exceeds the size limit")
    return body


class HostedClient:
    def __init__(self, instance: Instance, *, transport=None):
        self.client = httpx.AsyncClient(
            base_url=instance.url, headers={"Authorization": f"Bearer {instance.token}"},
            follow_redirects=False, trust_env=False, transport=transport,
            timeout=httpx.Timeout(10.0, connect=3.0, pool=3.0),
        )

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        await self.client.aclose()

    async def _rpc(self, method, params, *, stream=False):
        request_id = uuid4().hex
        payload = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
        async with asyncio.timeout(15), self.client.stream("POST", "/a2a", json=payload) as response:
            response.raise_for_status()
            if stream and response.headers.get("content-type", "").startswith("text/event-stream"):
                data = bytearray()
                # Only the durable acceptance frame is needed. Subsequent events are fetched by cursor.
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > 1024 * 1024:
                        raise HostedProtocolError("Hosted submission frame exceeds the size limit")
                    lines = bytes(data).replace(b"\r\n", b"\n").split(b"\n\n")
                    frames = [line[5:].strip() for frame in lines[:-1] for line in frame.splitlines()
                              if line.startswith(b"data:")]
                    if frames:
                        decoded = json.loads(frames[0])
                        break
                else:
                    raise HostedProtocolError("Missing hosted task acceptance")
            else:
                decoded = json.loads(await _bounded_body(response, 1024 * 1024))
        if isinstance(decoded, dict) and decoded.get("id") == request_id:
            error = decoded.get("error")
            if isinstance(error, dict) and error.get("code") == -32010 and method == "nexent.hosted.readEvents":
                raise HostedEventsExpired("The hosted task event history has expired")
        if (not isinstance(decoded, dict) or decoded.get("id") != request_id or decoded.get("jsonrpc") != "2.0"
                or "error" in decoded or not isinstance(decoded.get("result"), dict)):
            raise HostedProtocolError("Invalid hosted RPC response")
        return decoded["result"]

    async def ready(self):
        for endpoint in ("/health/ready", "/.well-known/agent-card.json"):
            async with asyncio.timeout(5), self.client.stream("GET", endpoint) as response:
                response.raise_for_status()
                raw = await _bounded_body(response, 128 * 1024)
        card = json.loads(raw)
        if not isinstance(card, dict) or not isinstance(card.get("capabilities"), dict):
            raise HostedProtocolError("Invalid hosted Agent Card")
        capabilities = card["capabilities"]
        extensions = capabilities.get("extensions")
        if not isinstance(extensions, list):
            raise HostedProtocolError("Hosted capabilities are missing")
        protocols = card.get("supportedInterfaces")
        if not isinstance(protocols, list) or not any(
            isinstance(interface, dict) and interface.get("protocolBinding") == "JSONRPC"
            and interface.get("protocolVersion") == "1.0" for interface in protocols
        ):
            raise HostedProtocolError("A2A JSON-RPC 1.0 is required")
        if capabilities.get("streaming") is not True or not any(
            isinstance(item, dict) and item.get("uri") == "urn:nexent:hosted:v1" for item in extensions
        ):
            raise HostedProtocolError("The instance does not implement the hosted v1 contract")

    async def lookup(self, context_id, message_id):
        receipt = await self._rpc("nexent.hosted.resolveSubmission", {"contextId": context_id, "messageId": message_id})
        if receipt.get("state") == "missing":
            return None
        if receipt.get("state") != "accepted" or not isinstance(receipt.get("taskId"), str) or not 0 < len(receipt["taskId"]) <= 256:
            raise HostedUnconfirmed("Hosted submission state is unknown")
        return receipt["taskId"]

    async def submit(self, context_id, message_id, question):
        accepted = await self.lookup(context_id, message_id)
        if accepted is not None:
            return accepted
        try:
            result = await self._rpc("SendStreamingMessage", {"message": {
                "messageId": message_id, "contextId": context_id, "role": "ROLE_USER", "parts": [{"text": question}],
            }}, stream=True)
            task = result.get("task")
            if (isinstance(task, dict) and isinstance(task.get("id"), str) and 0 < len(task["id"]) <= 256
                    and task.get("contextId") == context_id):
                return task["id"]
        except (httpx.HTTPError, TimeoutError, ValueError, HostedProtocolError):
            pass
        # A transport failure after sending cannot authorize a second prompt.
        accepted = await self.lookup(context_id, message_id)
        if accepted is None:
            raise HostedUnconfirmed("Hosted submission acknowledgement is unavailable")
        return accepted

    async def cancel(self, task_id):
        return await self._rpc("CancelTask", {"id": task_id})

    async def terminal_status(self, task_id):
        result = await self._rpc("GetTask", {"id": task_id})
        state = result.get("status", {}).get("state")
        return {
            "TASK_STATE_COMPLETED": "completed", "TASK_STATE_FAILED": "failed", "TASK_STATE_CANCELED": "stopped",
            "TASK_STATE_REJECTED": "failed",
        }.get(state)

    async def page(self, task_id, after_seq):
        result = await self._rpc("nexent.hosted.readEvents", {"taskId": task_id, "afterSeq": after_seq, "limit": 32})
        if not isinstance(result.get("events"), list) or len(result["events"]) > 32:
            raise HostedProtocolError("Invalid hosted event page")
        events = [HostedEvent.model_validate(item) for item in result["events"]]
        sequence = after_seq
        for event in events:
            if event.seq != sequence + 1:
                raise HostedProtocolError("Hosted event sequence is incomplete")
            sequence = event.seq
        terminal = result.get("terminal")
        at_recorded_terminal = bool(events and events[-1].kind == "terminal")
        if (type(result.get("nextSeq")) is not int or result["nextSeq"] != sequence or type(terminal) is not bool
                or (events and terminal != at_recorded_terminal) or (not events and terminal and not after_seq)
                or any(event.kind == "terminal" for event in events[:-1])):
            raise HostedProtocolError("Invalid hosted event cursor")
        return EventPage(events, terminal)


async def follow_task(client, task_id, emit, stopping, *, timeout=1800.0, cancel_grace=30.0):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    cursor = 0
    cancelling = False
    while loop.time() < deadline:
        if not cancelling and await stopping():
            cancelling = True
            deadline = min(deadline, loop.time() + cancel_grace)
            try:
                await client.cancel(task_id)
            except (TimeoutError, httpx.HTTPError):
                # The remote end may have accepted a CancelTask whose reply was lost.
                pass
        try:
            events, terminal = await client.page(task_id, cursor)
        except (TimeoutError, httpx.TransportError):
            await asyncio.sleep(0.25)
            continue
        for event in events:
            if event.kind == "terminal":
                if event.status not in {"completed", "stopped", "failed"}:
                    raise HostedProtocolError("Invalid hosted task terminal")
                return event.status
            await emit(event)
            cursor = event.seq
        if terminal:
            # A cursor exactly at the high-water mark can return an empty, already-finished page.
            status = await client.terminal_status(task_id)
            if status is None:
                raise HostedProtocolError("Hosted task end does not match the recorded terminal")
            return status
        if not events:
            await asyncio.sleep(0.25)
    if not cancelling:
        await client.cancel(task_id)
    confirmed = await client.terminal_status(task_id)
    if confirmed in {"failed", "stopped"}:
        return confirmed
    # A completed status without its final response cannot be published as a successful conversation.
    raise HostedUnconfirmed("Hosted task termination or final output is unconfirmed")
