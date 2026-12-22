# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Conversation-local storage for repeated model request content."""

from __future__ import annotations

import codecs
import hashlib
import json
import os
import re
import time
from uuid import uuid4

from nexent.monitor.trajectory.io import TrajectoryCorrupt, prefix_hash, write_all
from nexent.monitor.trajectory.reader import JSONReader, Text

INPUT = "input.value"
OUTPUT = "output.value"
RAW = "nexent.raw.value"
PREFIX = "\0nexent.body.v1:"
DIRECTORY = ".bodies"
READ_CHUNK_BYTES = 64 * 1024
MAX_RECIPE_BYTES = 1024 * 1024
BLOCK_ID = re.compile(r"[0-9a-f]{64}")
ITEM_FIELDS = frozenset({"messages", "tools", "input", "contents", "system", "instructions"})
CONTEXT_FIELDS = ITEM_FIELDS | {"items", "system_messages", "tail_messages"}


def _encode(value, *, spaced=False):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=not spaced,
        separators=None if spaced else (",", ":"), allow_nan=False,
    )


def _object(text):
    if not isinstance(text, str) or not text.startswith("{"):
        return None
    try:
        value = json.loads(text)
        return value if isinstance(value, dict) and _encode(value) == text else None
    except (ValueError, RecursionError):
        return None


def _block_part(value, blocks, *, spaced=False):
    payload = _encode(value, spaced=spaced).encode()
    key = hashlib.sha256(payload).hexdigest()
    blocks.setdefault(key, payload)
    return [key, len(payload)]


def _array_parts(items, blocks, *, spaced):
    parts = ["["]
    for index, item in enumerate(items):
        if index:
            parts.append(", " if spaced else ",")
        parts.append(_block_part(item, blocks, spaced=spaced))
    parts.append("]")
    return parts


def _request_parts(body, blocks, *, fields=ITEM_FIELDS, spaced=False):
    if isinstance(body, list):
        return _array_parts(body, blocks, spaced=spaced)
    comma, colon = (", ", ": ") if spaced else (",", ":")
    entries = body.items() if spaced else sorted(body.items())
    parts = ["{"]
    for index, (key, value) in enumerate(entries):
        parts.append((comma if index else "") + _encode(key) + colon)
        if key in fields and isinstance(value, list):
            parts.extend(_array_parts(value, blocks, spaced=spaced))
        elif key in fields:
            parts.append(_block_part(value, blocks, spaced=spaced))
        else:
            parts.append(_encode(value, spaced=spaced))
    parts.append("}")
    return parts


def _recipe(text, parts):
    data = text.encode()
    descriptor = f"{PREFIX}{len(data)}:{len(text)}:{hashlib.sha256(data).hexdigest()}:{_encode(parts)}"
    return descriptor if len(descriptor.encode()) <= MAX_RECIPE_BYTES else None


def _body_fields(name, attributes):
    if name == "model.attempt":
        return (INPUT, RAW)
    if name == "context.assemble":
        return (INPUT, OUTPUT)
    if (
        attributes.get("openinference.span.kind", {}).get("stringValue") == "CHAIN"
        and attributes.get("model.request_id", {}).get("stringValue")
    ):
        return (INPUT,)
    return ()


def _diagnostic_recipe(text, fields):
    if not isinstance(text, str) or not text.startswith(("{", "[")):
        return None, {}
    try:
        body = json.loads(text)
        # These captures use ordinary json.dumps; also accept compact canonical JSON.
        spaced = _encode(body, spaced=True) == text
        if not spaced and _encode(body) != text:
            return None, {}
        blocks = {}
        parts = _request_parts(body, blocks, fields=fields, spaced=spaced)
        recipe = _recipe(text, parts) if blocks else None
    except (ValueError, RecursionError):
        return None, {}
    return (recipe, blocks) if recipe is not None else (None, {})


def _attempt_recipes(attributes):
    input_text = attributes.get(INPUT, {}).get("stringValue")
    body = _object(input_text)
    if body is None:
        return {}, {}

    blocks = {}
    input_recipe = _recipe(input_text, _request_parts(body, blocks)) if body else None
    updates = {}
    if input_recipe is not None and blocks:
        updates[INPUT] = input_recipe
    else:
        blocks.clear()

    raw_text = attributes.get(RAW, {}).get("stringValue")
    raw = _object(raw_text)
    if raw is not None and "request" in raw and _encode(raw["request"]) == input_text:
        raw_blocks = {}
        parts = ["{"]
        for index, (key, value) in enumerate(sorted(raw.items())):
            parts.append(("," if index else "") + _encode(key) + ":")
            if key == "request":
                parts.append(None)
            elif key == "response":
                parts.append(_block_part(value, raw_blocks))
            else:
                parts.append(_encode(value))
        parts.append("}")
        raw_recipe = _recipe(raw_text, parts)
        if raw_recipe is not None:
            updates[RAW] = raw_recipe
            blocks.update(raw_blocks)
    return updates, blocks


