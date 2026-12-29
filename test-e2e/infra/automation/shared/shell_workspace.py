# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Real offline Docker exec with a controlled SDK lease provider."""

import io
import tarfile
from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

import docker
import pytest
from nexent.core.agents.resources.workspace import SandboxWorkspace
from nexent.core.agents.sandbox import execution
from nexent.core.agents.sandbox.command_execution import CommandContext
from nexent.core.agents.sandbox.config import (
    SandboxConfig,
    SandboxLevel,
    SandboxScope,
    ShellPolicy,
)
from nexent.core.agents.sandbox.run_session import RunSandboxSession
from nexent.core.agents.sandbox.run_state import SandboxRunState
from nexent.core.concurrency import RunCancellationScope
from shared.shell_images import resolve_shell_image

SOURCES = Path(__file__).resolve().parents[4] / "sdk/nexent/core/agents/sandbox"
FILES = ("launcher.py", "command_spec.py", "task_guard.py")
MOUNT = "/mnt/nexent/workdir"
RUN = "a" * 32
OTHER = "b" * 32
SETUP = r"""
from pathlib import Path
import os
import sys
mount = Path('/mnt/nexent/workdir')
mount.chmod(0o755)
root = mount / sys.argv[1]
(root / 'inputs').mkdir(parents=True)
for area in ('outputs', 'tmp'):
    (root / area).mkdir()
    (root / area).chmod(0o770)
(root / 'inputs' / 'sample').write_text('hello\nworld\n')
(root / 'outputs' / 'large').write_text('x' * 70000)
(root / 'tmp/base').write_text('protected')
(root / 'tmp/alias').symlink_to('../inputs/sample')
os.link(root / 'tmp/base', root / 'tmp/hard')
os.mkfifo(root / 'tmp/fifo')
other = root.with_name("b" * 32)
(other / "inputs").mkdir(parents=True)
(other / "inputs/foreign").write_text("other-only")
(other / "outputs").mkdir()
(other / "outputs").chmod(0o770)
(other / "tmp").mkdir()
(other / "tmp").chmod(0o770)
"""


@contextmanager
def shell_fixture(workspace, scope, variant="sandbox"):
    pool = execution.SandboxPoolManager()
    name = "shw-d3-" + uuid4().hex
    with closing(docker.from_env(timeout=45)) as engine:
        assert engine.api.base_url.startswith("http+docker://")
        image, selected = resolve_shell_image(engine, variant)
        with ExitStack() as cleanup:
            volume = engine.volumes.create(name=name)
            cleanup.callback(volume.remove)
            container = engine.containers.create(
                selected.id, ["sleep", "300"], name=name, runtime="runc", network_mode="none",
                volumes={name: {"bind": MOUNT, "mode": "rw"}}, detach=True,
            )
            cleanup.callback(container.remove, force=True)
            container.start()
            archive = io.BytesIO()
            with tarfile.open(fileobj=archive, mode="w") as bundle:
                for source in FILES:
                    data = (SOURCES / source).read_bytes()
                    header = tarfile.TarInfo("libexec/nexent/" + source)
                    header.size, header.mode = len(data), 0o555
                    bundle.addfile(header, io.BytesIO(data))
            assert container.put_archive("/usr/local", archive.getvalue())
            # Docker may initialize the named volume with the image user's ownership.
            setup_code = f"import os; os.chown({MOUNT!r}, 0, 0)\n" + SETUP
            setup_args = ["python", "-I", "-c", setup_code, "user/" + RUN]
            setup = container.exec_run(setup_args, user="0:1000")
            assert setup.exit_code == 0, setup.output[:200]
            cfg = SandboxConfig(
                level=SandboxLevel.DOCKER, scope=scope, docker_image=image, workspace_mode="bind",
                extra_kwargs={"workspace_root": str(workspace), "workspace_volume_name": name},
                container_workspace_root=MOUNT, shell_policy=ShellPolicy.RESTRICTED, auto_sync_outputs=False,
            )
            owner = SimpleNamespace(container=container, base_url="fixture", cleanup=Mock(),
                                    _nexent_sandbox_config=cfg)
            session = None
            if scope is SandboxScope.SESSION:
                group = execution._SessionDockerContainerGroup(owner)
                pool._build_docker_executor = Mock(return_value=group)
                session = RunSandboxSession()
            else:
                pool._system_containers[image] = owner
                pool._get_or_create_shared_docker_owner = Mock(return_value=owner)

            def verify(target):
                assert target is owner and container.status == "running"
                host = container.attrs["HostConfig"]
                assert host["Runtime"] == "runc" and not host["Privileged"]
                assert host["NetworkMode"] == "none"
                assert container.attrs["Config"]["User"] == "sandbox"
                assert any(m["Name"] == name and m["Destination"] == MOUNT for m in container.attrs["Mounts"])

            api = container.client.api
            def context(run):
                mapping = SandboxWorkspace(workspace / "user" / run, PurePosixPath(MOUNT, "user", run))

                def verifier(target):
                    verify(target)
                    return mapping

                state = SandboxRunState(SimpleNamespace(_retain_workspace=False))
                config = replace(cfg, task_state=state, task_verifier=verifier)
                return CommandContext(config, lambda target, op: target is owner, RunCancellationScope(), session)

            with ExitStack() as stack:
                stack.enter_context(patch.object(execution.SandboxPoolManager, "get_instance", return_value=pool))
                kernel = stack.enter_context(patch.object(execution, "build_python_executor", side_effect=AssertionError))
                launches = stack.enter_context(patch.object(api, "exec_start", wraps=api.exec_start))
                if session:
                    stack.callback(session.close)
                yield SimpleNamespace(a=context(RUN), b=context(OTHER), container=container, launches=launches)
                kernel.assert_not_called()
            if session:
                owner.cleanup.assert_called_once()
                pool._build_docker_executor.assert_called_once()
        with pytest.raises(docker.errors.NotFound):
            engine.containers.get(name)
        with pytest.raises(docker.errors.NotFound):
            engine.volumes.get(name)
