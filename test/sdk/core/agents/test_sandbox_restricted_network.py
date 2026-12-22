# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Verify the effective Docker control network and the lifetime of a proxy binding."""

import logging
from dataclasses import replace
from types import SimpleNamespace

import pytest

from nexent.core.agents.sandbox import execution as sb
from nexent.core.agents.sandbox_contracts import (
    SandboxBackendUnavailableError,
    SystemSandboxProfile,
    sandbox_proxy_environment,
)


@pytest.fixture
def restricted(mocker):
    mocker.patch.object(sb, "_is_containerized_runtime", return_value=True)
    mocker.patch.object(sb, "_require_no_runtime_forwarding")
    proxy = mocker.Mock()
    config = sb.SandboxConfig(level=sb.SandboxLevel.DOCKER, failure_policy="error",
                              isolate_docker_session_network=True, network_proxy=proxy)
    box = mocker.Mock(id="sandbox", status="running")
    box.name = "session"
    client = box.client
    runtime = client.containers.get.return_value
    runtime.id = "runtime"
    network = client.networks.get.return_value
    network.id = "net-1"
    network.attrs = {
        "Name": "session-control", "Driver": "bridge", "Internal": True,
        "Containers": {"runtime": {"IPv4Address": "172.20.0.2/24"}, "sandbox": {"IPv4Address": "172.20.0.3/24"}},
    }
    box.attrs = {
        "HostConfig": {"NetworkMode": network.id, "CapDrop": ["CAP_NET_ADMIN", "NET_RAW"]},
        "NetworkSettings": {"Networks": {"session-control": {"NetworkID": network.id}}},
        "Config": {"Env": [f"{k}={v}" for k, v in sandbox_proxy_environment("172.20.0.2").items()]},
    }
    return config, box, network, runtime


def test_proxy_options_use_runtime_endpoint_and_preserve_non_proxy_environment(restricted):
    _, _, network, runtime = restricted
    options = {"environment": {"LANG": "C", "http_proxy": "stale"}}
    sb._docker_proxy_run_options(network, runtime, options)
    network.reload.assert_called_once_with()
    assert options["environment"]["LANG"] == "C"
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        assert options["environment"][key] == "http://172.20.0.2:19091"
    assert set(options["cap_drop"]) == {"NET_RAW", "NET_ADMIN"}
    env = sandbox_proxy_environment("2001:db8::1")
    forwarded = env["KG_ENV_PROCESS_WHITELIST"].split(",")
    assert set(forwarded) == {
        "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
        "http_proxy", "https_proxy", "all_proxy", "no_proxy",
    }
    assert env["https_proxy"] == "http://[2001:db8::1]:19091"
    assert env["NO_PROXY"] == env["no_proxy"] == "127.0.0.1,localhost,::1,2001:db8::1,nexent-runtime"


@pytest.mark.parametrize("change", ["stopped", "address", "missing_address", "extra_member", "runtime_lookup"])
def test_each_proxy_admission_requires_the_original_running_endpoint(restricted, change):
    config, box, network, _ = restricted
    close = sb._bind_docker_proxy(config, box)
    attach = config.network_proxy.attach
    assert close is attach.return_value
    assert attach.call_args.args == ("sandbox", "172.20.0.3", "172.20.0.2")
    verify = attach.call_args.kwargs["verify"]
    verify()
    members = network.attrs["Containers"]
    if change == "stopped":
        box.status = "exited"
    elif change == "address":
        members["sandbox"]["IPv4Address"] = "172.20.0.4/24"
    elif change == "missing_address":
        members["sandbox"].clear()
    elif change == "extra_member":
        members["unrelated"] = {}
    else:
        box.client.containers.get.side_effect = OSError()
    with pytest.raises(SandboxBackendUnavailableError):
        verify()
    attach.assert_called_once()
    assert box.reload.call_count == 3


@pytest.mark.parametrize("change", ["privileged", "cap_add", "cap_drop", "proxy", "network", "port", "inspect"])
def test_script_runner_rechecks_isolation_before_execution(restricted, change):
    config, box, _, _ = restricted
    runner = sb.SandboxSkillScriptRunner(SimpleNamespace(container=box, _nexent_sandbox_config=config))
    host = box.attrs["HostConfig"]
    if change == "privileged":
        host["Privileged"] = True
    elif change == "cap_add":
        host["CapAdd"] = ["NET_RAW"]
    elif change == "cap_drop":
        host["CapDrop"] = ["NET_ADMIN"]
    elif change == "proxy":
        box.attrs["Config"]["Env"].append("HTTPS_PROXY=")
    elif change == "network":
        box.attrs["NetworkSettings"]["Networks"]["bridge"] = {}
    elif change == "port":
        host["PortBindings"] = {"8888/tcp": [{"HostIp": "127.0.0.1"}]}
    else:
        box.reload.side_effect = OSError()
    with pytest.raises(SandboxBackendUnavailableError):
        runner._execute_process(["true"])
    box.exec_run.assert_not_called()


def test_native_session_accepts_only_a_loopback_jupyter_mapping(restricted, mocker):
    config, box, network, _ = restricted
    mocker.patch.object(sb, "_is_containerized_runtime", return_value=False)
    with pytest.raises(SandboxBackendUnavailableError, match="host Runtime"):
        sb._check_managed_docker_network(config, box)
    native = replace(config, network_proxy=None)
    del network.attrs["Containers"]["runtime"]
    ports = {"8888/tcp": [{"HostIp": "127.0.0.1", "HostPort": "49173"}]}
    box.attrs["NetworkSettings"]["Ports"] = ports
    assert sb._check_managed_docker_network(native, box) == (network, None)
    ports["8888/tcp"].append({"HostIp": "0.0.0.0", "HostPort": "49173"})
    with pytest.raises(SandboxBackendUnavailableError, match="published port"):
        sb._check_managed_docker_network(native, box)


