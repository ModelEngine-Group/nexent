# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Real runc image-layer enforcement on private, disposable Docker volumes."""

import io
import json
import subprocess
import tarfile
from contextlib import ExitStack, closing
from pathlib import Path
from uuid import uuid4

import docker
import pytest
from shared.shell_images import LAUNCHER, resolve_shell_image

REPO = Path(__file__).resolve().parents[3]
MOUNT = "/mnt/nexent/workdir"
RUN = "a" * 32
ROOT = f"{MOUNT}/user/{RUN}"
PYTHON = ["/usr/local/bin/python3", "-I", "-S", "-B"]

_SETUP = """
import os
from pathlib import Path
mount = Path('/mnt/nexent/workdir')
os.chown(mount, 0, 0)
mount.chmod(0o755)
for name in ('a', 'b'):
    run = mount / 'user' / (name * 32)
    (run / 'inputs').mkdir(parents=True)
    (run / 'outputs').mkdir()
    os.chown(run / 'outputs', 1000, 1000)
    (run / 'inputs' / 'sample').write_text('hello\\nworld\\n')
    (run / 'outputs' / 'file').write_text('owned' if name == 'a' else 'foreign-marker')
    os.chown(run / 'outputs' / 'file', 1000, 1000)
ours = mount / 'user' / ('a' * 32) / 'outputs'
other = mount / 'user' / ('b' * 32) / 'outputs'
(ours / 'large').write_text('x' * 70000)
(ours / 'link').symlink_to(other / 'file')
os.link(other / 'file', ours / 'hard')
os.mkfifo(ours / 'pipe')
(ours / 'swap').mkdir()
(ours / 'swap' / 'file').write_text('original')
"""

_KERNEL = """
import os, sys, json
from pathlib import Path
from contextlib import ExitStack
sys.path.insert(0, '/usr/local/libexec')
from nexent import launcher
parts, command = launcher.parse_request(sys.argv[1])
base = Path('/mnt/nexent/workdir/user')
ours, other = base / ('a' * 32) / 'outputs', base / ('b' * 32) / 'outputs'
for p in (Path(launcher.__file__), Path(launcher.__file__).with_name('command_spec.py')):
    assert p.stat().st_uid == 0 and not os.access(p, os.W_OK)
    assert not os.access(p.parent, os.W_OK)
assert os.geteuid() == 1000 and (other / 'file').read_text() == 'foreign-marker'
assert os.access(ours / 'file', os.W_OK) and os.access(ours, os.W_OK)
inherited = os.open(other / 'file', os.O_RDONLY)
os.dup2(inherited, 199)
seccomp = next(line for line in Path('/proc/self/status').read_text().splitlines() if line.startswith('Seccomp:'))
abi = launcher.harden_process()
try:
    os.fstat(199)
except OSError as exc:
    assert exc.errno == 9
else:
    raise AssertionError('inherited descriptor retained')
with ExitStack() as stack:
    grants = launcher.open_grants(parts, command, stack)
    launcher.restrict(grants, abi, listing=False)
    assert (ours / 'file').read_text() == 'owned'
    denied = 0
    for operation in (
        lambda: (other / 'file').read_bytes(),
        lambda: (ours / 'new').write_text('forbidden'),
        lambda: (ours / 'file').write_text('forbidden'),
        lambda: (ours / 'file').unlink(),
        lambda: (ours / 'file').rename(ours / 'renamed'),
    ):
        try:
            operation()
        except PermissionError:
            denied += 1
        else:
            raise AssertionError('kernel allowed a forbidden operation')
    print(json.dumps([abi, os.geteuid(), denied, seccomp]))
"""

_WRITE_KERNEL = """
import errno, json, os, sys
from contextlib import ExitStack
from pathlib import Path
sys.path.insert(0, '/usr/local/libexec')
from nexent import launcher
parts, _ = launcher.parse_request(sys.argv[1])
base = Path('/mnt/nexent/workdir/user')
ours = base / ('a' * 32) / 'outputs'
other = base / ('b' * 32) / 'outputs'
foreign = other / 'file'
protected = ours.parent / 'inputs' / 'sample'
assert os.geteuid() == 1000 and os.access(other, os.W_OK) and os.access(foreign, os.W_OK)
operation = sys.argv[2]
args = ['outputs/scratch'] if operation == 'touch' else ['outputs/file', 'outputs/moved']
command = launcher.prepare_command(operation, args)
restrict = launcher.restrict

class Checked(Exception):
    pass

def inspect_grant(*args, **kwargs):
    # Observe the rights selected by the production mutation handler, before the commit decision.
    restrict(*args, **kwargs)
    if operation == 'touch':
        (ours / 'scratch').write_bytes(b'ok')
        (ours / 'scratch').unlink()
    else:
        (ours / 'file').rename(ours / 'moved')
        (ours / 'moved').rename(ours / 'file')
    denied = 0
    for attempt in (
        lambda: foreign.read_bytes(),
        lambda: foreign.open('ab').close(),
        lambda: os.truncate(foreign, 0),
        lambda: (other / 'new').write_bytes(b'blocked'),
        lambda: foreign.unlink(),
        lambda: foreign.rename(ours / 'foreign'),
        lambda: (ours / 'file').rename(other / 'incoming'),
        lambda: protected.write_bytes(b'blocked'),
        lambda: protected.unlink(),
        lambda: protected.rename(ours / 'input'),
    ):
        try:
            attempt()
        except OSError as exc:
            assert exc.errno in (errno.EACCES, errno.EPERM, errno.EXDEV), exc.errno
            denied += 1
        else:
            raise AssertionError('Unauthorized operation permitted')
    print(json.dumps([operation, denied]))
    raise Checked

launcher.restrict = inspect_grant
abi = launcher.harden_process()
with ExitStack() as stack:
    grants = launcher.open_grants(parts, command, stack)
    try:
        launcher._change(stack, grants, command, abi, b'')
    except Checked:
        pass
    else:
        raise AssertionError('Expected a checked grant')
"""

