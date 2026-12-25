# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Incremental JSON scalar decoding without materializing large OTLP strings."""

from __future__ import annotations

import codecs
import hashlib
import json
import math
import os
import re

from nexent.monitor.trajectory.io import TrajectoryCorrupt
from nexent.monitor.trajectory.text_index import STRIDE, TextIndex, file_stamp, text_index

SPECIAL = re.compile(rb'["\\\x00-\x1f]')
PREVIEW_BYTES = 16 * 1024
READ_CHECKPOINT = object()
# Conservative space for a deferred Text object and its source coordinates.
TEXT_REFERENCE_BYTES = 512


class TrajectoryReadBudgetExceeded(RuntimeError):
    """A valid input can exceed the reader's bounded memory or value budget."""


def _finish(steps):
    """Run a resumable parse synchronously and return its final value."""
    try:
        while True:
            next(steps)
    except StopIteration as done:
        return done.value


class Text(str):
    """A bounded preview with source coordinates and decoded lengths."""

    def __new__(cls, preview, *, start, end, byte_count, char_count, digest=None):
        obj = super().__new__(cls, preview)
        obj.start, obj.end = start, end
        obj.byte_count, obj.char_count = byte_count, char_count
        obj.digest = digest
        return obj

    def without_preview(self):
        return Text(
            "",
            start=self.start,
            end=self.end,
            byte_count=self.byte_count,
            char_count=self.char_count,
            digest=self.digest,
        )


