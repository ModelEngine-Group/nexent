# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Recovery uses only protected Docker references from the same mount and generation."""

from unittest.mock import Mock, call
from uuid import uuid4

import pytest
from nexent.core.agents.sandbox.execution import SandboxEnvironmentLease
from runtime.sandbox_journal import (
    DockerTaskReferences,
    SandboxCoordinationUnknown,
    SandboxRunJournal,
)

GENERATION = ('a' * 64, 'started')


def task(root, user, mount='b' * 64):
    return DockerTaskReferences(SandboxRunJournal(root), mount, 'tenant', user, 'c' * 32)


def test_live_owner_replacement_and_normal_release(tmp_path):
    live = task(tmp_path, 'a')
    first, second = str(uuid4()), str(uuid4())
    live.add(GENERATION, 'kernel', first)
    try:
        live.add(GENERATION, 'kernel', second, first)
        live.finish(first)
        assert live.journal._read(live.path)['refs'] == {second: 'kernel'}
        confirm = Mock()
        task(tmp_path, 'b').reconcile(GENERATION, confirm)
        confirm.assert_not_called()
        with pytest.raises(SandboxCoordinationUnknown):
            task(tmp_path, 'a').reconcile(GENERATION, confirm)
        with pytest.raises(SandboxCoordinationUnknown):
            live.add(('other', 'started'), 'exec', 'e' * 64)
    finally:
        live.finish(second)
    live.finish(second)
    assert not live.path.exists()


def test_lost_owner_only_retires_confirmed_references_once(tmp_path):
    lost = task(tmp_path, 'a')
    kernel, process = str(uuid4()), 'e' * 64
    lost.add(GENERATION, 'kernel', kernel)
    lost.add(GENERATION, 'exec', process)
    lost._owner.close()  # Simulate OS releasing the dead process's lock.
    confirm = Mock(side_effect=lambda kind, ref: kind == 'kernel')
    other = task(tmp_path, 'b')
    task(tmp_path, 'b', 'd' * 64).reconcile(GENERATION, confirm)
    other.reconcile((GENERATION[0], 'restarted'), confirm)
    confirm.assert_not_called()
    other.reconcile(GENERATION, confirm)
    assert lost.journal._read(lost.path)['refs'] == {process: 'exec'}
    confirm = Mock(return_value=True)
    other.reconcile(GENERATION, confirm)
    other.reconcile(GENERATION, confirm)
    assert confirm.call_args_list == [call('exec', process)]
    assert not lost.path.exists()
    with pytest.raises(SandboxCoordinationUnknown):
        task(tmp_path, 'a').add(GENERATION, 'kernel', str(uuid4()))


@pytest.mark.parametrize('status,identical,deleted,gone,confirmed', [
    (404, True, 204, 404, False), (200, False, 204, 404, False),
    (200, True, 404, 404, False), (200, True, 204, 200, False),
    (200, True, 204, 404, True),
])
def test_kernel_recovery_requires_exact_receipt(status, identical, deleted, gone, confirmed):
    owner, kernel = Mock(base_url='https://sandbox'), str(uuid4())
    http = owner.tls_client.http
    result = Mock(status_code=status)
    result.json.return_value = {'id': kernel if identical else str(uuid4())}
    http.get.side_effect = [result, Mock(status_code=gone)]
    http.delete.return_value.status_code = deleted
    assert SandboxEnvironmentLease._stop_abandoned_kernel(owner, kernel, Mock()) is confirmed
    if not identical or status != 200:
        http.delete.assert_not_called()
    else:
        http.delete.assert_called_once_with(f'https://sandbox/api/kernels/{kernel}', timeout=5)


def test_multiple_receipts_and_untrusted_reference_are_kept_separate(tmp_path):
    live = task(tmp_path, "user")
    kernel, process = str(uuid4()), "e" * 64
    live.add(GENERATION, "kernel", kernel)
    try:
        live.add(GENERATION, "exec", process)
        with pytest.raises(SandboxCoordinationUnknown, match="Invalid"):
            live.add(GENERATION, "exec", process)
        live.finish(process)
        assert live.journal._read(live.path)["refs"] == {kernel: "kernel"}
        other = task(tmp_path, "other")
        other.journal._write(other.path, {"key": other.key, "generation": GENERATION, "refs": {"bad": "exec"}})
        (tmp_path / (other.prefix + "invalid.json")).write_text("{}")
        confirm = Mock()
        live.reconcile(GENERATION, confirm)
        confirm.assert_not_called()
    finally:
        live.finish(kernel)
