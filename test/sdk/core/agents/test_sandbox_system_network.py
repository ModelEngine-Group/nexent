# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Native system endpoints and cancellation ownership regressions."""

import logging
import sys
from concurrent.futures import CancelledError
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from nexent.core.agents.sandbox import execution as sb


@pytest.fixture
def system(monkeypatch, docker_system_inspect):
    pool = sb.SandboxPoolManager()
    config = sb.SandboxConfig(level=sb.SandboxLevel.DOCKER, scope=sb.SandboxScope.SYSTEM)
    container = MagicMock()
    container.attrs = {"NetworkSettings": {
        "Networks": {"bridge": {}},
        "Ports": {"8888/tcp": [{"HostIp": "127.0.0.1", "HostPort": "49173"}]},
    }}
    container.labels = {"com.nexent.sandbox": "runtime", sb.TLS_LABEL: sb.TLS_VERSION}
    container.name = sb.SANDBOX_CONTAINER_NAME
    container.status = "running"
    docker_system_inspect(container)
    container.id = "system-id"
    container.attrs["State"] = {"StartedAt": "original"}
    run = MagicMock(return_value=container)
    client = SimpleNamespace(
        version=lambda: {"Version": "20.10.24"},
        networks=SimpleNamespace(get=MagicMock(return_value=MagicMock(
            attrs={"IPAM": {"Config": [{"Gateway": "172.18.0.1"}]}},
        ))),
        containers=SimpleNamespace(run=run, list=lambda **kwargs: [container]),
    )
    get = MagicMock(return_value=SimpleNamespace(raise_for_status=lambda: None, json=list))
    tls = SimpleNamespace(http=SimpleNamespace(get=get), ssl_context=object(), close=MagicMock())
    monkeypatch.setattr(sb, 'load_container_tls', lambda *args, **kwargs: tls)
    monkeypatch.setattr("docker.from_env", lambda: client)
    monkeypatch.setitem(sys.modules, "requests", SimpleNamespace(get=get))
    monkeypatch.setattr(sb, "_is_containerized_runtime", lambda: False)
    monkeypatch.setattr(sb, "_seed_pnpm_offline_store", lambda container: None)
    return SimpleNamespace(
        pool=pool, config=config, client=client, container=container, run=run, get=get,
        logger=logging.getLogger(__name__), scope=sb.RunCancellationScope(),
    )


def test_session_attachment_freshness_uses_one_network_inspection_per_check(mocker):
    container = mocker.Mock()
    container.attrs = {"HostConfig": {"NetworkMode": "control"}, "NetworkSettings": {
        "Networks": {"control": {"NetworkID": "net-1"}},
    }}
    client = container.client
    network = client.networks.get.return_value
    network.id = "net-1"
    network.attrs = {"Name": "control", "Driver": "bridge", "Internal": True}
    assert sb._require_docker_attachment(client, container, "control", internal=True) is network
    network.attrs["Internal"] = False
    with pytest.raises(sb.SandboxBackendUnavailableError):
        sb._require_docker_attachment(client, container, "control", internal=True)
    assert container.reload.call_count == client.networks.get.call_count == 2
    network.reload.assert_not_called()


def test_native_system_uses_actual_dynamic_port(system):
    s = system
    owner = s.pool._build_system_docker_executor(s.config, s.logger, {"network": sb.SANDBOX_NETWORK_NAME})
    assert s.run.call_args.kwargs["network"] == "bridge"
    assert s.run.call_args.kwargs["ports"] == {"8888/tcp": ("127.0.0.1", None)}
    assert owner.base_url == "https://127.0.0.1:49173"
    assert owner.port == 49173
    s.get.assert_called_once_with("https://127.0.0.1:49173/api/kernels", timeout=1)