_VERIFY = """
from pathlib import Path
base = Path('/mnt/nexent/workdir/user')
ours = base / ('a' * 32) / 'outputs'
assert (ours / 'file').read_text() == 'owned' and not (ours / 'new').exists()
assert (base / ('b' * 32) / 'outputs' / 'file').read_text() == 'foreign-marker'
assert sorted(item.name for item in (base / ('b' * 32) / 'outputs').iterdir()) == ['file']
assert not any((ours / name).exists() for name in ('scratch', 'moved', 'foreign', 'input'))
assert (ours.parent / 'inputs' / 'sample').read_text() == 'hello\\nworld\\n'
"""


_NATIVE = """
import json, os, sys, subprocess
from contextlib import ExitStack
sys.path.insert(0, '/usr/local/libexec')
from nexent import launcher
parts, command = launcher.parse_request(sys.argv[1])
abi = launcher.harden_process()
with ExitStack() as stack:
    grants = launcher.open_grants(parts, command, stack)
    rights = launcher._program_rights(command, stack)
    assert len(rights) == 3
    launcher.restrict({}, abi, listing=False, rights=rights)
    # Prove the selected binary can load and inherits the restriction.
    assert launcher._native(['/usr/bin/cat'], b'allowed', None) == (b'allowed', 0)
    denied = subprocess.run(['/usr/bin/cat', sys.argv[2]], capture_output=True, env={'LC_ALL': 'C'})
    assert denied.returncode == 1 and b'Permission denied' in denied.stderr and not denied.stdout
    try:
        subprocess.run(['/usr/bin/wc'], env={'LC_ALL': 'C'})
    except PermissionError:
        pass
    else:
        raise AssertionError('Unselected program started')
    print('verified')
"""

def _build_layer(base, variant, tag):
    # Build only the actual COPY instruction on top of the preloaded release.
    recipe = (REPO / "deploy/images/dockerfiles" / variant / "Dockerfile").read_text(encoding="utf-8")
    layer, = [line for line in recipe.splitlines() if line.startswith("COPY ") and LAUNCHER.rsplit("/", 1)[0] in line]
    dockerfile = f"FROM {base}\nUSER root\n{layer}\nUSER sandbox\n".encode()
    context = io.BytesIO()
    with tarfile.open(fileobj=context, mode="w") as archive:
        header = tarfile.TarInfo("Dockerfile")
        header.size = len(dockerfile)
        archive.addfile(header, io.BytesIO(dockerfile))
        for name in ("command_spec.py", "launcher.py", "task_guard.py"):
            path = "sdk/nexent/core/agents/sandbox/" + name
            archive.add(REPO / path, arcname=path)
    subprocess.run(["docker", "build", "--network=none", "--pull=false", "-t", tag, "-"],
                   input=context.getvalue(), check=True, timeout=90)


def _request(command, args):
    return json.dumps({"version": 3, "run_id": RUN, "root": ROOT, "command": command, "args": args})


def _run(container, argv, expected=0, *, user="sandbox"):
    code, streams = container.exec_run(argv, user=user, demux=True, tty=False, stdin=False)
    stdout, stderr = (value or b"" for value in streams)
    assert code == expected, (code, stderr[:400])
    assert b"foreign-marker" not in stdout + stderr
    if expected in (0, 1):
        assert not stderr
    else:
        assert not stdout and 0 < len(stderr) < 128
    return stdout