class JSONReader:
    """Use a fixed input buffer, depth/value limits and a bounded preview budget."""

    def __init__(self, fd, length, *, start=0, buffer_size=65536, check=None):
        self.fd, self.length, self.pos = fd, length, start
        self.buffer_size, self.check = buffer_size, check or (lambda: None)
        self.buffer, self.index = b"", 0
        self.values, self.retained = 0, 0
        self._stamp = None

    def _read(self, size, offset):
        return os.pread(self.fd, size, offset)

    def peek(self):
        if self.index == len(self.buffer) and self.pos < self.length:
            self.check()
            if not self.buffer and self.length - self.pos >= STRIDE:
                # A resumable reader binds its descriptor only at the first read.
                self._stamp = file_stamp(self.fd)
            self.buffer = self._read(min(self.buffer_size, self.length - self.pos), self.pos)
            self.index = 0
            if not self.buffer:
                raise TrajectoryCorrupt("Confirmed JSON prefix is missing")
        return (
            self.buffer[self.index : self.index + 1] if self.pos < self.length else b""
        )

    def take(self):
        value = self.peek()
        if not value:
            raise TrajectoryCorrupt("Unexpected end of JSON")
        self.index += 1
        self.pos += 1
        return value

    def _peek_steps(self):
        # Pause before the next read so callers may release and rebind the
        # descriptor and budget callback while the parser stack is suspended.
        if self.buffer and self.index == len(self.buffer) and self.pos < self.length:
            yield READ_CHECKPOINT
        return self.peek()

    def _take_steps(self):
        if self.index == len(self.buffer):
            yield from self._peek_steps()
        return self.take()

    def whitespace(self):
        _finish(self._whitespace_steps())

    def _whitespace_steps(self):
        while (byte := (yield from self._peek_steps())) and byte in b" \t\r\n":
            self.take()
        return byte

    def string_parts(self, *, skip=0):
        """Stream a string, optionally starting at a decoded UTF-8 byte offset."""
        start, position, index = self.pos, 0, None
        if skip >= STRIDE:
            stamp = file_stamp(self.fd)
            if stamp is not None:
                index = text_index(stamp, start, self.length)
                position, raw = index.locate(skip, start)
                if position:
                    self.pos, self.buffer, self.index = raw, b"", 0
        decoder = codecs.getincrementaldecoder("utf8")("strict")
        for part in self._string_part_steps(decoder, continuation=bool(position)):
            if part is READ_CHECKPOINT:
                continue
            if position >= skip:
                yield part
                continue
            data = part.encode()
            local = skip - position
            position += len(data)
            if index is not None and position >= index.next_point:
                index.record(position, self.pos - len(decoder.getstate()[0]))
            if local < len(data):
                try:
                    yield data[local:].decode()
                except UnicodeDecodeError as error:
                    raise ValueError("Text offset splits a codepoint") from error
        if position < skip:
            raise ValueError("Text offset exceeds source")

    def _string_part_steps(self, decoder, *, continuation=False):
        if not continuation and (yield from self._take_steps()) != b'"':
            raise TrajectoryCorrupt("Expected a JSON string")
        while True:
            if not (yield from self._peek_steps()):
                raise TrajectoryCorrupt("Unterminated JSON string")
            match = SPECIAL.search(self.buffer, self.index)
            end = match.start() if match else len(self.buffer)
            if end > self.index:
                raw = self.buffer[self.index : end]
                self.pos += len(raw)
                self.index = end
                text = decoder.decode(raw)
                if text:
                    yield text
                continue
            byte = self.take()
            if byte == b'"':
                tail = decoder.decode(b"", final=True)
                if tail:
                    yield tail
                return
            if byte != b"\\":
                raise TrajectoryCorrupt("Unescaped JSON control character")
            decoder.decode(b"", final=True)
            decoder.reset()
            escape = yield from self._take_steps()
            if escape == b"u":
                code = yield from self._unicode_steps()
                if 0xD800 <= code <= 0xDBFF:
                    if (yield from self._take_steps()) != b"\\" or (yield from self._take_steps()) != b"u":
                        raise TrajectoryCorrupt("Unpaired JSON surrogate")
                    low = yield from self._unicode_steps()
                    if not 0xDC00 <= low <= 0xDFFF:
                        raise TrajectoryCorrupt("Invalid JSON surrogate pair")
                    code = 0x10000 + ((code - 0xD800) << 10) + low - 0xDC00
                elif 0xDC00 <= code <= 0xDFFF:
                    raise TrajectoryCorrupt("Unpaired JSON surrogate")
                yield chr(code)
            else:
                decoded = {
                    b'"': '"',
                    b"\\": "\\",
                    b"/": "/",
                    b"b": "\b",
                    b"f": "\f",
                    b"n": "\n",
                    b"r": "\r",
                    b"t": "\t",
                }.get(escape)
                if decoded is None:
                    raise TrajectoryCorrupt("Invalid JSON escape")
                yield decoded

    def _unicode_steps(self):
        if self.index + 4 <= len(self.buffer):
            raw = self.buffer[self.index : self.index + 4]
            self.index += 4
            self.pos += 4
        else:
            raw = bytearray()
            for _ in range(4):
                raw.extend((yield from self._take_steps()))
        if not re.fullmatch(rb"[0-9a-fA-F]{4}", raw):
            raise TrajectoryCorrupt("Invalid JSON unicode escape")
        return int(raw, 16)

    def string(self):
        return _finish(self._string_steps())

    def _string_steps(self):
        start = self.pos
        preview, size, chars, kept = [], 0, 0, 0
        preview_full = False
        digest = hashlib.sha256()
        index, next_point = None, STRIDE
        decoder = codecs.getincrementaldecoder("utf8")("strict")
        for part in self._string_part_steps(decoder):
            if part is READ_CHECKPOINT:
                yield READ_CHECKPOINT
                continue
            encoded = part.encode("utf8")
            digest.update(encoded)
            size += len(encoded)
            chars += len(part)
            if size >= next_point:
                if index is None:
                    index = TextIndex()
                # The decoder may own a partial multi-byte suffix at buffer end.
                next_point = index.record(size, self.pos - len(decoder.getstate()[0]))
            if not preview_full and kept < PREVIEW_BYTES:
                prefix = encoded[: PREVIEW_BYTES - kept].decode("utf8", errors="ignore")
                preview.append(prefix)
                kept += len(prefix.encode())
                preview_full = len(prefix.encode()) < len(encoded)
        self.retained += kept
        if self.retained > 16 * 1024 * 1024:
            raise TrajectoryReadBudgetExceeded("JSON preview budget exceeded")
        if index is not None and self._stamp is not None and self._stamp == file_stamp(self.fd):
            text_index(self._stamp, start, self.pos).publish(index)
        return Text(
            "".join(preview),
            start=start,
            end=self.pos,
            byte_count=size,
            char_count=chars,
            digest=digest.hexdigest(),
        )

    def value(self, depth=0):
        return _finish(self._value_steps(depth))

    def _value_steps(self, depth):
        first = yield from self._whitespace_steps()
        self.values += 1
        if self.values > 500_000:
            raise TrajectoryReadBudgetExceeded("JSON value budget exceeded")
        if depth > 64:
            raise TrajectoryCorrupt("JSON structure budget exceeded")
        if first == b'"':
            return (yield from self._string_steps())
        if first in (b"{", b"["):
            self.take()
            obj = {} if first == b"{" else []
            closing = b"}" if first == b"{" else b"]"
            if (yield from self._whitespace_steps()) == closing:
                self.take()
                return obj
            while True:
                if first == b"{":
                    yield from self._whitespace_steps()
                    key = yield from self._string_steps()
                    if key.byte_count > 1024 or key in obj:
                        raise TrajectoryCorrupt("Invalid or duplicate JSON key")
                    yield from self._whitespace_steps()
                    if self.take() != b":":
                        raise TrajectoryCorrupt("Expected JSON colon")
                    obj[str(key)] = yield from self._value_steps(depth + 1)
                else:
                    obj.append((yield from self._value_steps(depth + 1)))
                yield from self._whitespace_steps()
                separator = self.take()
                if separator == closing:
                    return obj
                if separator != b",":
                    raise TrajectoryCorrupt("Invalid JSON separator")
        token = bytearray()
        while (byte := (yield from self._peek_steps())) and byte not in b",]} \t\r\n":
            token.extend(self.take())
            if len(token) > 128:
                raise TrajectoryCorrupt("Invalid JSON scalar")
        try:
            result = json.loads(
                token, parse_constant=lambda _: (_ for _ in ()).throw(ValueError())
            )
            if isinstance(result, (list, dict, str)) or (
                isinstance(result, float) and not math.isfinite(result)
            ):
                raise ValueError()
            return result
        except (ValueError, TypeError, UnicodeError) as exc:
            raise TrajectoryCorrupt("Invalid JSON scalar") from exc

    def requests(self):
        for step in self.request_steps():
            if step is not READ_CHECKPOINT:
                yield step

    def request_steps(self):
        """Yield complete requests and READ_CHECKPOINT before each subsequent buffer."""
        while (yield from self._whitespace_steps()):
            self.retained = self.values = 0
            yield (yield from self._value_steps(0))


