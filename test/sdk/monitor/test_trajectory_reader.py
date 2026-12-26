# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Incremental archive parsing can pause between buffers without replaying input."""

import hashlib
import json
import os

import pytest

from nexent.monitor.trajectory.bodies import body_strings
from nexent.monitor.trajectory.io import TrajectoryCorrupt
from nexent.monitor.trajectory.reader import (
    PREVIEW_BYTES,
    READ_CHECKPOINT,
    JSONReader,
    Text,
    TrajectoryReadBudgetExceeded,
    read_text,
)
from nexent.monitor.trajectory.text_index import TextIndex, file_stamp, text_index


class RecordingReader(JSONReader):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.reads = []
        self.digest = hashlib.sha256()

    def _read(self, size, offset):
        raw = super()._read(size, offset)
        self.reads.append((offset, len(raw)))
        self.digest.update(raw)
        return raw


@pytest.mark.parametrize("ensure_ascii", [False, True])
def test_single_large_request_pauses_before_each_read_and_preserves_text(tmp_path, ensure_ascii):
    body = '汉😀\\"\n' * 24_000
    raw = json.dumps({"body": body}, ensure_ascii=ensure_ascii).encode()
    path = tmp_path / "archive"
    path.write_bytes(raw)
    with path.open("rb") as stream:
        reader = RecordingReader(stream.fileno(), len(raw))
        steps = reader.request_steps()
        for expected in range(reader.buffer_size, len(raw), reader.buffer_size):
            assert next(steps) is READ_CHECKPOINT
            assert reader.pos == expected
            assert reader.reads[-1] == (expected - reader.buffer_size, reader.buffer_size)
        (result,) = steps
        text = result["body"]
        assert isinstance(text, Text)
        assert text == body.encode()[:PREVIEW_BYTES].decode(errors="ignore")
        assert text.char_count == len(body)
        assert text.byte_count == len(body.encode())
        assert text.digest == hashlib.sha256(body.encode()).hexdigest()
        assert read_text(stream.fileno(), text.start, text.end)["text"] == body
        assert reader.digest.digest() == hashlib.sha256(raw).digest()


def test_nested_arrays_and_whitespace_yield_progress_before_request_completion(tmp_path):
    value = [{"a": [i, False, None]} for i in range(5_000)]
    raw = b" " * 1_200 + json.dumps(value).encode() + b"\n{}\nnull\n"
    path = tmp_path / "archive"
    path.write_bytes(raw)
    with path.open("rb") as stream:
        reader = JSONReader(stream.fileno(), len(raw), buffer_size=137)
        positions, requests = [], []
        for step in reader.request_steps():
            if step is READ_CHECKPOINT:
                positions.append(reader.pos)
            else:
                requests.append(step)
        assert positions == list(range(137, len(raw), 137))
        assert requests == [value, {}, None]
        assert reader.values == 1 and reader.retained == 0
        assert list(JSONReader(stream.fileno(), len(raw), buffer_size=131).requests()) == requests


@pytest.mark.parametrize("buffer_size", [1, 2, 7, 13])
def test_resume_with_reopened_descriptor_and_new_budget_check(tmp_path, buffer_size):
    raw = b'{"k":"\xe6\xb1\x89\\uD83D\\uDE00\\n","v":true}'
    path = tmp_path / "archive"
    path.write_bytes(raw)
    checks = []
    with path.open("rb") as stream, path.open("rb") as reopened:
        reader = RecordingReader(
            stream.fileno(), len(raw), buffer_size=buffer_size, check=lambda: checks.append("initial")
        )
        steps = reader.request_steps()
        assert next(steps) is READ_CHECKPOINT
        assert checks == ["initial"]
        stream.close()
        reader.fd = reopened.fileno()
        reader.check = lambda: checks.append("resumed")
        requests = [step for step in steps if step is not READ_CHECKPOINT]
        assert requests == [{"k": "汉😀\n", "v": True}]
        assert checks == ["initial"] + ["resumed"] * (len(reader.reads) - 1)
        assert reader.digest.digest() == hashlib.sha256(raw).digest()