def test_native_session_environment_mounts_legacy_host_workspace_without_kernel(system, tmp_path):
    root = tmp_path.resolve() / "workspace"
    config = replace(
        system.config, scope=sb.SandboxScope.SESSION, extra_kwargs={"workspace_root": str(root)},
    )
    system.container.id = "session-id"
    system.container.attrs["State"] = {"StartedAt": "session-generation"}
    with system.pool.acquire_environment(config, system.logger) as lease:
        assert lease.connection.container is system.container
        assert lease.generation == ("session-id", "session-generation")
        if not root.drive:
            assert system.run.call_args.kwargs["extra_hosts"] == {"host.docker.internal": "172.18.0.1"}
        else:
            assert "extra_hosts" not in system.run.call_args.kwargs
        assert root.is_dir()
        assert system.run.call_args.kwargs["volumes"] == {str(root): {"bind": str(root), "mode": "rw"}}
        system.container.remove.assert_not_called()

    system.get.assert_called_once_with("https://127.0.0.1:49173/api/kernels", timeout=1)
    system.container.remove.assert_called_once_with(force=True)


def test_recovery_reads_dynamic_mapping_on_bridge(system):
    s = system
    owner = s.pool._recover_docker_container(s.config, s.logger, False)
    assert owner.base_url == "https://127.0.0.1:49173"
    s.run.assert_not_called()


@pytest.mark.parametrize("disabled,mode", [(False, "enabled"), (True, "disabled")])
def test_system_creation_stamps_mode_over_caller_labels(system, disabled, mode):
    config = replace(system.config, network_disabled=disabled)
    options = {"labels": {"com.nexent.sandbox.network": "restricted", "com.nexent.workspace": "owned"}}
    system.pool._build_system_docker_executor(config, system.logger, options)
    labels = system.run.call_args.kwargs["labels"]
    assert labels["com.nexent.sandbox.network"] == mode
    assert labels["com.nexent.workspace"] == "owned"
    assert labels[sb.TLS_LABEL] == sb.TLS_VERSION


@pytest.mark.parametrize("mode", [None, "enabled"])
@pytest.mark.parametrize("proxy", ["HTTP_PROXY=http://corp.example:3128", "https_proxy=http://proxy:8080",
                                   "ALL_PROXY=socks5://[2001:db8::1]:1080"])
def test_online_system_recovers_ordinary_proxy_without_recreation(system, mode, proxy):
    config = replace(system.config, network_disabled=False)
    if mode:
        system.container.labels["com.nexent.sandbox.network"] = mode
    system.container.attrs["Config"]["Env"] = [proxy, "NO_PROXY=localhost"]
    owner = system.pool._recover_docker_container(config, system.logger, False)
    assert owner.base_url == "https://127.0.0.1:49173"
    system.run.assert_not_called()
    system.container.remove.assert_not_called()


@pytest.mark.parametrize("mode,disabled,proxy", [
    ("restricted", False, ""),
    ("disabled", False, ""),
    ("enabled", True, ""),
    ("unknown", False, ""),
    (None, False, "http_proxy=http://172.20.0.2:19091"),
    (None, False, "ALL_PROXY=http://[fd00::1]:19091"),
    (None, False, "HTTP_PROXY=host:19091"),
    (None, False, "HTTPS_PROXY=http://proxy:bad"),
    (None, False, "HTTPS_PROXY=not a valid proxy"),
    (None, True, "HTTPS_PROXY=http://proxy:3128"),
])
def test_recovery_rejects_conflicting_or_ambiguous_network_without_probing(system, mode, disabled, proxy):
    if mode:
        system.container.labels["com.nexent.sandbox.network"] = mode
    system.container.attrs["Config"]["Env"] = [proxy]
    config = replace(system.config, network_disabled=disabled)
    with pytest.raises(sb.SandboxBackendUnavailableError):
        system.pool._recover_docker_container(config, system.logger, False)
    system.get.assert_not_called()
    system.container.remove.assert_not_called()


def test_legacy_online_proxy_requires_egress_bridge(system):
    system.container.attrs["NetworkSettings"]["Networks"] = {sb.SANDBOX_NETWORK_NAME: {}}
    system.container.attrs["Config"]["Env"] = ["HTTP_PROXY=http://proxy:3128"]
    with pytest.raises(sb.SandboxBackendUnavailableError):
        system.pool._recover_docker_container(replace(system.config, network_disabled=False), system.logger, False)
    system.get.assert_not_called()