@pytest.mark.parametrize("flags", [("0", "0"), ("1", "0"), ("0", "1"), ("0", OSError())])
def test_forwarding_check_requires_readable_disabled_flags(mocker, flags):
    mocker.patch.object(sb.Path, "exists", return_value=True)
    mocker.patch.object(sb.Path, "read_text", side_effect=flags)
    if flags == ("0", "0"):
        sb._require_no_runtime_forwarding()
    else:
        with pytest.raises(SandboxBackendUnavailableError, match="forwarding"):
            sb._require_no_runtime_forwarding()


@pytest.mark.parametrize("detach_failed", [False, True])
def test_cleanup_detaches_once_and_releases_only_the_owned_network(restricted, mocker, detach_failed, caplog):
    config, box, network, runtime = restricted
    logger = logging.getLogger(__name__)
    owner = sb._RecoveredDockerExecutor(box, logger, "sandbox", tls_client=mocker.Mock())
    owner._close_proxy = sb._bind_docker_proxy(config, box)
    if detach_failed:
        owner._close_proxy.side_effect = SandboxBackendUnavailableError("private diagnostic")
    owner.detach_proxy()
    owner.detach_proxy()
    config.network_proxy.attach.return_value.assert_called_once_with()
    if detach_failed:
        assert "cleanup deferred" in caplog.text and "private diagnostic" not in caplog.text
    sb._remove_session_network(network, runtime, logger)
    network.disconnect.assert_called_once_with(runtime)
    network.remove.assert_called_once_with()


def test_restricted_profile_requires_consistent_policy_and_no_fallback(restricted):
    config, _, _, _ = restricted
    for values in ({"network_disabled": False}, {"failure_policy": "local"}, {"level": sb.SandboxLevel.LOCAL}):
        with pytest.raises(ValueError, match="Restricted networking"):
            replace(config, **values)
    with pytest.raises(ValueError, match="physical network isolation"):
        SystemSandboxProfile("sandbox", "claim", network_disabled=False, restricted_network=True)
    profile = SystemSandboxProfile("sandbox", "claim", restricted_network=True)
    with pytest.raises(ValueError, match="restricted network policy"):
        profile.validate_config(SimpleNamespace(**profile.policy_defaults()))
    with pytest.raises(SandboxBackendUnavailableError, match="dedicated internal network"):
        sb.SandboxPoolManager()._build_docker_executor(
            replace(config, isolate_docker_session_network=False), logging.getLogger(__name__),
        )


def test_session_creation_binds_only_a_verified_runtime_and_checks_each_lease(restricted, mocker):
    config, box, network, runtime = restricted
    client = box.client
    mocker.patch("docker.from_env", return_value=client)
    client.version.return_value = {"Version": "20.10.24"}

    def create_network(name, **kwargs):
        network.name = network.attrs["Name"] = name
        return network

    def run_container(image, **kwargs):
        box.name = kwargs["name"]
        box.attrs["NetworkSettings"]["Networks"] = {kwargs["network"]: {"NetworkID": network.id}}
        box.attrs["Config"]["Env"] = [f"{k}={v}" for k, v in kwargs["environment"].items()]
        box.attrs["HostConfig"]["CapDrop"] = kwargs["cap_drop"]
        return box

    client.networks.create.side_effect = create_network
    client.containers.run.side_effect = run_container
    mocker.patch.object(sb, "_seed_pnpm_offline_store")
    tls = mocker.patch.object(sb, "load_container_tls").return_value
    tls.http.get.return_value.json.return_value = []
    pool = sb.SandboxPoolManager()
    logger = logging.getLogger(__name__)
    group = pool._build_session_docker_group(config, logger, {})
    try:
        creation = client.containers.run.call_args.kwargs
        assert "ports" not in creation and creation["network"] == network.name == f"{box.name}-control"
        assert creation["environment"]["HTTP_PROXY"] == "http://172.20.0.2:19091"
        assert client.networks.create.call_args.kwargs["internal"] is True
        network.connect.assert_called_once_with(runtime, aliases=["nexent-runtime"])
        network.attrs["Containers"]["extra"] = {}
        with pytest.raises(SandboxBackendUnavailableError, match="membership"):
            pool._lease_session_docker_kernel(config, logger, group)
    finally:
        group.close_if_unused()
    config.network_proxy.attach.return_value.assert_called_once()
    network.remove.assert_called_once()


def test_network_cleanup_handles_an_already_detached_runtime(restricted, caplog):
    _, _, network, runtime = restricted
    del network.attrs["Containers"][runtime.id]
    network.remove.side_effect = OSError("sensitive diagnostic")
    sb._remove_session_network(network, runtime, logging.getLogger(__name__))
    network.disconnect.assert_not_called()
    assert "net-1" in caplog.text and "OSError" in caplog.text
    assert "sensitive diagnostic" not in caplog.text


def test_docker_admission_rejects_host_runtime_and_offline_local_fallback(restricted, mocker):
    config, _, _, _ = restricted
    logger = logging.getLogger(__name__)
    pool = sb.SandboxPoolManager()
    with pytest.raises(SandboxBackendUnavailableError, match="local fallback"):
        pool._build_docker_executor(
            replace(config, network_proxy=None, require_internal_docker_network=True, failure_policy="local"), logger,
        )
    mocker.patch.object(sb, "_is_containerized_runtime", return_value=False)
    with pytest.raises(SandboxBackendUnavailableError, match="host Runtime"):
        pool._build_docker_executor(config, logger)