def test_budget_check_can_stop_resume_before_the_next_read(tmp_path):
    raw = b'{"key":"value"}'
    path = tmp_path / "archive"
    path.write_bytes(raw)

    def cancelled():
        raise TimeoutError("cancelled")

    with path.open("rb") as stream:
        reader = RecordingReader(stream.fileno(), len(raw), buffer_size=5)
        steps = reader.request_steps()
        assert next(steps) is READ_CHECKPOINT
        reader.check = cancelled
        with pytest.raises(TimeoutError, match="cancelled"):
            next(steps)
        assert reader.reads == [(0, 5)]


def test_incomplete_utf8_is_rejected_across_buffers(tmp_path):
    raw = b'"\xe6\xb1"'
    path = tmp_path / "archive"
    path.write_bytes(raw)
    with path.open("rb") as stream, pytest.raises(UnicodeDecodeError):
        for step in JSONReader(stream.fileno(), len(raw), buffer_size=1).request_steps():
            assert step is READ_CHECKPOINT


@pytest.mark.parametrize(
    "raw, message",
    [
        (b'{"k":"\\uD800\\u0041"}', "surrogate pair"),
        (b'{"k":"abc', "Unterminated"),
        (b'{"k":2,"k":4}', "duplicate"),
        (b'{"k":[1,2', "end of JSON"),
        (b"[" * 66 + b"0" + b"]" * 66, "structure budget"),
    ],
)
def test_malformed_input_never_emits_a_partial_request(tmp_path, raw, message):
    path = tmp_path / "archive"
    path.write_bytes(raw)
    with path.open("rb") as stream, pytest.raises(TrajectoryCorrupt, match=message):
        for step in JSONReader(stream.fileno(), len(raw), buffer_size=2).request_steps():
            assert step is READ_CHECKPOINT


@pytest.mark.parametrize("counter, bound", [("values", 500_000), ("retained", 16 * 1024 * 1024)])
def test_pausing_inside_one_request_does_not_reset_limits(tmp_path, counter, bound):
    raw = b'["a","b"]'
    path = tmp_path / "archive"
    path.write_bytes(raw)
    with path.open("rb") as stream:
        reader = JSONReader(stream.fileno(), len(raw), buffer_size=5)
        steps = reader.request_steps()
        assert next(steps) is READ_CHECKPOINT
        setattr(reader, counter, bound)
        with pytest.raises(TrajectoryReadBudgetExceeded):
            next(steps)


def test_legacy_scalar_and_parts_apis_do_not_expose_checkpoints(tmp_path):
    raw = b'  "a\\t\\uD83D\\uDE00" 12'
    path = tmp_path / "archive"
    path.write_bytes(raw)
    with path.open("rb") as stream:
        reader = JSONReader(stream.fileno(), len(raw), buffer_size=1)
        reader.whitespace()
        assert reader.string() == "a\t😀"
        assert reader.value() == 12
        parts = JSONReader(stream.fileno(), len(raw), start=2, buffer_size=1).string_parts()
        assert "".join(parts) == "a\t😀"


MIB = 1024 * 1024


@pytest.fixture(autouse=True)
def isolated_index():
    text_index.cache_clear()
    yield
    text_index.cache_clear()


@pytest.fixture
def reads(monkeypatch):
    calls = []
    pread = os.pread

    def record(fd, size, offset):
        calls.append((offset, size))
        return pread(fd, size, offset)

    monkeypatch.setattr("nexent.monitor.trajectory.reader.os.pread", record)
    return calls


@pytest.mark.parametrize("prepare", [True, False], ids=["progressive", "cold-replica"])
def test_tail_requests_do_not_replay_the_json_prefix(tmp_path, reads, prepare):
    path = tmp_path / "archive"
    prefix = b'{"body":"'
    raw = prefix + b"\\u0041" + b"x" * (5 * MIB) + b'\\uD83D\\uDE00end"}'
    path.write_bytes(raw)
    start, end, offset = len(prefix) - 1, len(raw) - 1, 5 * MIB + 1
    if prepare:
        with path.open("rb") as stream:
            (request,) = JSONReader(stream.fileno(), len(raw)).requests()
            assert request["body"].byte_count == offset + 7
    with path.open("rb") as stream:
        fd = stream.fileno()
        for attempt in range(2):
            reads.clear()
            result = read_text(fd, start, end, offset=offset, limit=7)
            assert result == {"text": "😀end", "offset": offset, "next_offset": offset + 7}
            if prepare or attempt:
                assert reads[0][0] > 3 * MIB
                assert sum(size for _, size in reads) < 2 * MIB
        reads.clear()
        assert "".join(body_strings(None, fd, {"start": start, "end": end}, lambda: None, skip=offset)) == "😀end"
        assert reads[0][0] > 3 * MIB
        with pytest.raises(ValueError, match="splits a codepoint"):
            read_text(fd, start, end, offset=offset + 1)
        with pytest.raises(ValueError, match="exceeds source"):
            read_text(fd, start, end, offset=offset + 8)
        assert read_text(fd, start, end, offset=offset + 7)["text"] == ""

        def cancelled():
            raise TimeoutError("cancelled")

        with pytest.raises(TimeoutError, match="cancelled"):
            read_text(fd, start, end, offset=offset, check=cancelled)