@pytest.mark.parametrize("mode", ["enabled", "restricted", None])
def test_restricted_recovery_still_verifies_trusted_network_before_binding(system, mocker, mode):
    config = replace(system.config, network_proxy=MagicMock(), require_internal_docker_network=True,
                     failure_policy="error")
    if mode:
        system.container.labels["com.nexent.sandbox.network"] = mode
    verify = mocker.patch.object(sb, "_check_managed_docker_network")
    bind = mocker.patch.object(sb, "_bind_docker_proxy")
    if mode == "enabled":
        with pytest.raises(sb.SandboxBackendUnavailableError, match="network mode"):
            system.pool._recover_docker_container(config, system.logger, False)
        verify.assert_not_called()
        bind.assert_not_called()
        system.get.assert_not_called()
    else:
        owner = system.pool._recover_docker_container(config, system.logger, False)
        verify.assert_called_once_with(config, system.container)
        bind.assert_called_once_with(config, system.container)
        assert owner.container is system.container


def test_protected_recovery_preserves_bridge_owner_without_opening_gateway(system, monkeypatch):
    s = system
    s.config.require_internal_docker_network = True
    monkeypatch.setattr(sb, "_is_containerized_runtime", lambda: True)
    with pytest.raises(sb.SandboxBackendUnavailableError, match="control network"):
        s.pool._recover_docker_container(s.config, s.logger, False)
    s.get.assert_not_called()
    s.container.remove.assert_not_called()


@pytest.mark.parametrize("conflict", ["workspace", "image", "memory", "cpu"])
def test_recovery_rejects_base_conflict_before_network_or_proxy(system, mocker, conflict, tmp_path):
    config = replace(system.config, network_proxy=MagicMock(), require_internal_docker_network=True,
                     failure_policy="error")
    if conflict == "workspace":
        config.extra_kwargs = {"workspace_root": str(tmp_path)}
    elif conflict == "image":
        config.docker_image = "different:tag"
    elif conflict == "memory":
        config.memory_limit_mb *= 2
    else:
        config.cpu_quota = 0.5
    check = mocker.patch.object(sb, "_check_managed_docker_network")
    with pytest.raises(sb.SandboxBackendUnavailableError, match=conflict.upper() if conflict == "cpu" else conflict):
        system.pool.acquire_environment(config, system.logger)
    check.assert_not_called()
    config.network_proxy.attach.assert_not_called()
    system.get.assert_not_called()
    system.container.remove.assert_not_called()
    assert not system.pool._system_containers


def test_cancel_after_proxy_binding_detaches_without_removing_system(system, mocker):
    config = replace(system.config, network_proxy=MagicMock(), require_internal_docker_network=True,
                     failure_policy="error")
    detach = MagicMock()
    check = mocker.patch.object(sb, "_check_managed_docker_network")

    def bind(requested, container):
        check.assert_called_once_with(requested, container)
        system.get.assert_called_once()
        system.scope.cancel()
        return detach

    mocker.patch.object(sb, "_bind_docker_proxy", side_effect=bind)
    with pytest.raises(CancelledError):
        system.pool.acquire_environment(config, system.logger, cancellation_scope=system.scope)
    detach.assert_called_once_with()
    system.container.remove.assert_not_called()
    assert not system.pool._system_containers


@pytest.mark.parametrize("network_disabled", [True, False])
def test_fresh_pool_rejects_previous_restricted_network(system, monkeypatch, network_disabled):
    system.config.network_disabled = network_disabled
    system.container.attrs["Config"]["Env"] = ["HTTPS_PROXY=http://192.0.2.1:19091"]
    system.container.attrs["NetworkSettings"]["Networks"] = {sb.SANDBOX_NETWORK_NAME: {}}
    monkeypatch.setattr(sb, "_is_containerized_runtime", lambda: True)
    with pytest.raises(sb.SandboxBackendUnavailableError, match="proxy|egress"):
        system.pool.acquire_environment(system.config, system.logger)
    system.get.assert_not_called()
    system.container.remove.assert_not_called()