def compact_request(span):
    """Encode fresh storage references without mutating incoming Span values."""
    attributes = {item["key"]: item["value"] for item in span.get("attributes", [])}
    name = span.get("name")
    if name == "model.attempt":
        updates, blocks = _attempt_recipes(attributes)
    else:
        updates, blocks = {}, {}
        item_fields = CONTEXT_FIELDS if name == "context.assemble" else ITEM_FIELDS
        for key in _body_fields(name, attributes):
            recipe, value_blocks = _diagnostic_recipe(attributes.get(key, {}).get("stringValue"), item_fields)
            if recipe is not None:
                updates[key] = recipe
                blocks.update(value_blocks)

    if updates:
        span["attributes"] = [
            {**item, "value": {"stringValue": updates[item["key"]]}}
            if item["key"] in updates else item
            for item in span["attributes"]
        ]
    return blocks, bool(updates)


def _open_body_file(storage, digest):
    try:
        return storage.open(f"{digest}.json", os.O_RDONLY)
    except FileNotFoundError:
        return storage.open(f"{digest}.block", os.O_RDONLY)


def write_blocks(directory, blocks):
    """Make blocks durable before the caller publishes confirmed references."""
    if not blocks:
        return
    with directory.child(DIRECTORY, create=True) as storage:
        for digest, payload in blocks.items():
            try:
                fd = _open_body_file(storage, digest)
            except FileNotFoundError:
                name = f"{digest}.json"
                temporary = f".tmp-{uuid4()}"
                fd = storage.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
                try:
                    write_all(fd, payload)
                    os.fsync(fd)
                    os.replace(temporary, name, src_dir_fd=storage.fd, dst_dir_fd=storage.fd)
                finally:
                    os.close(fd)
                    try:
                        os.unlink(temporary, dir_fd=storage.fd)
                    except FileNotFoundError:
                        pass
            else:
                try:
                    _verify_block(fd, len(payload), digest, check=None)
                finally:
                    os.close(fd)
        os.fsync(storage.fd)


def prune_blocks(directory, runs, deadline=None):
    """Reclaim only blocks outside every execution with a retained file."""
    try:
        storage = directory.child(DIRECTORY)
    except FileNotFoundError:
        return 0
    referenced = {key for run in runs if not run.get("file_deleted_at") for key in run.get("body_blocks", [])}
    count, size = 0, 0
    with storage, os.scandir(storage.fd) as entries:
        for entry in entries:
            if count >= 100 or (deadline is not None and time.monotonic() >= deadline):
                break
            stem, _, suffix = entry.name.rpartition(".")
            block = suffix in {"json", "block"} and BLOCK_ID.fullmatch(stem)
            abandoned = re.fullmatch(r"\.tmp-[0-9a-f-]{36}", entry.name)
            if (abandoned or (block and stem not in referenced)) and entry.is_file(follow_symlinks=False):
                size += entry.stat(follow_symlinks=False).st_size
                os.unlink(entry.name, dir_fd=storage.fd)
                count += 1
        if count:
            os.fsync(storage.fd)
    return size


class ArchivedText(Text):
    """Keep the recipe position in the bounded node cache and content cursor."""

    def __new__(cls, value, linked=None):
        try:
            byte_count, char_count, digest, _ = value[len(PREFIX):].split(":", 3)
            byte_count, char_count = int(byte_count), int(char_count)
            if not 0 <= char_count <= byte_count or not BLOCK_ID.fullmatch(digest):
                raise ValueError
        except ValueError as error:
            raise TrajectoryCorrupt("Invalid trajectory body recipe") from error
        item = super().__new__(
            cls, "", start=value.start, end=value.end,
            byte_count=byte_count, char_count=char_count, digest=digest,
        )
        item.linked = linked
        return item

    def without_preview(self):
        return self


def body_source(value):
    source = {"start": value.start, "end": value.end}
    if isinstance(value, ArchivedText):
        source["recipe"] = True
        if value.linked is not None:
            source["linked_input"] = {**body_source(value.linked), "bytes": value.linked.byte_count}
    return source


def body_locations(span):
    attributes = {item["key"]: item["value"] for item in span.get("attributes", [])}
    values = {
        key: attributes.get(key, {}).get("stringValue")
        for key in _body_fields(span.get("name"), attributes)
    }
    result = {
        key: ArchivedText(value) for key, value in values.items()
        if key != RAW and isinstance(value, Text) and value.startswith(PREFIX)
    }
    value = values.get(INPUT)
    raw = values.get(RAW)
    if isinstance(raw, Text) and raw.startswith(PREFIX):
        if not isinstance(value, Text):
            raise TrajectoryCorrupt("Trajectory raw request has no linked input")
        result[RAW] = ArchivedText(raw, linked=result.get(INPUT, value.without_preview()))
    return result


