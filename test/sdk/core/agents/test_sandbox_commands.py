# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Offline command grammar and per-operand access checks."""

import pytest
from nexent.core.agents.sandbox import command_spec as commands


@pytest.mark.parametrize("command,args,expected", [
    ("ls", ["-l", "-a", "inputs"], ("ls", "-l", "-a", "--", "inputs")),
    ("head", ["-n", "5", "inputs/表 1"], ("head", "-n", "5", "--", "inputs/表 1")),
    ("tail", ["outputs/-log"], ("tail", "--", "outputs/-log")),
    ("cat", ["-n", "inputs/a", "tmp/b"], ("cat", "-n", "--", "inputs/a", "tmp/b")),
    ("grep", ["-i", "-n", "-m", "8", "--", "-x", "inputs/a"],
     ("grep", "-F", "-i", "-n", "-m", "8", "--", "-x", "inputs/a")),
    ("grep", ["-F", "foo.bar", "outputs/-x"], ("grep", "-F", "--", "foo.bar", "outputs/-x")),
    ("wc", ["-l", "-w", "-c", "skills/data"], ("wc", "-l", "-w", "-c", "--", "skills/data")),
])
def test_read_request_rebuilds_arguments(command, args, expected):
    request = commands.prepare_command(command, args)
    assert request.argv == expected
    assert not request.mutating
    assert request.succeeded(0) and not request.succeeded(2)
    assert request.succeeded(1) is (command == "grep")


@pytest.mark.parametrize("command,args", [
    ("mkdir", ["-p", "tmp/folder/sub"]), ("touch", ["outputs/-file"]),
    ("cp", ["inputs/raw", "tmp/data"]), ("mv", ["tmp/data", "outputs/result"]),
    ("rm", ["tmp/data"]), ("rmdir", ["outputs/empty"]),
])
def test_mutations_use_structured_operands_only(command, args):
    request = commands.prepare_command(command, args)
    assert request.mutating and request.argv is None
    assert request.paths[-1] == args[-1]
    assert request.options == (("-p",) if command == "mkdir" else ())


@pytest.mark.parametrize("mode", ["create", "overwrite", "append"])
def test_write_body_is_bounded_by_bytes_and_excluded_from_arguments_and_repr(mode):
    content = "é" * 32768
    request = commands.prepare_command("write_file", ["tmp/a"], content=content, mode=mode)
    assert request.content == content and request.mode == mode and request.mutating
    assert request.argv is None and content not in repr(request)
    with pytest.raises(ValueError):
        commands.prepare_command("write_file", ["tmp/a"], content=content + "!", mode=mode)


@pytest.mark.parametrize("command,args", [
    ("bash", ["inputs/a"]), ("ls", ["-R", "inputs"]), ("ls", ["-L", "outputs"]),
    ("cat", []), ("cat", ["-"]), ("cat", ["inputs/a", "|", "wc"]), ("tail", ["-f", "tmp/x"]),
    ("head", ["-n", "0", "inputs/a"]), ("tail", ["-n", "10001", "inputs/a"]),
    ("grep", ["-e", "x", "inputs/a"]), ("grep", ["-m", "1"]), ("grep", ["x\nb", "inputs/a"]),
    ("grep", ["é" * 513, "inputs/a"]), ("wc", ["-l", "-l", "inputs/a"]),
    ("cat", "inputs/a"), ("cat", [None]), ("cat", ["inputs/a"] * 17),
    ("rm", ["-rf", "tmp"]), ("touch", ["tmp/a", "tmp/b"]), ("cp", ["tmp/a"]),
    ("mv", ["-f", "tmp/a", "outputs/b"]), ("write_file", ["tmp/data"]),
])
def test_invalid_grammar_is_rejected(command, args):
    with pytest.raises(ValueError):
        commands.prepare_command(command, args)


@pytest.mark.parametrize("command,args", [
    ("cat", ["inputs/*"]), ("cat", ["inputs/a;pwd"]), ("cat", ["tmp/$(pwd)"]),
    ("cat", ["tmp/a", "/etc/passwd"]), ("cp", ["inputs/data", "inputs/other"]),
    ("mv", ["inputs/data", "tmp/a"]), ("mv", ["tmp/a", "skills/data"]),
    ("touch", ["outputs"]), ("rmdir", ["tmp"]), ("rm", ["tmp/../inputs/raw"]),
])
def test_operands_are_independently_authorized(command, args):
    with pytest.raises(PermissionError):
        commands.prepare_command(command, args)


@pytest.mark.parametrize("command,body,mode", [
    ("cat", "", None), ("ls", None, "append"), ("write_file", "", "replace"),
    ("write_file", "x\0", "create"), ("write_file", 1, "create"), ("write_file", "x", None),
])
def test_reject_unexpected_or_invalid_body(command, body, mode):
    with pytest.raises(ValueError):
        commands.prepare_command(command, ["tmp/data"], content=body, mode=mode)


def test_command_budget_boundaries_and_empty_write():
    assert commands.prepare_command("write_file", ["outputs/empty"], content="", mode="create").content == ""
    assert commands.prepare_command("head", ["-n", "10000", "inputs/log"]).options == ("-n", "10000")
    files = ["inputs/a"] * 16
    assert commands.prepare_command("cat", files).paths == tuple(files)
    with pytest.raises(ValueError):
        commands.prepare_command("cat", ["inputs/" + "a/" * 300 + "file"] * 16)