@pytest.mark.parametrize("scope", [sb.SandboxScope.SYSTEM, sb.SandboxScope.SESSION])
def test_protected_native_runtime_stops_before_container_creation(system, scope):
    s = system
    s.config.scope = scope
    s.config.require_internal_docker_network = True
    s.config.failure_policy = "error"
    with pytest.raises(sb.SandboxBackendUnavailableError, match="host Runtime"):
        s.pool._build_docker_executor(s.config, s.logger)
    s.run.assert_not_called()


@pytest.mark.parametrize("invalid", [None, "extra", "publication", "unknown", "external", "wrong-id"])
def test_actual_docker_network_attachment_is_required(system, invalid):
    net_id = "verified-id"
    s = system
    attrs = s.container.attrs
    attrs["HostConfig"] = {"NetworkMode": sb.SANDBOX_NETWORK_NAME}
    attrs["NetworkSettings"] = {
        "Networks": {sb.SANDBOX_NETWORK_NAME: {"NetworkID": net_id}},
        "Ports": {"8888/tcp": None},
    }
    network = MagicMock(id=net_id, attrs={"Name": sb.SANDBOX_NETWORK_NAME, "Driver": "bridge", "Internal": True})
    lookup = MagicMock(return_value=network)
    client = SimpleNamespace(networks=SimpleNamespace(get=lookup))
    if invalid == "extra":
        attrs["NetworkSettings"]["Networks"]["bridge"] = {"NetworkID": "other"}
    elif invalid == "publication":
        attrs["HostConfig"]["PortBindings"] = {"8888/tcp": [{"HostPort": "49173"}]}
    elif invalid == "unknown":
        lookup.side_effect = OSError("inspect unavailable")
    elif invalid == "external":
        network.attrs["Internal"] = False
    elif invalid == "wrong-id":
        network.id = "other"
    if invalid:
        with pytest.raises(sb.SandboxBackendUnavailableError, match="control network"):
            sb._require_docker_attachment(client, s.container, sb.SANDBOX_NETWORK_NAME, internal=True)
    else:
        sb._require_docker_attachment(client, s.container, sb.SANDBOX_NETWORK_NAME, internal=True)
        lookup.assert_called_once_with(net_id)


@pytest.mark.parametrize("network_disabled", [False, True])
@pytest.mark.parametrize("fail_creation", [False, True])
def test_managed_session_owns_and_cleans_its_specific_network(system, monkeypatch, network_disabled, fail_creation):
    s = system
    s.config.scope = sb.SandboxScope.SESSION
    s.config.network_disabled = network_disabled
    s.config.require_internal_docker_network = network_disabled
    s.config.isolate_docker_session_network = True
    runtime = MagicMock(id="runtime-id")
    s.client.containers.get = MagicMock(return_value=runtime)
    network = MagicMock(id="session-network-id")
    network.attrs = {"Internal": network_disabled, "Driver": "bridge", "Containers": {runtime.id: {}}}
    s.container.id = "session-id"
    s.container.client = s.client

    def create_control_network(name, **kwargs):
        network.name = network.attrs["Name"] = name
        assert kwargs["internal"] is network_disabled
        return network

    def run_container(image, **kwargs):
        if fail_creation:
            raise OSError("fixture creation failed")
        s.container.name = kwargs["name"]
        assert kwargs["network"] == network.name == f"{s.container.name}-control"
        assert "ports" not in kwargs
        s.container.attrs = {
            "HostConfig": {"NetworkMode": network.name},
            "NetworkSettings": {"Networks": {network.name: {"NetworkID": network.id}}},
        }
        network.attrs["Containers"][s.container.id] = {}
        return s.container

    monkeypatch.setattr(sb, "_is_containerized_runtime", lambda: True)
    monkeypatch.setattr(sb, "_require_no_runtime_forwarding", lambda: None)
    s.client.networks = SimpleNamespace(
        create=MagicMock(side_effect=create_control_network), get=MagicMock(return_value=network),
    )
    s.run.side_effect = run_container
    if fail_creation:
        with pytest.raises(OSError, match="fixture creation failed"):
            s.pool._build_session_docker_group(s.config, s.logger, {})
        s.container.remove.assert_not_called()
    else:
        group = s.pool._build_session_docker_group(s.config, s.logger, {})
        network.remove.assert_not_called()
        group.close_if_unused()
        s.container.remove.assert_called_once_with(force=True)
    network.connect.assert_called_once_with(runtime, aliases=["nexent-runtime"])
    network.disconnect.assert_called_once_with(runtime)
    network.remove.assert_called_once()


