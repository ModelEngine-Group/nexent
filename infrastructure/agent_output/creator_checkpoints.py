# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Incremental, ordered persistence of creator SSE output."""

import asyncio
import json
import time

from infrastructure.agent_output.creator_events import CreatorAnswer, creator_event_content, creator_terminal_status
from nexent.core.concurrency import run_blocking


CHECKPOINT_BOUNDARIES = frozenset({"nl2a", "nl2a_state", "error", "done"})


def _valid_chunks(frame):
    for line in frame.splitlines():
        if not line.startswith("data: "):
            continue
        try:
            chunk = json.loads(line[6:])
        except json.JSONDecodeError:
            continue
        if isinstance(chunk, dict) and isinstance(chunk.get("type"), str):
            yield chunk


def _checkpoint_unit(chunk, message_id, index):
    chunk["unit_index"] = index
    content = chunk.get("content", "")
    if chunk["type"] == "nl2a":
        payload = json.loads(content) if isinstance(content, str) else dict(content)
        payload.setdefault("card_id", f"{message_id}:{index}")
        content = chunk["content"] = json.dumps(payload, ensure_ascii=False)
    if not isinstance(content, str):
        content = json.dumps(content, ensure_ascii=False)
    return {
        "unit_index": index,
        "unit_type": chunk["type"],
        "unit_content": creator_event_content(chunk, content),
        "tool_call_id": chunk.get("tool_call_id"),
        "invocation_id": chunk.get("invocation_id"),
    }


class _CheckpointBatch:
    """Keep the durable units and their answer projection in the same order."""

    def __init__(self, message_id, conversation_id, user_id, *, write_checkpoint, dispatch):
        self.write_checkpoint = write_checkpoint
        self.dispatch = dispatch
        self.message_id = message_id
        self.conversation_id = conversation_id
        self.user_id = user_id
        self.pending = []
        self.answer = CreatorAnswer()
        self.index = 0
        self.status = "completed"
        self.last_flush = time.monotonic()

    def append(self, chunk):
        self.pending.append(_checkpoint_unit(chunk, self.message_id, self.index))
        self.index += 1
        self.answer.push(chunk)
        outcome = creator_terminal_status(chunk)
        if outcome:
            self.status = outcome
        if outcome == "completed":
            self.answer.content = str(chunk.get("final_content") or "")

    def fail(self):
        self.status = "failed"
        self.pending.append({
            "unit_index": self.index,
            "unit_type": "error",
            "unit_content": "Creator execution failed.",
        })

    def should_flush(self, chunks):
        return (
            len(self.pending) >= 64
            or time.monotonic() - self.last_flush >= 0.25
            or any(chunk["type"] in CHECKPOINT_BOUNDARIES for chunk in chunks)
        )

    async def flush(self, state):
        # Submit a snapshot. A cancelled caller must settle this write before
        # its terminal flush can touch the batch again.
        write = asyncio.create_task(
            self.dispatch(
                "creator-checkpoint",
                self.write_checkpoint,
                self.message_id,
                self.conversation_id,
                self.user_id,
                list(self.pending),
                self.answer.content,
                state,
            )
        )
        try:
            await asyncio.shield(write)
        except asyncio.CancelledError:
            await write
            self._acknowledge_write()
            raise
        self._acknowledge_write()

    def _acknowledge_write(self):
        self.pending.clear()
        self.last_flush = time.monotonic()


async def checkpoint_creator_stream(
    stream, *, message_id, conversation_id, user_id, write_checkpoint, dispatch=run_blocking,
):
    batch = _CheckpointBatch(
        message_id, conversation_id, user_id, write_checkpoint=write_checkpoint, dispatch=dispatch,
    )
    try:
        async for frame in stream:
            chunks = []
            for chunk in _valid_chunks(frame):
                batch.append(chunk)
                chunks.append(chunk)
            # Persist interaction boundaries before publishing and batch token deltas.
            if batch.should_flush(chunks):
                await batch.flush("streaming")
            for chunk in chunks:
                yield "data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n"
    except (asyncio.CancelledError, GeneratorExit):
        batch.status = "stopped"
        raise
    except Exception:
        batch.fail()
        raise
    finally:
        await batch.flush(batch.status)