@pytest.mark.parametrize(
    "before, buffer_size",
    [
        (b"x" * MIB, MIB + 3),
        (b"x" * (MIB - 4) + b"\\uD83D\\uDE03", MIB + 1),
        (b"x" * (MIB - 1) + b"\\n", MIB + 1),
    ],
    ids=["partial-utf8", "surrogate-pair", "escaped-newline"],
)
def test_resume_at_whole_characters_across_raw_buffer_boundaries(tmp_path, reads, before, buffer_size):
    raw = b'"' + before + '😀尾'.encode() + b'"'
    path = tmp_path / "archive"
    path.write_bytes(raw)
    with path.open("rb") as stream:
        fd = stream.fileno()
        text = JSONReader(fd, len(raw), buffer_size=buffer_size).string()
        assert text.byte_count == MIB + 7
        reads.clear()
        assert read_text(fd, 0, len(raw), offset=MIB, limit=6) == {
            "text": "😀", "offset": MIB, "next_offset": MIB + 4,
        }
        assert reads[0][0] == 1 + len(before)
        with pytest.raises(ValueError, match="splits a codepoint"):
            read_text(fd, 0, len(raw), offset=MIB + 1)


def test_replaced_same_size_file_does_not_reuse_an_old_decoded_offset(tmp_path, reads):
    path = tmp_path / "archive"
    raw = b'"' + b"x" * (MIB - 1) + b'\\u0041abcde"'
    path.write_bytes(raw)
    with path.open("rb") as stream:
        JSONReader(stream.fileno(), len(raw)).string()
    new = tmp_path / "replacement"
    new.write_bytes(b'"' + b"x" * MIB + b'0123456789"')
    assert new.stat().st_size == len(raw)
    new.replace(path)
    with path.open("rb") as stream:
        reads.clear()
        assert read_text(stream.fileno(), 0, len(raw), offset=MIB)["text"] == "0123456789"
        assert reads[0][0] == 0


def test_unavailable_file_identity_falls_back_to_streaming(tmp_path, reads, monkeypatch):
    path = tmp_path / "archive"
    raw = b'"' + b"x" * MIB + b'tail"'
    path.write_bytes(raw)
    with path.open("rb") as stream:
        fd = stream.fileno()
        JSONReader(fd, len(raw)).string()
        assert file_stamp(-1) is None
        monkeypatch.setattr("nexent.monitor.trajectory.reader.file_stamp", lambda _: None)
        reads.clear()
        assert read_text(fd, 0, len(raw), offset=MIB)["text"] == "tail"
        assert reads[0][0] == 0


def test_index_coarsens_and_preserves_furthest_progress_across_readers(monkeypatch):
    monkeypatch.setattr("nexent.monitor.trajectory.text_index._MAX_POINTS", 4)
    index = TextIndex()
    for point in range(1, 7):
        index.record(point * MIB, point * MIB + 1)
    assert index.locate(MIB, 0) == (0, 0)
    assert index.locate(2 * MIB + 7, 0) == (2 * MIB, 2 * MIB + 1)
    assert index.record(MIB, 13) == 8 * MIB
    index.publish(TextIndex())
    assert index.locate(6 * MIB, 0) == (6 * MIB, 6 * MIB + 1)
    for start in range(70):
        text_index((1, 2, 100, 4, 5), start, 100)
    assert text_index.cache_info().currsize == 64