def test_cancel_during_recovery_closes_only_new_transport(system, monkeypatch):
    tls = MagicMock()

    def cancel_during_probe(*args, **kwargs):
        system.scope.cancel()
        return system.get(*args, **kwargs)

    tls.http.get.side_effect = cancel_during_probe
    monkeypatch.setattr(sb, "load_container_tls", lambda *_: tls)
    with pytest.raises(CancelledError):
        system.pool.acquire_environment(system.config, system.logger, cancellation_scope=system.scope)
    tls.close.assert_called_once()
    assert not system.pool._system_containers
    system.container.remove.assert_not_called()


def test_stopped_owner_allows_replacement(system, mocker):
    system.container.status = "exited"
    replacement = object()
    build = mocker.patch.object(system.pool, "_build_executor", return_value=replacement)
    assert system.pool._get_or_create_shared_docker_owner(system.config, system.logger, False) is replacement
    system.container.remove.assert_called_once_with()
    build.assert_called_once()


@pytest.mark.parametrize("entry", ["acquire_environment", "acquire"])
@pytest.mark.parametrize("field,value", [
    ("Memory", 1024**3), ("CpuQuota", 50000), ("CpuPeriod", 200000),
    ("Memory", None), ("CpuQuota", None), ("CpuPeriod", None),
    ("Image", "sha256:old"), ("Config.Image", "other:tag"),
])
def test_conflicting_recovery_never_publishes_or_replaces_owner(system, mocker, entry, field, value):
    attrs = system.container.attrs
    if field == "Config.Image":
        attrs["Config"]["Image"] = value
    elif field == "Image":
        attrs[field] = value
    elif value is None:
        del attrs["HostConfig"][field]
    else:
        attrs["HostConfig"][field] = value
    kernel = mocker.patch.object(sb, "_DockerKernelLease")
    with pytest.raises(sb.SandboxBackendUnavailableError):
        getattr(system.pool, entry)(system.config, system.logger)
    assert not system.pool._system_containers
    system.container.remove.assert_not_called()
    system.run.assert_not_called()
    system.get.assert_not_called()
    kernel.assert_not_called()


def test_recovered_owner_rechecks_new_kernel_request(system, mocker):
    kernel = mocker.patch.object(sb, "_DockerKernelLease")
    with system.pool.acquire_environment(system.config, system.logger) as lease:
        owner = lease.connection
        system.config.memory_limit_mb *= 2
        with pytest.raises(sb.SandboxBackendUnavailableError):
            system.pool.acquire(system.config, system.logger)
        assert system.pool._system_containers[system.config.docker_image] is owner
    kernel.assert_not_called()
    system.container.remove.assert_not_called()


@pytest.mark.parametrize("status", ["running", "paused", "restarting", "unknown"])
def test_stale_cleanup_refuses_unconfirmed_stop(system, status):
    system.container.status = status
    with pytest.raises(sb.SandboxBackendUnavailableError):
        system.pool._remove_stale_docker_containers(system.config, system.logger)
    system.container.remove.assert_not_called()


def test_recovery_rejects_unrequested_workspace(system):
    system.container.attrs["Mounts"] = [{"Type": "volume", "Name": "old", "Destination": "/work", "RW": True}]
    with pytest.raises(sb.SandboxBackendUnavailableError, match="workspace"):
        system.pool.acquire_environment(system.config, system.logger)
    system.container.remove.assert_not_called()
    system.run.assert_not_called()
    system.get.assert_not_called()


@pytest.mark.parametrize("failure", ["inspect", "image"])
def test_failed_inspection_preserves_owner(system, failure):
    operation = system.container.reload if failure == "inspect" else system.container.client.images.get
    operation.side_effect = OSError("daemon unavailable")
    with pytest.raises(sb.SandboxBackendUnavailableError):
        system.pool.acquire_environment(system.config, system.logger)
    system.container.remove.assert_not_called()
    system.run.assert_not_called()
    system.get.assert_not_called()