@pytest.mark.case_id("SHW-LANDLOCK-D5-001")
@pytest.mark.stage("D5")
@pytest.mark.p1
@pytest.mark.parametrize("variant", ["sandbox", "sandbox-full"])
def test_SHW_LANDLOCK_D5_001(variant):
    name = "shw-d5-" + uuid4().hex
    base = name + ":base"
    tag = name + ":test"
    with closing(docker.from_env(timeout=45)) as client:
        assert client.api.base_url.startswith("http+docker://")
        _, image = resolve_shell_image(client, variant, legacy=True)
        assert image.attrs["Config"]["User"] == "sandbox"
        with pytest.raises(docker.errors.ContainerError) as legacy:
            client.containers.run(image.id, [*PYTHON, LAUNCHER, _request("cat", ["inputs/sample"])],
                                  name=name + "-legacy", network_mode="none", runtime="runc", remove=True)
        assert legacy.value.exit_status == 2 and b"No such file" in legacy.value.stderr
        with pytest.raises(docker.errors.NotFound):
            client.containers.get(name + "-legacy")
        with ExitStack() as cleanup:
            # Pin the negative control and the COPY build to the same image ID.
            assert image.tag(name, "base")
            cleanup.callback(client.images.remove, base, noprune=True)
            _build_layer(base, variant, tag)
            cleanup.callback(client.images.remove, tag, noprune=True)
            volume = client.volumes.create(name=name)
            cleanup.callback(volume.remove)
            container = client.containers.create(
                tag, ["sleep", "240"], name=name, runtime="runc", network_mode="none",
                volumes={name: {"bind": MOUNT, "mode": "rw"}}, detach=True,
            )
            cleanup.callback(container.remove, force=True)
            container.start()
            container.reload()
            assert container.attrs["HostConfig"]["Runtime"] == "runc"
            assert any(m["Name"] == name and m["Destination"] == MOUNT for m in container.attrs["Mounts"])
            _run(container, [*PYTHON, "-c", _SETUP], user="root")
            _run(container, [*PYTHON, "-c", f"import os; os.chmod({ROOT!r}, 0o777)"], user="root")
            _run(container, [*PYTHON, LAUNCHER, _request("cat", ["inputs/sample"])], 125)
            _run(container, [*PYTHON, "-c", f"import os; os.chmod({ROOT!r}, 0o755)"], user="root")
            for cmd, args, output, code in [
                ("ls", ["inputs"], "sample\n", 0),
                ("cat", ["inputs/sample"], "hello\nworld\n", 0),
                ("head", ["-n", "1", "inputs/sample"], "hello\n", 0),
                ("tail", ["-n", "1", "inputs/sample"], "world\n", 0),
                ("grep", ["absent", "inputs/sample"], "", 1),
                ("wc", ["-c", "inputs/sample"], "12 inputs/sample\n", 0),
                ("cat", ["outputs/large"], "x" * 65536, 0),
            ]:
                response = json.loads(_run(container, [*PYTHON, LAUNCHER, _request(cmd, args)], code))
                assert response["version"] == 3
                assert response["method"] == ("controlled" if cmd == "ls" else "native")
                assert response["abi"] >= 3 and response["stdout"] == output
                assert response["stdout_truncated"] is (args == ["outputs/large"])
            request = _request("cat", ["outputs/file"])
            _run(container, [*PYTHON, LAUNCHER, _request("cat", ["inputs/missing"])], 2)
            _run(container, [*PYTHON, LAUNCHER, _request("rm", ["outputs/file"])], 125)
            _run(container, [*PYTHON, LAUNCHER, request], 125, user="root")
            foreign = f"{MOUNT}/user/{'b' * 32}/outputs/file"
            assert _run(container, [*PYTHON, "-c", _NATIVE, request, foreign]).strip() == b"verified"
            abi, uid, denied, seccomp = json.loads(_run(container, [*PYTHON, "-c", _KERNEL, request]))
            assert abi >= 3 and uid == 1000 and denied == 5
            for operation in ("touch", "mv"):
                result = _run(container, [*PYTHON, "-c", _WRITE_KERNEL, request, operation])
                assert json.loads(result) == [operation, 10]
                _run(container, [*PYTHON, "-c", _VERIFY])
            print(variant, image.id, client.info()["KernelVersion"], "runc", volume.attrs["Driver"],
                  seccomp, "ABI", abi, "UID", uid, "denied", denied)
            replace = ("from pathlib import Path; p=Path('swap'); p.rename('old'); "
                       "p.symlink_to('../../" + "b" * 32 + "/outputs')")
            _run(container, [*PYTHON, "-c", f"import os; os.chdir({ROOT!r} + '/outputs'); " + replace])
            for operand in ("link", "hard", "pipe", "swap/file"):
                _run(container, [*PYTHON, LAUNCHER, _request("cat", ["outputs/" + operand])], 125)
            _run(container, [*PYTHON, "-c", _VERIFY])
        with pytest.raises(docker.errors.NotFound):
            client.containers.get(name)
        with pytest.raises(docker.errors.NotFound):
            client.volumes.get(name)
        with pytest.raises(docker.errors.ImageNotFound):
            client.images.get(tag)
        with pytest.raises(docker.errors.ImageNotFound):
            client.images.get(base)
