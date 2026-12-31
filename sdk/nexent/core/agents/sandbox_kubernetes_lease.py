# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Kubernetes generation checks around the existing shared Jupyter protocol."""

from nexent.core.agents.sandbox.execution import _JupyterKernelLease


class KubernetesKernelLease(_JupyterKernelLease):
    _journal_kernel = False

    def __init__(self, *args, run_lifecycle=None, shared_task=False, **kwargs):
        self._runtime_lifecycle = run_lifecycle
        self._journal_kernel = shared_task and run_lifecycle is not None
        self._execution_pending = False
        self._lifetime_holder = run_lifecycle.begin('kernel') if run_lifecycle is not None else None
        try:
            super().__init__(*args, **kwargs)
        except BaseException:
            # Kernel allocation has not returned to any business executor.
            if self._lifetime_holder is not None:
                run_lifecycle.finish(self._lifetime_holder)
            raise

    def _create_kernel(self):
        connection = self._container_executor
        connection.assert_generation()
        if not self._journal_kernel:
            return super()._create_kernel()
        from nexent.core.agents.sandbox_kubernetes import _document

        backend, owner = connection.backend, connection.owner
        with backend.api_factory() as api:
            service = _document(api.read_namespaced_service(
                backend.resource_name(owner), owner.namespace, _request_timeout=3,
            ))
        backend.validate_resource(service, backend.manifests(owner, connection.profile)[1])
        kernel = super()._create_kernel()
        try:
            connection.assert_generation()
            self._runtime_lifecycle.bind_kernel(
                self._lifetime_holder, kernel, generation=connection.generation,
                service_uid=service['metadata']['uid'], previous=getattr(self, 'kernel_id', None),
                certificate=connection.tls_client.ca_file.read_text(encoding='ascii'),
            )
        except BaseException:
            # Nothing from this run was submitted to the new kernel.
            from uuid import UUID

            if str(UUID(kernel)) == kernel:
                self._requests.delete(f'{self.base_url}/api/kernels/{kernel}', timeout=5)
            raise
        return kernel

    def run_code_raise_errors(self, code):
        self._container_executor.assert_generation()
        result = super().run_code_raise_errors(code)
        self._container_executor.assert_generation()
        return result

    def cleanup(self):
        if self._closed:
            return
        stopped = not self._execution_pending and not self._journal_kernel
        try:
            self._container_executor.assert_generation()
            response = self._requests.delete(f'{self.base_url}/api/kernels/{self.kernel_id}', timeout=5)
            if response.status_code == 204:
                if self._journal_kernel:
                    self._container_executor.assert_generation()
                stopped = True
            elif response.status_code != 404:
                self._logger.warning('Kubernetes kernel cleanup was not confirmed kernel_id=%s status=%s',
                                     self.kernel_id, response.status_code)
        finally:
            self._closed = True
            if self._lifetime_holder is not None:
                if stopped:
                    self._runtime_lifecycle.finish(self._lifetime_holder)
                else:
                    self._runtime_lifecycle.unknown(self._lifetime_holder)
