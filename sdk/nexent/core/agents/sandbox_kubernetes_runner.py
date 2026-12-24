# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Existing script planning with RWX preparation and nonroot Kubernetes exec."""

import hashlib
import logging
import secrets
from dataclasses import dataclass
from pathlib import Path

from nexent.core.agents.sandbox.execution import SandboxSkillScriptRunner
from nexent.core.agents.sandbox_kubernetes_exec import KubernetesProcessAdapter


logger = logging.getLogger(__name__)
_STORE_ROOT = '/tmp/nexent-pnpm-stores'


_PREPARE_STORE = """import os, shutil, sys
from pathlib import Path
key = sys.argv[1]
assert len(key) == 24 and all(c in '0123456789abcdef' for c in key)
base = Path('/tmp/nexent-pnpm-stores')
if base.is_symlink():
    raise RuntimeError('Unsafe pnpm store parent')
base.mkdir(mode=0o700, exist_ok=True)
target = base / key
source = Path('/opt/nexent/pnpm-store')

def seed(src, dst):
    # The helper runs in its own process. Create private copies directly
    # instead of copying root-owned metadata and walking the store again.
    dst.mkdir(mode=0o700)
    with os.scandir(src) as entries:
        for entry in entries:
            out = dst / entry.name
            if entry.is_dir(follow_symlinks=False):
                seed(entry.path, out)
            elif entry.is_file(follow_symlinks=False):
                shutil.copyfile(entry.path, out)
            else:
                raise RuntimeError('Unsafe pnpm seed')

os.umask(0o077)
if (source / 'v3').is_dir():
    seed(source, target)
else:
    target.mkdir(mode=0o700)
"""


_REMOVE_STORE = """import os, shutil, sys
key = sys.argv[1]
if len(key) != 24 or any(c not in '0123456789abcdef' for c in key):
    raise ValueError('Invalid pnpm store key')
try:
    fd = os.open('/tmp/nexent-pnpm-stores', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
except FileNotFoundError:
    sys.exit(0)
try:
    shutil.rmtree(key, dir_fd=fd)
except FileNotFoundError:
    pass
finally:
    os.close(fd)
"""


@dataclass(frozen=True)
class _ProcessOutput:
    exit_code: int
    output: bytes | tuple[bytes, bytes]


class KubernetesSkillScriptRunner(SandboxSkillScriptRunner):
    def __init__(self, executor, *, workspace_access, environment_lease=None, run_lifecycle=None, **kwargs):
        super().__init__(executor, environment_lease=environment_lease, **kwargs)
        self._access = workspace_access
        self._host_workspace = kwargs['workspace_path']
        if environment_lease is None:
            connection = executor._container_executor
            check_cancelled = executor._check_execution_cancelled
            run_lifecycle = getattr(executor, '_runtime_lifecycle', None)
            self._invocation = hashlib.sha256(executor.kernel_id.encode()).hexdigest()[:24]
        else:
            connection = environment_lease.connection

            def check_cancelled():
                environment_lease.connection

            self._invocation = secrets.token_hex(12)
        self._process = KubernetesProcessAdapter(
            connection.backend, connection.owner, connection.profile, connection.generation,
            check_cancelled=check_cancelled, run_lifecycle=run_lifecycle, gateway=connection,
        )
        # Owned housekeeping is bounded and cannot execute business work.
        self._cleanup_process = KubernetesProcessAdapter(
            connection.backend, connection.owner, connection.profile, connection.generation,
        )
        self._root = f'{self._workspace_path}/skills/{self._invocation}'

    @property
    def available(self):
        return self._process is not None

    def _execute_process(self, command, **kwargs):
        if kwargs.get('user', 'sandbox') not in ('sandbox', '1000'):
            raise PermissionError('Kubernetes scripts cannot request root or another execution user')
        try:
            result = self._process.run(
                command, cwd=kwargs.get('workdir', self._workspace_path), env=kwargs.get('environment', {}),
                timeout_seconds=kwargs.get('timeout_seconds', self._timeout_seconds + 3),
                stop_on_cancel=kwargs.get('stop_on_cancel', False),
            )
        finally:
            if kwargs.get('stop_on_cancel'):
                self.execution_pending = self._process.execution_pending
        return _ProcessOutput(result.exit_code, (result.stdout, result.stderr) if kwargs.get('demux')
                              else result.stdout + result.stderr)

    def _resolve_skills_root(self, working_directory):
        if (working_directory or self._workspace_path).rstrip('/') != self._workspace_path:
            raise RuntimeError('Skill script workspace does not match the sandbox runner workspace')
        return self._root

    def _stage_skill(self, manager, skill_name, script_path, tenant_id, skills_root):
        source, script, normalized = manager.resolve_skill_script(skill_name, script_path, tenant_id=tenant_id)
        relative = Path(script).resolve().relative_to(Path(source).resolve())
        staged = self._stage_skill_directory(source, skill_name, skills_root)
        return f'{staged}/{relative.as_posix()}', normalized

    def _stage_skill_directory(self, local_skill_dir, skill_name, skills_root):
        if skills_root != self._root:
            raise ValueError('Invalid Skill staging root')
        host = self._access.stage_skill(local_skill_dir, self._host_workspace, self._invocation)
        return str(self._workspace_mapping.to_container(host))

    def _ensure_output_directory(self, output_dir):
        if output_dir != self._workspace_path + '/outputs':
            raise ValueError('Invalid script output directory')
        result = self._execute_process(['test', '-w', output_dir])
        if result.exit_code:
            raise PermissionError('Sandbox outputs directory is not writable')

    def _resolve_network_pnpm_store(self, workspace_dir):
        key = hashlib.sha256((workspace_dir + ':' + self._invocation).encode()).hexdigest()[:24]
        self._pnpm_store_path = f'{_STORE_ROOT}/{key}'
        return self._pnpm_store_path

    def _ensure_network_pnpm_store(self, workspace_dir):
        path = self._resolve_network_pnpm_store(workspace_dir)
        if not self._pnpm_store_seeded:
            # Copying the image store can outlast a short script's execution budget.
            result = self._execute_process(
                ['python', '-c', _PREPARE_STORE, path.rsplit('/', 1)[1]],
                timeout_seconds=max(30, self._timeout_seconds + 3),
            )
            if result.exit_code != 0:
                raise RuntimeError(f'Failed to prepare nonroot pnpm store (exit {result.exit_code})')
            self._pnpm_store_seeded = True

    def cleanup(self):
        try:
            self._access.cleanup_skills(self._host_workspace, self._invocation)
        except Exception as exc:
            logger.warning('Kubernetes Skill staging cleanup failed: %s', type(exc).__name__)
        if self._pnpm_store_path:
            try:
                key = self._pnpm_store_path.rsplit('/', 1)[1]
                result = self._cleanup_process.run(['python', '-c', _REMOVE_STORE, key],
                                                   cwd='/', env={}, timeout_seconds=5)
                if result.exit_code != 0:
                    logger.warning('Kubernetes pnpm store cleanup exited with status %s', result.exit_code)
            except Exception as exc:
                logger.warning('Kubernetes pnpm store cleanup failed: %s', type(exc).__name__)