@pytest.mark.parametrize("bindings", [[], [{"HostIp": "0.0.0.0", "HostPort": "49173"}]])
def test_missing_or_public_mapping_fails_without_probing_other_service(system, bindings):
    s = system
    s.container.attrs["NetworkSettings"]["Ports"]["8888/tcp"] = bindings
    with pytest.raises(RuntimeError, match="no effective loopback"):
        s.pool._build_system_docker_executor(s.config, s.logger, {})
    s.get.assert_not_called()
    s.container.remove.assert_called_once_with(force=True)


@pytest.mark.parametrize("phase", ["before_create", "after_create", "probe", "shutdown"])
def test_cancel_unpublished_startup_cleans_only_created_container(system, phase):
    s = system
    if phase == "before_create":
        s.scope.cancel()
    elif phase == "after_create":
        def create(*args, **kwargs):
            s.scope.cancel()
            return s.container
        s.run.side_effect = create
    else:
        def probe(*args, **kwargs):
            if phase == "shutdown":
                s.pool._stop_evict.set()
            else:
                s.scope.cancel()
            raise OSError("connection closed")
        s.get.side_effect = probe
    with pytest.raises(CancelledError):
        s.pool._build_system_docker_executor(s.config, s.logger, {}, s.scope)
    if phase == "before_create":
        s.run.assert_not_called()
        s.container.remove.assert_not_called()
    else:
        s.container.remove.assert_called_once_with(force=True)
    assert not s.pool._system_containers


def test_cancel_after_kernel_creation_preserves_shared_owner_and_b(system, monkeypatch):
    s = system
    owner = SimpleNamespace(container=s.container, base_url="http://127.0.0.1:49173")
    s.pool._system_containers[s.config.docker_image] = owner
    b = MagicMock(container=s.container)
    s.pool._executors[id(b)] = b
    s.pool._lease_owners[id(b)] = owner
    lease = MagicMock(container=s.container)
    def create_lease(*args, **kwargs):
        s.scope.cancel()
        return lease
    monkeypatch.setattr(s.pool, "_is_alive", lambda owner: True)
    monkeypatch.setattr(sb, "_DockerKernelLease", create_lease)
    with pytest.raises(CancelledError):
        s.pool._acquire_shared_docker_kernel(s.config, s.logger, False, s.scope)
    lease.cleanup.assert_called_once()
    b.cleanup.assert_not_called()
    s.container.remove.assert_not_called()
    assert s.pool._system_containers[s.config.docker_image] is owner


def test_immediate_release_of_a_preserves_b_and_shared_container(system, monkeypatch):
    s = system
    owner = MagicMock()
    a, b = MagicMock(), MagicMock()
    s.pool._system_containers[s.config.docker_image] = owner
    for lease in (a, b):
        s.pool._lease_owners[id(lease)] = owner
        s.pool._executors[id(lease)] = lease
        s.pool._in_use[id(lease)] = s.config.docker_image
    destroy = MagicMock()
    monkeypatch.setattr(s.pool, "_destroy_executor", destroy)
    s.pool.release_immediate(a, s.logger)
    destroy.assert_called_once_with(a, s.logger)
    assert s.pool._system_containers[s.config.docker_image] is owner
    assert s.pool._executors[id(b)] is b


def test_unrelated_same_name_container_is_not_removed(system):
    s = system
    s.container.labels = {}
    s.pool._remove_stale_docker_containers(s.config, s.logger)
    s.container.remove.assert_not_called()


def test_cancel_before_owner_publication_cleans_unpublished_owner(system, monkeypatch):
    s = system
    owner = SimpleNamespace(container=s.container, base_url="http://127.0.0.1:49173")
    monkeypatch.setattr(s.pool, "_recover_docker_container", lambda *args: None)
    monkeypatch.setattr(s.pool, "_remove_stale_docker_containers", lambda *args: None)
    def build(*args, cancellation_scope=None):
        assert cancellation_scope is s.scope
        s.scope.cancel()
        return owner
    monkeypatch.setattr(s.pool, "_build_executor", build)
    destroy = MagicMock()
    monkeypatch.setattr(s.pool, "_destroy_executor", destroy)
    with pytest.raises(CancelledError):
        s.pool._acquire_shared_docker_kernel(s.config, s.logger, False, s.scope)
    destroy.assert_called_once_with(owner, s.logger)
    assert not s.pool._system_containers
    assert s.pool._container_build_lock.acquire(blocking=False)
    s.pool._container_build_lock.release()


