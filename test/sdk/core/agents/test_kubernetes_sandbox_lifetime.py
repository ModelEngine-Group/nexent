# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import logging
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from nexent.core.agents.sandbox_kubernetes_lease import KubernetesKernelLease


@pytest.mark.parametrize('pending,status,confirmed', [(True, 204, True), (True, 404, False),
                                                    (True, 500, False), (False, 404, True)])
def test_kernel_cleanup_releases_only_proved_finished_business(pending, status, confirmed):
    lease = object.__new__(KubernetesKernelLease)
    lease._closed, lease._execution_pending = False, pending
    lease._journal_kernel = pending
    lease._runtime_lifecycle = Mock()
    lease._lifetime_holder = 'kernel:fixture'
    lease._container_executor = SimpleNamespace(assert_generation=Mock())
    lease._requests = Mock()
    lease._requests.delete.return_value.status_code = status
    lease.base_url, lease.kernel_id, lease._logger = 'https://fixture', 'kernel', logging.getLogger(__name__)
    lease.cleanup()
    if confirmed:
        lease._runtime_lifecycle.finish.assert_called_once_with('kernel:fixture')
        lease._runtime_lifecycle.unknown.assert_not_called()
    else:
        lease._runtime_lifecycle.unknown.assert_called_once_with('kernel:fixture')
        lease._runtime_lifecycle.finish.assert_not_called()
    lease.cleanup()
    assert lease._closed


def test_failed_kernel_allocation_releases_its_unpublished_holder(monkeypatch):
    from nexent.core.agents.sandbox.execution import _JupyterKernelLease

    lifetime = Mock()
    monkeypatch.setattr(_JupyterKernelLease, '__init__', Mock(side_effect=OSError('allocation failed')))
    with pytest.raises(OSError, match='allocation failed'):
        KubernetesKernelLease(run_lifecycle=lifetime)
    lifetime.begin.assert_called_once_with('kernel')
    lifetime.finish.assert_called_once_with(lifetime.begin.return_value)


def test_kernel_execution_revalidates_generation_before_returning_result(monkeypatch):
    from nexent.core.agents.sandbox.execution import _JupyterKernelLease

    lease = object.__new__(KubernetesKernelLease)
    generation = Mock(side_effect=[None, RuntimeError('generation changed')])
    lease._container_executor = SimpleNamespace(assert_generation=generation)
    execute = Mock(return_value='untrusted result')
    monkeypatch.setattr(_JupyterKernelLease, 'run_code_raise_errors', execute)
    with pytest.raises(RuntimeError, match='generation changed'):
        lease.run_code_raise_errors('print(42)')
    execute.assert_called_once_with('print(42)')
    assert generation.call_count == 2


@pytest.mark.parametrize("lost", [False, True])
def test_shared_kernel_binds_service_identity_or_removes_unpublished_kernel(lost, mocker, tmp_path):
    from contextlib import nullcontext

    from nexent.core.agents.sandbox.execution import _JupyterKernelLease

    kernel = "abbec016-1431-4fa7-896b-d471fe1dab42"
    mocker.patch.object(_JupyterKernelLease, "_create_kernel", return_value=kernel)
    lease = object.__new__(KubernetesKernelLease)
    lease._journal_kernel = True
    lease._runtime_lifecycle = Mock()
    lease._lifetime_holder = "kernel:holder"
    lease._requests, lease.base_url = Mock(), "https://fixture"
    connection = lease._container_executor = Mock(generation="pod:container:1", assert_generation=Mock())
    api = Mock()
    api.read_namespaced_service.return_value = {"metadata": {"uid": "service"}}
    connection.backend.api_factory.return_value = nullcontext(api)
    connection.backend.manifests.return_value = ({}, {"kind": "Service"})
    connection.tls_client.ca_file = tmp_path / "cert"
    connection.tls_client.ca_file.write_text("test")
    bind = lease._runtime_lifecycle.bind_kernel
    if lost:
        bind.side_effect = ConnectionError("lost")
        with pytest.raises(ConnectionError):
            lease._create_kernel()
        lease._requests.delete.assert_called_once_with(f"https://fixture/api/kernels/{kernel}", timeout=5)
    else:
        assert lease._create_kernel() == kernel
        lease._requests.delete.assert_not_called()
    bind.assert_called_once_with("kernel:holder", kernel, generation=connection.generation,
                                 service_uid="service", previous=None, certificate="test")
    assert connection.assert_generation.call_count == 2
    connection.backend.validate_resource.assert_called_once_with(api.read_namespaced_service.return_value,
                                                                 {"kind": "Service"})