def _utf8_suffix(data, skip):
    try:
        return data[skip:].decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError("Text offset splits a codepoint") from error


def _verify_block(fd, length, digest, *, check):
    if os.fstat(fd).st_size != length or prefix_hash(fd, length, check=check).hexdigest() != digest:
        raise TrajectoryCorrupt("Trajectory body block checksum differs")


def _block_strings(directory, digest, length, skip, check, verify):
    with directory.child(DIRECTORY) as storage:
        fd = _open_body_file(storage, digest)
        try:
            verify(fd, length, digest, check=check)
            decoder = codecs.getincrementaldecoder("utf-8")()
            for chunk in file_chunks(fd, skip, length, check):
                check(size=len(chunk))
                text = decoder.decode(chunk)
                if text:
                    yield text
            tail = decoder.decode(b"", final=True)
            if tail:
                yield tail
        except UnicodeDecodeError as error:
            if skip:
                raise ValueError("Text offset splits a codepoint") from error
            raise TrajectoryCorrupt("Invalid UTF-8 in trajectory body block") from error
        finally:
            os.close(fd)


def body_strings(directory, fd, location, check, *, skip=0, verify=_verify_block):
    """Stream the decoded UTF-8 body represented by a trusted OTLP location."""
    source = body_source(location) if isinstance(location, Text) else location
    reader = JSONReader(fd, source["end"], start=source["start"], check=check)
    if not source.get("recipe"):
        for text in reader.string_parts():
            if not skip:
                yield text
                continue
            data = text.encode()
            if skip >= len(data):
                skip -= len(data)
                continue
            yield _utf8_suffix(data, skip)
            skip = 0
        if skip:
            raise ValueError("Text offset exceeds source")
        return

    chunks, size = [], 0
    for chunk in reader.string_parts():
        size += len(chunk.encode())
        if size > MAX_RECIPE_BYTES:
            raise TrajectoryCorrupt("Trajectory body recipe exceeds its limit")
        chunks.append(chunk)
    description = "".join(chunks)
    try:
        if not description.startswith(PREFIX):
            raise ValueError
        recipe = json.loads(description[len(PREFIX):].split(":", 3)[3])
        if not isinstance(recipe, list):
            raise ValueError
    except (ValueError, IndexError, RecursionError) as error:
        raise TrajectoryCorrupt("Invalid trajectory body recipe") from error
    for part in recipe:
        check()
        if isinstance(part, str):
            data = part.encode()
            if skip >= len(data):
                skip -= len(data)
                continue
            yield _utf8_suffix(data, skip) if skip else part
        elif part is None and "linked_input" in source:
            linked = source["linked_input"]
            if skip >= linked["bytes"]:
                skip -= linked["bytes"]
                continue
            yield from body_strings(directory, fd, linked, check, skip=skip, verify=verify)
        else:
            if (
                not isinstance(part, list) or len(part) != 2
                or not isinstance(part[0], str) or not BLOCK_ID.fullmatch(part[0])
                or type(part[1]) is not int or part[1] <= 0
            ):
                raise TrajectoryCorrupt("Invalid trajectory body block reference")
            digest, length = part
            if skip >= length:
                skip -= length
                continue
            yield from _block_strings(directory, digest, length, skip, check, verify)
        skip = 0
    if skip:
        raise ValueError("Text offset exceeds source")


def file_chunks(fd, start, end, check):
    while start < end:
        check()
        data = os.pread(fd, min(READ_CHUNK_BYTES, end - start), start)
        if not data:
            raise TrajectoryCorrupt("Trajectory file has no confirmed bytes at the requested offset")
        start += len(data)
        yield data


def inline_chunks(directory, fd, size, check, *, verify=_verify_block):
    """Recreate portable OTLP, preserving bytes outside the storage recipes."""
    offset = 0
    for request in JSONReader(fd, size, check=check).requests():
        locations = [
            value
            for resource in request.get("resourceSpans", [])
            for scope in resource.get("scopeSpans", [])
            for span in scope.get("spans", [])
            for value in body_locations(span).values()
        ]
        for value in sorted(locations, key=lambda body: body.start):
            yield from file_chunks(fd, offset, value.start, check)
            yield b'"'
            digest, byte_count = hashlib.sha256(), 0
            for part in body_strings(directory, fd, value, check, verify=verify):
                encoded = part.encode()
                byte_count += len(encoded)
                digest.update(encoded)
                yield json.dumps(part, ensure_ascii=False)[1:-1].encode()
            if byte_count != value.byte_count or digest.hexdigest() != value.digest:
                raise TrajectoryCorrupt("Restored trajectory body checksum differs")
            yield b'"'
            offset = value.end
    yield from file_chunks(fd, offset, size, check)