def test_system_cancellation_never_falls_back_to_local(system, monkeypatch):
    s = system
    monkeypatch.setitem(sys.modules, "smolagents.remote_executors", SimpleNamespace(DockerExecutor=object()))
    builder = MagicMock(side_effect=CancelledError("cancelled"))
    local = MagicMock()
    monkeypatch.setattr(s.pool, "_build_system_docker_executor", builder)
    monkeypatch.setattr(sb, "_make_local_executor", local)
    with pytest.raises(CancelledError):
        s.pool._build_docker_executor(s.config, s.logger, cancellation_scope=s.scope)
    assert builder.call_args.kwargs["cancellation_scope"] is s.scope
    local.assert_not_called()


@pytest.mark.parametrize('port', ['', None, 'bad', '0', '-1', '65536'])
def test_invalid_published_ports_are_not_used(system, port):
    system.container.attrs['NetworkSettings']['Ports']['8888/tcp'] = [
        {'HostIp': '127.0.0.1', 'HostPort': port},
    ]
    with pytest.raises(RuntimeError, match='no effective loopback'):
        sb._published_sandbox_port(system.container)
    with pytest.raises(sb.SandboxBackendUnavailableError):
        system.pool._recover_docker_container(system.config, system.logger, False)
    system.get.assert_not_called()


def test_port_parser_skips_invalid_binding_and_uses_valid_loopback(system):
    system.container.attrs['NetworkSettings']['Ports']['8888/tcp'] = [
        {'HostIp': '0.0.0.0', 'HostPort': '8888'},
        {'HostIp': '127.0.0.1', 'HostPort': 'bad'},
        {'HostIp': '127.0.0.1', 'HostPort': '65535'},
    ]
    assert sb._published_sandbox_port(system.container) == 65535


@pytest.mark.parametrize('matching_mount', [False, True])
def test_recovery_requires_matching_bind_mount(system, tmp_path, matching_mount):
    system.config.workspace_mode = 'bind'
    system.config.container_workspace_root = '/mnt/work'
    system.config.extra_kwargs = {'workspace_root': str(tmp_path)}
    mapping = system.config.bind_workspace()
    system.container.labels['com.nexent.workspace'] = mapping.mount_id
    system.container.attrs['Mounts'] = [{
        'Type': 'bind', 'Source': str(tmp_path if matching_mount else tmp_path / 'wrong'),
        'Destination': '/mnt/work', 'RW': True,
    }]
    if matching_mount:
        result = system.pool._recover_docker_container(system.config, system.logger, False)
        assert result.container is system.container
        system.get.assert_called_once()
    else:
        with pytest.raises(sb.SandboxBackendUnavailableError, match="workspace"):
            system.pool.acquire_environment(system.config, system.logger)
        system.run.assert_not_called()
        system.get.assert_not_called()
    system.container.remove.assert_not_called()


@pytest.mark.parametrize("mismatch", [None, "source", "destination"])
@pytest.mark.parametrize("mount_type", ["bind", "volume"])
def test_recovery_checks_legacy_workspace_before_reuse(system, tmp_path, mount_type, mismatch):
    root = str(tmp_path.resolve())
    system.config.extra_kwargs = {"workspace_root": root}
    mount = {
        "Type": mount_type,
        "Destination": str(tmp_path / "other") if mismatch == "destination" else root,
        "RW": True,
    }
    if mount_type == "volume":
        system.config.extra_kwargs["workspace_volume_name"] = "workspace-a"
        mount["Name"] = "workspace-b" if mismatch == "source" else "workspace-a"
    else:
        mount["Source"] = str(tmp_path / "other") if mismatch == "source" else root
    system.container.attrs["Mounts"] = [mount]
    if mismatch is None:
        owner = system.pool._recover_docker_container(system.config, system.logger, False)
        assert owner.container is system.container
        system.get.assert_called_once()
    else:
        with pytest.raises(sb.SandboxBackendUnavailableError, match="workspace"):
            system.pool.acquire(system.config, system.logger)
        system.run.assert_not_called()
        system.get.assert_not_called()
    system.container.remove.assert_not_called()


