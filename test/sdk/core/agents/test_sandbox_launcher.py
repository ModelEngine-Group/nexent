# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit evidence for the image protocol and failure boundaries, separate from runc D5."""

import json
import os
import sys
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.mark.parametrize("variant", ["sandbox", "sandbox-full"])
def test_image_installs_same_protected_launcher(variant):
    root = Path(__file__).resolve().parents[4]
    recipe = (root / "deploy/images/dockerfiles" / variant / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY --chown=0:0 --chmod=0555 sdk/nexent/core/agents/sandbox/command_spec.py" in recipe
    assert "sdk/nexent/core/agents/sandbox/task_guard.py /usr/local/libexec/nexent/" in recipe
    assert recipe.index("/usr/local/libexec/nexent/") < recipe.rindex("USER sandbox")


@pytest.fixture
def launcher():
    from nexent.core.agents.sandbox import launcher

    return launcher


def payload(**changes):
    run = "a" * 32
    request = {"version": 3, "root": f"/mnt/nexent/workdir/user/{run}", "run_id": run,
               "command": "cat", "args": ["inputs/file"]}
    return json.dumps({**request, **changes})


@pytest.mark.parametrize("changes", [
    {"version": True}, {"version": 1}, {"version": 2}, {"run_id": "b" * 32}, {"root": "/tmp/user/" + "a" * 32},
    {"root": "/mnt/nexent/workdir/../" + "a" * 32}, {"command": "touch", "args": ["tmp/x"]},
    {"command": "bash"}, {"env": {}}, {"args": ["inputs/../secret"]}, {"args": ["-"]},
])
def test_invalid_request_never_reaches_filesystem(launcher, changes):
    with pytest.raises((ValueError, PermissionError)):
        launcher.parse_request(payload(**changes))


@pytest.mark.parametrize("uid,abi", [(0, 7), (1000, 2), (1000, -1)])
def test_deny_root_or_missing_landlock(launcher, uid, abi):
    with pytest.raises(PermissionError):
        launcher.check_support(uid, abi)


@pytest.mark.skipif(sys.platform != "linux", reason="Linux image paths")
def test_rule_failure_prevents_operation(launcher, mocker):
    mocker.patch.object(launcher, "harden_process", return_value=7)
    mocker.patch.object(launcher, "open_grants", return_value={"inputs": 5})
    mocker.patch.object(launcher, "restrict", side_effect=PermissionError)
    read = mocker.patch.object(launcher, "read_command")
    with pytest.raises(PermissionError):
        launcher.execute(payload())
    read.assert_not_called()


@pytest.mark.parametrize("name,args,expected,exit_code", [
    ("head", ["-n", "1", "inputs/file"], "First\n", 0),
    ("tail", ["-n", "1", "inputs/file"], "last", 0),
    ("grep", ["-ni", "first", "inputs/file"], None, None),
    ("grep", ["-i", "-n", "first", "inputs/file"], "1:First\n", 0),
    ("grep", ["missing", "inputs/file"], "", 1),
    ("wc", ["-l", "-w", "-c", "inputs/file"], "1 2 10 inputs/file\n", 0),
    ("cat", ["inputs/file"], "First\nlast", 0),
])
@pytest.mark.skipif(sys.platform != "linux", reason="GNU utilities")
def test_bounded_text_operations(launcher, name, args, expected, exit_code, mocker):
    if expected is None:
        with pytest.raises(ValueError):
            launcher.parse_request(payload(command=name, args=args))
        return
    _, command = launcher.parse_request(payload(command=name, args=args))
    mocker.patch.object(launcher, "read_text", return_value=b"First\nlast")
    result = launcher.read_command(command, {"inputs": 3}, control=None)
    assert result == (expected, False, exit_code)


@pytest.mark.skipif(sys.platform != "linux", reason="GNU utilities")
def test_bounded_utf8_does_not_split_codepoints(launcher, mocker):
    _, command = launcher.parse_request(payload())
    mocker.patch.object(launcher, "read_text", return_value=("界" * 30000).encode())
    output, truncated, code = launcher.read_command(command, {"inputs": 3}, control=None)
    assert truncated and code == 0 and output == "界" * (65536 // 3)


@pytest.mark.parametrize("data,initial_size,limit", [
    (b"a", 1, 0), (b"abc", 1, 2), (b"\0", 1, 1), (b"", 1024 * 1024 + 1, 4 * 1024 * 1024),
])
def test_read_rejects_binary_oversize_or_growth(launcher, mocker, data, initial_size, limit):
    stream = BytesIO(data)
    stream.fileno = lambda: 8
    mocker.patch.object(launcher, "_open_object", return_value=8)
    mocker.patch.object(launcher, "os", SimpleNamespace(
        fdopen=lambda *_: stream, fstat=lambda _: SimpleNamespace(st_size=initial_size),
    ))
    with pytest.raises(ValueError):
        launcher.read_text({"inputs": 5}, "inputs/file", limit)
    assert stream.closed


@pytest.mark.skipif(sys.platform != "linux", reason="GNU utilities")
def test_aggregate_budget_is_shared_across_files(launcher, mocker):
    _, command = launcher.parse_request(payload(args=["inputs/a", "inputs/b"]))
    read = mocker.patch.object(launcher, "read_text", side_effect=[b"abc", b"def"])
    assert launcher.read_command(command, {"inputs": 3}, control=None) == ("abcdef", False, 0)
    assert [call.args[-1] for call in read.call_args_list] == [launcher.TOTAL_LIMIT, launcher.TOTAL_LIMIT - 3]


def test_mutation_envelope_only_accepts_external_bounded_content(launcher):
    request = payload(version=3, command="write_file", args=["--", "outputs/a"], mode="overwrite", size=4)
    _, command = launcher.parse_request(request, allow_mutations=True)
    assert command.mutating and command.mode == "overwrite"
    for invalid in [{"size": -1}, {"size": True}, {"size": 65537}, {"content": "x"}, {"args": ["inputs/a"]}]:
        with pytest.raises((ValueError, PermissionError)):
            launcher.parse_request(json.dumps({**json.loads(request), **invalid}), allow_mutations=True)


def test_failed_atomic_publication_removes_only_owned_temporary(launcher, mocker):
    fake = mocker.patch.object(launcher, "os")
    fake.urandom.return_value = b"x" * 16
    fake.open.return_value = 42
    fake.write.side_effect = [2, OSError("disk full")]
    with pytest.raises(OSError):
        launcher._atomic_write(8, "existing", b"new data", overwrite=True)
    fake.replace.assert_not_called()
    fake.close.assert_called_once_with(42)
    temporary = fake.open.call_args.args[0]
    assert temporary != "existing"
    fake.unlink.assert_called_once_with(temporary, dir_fd=8)


def test_temp_collision_does_not_remove_unowned_file(launcher, mocker):
    fake = mocker.patch.object(launcher, "os")
    fake.urandom.return_value = b"x" * 16
    fake.open.side_effect = FileExistsError
    with pytest.raises(FileExistsError):
        launcher._atomic_write(8, "existing", b"x", overwrite=True)
    fake.unlink.assert_not_called()


def test_partial_append_is_reported(launcher, mocker):
    fake = mocker.patch.object(launcher, "os")
    fake.open.return_value = 42
    fake.fstat.return_value.st_size = 10
    fake.write.side_effect = [1, OSError("interrupted")]
    with pytest.raises(launcher.PartialChange):
        launcher._append(10, b"payload")
    fake.close.assert_called_once_with(42)


def test_truncated_stdin_never_implicitly_pads_body(launcher, mocker):
    mocker.patch.object(launcher.os, "read", side_effect=[b"abc", b""])
    with pytest.raises(ValueError):
        launcher._read_exact(4)


def test_atomic_close_failure_prevents_publication(launcher, mocker):
    fake = mocker.patch.object(launcher, "os")
    fake.open.return_value = 42
    fake.write.return_value = 3
    fake.close.side_effect = OSError("delayed write error")
    mocker.patch.object(launcher, "_same_object")
    with pytest.raises(OSError):
        launcher._atomic_write(8, "existing", b"new", overwrite=True, pinned=10)
    fake.replace.assert_not_called()
    fake.unlink.assert_called_once_with(fake.open.call_args.args[0], dir_fd=8)


def test_failed_temporary_cleanup_reports_uncertain_change(launcher, mocker):
    fake = mocker.patch.object(launcher, "os")
    fake.write.side_effect = OSError("disk full")
    fake.unlink.side_effect = OSError("cleanup failed")
    with pytest.raises(launcher.UncertainChange):
        launcher._atomic_write(8, "existing", b"new", overwrite=True, pinned=10)
    fake.replace.assert_not_called()


def test_delayed_append_error_is_partial(launcher, mocker):
    fake = mocker.patch.object(launcher, "os")
    fake.fstat.return_value.st_size = 0
    fake.write.return_value = 2
    fake.close.side_effect = OSError("delayed write error")
    with pytest.raises(launcher.PartialChange):
        launcher._append(6, b"ab")


@pytest.mark.skipif(sys.platform != "linux", reason="GNU utilities")
@pytest.mark.parametrize("op,args,output", [
    ("grep", ["--", "-x", "inputs/甲 乙", "tmp/b"], "inputs/甲 乙:-x\ntmp/b:-x\n"),
    ("wc", ["-c", "inputs/甲 乙", "tmp/b"], "2 inputs/甲 乙\n2 tmp/b\n4 total\n"),
    ("head", ["inputs/甲 乙", "tmp/b"], "==> inputs/甲 乙 <==\n-x\n==> tmp/b <==\n-x"),
    ("cat", ["-n", "inputs/甲 乙", "tmp/b"], "     1\t-x-x"),
])
def test_native_multifile_uses_only_validated_stdin(launcher, mocker, op, args, output):
    mocker.patch.object(launcher, "read_text", return_value=b"-x")
    spawn = mocker.patch.object(launcher.subprocess, "Popen", wraps=launcher.subprocess.Popen)
    _, command = launcher.parse_request(payload(command=op, args=args))
    assert launcher.read_command(command, {}, control=None) == (output, False, 0)
    argv = spawn.call_args.args[0]
    assert argv[0] == "/usr/bin/" + op and "tmp/b" not in argv
    assert spawn.call_args.kwargs["env"] == {"LC_ALL": "C"}


def test_native_program_failure_has_no_fallback(launcher, mocker):
    _, command = launcher.parse_request(payload())
    mocker.patch.object(launcher, "read_text", return_value=b"x")
    mocker.patch.object(launcher, "_native", side_effect=FileNotFoundError)
    with pytest.raises(FileNotFoundError):
        launcher.read_command(command, {}, control=None)


@pytest.fixture
def workspace(launcher, tmp_path, mocker):
    """Run against real temporary files without changing the pytest process policy or stdio."""
    if sys.platform != "linux":
        pytest.skip("Linux file descriptors")
    for area in ("inputs", "outputs", "tmp"):
        (tmp_path / area).mkdir()
    (tmp_path / "inputs/file").write_bytes(b"sample")

    def open_root(parts, stack):
        assert parts == ("user", "a" * 32)
        fd = os.open(tmp_path, os.O_PATH | os.O_DIRECTORY)
        stack.callback(os.close, fd)
        return fd

    mocker.patch.object(launcher, "open_run", open_root)
    mocker.patch.object(launcher, "_protected")
    mocker.patch.object(launcher, "harden_process", return_value=5)
    restrict = mocker.patch.object(launcher, "restrict")
    io = SimpleNamespace(**vars(os))
    mocker.patch.object(launcher, "os", io)
    io.close = lambda fd: None if fd == 0 else os.close(fd)

    def change(op, *paths, body=b"", mode=None, decision=b"1"):
        stream = BytesIO(body + decision)
        ready = BytesIO()
        io.read = lambda fd, count: stream.read(count) if fd == 0 else os.read(fd, count)
        io.write = lambda fd, data: ready.write(data) if fd == 1 else os.write(fd, data)
        result, code = launcher.execute(payload(command=op, args=list(paths), mode=mode, size=len(body)))
        assert code == 0 and not result["stdout"] and ready.getvalue() == b"READY\n"
        assert not stream.read()
        return restrict.call_args.kwargs["rights"]

    return change


def test_publication_and_pinned_mutations(workspace, launcher, tmp_path):
    path = tmp_path / "outputs/file"
    workspace("write_file", "outputs/file", body=b"first", mode="create")
    with pytest.raises(FileExistsError):
        workspace("touch", "outputs/file")
    assert path.read_bytes() == b"first"
    workspace("write_file", "outputs/file", body=b"new", mode="overwrite")
    rights = workspace("write_file", "outputs/file", body=b"+", mode="append")
    assert list(rights.values()) == [launcher._WRITE_FILE]
    assert path.read_bytes() == b"new+"
    workspace("mkdir", "tmp/dir")
    workspace("mkdir", "-p", "tmp/dir/nested")
    workspace("mv", "outputs/file", "tmp/dir/nested/moved")
    assert not path.exists() and (tmp_path / "tmp/dir/nested/moved").read_bytes() == b"new+"
    workspace("rm", "tmp/dir/nested/moved")
    workspace("rmdir", "tmp/dir/nested")
    assert not list((tmp_path / "tmp/dir").iterdir())
    rights = workspace("cp", "inputs/file", "outputs/file")
    assert launcher._READ_FILE in rights.values()
    assert list(path.parent.iterdir()) == [path] and path.read_bytes() == b"sample"


def test_rejected_publication_leaves_no_destination_or_temporary(workspace, launcher, tmp_path, mocker):
    with pytest.raises(launcher.CancelledChange):
        workspace("touch", "outputs/file", decision=b"0")
    with pytest.raises(ValueError, match="Invalid text"):
        workspace("write_file", "outputs/file", body=b"x\0", mode="create")
    mocker.patch.object(launcher, "FILE_LIMIT", 3)
    with pytest.raises(ValueError, match="Copy limit"):
        workspace("cp", "inputs/file", "outputs/file")
    assert not list((tmp_path / "outputs").iterdir())


def test_listing_filters_hidden_names_and_refuses_unsafe_entries(workspace, launcher, tmp_path, mocker):
    root = tmp_path / "inputs"
    (root / ".hidden").touch()
    result, code = launcher.execute(payload(command="ls", args=["inputs"]))
    assert (result["stdout"], code) == ("file\n", 0)
    result, _ = launcher.execute(payload(command="ls", args=["-l", "-a", "inputs"]))
    assert [line.split()[-1] for line in result["stdout"].splitlines()] == [".hidden", "file"]
    os.link(root / "file", root / "alias")
    for op, arg in [("ls", "inputs"), ("cat", "inputs/file")]:
        with pytest.raises(PermissionError, match="Unsafe"):
            launcher.execute(payload(command=op, args=[arg]))
    mocker.patch.object(launcher, "ENTRY_LIMIT", 0)
    with pytest.raises(ValueError, match="Too many"):
        launcher.execute(payload(command="ls", args=["inputs"]))


def test_native_query_drops_workspace_access_before_exec(workspace, launcher, tmp_path, mocker):
    # The image loader and libraries need not be installed on the test host.
    def open_dependency(path, flags):
        if path.startswith("/proc/self/fd/"):
            return os.open(path, flags)
        return os.open(tmp_path / "inputs/file", flags)

    mocker.patch.object(launcher.os, "open", side_effect=open_dependency)
    native = mocker.patch.object(launcher, "_native", return_value=(b"sample", 0))
    result, code = launcher.execute(payload(command="grep", args=["sample", "inputs/file"]))
    assert (result["stdout"], code) == ("sample", 0)
    first, second = launcher.restrict.call_args_list
    programs = second.kwargs["rights"]
    assert len(programs) == 4 and len(first.kwargs["rights"]) == 5
    assert launcher.os.open.call_args_list[0].args[0] == "/usr/bin/grep"
    assert set(programs).isdisjoint(first.args[0].values())
    assert sum(bool(value & launcher._EXECUTE) for value in programs.values()) == 2
    assert native.call_args.args[1] == b"sample"
    launcher.os.open.side_effect = FileNotFoundError
    with pytest.raises(launcher.MissingProgram):
        launcher.execute(payload())
    native.assert_called_once()


@pytest.mark.parametrize("keep", [True, False])
def test_hardening_closes_inherited_descriptors_without_losing_control(launcher, mocker, keep):
    mocker.patch.object(launcher, "check_identity", return_value=5)
    io = mocker.patch.object(launcher, "os")
    io.listdir.return_value = ["0", "1", "2", "7"]
    assert launcher.harden_process(keep_input=keep) == 5
    io.environ.clear.assert_called_once_with()
    io.chdir.assert_called_once_with("/")
    assert [call.args for call in io.closerange.call_args_list] == [(7, 8)] + ([] if keep else [(0, 1)])


@pytest.mark.parametrize("error,code", [
    ("MissingProgram", 126), ("CancelledChange", 130), ("UncertainChange", 5), ("PartialChange", 4),
    (TimeoutError, 124), (FileExistsError, 3), (FileNotFoundError, 2), (ValueError, 125),
])
def test_launcher_distinguishes_exit_conditions(launcher, mocker, capsys, error, code):
    mocker.patch.object(launcher, "signal")
    mocker.patch.object(launcher.sys, "argv", ["launcher", payload()])
    exception = getattr(launcher, error) if isinstance(error, str) else error
    mocker.patch.object(launcher, "execute", side_effect=exception("private"))
    assert launcher.main() == code
    output = capsys.readouterr()
    assert not output.out and "private" not in output.err


def test_lost_success_receipt_is_uncertain(launcher, mocker, capsys):
    mocker.patch.object(launcher, "signal")
    mocker.patch.object(launcher.sys, "argv", ["launcher", payload()])
    mocker.patch.object(launcher, "execute", return_value=({"version": 3}, 0))
    assert launcher.main() == 0 and json.loads(capsys.readouterr().out) == {"version": 3}
    mocker.patch.object(launcher, "print", create=True, side_effect=BrokenPipeError)
    assert launcher.main() == 5


@pytest.mark.skipif(sys.platform != "linux", reason="Linux memfd")
@pytest.mark.parametrize("cancel", [True, False])
def test_control_channel_distinguishes_cancellation_from_eof(launcher, mocker, cancel):
    child = mocker.patch.object(launcher.subprocess, "Popen").return_value.__enter__.return_value
    child.poll.return_value = None if cancel else 0
    child.wait.return_value = 0
    mocker.patch.object(launcher.select, "select", side_effect=[([9], [], []), ([child.stdout], [], [])])
    mocker.patch.object(launcher, "os", wraps=os)
    launcher.os.read.side_effect = [b"1"] if cancel else [b"", b""]
    if cancel:
        with pytest.raises(launcher.CancelledChange):
            launcher._native(["/usr/bin/cat"], b"", 9)
        child.kill.assert_called_once()
    else:
        assert launcher._native(["/usr/bin/cat"], b"", 9) == (b"", 0)
        child.kill.assert_not_called()
    child.wait.assert_called_once()


def test_pinned_target_substitution_prevents_removal(workspace, launcher, tmp_path):
    path = tmp_path / "outputs/file"
    path.write_bytes(b"initial")

    def replace_target(*args, **kwargs):
        path.rename(path.with_suffix(".old"))
        path.write_bytes(b"replacement")

    launcher.restrict.side_effect = replace_target
    with pytest.raises(PermissionError, match="Target changed"):
        workspace("rm", "outputs/file")
    assert path.read_bytes() == b"replacement"


def test_partial_mkdir_is_distinct_from_initial_rejection(workspace, launcher, tmp_path, mocker):
    def mkdir(name, **kwargs):
        if name == "blocked":
            raise PermissionError("denied")
        os.mkdir(name, **kwargs)

    mocker.patch.object(launcher.os, "mkdir", mkdir)
    with pytest.raises(PermissionError, match="denied"):
        workspace("mkdir", "-p", "tmp/blocked")
    with pytest.raises(launcher.PartialChange):
        workspace("mkdir", "-p", "tmp/new/blocked")
    assert (tmp_path / "tmp/new").is_dir()
    assert not (tmp_path / "tmp/new/blocked").exists()