def read_text(fd, start, end, *, offset=0, limit=1024 * 1024, check=None):
    """Select decoded UTF-8 bytes, returning only whole Unicode codepoints."""
    if (
        type(offset) is not int
        or offset < 0
        or type(limit) is not int
        or not 4 <= limit <= 1024 * 1024
    ):
        raise ValueError("Invalid text range")
    reader = JSONReader(fd, end, start=start, check=check)
    result = select_text(reader.string_parts(skip=offset), offset=0, limit=limit)
    return {**result, "offset": offset, "next_offset": offset + result["next_offset"]}


def select_text(strings, *, offset, limit):
    """Apply a UTF-8 byte range to an incremental text source."""
    position, parts, selected = 0, [], 0
    for text in strings:
        encoded = text.encode("utf8")
        following = position + len(encoded)
        if following > offset and selected < limit:
            local = max(0, offset - position)
            try:
                tail = encoded[local:].decode("utf8")
            except UnicodeError as exc:
                raise ValueError("Text offset splits a codepoint") from exc
            prefix = tail.encode()[: limit - selected].decode("utf8", errors="ignore")
            parts.append(prefix)
            selected += len(prefix.encode())
            if len(prefix.encode()) < len(tail.encode()):
                break
        position = following
        if selected >= limit:
            break
    if position < offset and selected == 0:
        raise ValueError("Text offset exceeds source")
    return {"text": "".join(parts), "offset": offset, "next_offset": offset + selected}