@pytest.mark.parametrize('response', ['invalid', 'exception'])
def test_system_startup_timeout_cleans_created_container(system, monkeypatch, response):
    times = iter([0, 0, 1000])
    monkeypatch.setattr(sb.time, 'monotonic', lambda: next(times))
    monkeypatch.setattr(system.pool._stop_evict, 'wait', lambda _: None)
    if response == 'invalid':
        system.get.return_value = SimpleNamespace(raise_for_status=lambda: None, json=dict)
    else:
        system.get.side_effect = OSError('unavailable')
    with pytest.raises(RuntimeError, match='did not become ready'):
        system.pool._build_system_docker_executor(system.config, system.logger, {})
    system.container.remove.assert_called_once_with(force=True)
    assert not system.pool._system_containers


@pytest.mark.parametrize('deployment_bind', [False, True])
def test_changed_system_workspace_does_not_destroy_active_owner(system, tmp_path, monkeypatch, deployment_bind):
    if deployment_bind:
        system.config.workspace_mode = 'bind'
        system.config.container_workspace_root = '/mnt/nexent/workdir'
        system.config.extra_kwargs['workspace_root'] = str(tmp_path)
        system.config.docker_workspace_source = '/srv/nexent-data/agent-workspace'
        original = replace(system.config, docker_workspace_source='/srv/old/agent-workspace')
    else:
        original = sb.SandboxConfig(
            level=sb.SandboxLevel.DOCKER, workspace_mode='bind', container_workspace_root='/mnt/old',
            extra_kwargs={'workspace_root': str(tmp_path)},
        )
    owner = SimpleNamespace(_nexent_sandbox_config=original, container=system.container)
    system.pool._system_containers[system.config.docker_image] = owner
    destroy = MagicMock()
    monkeypatch.setattr(system.pool, '_destroy_executor', destroy)
    with pytest.raises(RuntimeError, match='workspace changed'):
        system.pool._acquire_shared_docker_kernel(system.config, system.logger, False)
    destroy.assert_not_called()
    assert system.pool._system_containers[system.config.docker_image] is owner


def test_failed_new_lease_preserves_owner_with_active_leases(system, monkeypatch):
    owner = SimpleNamespace(_nexent_sandbox_config=system.config, container=system.container, base_url='http://127.0.0.1')
    system.pool._system_containers[system.config.docker_image] = owner
    active = SimpleNamespace(container=system.container)
    system.pool._executors[id(active)] = active
    monkeypatch.setattr(system.pool, '_is_alive', lambda _: True)
    monkeypatch.setattr(sb, '_DockerKernelLease', MagicMock(side_effect=OSError('connect failed')))
    destroy = MagicMock()
    monkeypatch.setattr(system.pool, '_destroy_executor', destroy)
    with pytest.raises(RuntimeError, match='preserving the shared container'):
        system.pool._acquire_shared_docker_kernel(system.config, system.logger, False)
    destroy.assert_not_called()
    assert system.pool._executors[id(active)] is active


def test_cancel_before_lease_registration_preserves_shared_owner(system, monkeypatch):
    owner = SimpleNamespace(_nexent_sandbox_config=system.config, container=system.container, base_url='http://127.0.0.1')
    system.pool._system_containers[system.config.docker_image] = owner
    lease = MagicMock()
    monkeypatch.setattr(system.pool, '_is_alive', lambda _: True)
    monkeypatch.setattr(sb, '_DockerKernelLease', lambda *args, **kwargs: lease)
    def wrap(executor, *args):
        system.scope.cancel()
        return executor
    monkeypatch.setattr(sb, '_wrap_executor', wrap)
    with pytest.raises(CancelledError, match='acquisition cancelled'):
        system.pool._acquire_shared_docker_kernel(system.config, system.logger, False, system.scope)
    lease.cleanup.assert_called_once()
    assert not system.pool._executors
    assert system.pool._system_containers[system.config.docker_image] is owner
