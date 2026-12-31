# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Offline regression for exception selection, opt-in, backups and recovery."""
from pathlib import Path
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from unittest.mock import patch
from urllib.request import ProxyHandler, Request, build_opener

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import deployment_exceptions as modes
from suite_runtime import finalize, save

REPO = Path(__file__).resolve().parents[4]


def test_suite_mock_runtime_state_never_changes_source_json(tmp_path):
    source = tmp_path / "checkout/mock"
    shutil.copytree(REPO / "test-e2e/infra/mock-services/ext-knowledge-mock", source,
                    ignore=shutil.ignore_patterns("_state", "__pycache__"))
    before = {str(p.relative_to(source)): p.read_bytes() for p in source.rglob("*.json")}
    state = tmp_path / "test-home/case/runtime/ext-knowledge-state"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    env = {**os.environ, "EXT_KNOWLEDGE_AIDP_MOCK_PATH": str(
        REPO / "test/ext_components/aidp/mock_servers/aidp_mgmt_mock_server.py")}
    with (tmp_path / "mock.log").open("w", encoding="utf-8") as output:
        process = subprocess.Popen([sys.executable, str(source / "server.py"), "--host", "127.0.0.1",
                                    "--port", str(port), "--state-dir", str(state)],
                                   env=env, stdout=output, stderr=subprocess.STDOUT)
        try:
            opener = build_opener(ProxyHandler({}))
            deadline = time.monotonic() + 20
            while True:
                try:
                    with opener.open(f"http://127.0.0.1:{port}/health", timeout=1) as response:
                        assert response.status == 200
                    break
                except OSError:
                    assert process.poll() is None, (tmp_path / "mock.log").read_text()
                    assert time.monotonic() < deadline, "Mock did not become ready"
                    time.sleep(0.1)
            with opener.open(Request(f"http://127.0.0.1:{port}/_reset", method="POST"), timeout=3) as response:
                assert response.status == 200
            assert (state / "aidp.json").is_file()
            assert (state / "dify.json").is_file()
            after = {str(p.relative_to(source)): p.read_bytes() for p in source.rglob("*.json")}
            assert after == before
            assert not (source / "_state").exists()
        finally:
            process.terminate()
            process.wait(timeout=10)


def test_only_active_exceptions_switch_and_normal_cases_run_once():
    rules = modes.catalog(REPO)
    records = [{"case_id": key, "status": status} for key, status in [
        ("ORDINARY-01", "active"), ("CTR-047", "active"), ("PW-KB-AIDP-01", "retired")]]
    grouped = modes.groups(records, rules)
    assert [r["case_id"] for r in grouped["local"]] == ["ORDINARY-01", "PW-KB-AIDP-01"]
    assert [r["case_id"] for r in grouped["modelengine"]] == ["CTR-047"]
    assert "aidp" not in grouped


def test_daily_tfp_group_contains_only_the_two_deployed_cases():
    rules = modes.catalog(REPO)
    records = [{"case_id": key, "status": "active"}
               for key in ("TFP-D3-001", "TFP-D4-001", "TFP-D1-005", "PW-KB-AIDP-01", "CTR-047")]
    selected = modes.groups(records, rules)
    assert list(selected) == ["local", "modelengine", "aidp", "tfp"]
    assert [record["case_id"] for record in selected["tfp"]] == ["TFP-D3-001", "TFP-D4-001"]
    assert [record["case_id"] for record in selected["local"]] == ["TFP-D1-005"]


def test_jiuwen_cases_route_by_deployment_requirement():
    rules = modes.catalog(REPO)
    fixed = {
        "JIUWEN-CONCURRENCY-D3-001", "JIUWEN-IMAGE-D3-001", "JIUWEN-RESOURCES-D3-003",
        "JIUWEN-CLARIFICATION-D4-001", "JIUWEN-CREATOR-RESOURCES-D4-001",
        "JIUWEN-SKILL-CREATOR-D4-001", "JIUWEN-SKILL-FILES-D4-001", "JIUWEN-WORKBENCH-HITL-D4-001",
    }
    roundtrip = {"JIUWEN-RELEASE-D3-001", "JIUWEN-REAL-UI-D4-001"}
    dual = roundtrip | {"CHAT-RETRY-HISTORY-D4-001", "JIUWEN-DELEGATION-D4-001"}
    local = {"JIUWEN-OUTPUT-D3-001", "JIUWEN-RESOURCES-D3-001", "JIUWEN-AGENT-CREATOR-D4-001",
             "JIUWEN-MODEL-BRIDGE-D5-001"}
    records = [{"case_id": key, "status": "active"} for key in sorted(fixed | local | dual)]
    grouped = modes.groups(records, rules, shared=True)
    assert rules["profiles"]["jiuwen"]["environment"] == {"NEXENT_AGENT_CORE": "jiuwen"}
    assert {label: {r["case_id"] for r in group} for label, group in grouped.items()} == {
        "local": local | dual, "jiuwen": fixed | dual, "restore-local": roundtrip,
    }
    for record in records:
        if record["case_id"] in dual:
            selected = modes.groups([record], rules)
            expected = ["local", "jiuwen", "restore-local"] if record["case_id"] in roundtrip else ["local", "jiuwen"]
            assert list(selected) == expected
            assert all(group == [record] for group in selected.values())


def test_dual_core_rollup_requires_each_phase_and_preserves_failure():
    record = {"case_id": "CASE", "stage": "D4"}
    phases = modes.CORE_PHASES["roundtrip"]
    passed = {"result": "PASS", "acceptance_status": "MAPPED_EXECUTION_PASSED"}
    variants = {"local": passed, "jiuwen": passed}
    assert modes.core_result(record, phases, variants)["result"] == "BLOCKED_BY_DEPENDENCY"
    variants["jiuwen"] = {"result": "FAIL", "reason": "assertion failed"}
    outcome = modes.core_result(record, phases, variants)
    assert outcome["result"] == "FAIL" and outcome["reason"] == "assertion failed"
    variants.update(jiuwen=passed)
    variants["restore-local"] = passed
    outcome = modes.core_result(record, phases, variants)
    assert outcome["result"] == "PASS" and len(outcome["evidence"]) == 3
    assert outcome["acceptance_status"] == "MAPPED_EXECUTION_PASSED"


def test_d4_plan_partitions_every_step_into_its_deployment_phase(tmp_path):
    from run_cases import d4_plan

    case = REPO / "test-e2e/cases/JIUWEN-REAL-UI-D4-001/case.yaml"
    original = yaml.safe_load(case.read_bytes())["case"]["steps"]
    for phase, indices in {"local": (0,), "jiuwen": (1, 3), "restore-local": (2,)}.items():
        plan = d4_plan(case, tmp_path / phase, phase)
        item, = json.loads(plan.read_text(encoding="utf-8"))["items"]
        assert item["steps"] == "\n".join(f"{number}. {original[index]['action']}"
                                          for number, index in enumerate(indices, 1))
    with pytest.raises(ValueError, match="managed deployment phase"):
        d4_plan(case, tmp_path / "standalone")


def test_docker_preflight_rejects_bridge_kept_only_in_engine_metadata(monkeypatch):
    import local_preflight as preflight

    monkeypatch.setattr(preflight.sys, "platform", "linux")
    responses = iter([
        [{"Endpoints": {"docker": {"Host": "unix:///var/run/docker.sock"}}}],
        [{"Driver": "bridge", "Options": {"com.docker.network.bridge.name": "docker0"}}],
    ])
    with patch.object(preflight.subprocess, "run") as run, patch.object(preflight, "Path") as paths:
        run.side_effect = lambda *_a, **_kw: type("Output", (), {"stdout": json.dumps(next(responses))})()
        paths.return_value.__truediv__.return_value.__truediv__.return_value.is_dir.return_value = False
        with pytest.raises(RuntimeError, match="default bridge device docker0 is missing"):
            preflight.check_default_docker_bridge({})
    assert [call.args[0][1:3] for call in run.call_args_list] == [["context", "inspect"], ["network", "inspect"]]


@pytest.mark.parametrize("mismatch", [None, "gateway", "/nexent-management", "/nexent-runtime"])
def test_jiuwen_requires_agreement_between_gateway_and_service_containers(tmp_path, mismatch):
    switch = modes.ModeSwitch(tmp_path, tmp_path, tmp_path / "run", {}, {}, None)
    switch.jiuwen_requested = True
    containers = [
        {"Name": name, "Config": {"Env": ["NEXENT_AGENT_CORE=" + ("jiuwen" if name != mismatch else "smolagents")]}}
        for name in ("/nexent-management", "/nexent-runtime", "/nexent-web")
    ]
    gateway = {"enable_aidp_knowledge": False, "agent_core": "smolagents" if mismatch == "gateway" else "jiuwen"}
    with patch.object(switch, "_gateway_deployment_mode", return_value=gateway), \
            patch.object(modes.subprocess, "check_output", return_value=json.dumps(containers)), \
            patch.object(modes.time, "sleep"):
        if mismatch:
            with pytest.raises(RuntimeError, match="mode mismatch"):
                switch.verify(modes.JIUWEN_MODE, "jiuwen")
        else:
            switch.verify(modes.JIUWEN_MODE, "jiuwen")
            receipt = json.loads((switch.directory / "jiuwen/mode-verification.json").read_text())
            assert receipt["agent_core"] == "jiuwen"


@pytest.mark.parametrize("variant", ["docker-compose.yml", "docker-compose.prod.yml"])
def test_runtime_workspace_mount_matches_the_docker_sandbox_source(variant):
    compose = yaml.safe_load((REPO / "deploy/docker/compose" / variant).read_bytes())
    runtime = compose["services"]["nexent-runtime"]
    assert "${ROOT_DIR}/agent-workspace:/mnt/nexent/workdir" in runtime["volumes"]
    assert runtime["environment"]["NEXENT_SANDBOX_DOCKER_WORKSPACE_SOURCE"] == "${ROOT_DIR}/agent-workspace"
    overlay = yaml.safe_load((REPO / modes.TFP_OVERRIDE).read_bytes())["services"]["nexent-runtime"]
    assert overlay["environment"]["NEXENT_SANDBOX_DOCKER_WORKSPACE_SOURCE"] == overlay["environment"]["AGENT_WORKSPACE_ROOT"]


@pytest.mark.parametrize("configuration", ["same", "wrong-project", "wrong-root", "different-hash"])
def test_tfp_runtime_override_only_uses_the_reproducible_owned_compose_service(tmp_path, configuration):
    base = str(tmp_path / "deploy/docker/compose/docker-compose.prod.yml")
    workspace = tmp_path / "private/workspace"
    labels = {"com.docker.compose.project": "inventory" if configuration == "wrong-project" else "nexent",
              "com.docker.compose.service": "nexent-runtime",
              "com.docker.compose.project.config_files": "/other/compose.yml" if configuration == "wrong-root" else base,
              "com.docker.compose.config-hash": "owned-hash"}
    replies = [json.dumps([{"Config": {"Labels": labels}}]),
               "nexent-runtime other-hash" if configuration == "different-hash" else "nexent-runtime owned-hash"]
    with patch.object(modes.subprocess, "check_output", side_effect=replies) as inspect, \
            patch.object(modes, "logged", return_value=0) as compose:
        if configuration == "same":
            modes.apply_tfp_workspace(tmp_path, workspace, {}, tmp_path, 30)
            assert "--hash" in inspect.call_args.args[0]
            command, cwd, env, *_ = compose.call_args.args
            assert cwd == tmp_path and env["NEXENT_TFP_WORKSPACE"] == workspace.as_posix()
            assert command[-9:] == ["-f", str(tmp_path / modes.TFP_OVERRIDE), "up", "-d", "--no-deps", "--no-build",
                                     "--pull", "never", "nexent-runtime"]
        else:
            with pytest.raises(RuntimeError, match="TFP overlay"):
                modes.apply_tfp_workspace(tmp_path, workspace, {}, tmp_path, 30)
            compose.assert_not_called()


def test_tfp_mode_verifies_active_bind_mount_and_requires_local_volume_on_restore(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    switch = modes.ModeSwitch(REPO, tmp_path, tmp_path, {}, {}, None)
    switch.tfp_requested = True
    mount_path = switch.tfp_workspace.as_posix()
    local = {"Source": "/docker/volume", "Destination": "/mnt/nexent/workdir", "Type": "volume", "RW": True}
    bound = {"Source": mount_path, "Destination": mount_path, "Type": "bind", "RW": True}
    runtime = {"Name": "/nexent-runtime", "Config": {"Env": []}, "Mounts": [local]}
    management = {"Name": "/nexent-management", "Config": {"Env": []}}
    monkeypatch.setattr(switch, "_gateway_deployment_mode", AsyncMock(return_value={"enable_aidp_knowledge": False}))
    monkeypatch.setattr(modes.subprocess, "check_output", lambda *_args, **_kwargs: json.dumps([runtime, management]))
    monkeypatch.setattr(modes.time, "sleep", lambda _: None)
    switch.verify({}, "local")

    switch.tfp_switched = True
    flags = [f"{key}={value}" for key, value in modes.TFP_CONTAINER_MODE.items()]
    management["Config"]["Env"] = flags
    runtime["Config"]["Env"] = [*flags, "AGENT_WORKSPACE_ROOT=" + mount_path]
    with pytest.raises(RuntimeError, match="mode mismatch"):
        switch.verify(modes.TFP_MODE, "tfp")
    runtime["Mounts"] = [bound]
    switch.verify(modes.TFP_MODE, "tfp")

    runtime["Config"]["Env"] = management["Config"]["Env"] = []
    with pytest.raises(RuntimeError, match="mode mismatch"):
        switch.verify({}, "restore-local")
    runtime["Mounts"] = [local]
    switch.verify({}, "restore-local")


def test_docx_overlay_verifies_full_sandbox_and_exact_local_restore(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    switch = modes.ModeSwitch(REPO, tmp_path, tmp_path, {}, {}, None)
    switch.docx_image = "sandbox-full:test"
    runtime = {"Name": "/nexent-runtime", "Config": {"Env": ["NEXENT_SANDBOX_DOCKER_IMAGE=sandbox:test"]}}
    management = {"Name": "/nexent-management", "Config": {"Env": []}}
    monkeypatch.setattr(switch, "_gateway_deployment_mode", AsyncMock(return_value={"enable_aidp_knowledge": False}))
    monkeypatch.setattr(modes.subprocess, "check_output", lambda *_args, **_kwargs: json.dumps([runtime, management]))
    monkeypatch.setattr(modes.time, "sleep", lambda _: None)
    switch.verify({}, "local")
    with pytest.raises(RuntimeError, match="sandbox image"):
        switch.verify({}, "jiuwen")
    runtime["Config"]["Env"] = ["NEXENT_SANDBOX_DOCKER_IMAGE=sandbox-full:test"]
    switch.verify({}, "jiuwen")
    with pytest.raises(RuntimeError, match="sandbox image"):
        switch.verify({}, "restore-local")
    runtime["Config"]["Env"] = ["NEXENT_SANDBOX_DOCKER_IMAGE=sandbox:test"]
    switch.verify({}, "restore-local")


@pytest.mark.parametrize(("case", "service"), [
    ("V5-BASELINE-AIDP-CHUNK-D2-001", "knowledge-provider"),
    ("JIUWEN-RESOURCES-D3-003", "mcp-server"),
])
def test_deployed_probes_declare_their_worker_services(case, service):
    path = REPO / "test-e2e/cases" / case / "execution.yaml"
    assert service in yaml.safe_load(path.read_bytes())["required_mock_services"]


def test_every_feature_gated_aidp_case_has_deployment_and_owned_mock():
    policy = json.loads((REPO / 'test-e2e/infra/automation/feature-test-policy.json').read_text())
    gated = policy['required_features']['aidp_knowledge']
    rules = modes.catalog(REPO)
    assert len(gated) == 6
    records = [{'case_id': case_id, 'status': 'active'} for case_id in gated]
    assert {row['case_id'] for row in modes.groups(records, rules)['aidp']} == set(gated)
    for case_id in gated:
        binding = yaml.safe_load((REPO / 'test-e2e/cases' / case_id / 'execution.yaml').read_text(encoding='utf-8'))
        assert 'knowledge-provider' in binding['required_mock_services']
        assert binding['preparation']['anchors'] is True


@pytest.mark.parametrize("case_id", [
    "AIDP-RET-CONFIG-API-D2-001", "AIDP-RET-RUNTIME-D3-001",
    "AIDP-RET-JOURNEY-D4-001", "V5-BASELINE-AIDP-CHUNK-D2-001",
])
def test_aidp_retrieval_and_chunk_cases_use_provider_deployment(case_id):
    plan = modes.groups([{"case_id": case_id, "status": "active"}], modes.catalog(REPO))
    assert [row["case_id"] for row in plan["aidp"]] == [case_id]
    binding = yaml.safe_load((REPO / "test-e2e/cases" / case_id / "execution.yaml").read_text(encoding="utf-8"))
    assert "knowledge-provider" in binding["required_mock_services"]
    assert binding["preparation"]["anchors"] is True


def test_mode_switch_updates_pytest_flag_and_restores_original_local_bytes(tmp_path):
    repo, home, env_path, original, records, settings = campaign_fixture(tmp_path)
    environment = home / 'config/environment.yaml'
    before = environment.read_bytes()
    calls = []
    switch = modes.ModeSwitch(repo, home, tmp_path / 'campaign', settings, {},
                              lambda name, *args: calls.append(name))
    switch.snapshot()
    with patch.object(switch, 'verify'):
        switch.apply('aidp', {'ENABLE_AIDP_KNOWLEDGE': 'true'})
        assert yaml.safe_load(environment.read_text())['features']['aidp_knowledge'] is True
        switch.restore()
    assert environment.read_bytes() == before
    assert env_path.read_bytes() == original
    assert calls == ['deploy', 'preflight', 'deploy', 'preflight']


def test_catalog_rejects_unknown_cases_and_profiles(tmp_path):
    config = tmp_path / "test-e2e/infra/config"
    config.mkdir(parents=True)
    import shutil
    for suffix in (".yaml", ".schema.json"):
        shutil.copyfile(REPO / (modes.CATALOG.removesuffix(".yaml") + suffix), config / ("deployment-exceptions" + suffix))
    with pytest.raises(ValueError, match="unknown Case"):
        modes.catalog(tmp_path, [])
    path = tmp_path / modes.CATALOG
    data = yaml.safe_load(path.read_text())
    data["cases"]["CTR-047"] = "invented"
    path.write_text(yaml.safe_dump(data))
    with pytest.raises(ValueError, match="unknown profile"):
        modes.catalog(tmp_path)


def test_duplicate_yaml_keys_and_unsafe_env_are_rejected(tmp_path):
    path = tmp_path / "settings.yaml"
    schema = REPO / "test-e2e/infra/config/deployment-switch.schema.json"
    path.write_text("schema_version: 1\nenabled: true\nenabled: false\n")
    with pytest.raises(ValueError, match="Duplicate"):
        modes.checked_yaml(path, schema)
    path.write_text("schema_version: 1\nenabled: true\ndatabase: destroy\n")
    with pytest.raises(ValueError, match="Invalid"):
        modes.checked_yaml(path, schema)


def test_opt_in_is_not_implicit_and_pending_blocks(tmp_path):
    assert not modes.enabled(REPO, tmp_path)
    save(tmp_path / modes.MARKER, {"status": "RESTORE_FAILED"})
    with pytest.raises(RuntimeError, match="Pending"):
        modes.assert_recovered(tmp_path)


def test_env_patch_preserves_other_settings_and_is_not_shell_evaluation():
    original = b"# retained\nDATABASE=original\nENABLE_AIDP_KNOWLEDGE=false\nAPI_KEY='secret'\n"
    patched = modes.patch_env(original, {"ENABLE_AIDP_KNOWLEDGE": "true"})
    assert patched == original.replace(b"ENABLE_AIDP_KNOWLEDGE=false", b"ENABLE_AIDP_KNOWLEDGE=true")
    with pytest.raises(ValueError, match="Duplicate"):
        modes.patch_env(b"MODEL_ENGINE_ENABLED=false\nMODEL_ENGINE_ENABLED=false\n", {"MODEL_ENGINE_ENABLED": "true"})


@pytest.mark.parametrize("host", ["", "host/path", "user@host", "host\nINJECT=true", "host:1234"])
def test_invalid_mock_host_never_reaches_deployment(host):
    with pytest.raises(ValueError):
        modes.mock_product_url({"NEXENT_TEST_ASSETS_CONTAINER_HOST": host})


def test_valid_mock_host_and_registered_port():
    assert modes.mock_product_url({"NEXENT_TEST_ASSETS_CONTAINER_HOST": "172.17.0.1"}) == "http://172.17.0.1:30090"


def test_single_case_cli_uses_the_same_switching_controller(tmp_path):
    import run_cases
    from types import SimpleNamespace
    record = {"case_id": "CTR-047", "stage": "D3", "status": "active", "execution": {"implemented": True}}
    with patch.object(run_cases, "repository_root", return_value=REPO), \
         patch.object(run_cases, "inspect", return_value=([], {"cases": [record]})), \
         patch.object(run_cases, "machine_environment", return_value={}), \
         patch.object(run_cases.subprocess, "run", return_value=SimpleNamespace(returncode=2)) as launch, \
         patch.object(sys, "argv", ["run_cases.py", "CTR-047", "--test-home", str(tmp_path)]):
        assert run_cases.main() == 2
        command = launch.call_args.args[0]
        assert command[2] == "run" and command[-2:] == ["--case", "CTR-047"]
        assert "--execute" in command


@pytest.mark.parametrize("mode,container_mode,expected_error", [
    (True, "true", None),
    (True, "false", "mode mismatch"),
    (1, "true", "mode mismatch"),
    (401, "true", "Gateway returned HTTP 401"),
])
def test_mode_verification_authenticates_via_gateway(tmp_path, monkeypatch, mode, container_mode, expected_error):
    import httpx

    config = tmp_path / "config"
    config.mkdir()
    (config / "users.yaml").write_text(
        "users: [{id: tenant_a_admin, username: admin@example.test, password_env_key: MODE_TEST_PASSWORD}]",
        encoding="utf-8",
    )
    (config / "secrets.env").write_text("MODE_TEST_PASSWORD=fixture-password", encoding="utf-8")
    env = {"NEXENT_CONFIG_URL": "http://management.local:5010", "NEXENT_NORTHBOUND_URL": "http://gateway.local:5013"}
    switch = modes.ModeSwitch(REPO, tmp_path, tmp_path, {}, env, None)
    requests = []
    inspect = [{"Name": "test-container", "Config": {"Env": [f"ENABLE_AIDP_KNOWLEDGE={container_mode}"]}}]

    def respond(request):
        requests.append(request)
        assert request.url.host == "gateway.local"
        if request.method == "POST":
            assert request.url.path == "/api/user/signin"
            assert json.loads(request.content) == {"email": "admin@example.test", "password": "fixture-password"}
            return httpx.Response(200, json={"data": {"access_token": "Bearer fixture-token"}})
        assert request.url.path == "/api/tenant_config/deployment_version"
        assert request.headers["Authorization"] == "Bearer fixture-token"
        if mode == 401:
            return httpx.Response(401)
        return httpx.Response(200, json={"enable_aidp_knowledge": mode})

    real_client = httpx.AsyncClient

    def client(**kwargs):
        return real_client(**kwargs, transport=httpx.MockTransport(respond))

    monkeypatch.setattr(modes.httpx, "AsyncClient", client)
    monkeypatch.setattr(modes.subprocess, "check_output", lambda *_args, **_kwargs: json.dumps(inspect))
    monkeypatch.setattr(modes.time, "sleep", lambda _: None)
    if expected_error:
        with pytest.raises(RuntimeError, match=expected_error):
            switch.verify({"ENABLE_AIDP_KNOWLEDGE": "true"}, "aidp")
        assert not (tmp_path / "aidp/mode-verification.json").exists()
    else:
        switch.verify({"ENABLE_AIDP_KNOWLEDGE": "true"}, "aidp")
        receipt = (tmp_path / "aidp/mode-verification.json").read_text(encoding="utf-8")
        assert json.loads(receipt)["aidp_enabled"] is True
        assert "fixture-token" not in receipt
    assert [request.method for request in requests[:2]] == ["POST", "GET"]


def test_a2a_retry_profile_verifies_timeout_and_restoration(tmp_path, monkeypatch):
    switch = modes.ModeSwitch(REPO, tmp_path, tmp_path, {}, {}, None)
    switch.a2a_retry_requested = True

    async def deployment_mode():
        return {"enable_aidp_knowledge": False}

    management_env = ["A2A_AGENT_INVOCATION_TIMEOUT_SECONDS=10"]
    snapshot = 900.0
    monkeypatch.setattr(switch, "_a2a_snapshot_timeout", lambda: snapshot)
    monkeypatch.setattr(switch, "_gateway_deployment_mode", deployment_mode)
    monkeypatch.setattr(modes.time, "sleep", lambda _: None)
    monkeypatch.setattr(modes.subprocess, "check_output", lambda *_args, **_kwargs: json.dumps([
        {"Name": "/nexent-management", "Config": {"Env": management_env}},
        {"Name": "/nexent-runtime", "Config": {"Env": []}},
    ]))

    with pytest.raises(RuntimeError, match="mode mismatch: A2A_AGENT_INVOCATION_TIMEOUT_SECONDS expected 10.0, actual 900.0"):
        switch.verify({"A2A_AGENT_INVOCATION_TIMEOUT_SECONDS": "10"}, "a2a-retry-timeout")
    snapshot = 10.0
    switch.verify({"A2A_AGENT_INVOCATION_TIMEOUT_SECONDS": "10"}, "a2a-retry-timeout")
    with pytest.raises(RuntimeError, match="mode mismatch"):
        switch.verify({}, "restore-local")
    snapshot = 900.0
    switch.verify({}, "restore-local")


@pytest.mark.parametrize("missing_on", [None, "nexent-management", "nexent-runtime"])
def test_mode_verification_checks_aidp_only_on_its_consumers(tmp_path, monkeypatch, missing_on):
    switch = modes.ModeSwitch(REPO, tmp_path, tmp_path, {}, {}, None)
    switch.baseline_values = {"AIDP_API_KEY": "synthetic-aidp-key"}

    async def deployment_mode():
        return {"enable_aidp_knowledge": False}

    containers = {
        name: {"Name": "/" + name, "Config": {"Env": ["AIDP_API_KEY=synthetic-aidp-key"]
                                                if name != missing_on and name in {"nexent-management", "nexent-runtime"} else []}}
        for name in ("nexent-management", "nexent-runtime", "nexent-web")
    }
    monkeypatch.setattr(switch, "_gateway_deployment_mode", deployment_mode)
    monkeypatch.setattr(modes.subprocess, "check_output",
                        lambda command, **_: json.dumps([containers[name] for name in command[2:]]))
    monkeypatch.setattr(modes.time, "sleep", lambda _: None)
    if missing_on is None:
        switch.verify(switch.baseline_values, "restore-local")
    else:
        with pytest.raises(RuntimeError, match="mode mismatch.*AIDP_API_KEY") as error:
            switch.verify(switch.baseline_values, "restore-local")
        assert "synthetic-aidp-key" not in str(error.value)


@pytest.mark.asyncio
async def test_shared_login_and_api_use_gateway_while_readiness_keeps_downstream(tmp_path, monkeypatch):
    import httpx

    monkeypatch.syspath_prepend(str(REPO / "test-e2e/infra/automation"))
    from shared import auth
    from shared.config import readiness_url, service_url
    from shared.http import client

    config = tmp_path / "config"
    config.mkdir()
    (config / "environment.yaml").write_text(
        "services:\n  config:\n    url: http://gateway.local:5013/api\n"
        "    readiness_url: http://management.local:5010/health/ready\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("NEXENT_TEST_HOME", str(tmp_path))
    monkeypatch.delenv("NEXENT_CONFIG_URL", raising=False)
    monkeypatch.delenv("NEXENT_RUNTIME_URL", raising=False)
    routes = []

    def respond(request):
        routes.append((request.url.host, request.url.path))
        if request.url.path == "/api/user/signin":
            return httpx.Response(200, json={"data": {"access_token": "fixture-token"}})
        assert request.headers["Authorization"] == "Bearer fixture-token"
        return httpx.Response(200, json={"data": {"user": {"id": "user-id", "tenant_id": "tenant-id"}}})

    real_client = httpx.AsyncClient

    def fixture_client(**kwargs):
        return real_client(**kwargs, transport=httpx.MockTransport(respond))

    monkeypatch.setattr(httpx, "AsyncClient", fixture_client)
    identity = await auth.sign_in_credentials("fixture", {"username": "fixture@example.test"}, "fixture-password")
    assert identity.tenant_id == "tenant-id"
    async with client("config", token=identity.access_token) as api:
        assert (await api.get("/config/load_config")).is_success
    assert routes == [
        ("gateway.local", "/api/user/signin"),
        ("gateway.local", "/api/user/current_user_info"),
        ("gateway.local", "/api/config/load_config"),
    ]
    assert readiness_url("config") == "http://management.local:5010/health/ready"
    assert service_url("runtime") == "http://localhost:5013/api"
    monkeypatch.setenv("NEXENT_CONFIG_URL", "http://isolated-fixture.local:5020")
    assert service_url("config") == "http://isolated-fixture.local:5020"


def campaign_fixture(tmp_path, *, a2a=False):
    repo, home = tmp_path / "repo", tmp_path / "home"
    import shutil
    shutil.copytree(REPO / "test-e2e/infra/config", repo / "test-e2e/infra/config")
    catalog_path = repo / modes.CATALOG
    rules = yaml.safe_load(catalog_path.read_text(encoding='utf-8'))
    rules.pop("isolated_core_cases", None)
    rules.pop("dual_core_cases", None)
    rules['cases'] = {key: value for key, value in rules['cases'].items()
                      if key in ({'CTR-038'} if a2a else {'CTR-047', 'PW-KB-AIDP-01'})}
    catalog_path.write_text(yaml.safe_dump(rules), encoding='utf-8')
    (repo / ".git").mkdir()
    env_path = repo / "deploy/env/.env"
    env_path.parent.mkdir(parents=True)
    original = b"ENABLE_AIDP_KNOWLEDGE=false\nMODEL_ENGINE_ENABLED=false\nDATABASE=do-not-change\n"
    env_path.write_bytes(original)
    (home / "config").mkdir(parents=True)
    (home / "config/environment.yaml").write_text("features:\n  aidp_knowledge: false\n")
    (home / "config/deployment-switch.yaml").write_text("schema_version: 1\nenabled: true\n")
    records = [{"case_id": case_id, "stage": "D4" if case_id.startswith("PW") else "D3",
                "status": "active", "execution": {}} for case_id in ["CTR-047", "PW-KB-AIDP-01", "PW-KB-LOCAL-01"]]
    settings = {"hooks": {"deploy": [["deploy"]], "preflight": [["wait"]]}, "notify": True}
    return repo, home, env_path, original, records, settings


def test_a2a_gateway_patch_uses_only_the_timeout_and_operations_identity(tmp_path, monkeypatch):
    import asyncio
    import httpx

    config = tmp_path / "config"
    config.mkdir()
    (config / "users.yaml").write_text(
        "users: [{id: super_admin, username: ops@example.test, password_env_key: TEST_OPS_PASSWORD}]")
    monkeypatch.setenv("TEST_OPS_PASSWORD", "fixture-only")
    switch = modes.ModeSwitch(REPO, tmp_path, tmp_path, {}, {"NEXENT_NORTHBOUND_URL": "http://gateway.test"}, None)
    replies = iter([True, False])

    def respond(request):
        assert request.url.host == "gateway.test"
        if request.url.path == "/api/user/signin":
            assert json.loads(request.content)["email"] == "ops@example.test"
            return httpx.Response(200, json={"access_token": "fixture-token"})
        assert request.method == "PATCH" and request.url.path == "/api/system_configurations"
        assert request.headers["Authorization"] == "Bearer fixture-token"
        assert json.loads(request.content) == {"changes": {modes.A2A_TIMEOUT_KEY: 10}}
        return httpx.Response(200, json={"saved": next(replies)})

    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client(**kw, transport=httpx.MockTransport(respond)))
    asyncio.run(switch._set_a2a_timeout(10))
    with pytest.raises(RuntimeError, match="did not confirm"):
        asyncio.run(switch._set_a2a_timeout(10))


@pytest.mark.parametrize("failure", ["lost-response", "verify", "worker", "conflict", "restore", "none"])
def test_a2a_fences_other_deployments_until_timeout_restored(tmp_path, monkeypatch, failure):
    repo, home, env_path, original, records, settings = campaign_fixture(tmp_path)
    catalog = repo / modes.CATALOG
    rules = yaml.safe_load(catalog.read_text())
    rules["cases"] = {"CTR-038": modes.A2A_RETRY_PROFILE, "CTR-047": "modelengine"}
    catalog.write_text(yaml.safe_dump(rules))
    records = [dict(records[0], case_id="CTR-038"), records[0]]
    settings["notify"] = False
    value = 150
    seen = []

    async def update(switch, seconds):
        nonlocal value
        if seconds == 150 and failure == "restore":
            raise RuntimeError("restore rejected")
        value = seconds
        if seconds == 10 and failure == "lost-response":
            raise modes.httpx.ReadTimeout("private upstream text")

    def verify(switch, updates, label):
        if label == "local":
            switch.baseline_values[modes.A2A_TIMEOUT_KEY] = str(value)
        elif label == modes.A2A_RETRY_PROFILE and failure == "verify":
            raise RuntimeError("mode mismatch")
        elif label != modes.A2A_RETRY_PROFILE:
            assert value == 150

    def execute(_repo, _home, group, _settings, *, directory, on_result):
        nonlocal value
        seen.append((directory.name, value))
        if directory.name == modes.A2A_RETRY_PROFILE:
            assert env_path.read_bytes() == original
            if failure == "worker":
                raise KeyboardInterrupt
            if failure == "conflict":
                value = 240
        row = {"case_id": group[0]["case_id"], "stage": "D3", "result": "PASS"}
        on_result(dict(row))
        finalize(directory, group, [row])

    monkeypatch.setattr(modes.ModeSwitch, "_a2a_snapshot_timeout", staticmethod(lambda: value))
    monkeypatch.setattr(modes.ModeSwitch, "_set_a2a_timeout", update)
    monkeypatch.setattr(modes.ModeSwitch, "verify", verify)
    monkeypatch.setattr(modes, "fingerprint", lambda _: {"head": "fixture"})
    with patch("report_ownership.enrich", side_effect=lambda repo, rows, head: (rows, [])):
        code = modes.execute_campaign(repo, home, records, settings, daily=False, publish_latest=False,
                                      execute_one=execute, all_records=records, hook=lambda *_: None,
                                      machine_env=lambda *_: {})
    batch = next((home / "runs/repository-daily").iterdir())
    summary = json.loads((batch / "summary.json").read_text())
    results = {r["case_id"]: r for r in map(json.loads, (batch / "checkpoints/results.jsonl").read_text().splitlines())}
    assert code == int(failure != "none")
    assert value == {"conflict": 240, "restore": 10}.get(failure, 150)
    assert (home / modes.MARKER).exists() == (failure in {"conflict", "restore"})
    assert env_path.read_bytes() == original
    if failure in {"lost-response", "verify"}:
        assert seen == [("modelengine", 150)]
        assert results["CTR-038"]["result"] == "BLOCKED_BY_DEPENDENCY"
        assert "private upstream text" not in results["CTR-038"]["reason"]
        assert results["CTR-047"]["result"] == "PASS"
        assert summary["execution_complete"] and summary["status"] == "FAILED"
    elif failure == "none":
        assert seen == [(modes.A2A_RETRY_PROFILE, 10), ("modelengine", 150)]
    else:
        assert seen == [(modes.A2A_RETRY_PROFILE, 10)]
        assert results["CTR-047"]["result"] == "NOT_EXECUTED"
        assert not summary["execution_complete"]


def test_daily_a2a_reads_baseline_only_after_local_preflight(tmp_path, monkeypatch):
    repo, home, env_path, original, records, settings = campaign_fixture(tmp_path, a2a=True)
    settings.update(notify=False)
    settings["hooks"]["build"] = [["offline-build"]]
    records = [records[-1], dict(records[0], case_id="CTR-038")]
    hooks, snapshots, groups = [], [], []
    writes = []

    async def update(switch, seconds):
        assert env_path.read_bytes() == original
        assert json.loads((switch.backup / "a2a-pending.json").read_text()) == {"original": 73, "target": 10}
        writes.append(seconds)

    def snapshot():
        if hooks[:3] != ["build", "deploy", "preflight"]:
            raise subprocess.CalledProcessError(1, ["docker", "exec"])
        # The new Management's persisted value differs from the default and .env.
        value = writes[-1] if writes else 73.0
        snapshots.append(value)
        return value

    async def deployment_mode(_self):
        return {"enable_aidp_knowledge": False}

    def command(args, **kwargs):
        if args[0] == "git":
            return ""
        assert args[:2] == ["docker", "inspect"]
        return json.dumps([{"Name": f"/nexent-{name}", "Config": {"Env": []}}
                           for name in ("management", "runtime")])

    def execute(repo, home, selected, settings, *, directory, on_result=None):
        groups.append(directory.name)
        rows = [{"case_id": row["case_id"], "stage": row["stage"], "result": "PASS"} for row in selected]
        for row in rows:
            on_result(dict(row))
        finalize(directory, selected, rows)
        return 0

    monkeypatch.setattr(modes.ModeSwitch, "_set_a2a_timeout", update)
    monkeypatch.setattr(modes.ModeSwitch, "_a2a_snapshot_timeout", staticmethod(snapshot))
    monkeypatch.setattr(modes.ModeSwitch, "_gateway_deployment_mode", deployment_mode)
    monkeypatch.setattr(modes.subprocess, "check_output", command)
    monkeypatch.setattr(modes.time, "sleep", lambda _: None)
    monkeypatch.setattr(modes, "fingerprint", lambda _: {"head": "fixture"})
    with patch("report_ownership.enrich", side_effect=lambda repo, rows, head: (rows, [])), \
            patch("static_assets.inventory", return_value=[]):
        assert modes.execute_campaign(
            repo, home, records, settings, daily=True, publish_latest=False,
            execute_one=execute, all_records=records, hook=lambda name, *args: hooks.append(name),
            machine_env=lambda *args: {"NEXENT_TEST_ASSETS_CONTAINER_HOST": "127.0.0.1"}) == 0
    assert groups == ["local", modes.A2A_RETRY_PROFILE]
    assert snapshots == [73.0, 73.0, 10.0, 10.0, 73.0]
    assert writes == [10.0, 73.0]
    assert hooks == ["build", "deploy", "preflight"]
    assert env_path.read_bytes() == original
    assert not (home / modes.MARKER).exists()


@pytest.mark.parametrize("failed_phase", [
    None, "local", "jiuwen", "restore-local", "restore-error", "cleanup-error", "phase-and-cleanup", "cleanup-raises",
])
def test_dual_core_campaign_publishes_one_result_and_keeps_phase_receipts(tmp_path, failed_phase):
    repo, home, env_path, original, records, settings = campaign_fixture(tmp_path)
    case_id = "JIUWEN-REAL-UI-D4-001"
    rules_path = repo / modes.CATALOG
    rules = yaml.safe_load(rules_path.read_bytes())
    rules["cases"] = {}
    rules["dual_core_cases"] = {case_id: "roundtrip"}
    rules_path.write_text(yaml.safe_dump(rules), encoding="utf-8")
    case = {"case_id": case_id, "stage": "D4", "status": "active", "execution": {"test": True}}
    deploys, executions = [], []

    def hook(name, _settings, _repo, _home, directory, _env):
        if name == "deploy":
            deploys.append((directory.name, modes.env_file(env_path)[0].get(modes.CORE_KEY, modes.DEFAULT_CORE)))
        if name == "preflight" and directory.name == "restore-local" and failed_phase == "restore-error":
            raise RuntimeError("Local preflight failed")

    def execute(_repo, _home, group, _settings, *, directory, on_result, deployment_profile=None, core_campaign=None):
        record, = group
        label = directory.name
        executions.append(label)
        assert deployment_profile == label and core_campaign == directory.parents[1]
        if label == "restore-local" and failed_phase == "phase-and-cleanup":
            raise RuntimeError("Restored phase failed")
        if label == failed_phase == "jiuwen":
            directory.mkdir(parents=True)
            finalize(directory, group, [], "injected Jiuwen interruption")
            return 1
        result = "FAIL" if label == failed_phase else "PASS"
        row = {"case_id": record["case_id"], "stage": record["stage"], "result": result,
               "cleanup_exit_code": 0, "acceptance_status": "MAPPED_EXECUTION_PASSED" if result == "PASS" else "FAIL"}
        save(directory / "cases" / record["case_id"] / "receipt.json", row)
        on_result(dict(row))
        finalize(directory, group, [row], None)
        return int(result != "PASS")

    # If restoration fails, the failing cleanup must never run on the unverified deployment.
    failures = {case_id} if failed_phase in {"restore-error", "cleanup-error", "phase-and-cleanup", "cleanup-raises"} else set()
    cleanup_exception = RuntimeError("Cleanup transport unavailable") if failed_phase == "cleanup-raises" else None
    cleanup_patch = patch.object(modes, "cleanup_core_resources", return_value=failures, side_effect=cleanup_exception)
    with patch.object(modes.ModeSwitch, "verify"), cleanup_patch as cleanup, \
            patch.object(modes, "fingerprint", return_value={"head": "same", "test_assets_sha256": "same"}), \
            patch("report_ownership.enrich", side_effect=lambda _, selected, __: (selected, [])):
        code = modes.execute_campaign(
            repo, home, [case], {**settings, "command_timeout_seconds": 30},
            daily=False, publish_latest=False, execute_one=execute, all_records=[case],
            hook=hook, machine_env=lambda *_: {},
        )
    assert code == int(failed_phase is not None)
    assert deploys == [("jiuwen", "jiuwen"), ("restore-local", "smolagents")]
    assert executions == {
        "local": ["local"],
        "jiuwen": ["local", "jiuwen"],
        "restore-error": ["local", "jiuwen"],
    }.get(failed_phase, ["local", "jiuwen", "restore-local"])
    if failures:
        batch = next((home / "runs/repository-daily").iterdir())
        state = json.loads((batch / "status.json").read_text(encoding="utf-8"))
        summary = json.loads((batch / "summary.json").read_text(encoding="utf-8"))
        assert not summary["execution_complete"]
        assert (home / modes.MARKER).exists()
        assert summary["recovery_error"] == state["recovery_error"]
        if failed_phase == "restore-error":
            cleanup.assert_not_called()
            assert state["recovery_error"] == "Local preflight failed"
            assert not state["local_restored_and_verified"]
            assert state["core_cleanup"] == {"status": "DEFERRED", "cases": [case_id]}
        else:
            cleanup.assert_called_once()
            assert state["local_restored_and_verified"]
            assert state["core_cleanup"]["status"] == "FAILED"
            assert state["core_cleanup"]["cases"] == [case_id]
            if cleanup_exception:
                assert str(cleanup_exception) in state["recovery_error"]
            else:
                assert case_id in state["recovery_error"]
            if failed_phase == "phase-and-cleanup":
                assert "Restored phase failed" in state["recovery_error"]
        return
    cleanup.assert_called_once()
    batch = next((home / "runs/repository-daily").iterdir())
    rows = (batch / "checkpoints/results.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(rows) == 1
    row = json.loads(rows[0])
    assert row["result"] == {None: "PASS", "jiuwen": "BLOCKED_BY_DEPENDENCY"}.get(failed_phase, "FAIL")
    assert set(row["deployment_variants"]) == ({"local", "jiuwen"} if failed_phase in {"local", "jiuwen"}
                                               else set(modes.CORE_PHASES["roundtrip"]))
    state = json.loads((batch / "status.json").read_text())
    assert state["stages"]["D4"] == ("INTERRUPTED" if failed_phase == "jiuwen" else "COMPLETE")
    assert env_path.read_bytes() == original
    assert not (home / modes.MARKER).exists()


@pytest.mark.parametrize("failure", [None, "switch", "restore"])
def test_jiuwen_restores_core_without_a_knowledge_case_and_skips_isolated_case(tmp_path, failure):
    repo, home, env_path, original, records, settings = campaign_fixture(tmp_path)
    fixed, isolated = "JIUWEN-IMAGE-D3-001", "JIUWEN-RELEASE-D3-001"
    path = repo / modes.CATALOG
    rules = yaml.safe_load(path.read_bytes())
    rules["cases"] = {fixed: "jiuwen"}
    rules["isolated_core_cases"] = [isolated]
    path.write_text(yaml.safe_dump(rules), encoding="utf-8")
    selected = [{"case_id": case_id, "stage": "D3", "status": "active", "execution": {"test": True}}
                for case_id in (fixed, isolated)]
    calls = []
    validation = {"status": "INCOMPLETE", "ready": True, "blocked_cases": [], "issues": [
        {"code": "DERIVED_VIEW_STALE", "severity": "WARNING", "case_id": None, "location": name, "detail": "stale"}
        for name in ("registry.json", "baseline.xlsx")
    ]}

    def hook(name, _settings, _repo, _home, directory, _env):
        if name == "deploy":
            core = modes.env_file(env_path)[0].get(modes.CORE_KEY, modes.DEFAULT_CORE)
            calls.append((directory.name, core))
            if core == "jiuwen" and failure == "switch":
                raise RuntimeError("Controlled switch error")

    def verify(updates, label):
        if label == "restore-local" and failure == "restore":
            raise RuntimeError("Core did not return to Local")

    def execute(_repo, _home, group, _settings, *, directory, on_result, deployment_profile=None):
        record, = group
        assert record["case_id"] == fixed and deployment_profile == "jiuwen"
        calls.append((directory.name, fixed))
        row = {"case_id": fixed, "stage": record["stage"], "result": "PASS", "cleanup_exit_code": 0}
        save(directory / "cases" / fixed / "receipt.json", row)
        on_result(dict(row))
        finalize(directory, group, [row])
        return 0

    with patch.object(modes.ModeSwitch, "verify", side_effect=verify), \
            patch.object(modes, "fingerprint", return_value={"head": "same", "test_assets_sha256": "same"}), \
            patch("report_ownership.enrich", side_effect=lambda _, selected, __: (selected, [])):
        assert modes.execute_campaign(
            repo, home, selected, settings, daily=False, publish_latest=False,
            execute_one=execute, all_records=selected, hook=hook, machine_env=lambda *_: {}, validation_report=validation,
        ) == 1  # The standalone Case is blocked, or the switch failed before it.
    assert env_path.read_bytes() == original
    assert calls == [("jiuwen", "jiuwen"), *([] if failure == "switch" else [("jiuwen", fixed)]),
                     ("restore-local", "smolagents")]
    assert (home / modes.MARKER).exists() == (failure == "restore")
    batch = next((home / "runs/repository-daily").iterdir())
    assert json.loads((batch / "asset-validation.json").read_text()) == validation
    assert json.loads((batch / "summary.json").read_text())["coverage_integrity"] == "INCOMPLETE"
    state = json.loads((batch / "status.json").read_text())
    assert state["local_restored_and_verified"] == (failure != "restore")
    assert not (batch / "restore-local/business-smoke").exists()
    if failure != "switch":
        row = json.loads((batch / "cases" / isolated / "receipt.json").read_text())
        assert row["result"] == "BLOCKED_BY_DEPENDENCY"


@pytest.mark.parametrize("outcome", ["missing", "passed", "interrupted", "kb_failed", "no_kb", "restore_failed"])
def test_tfp_profile_restores_private_config_and_checks_local_without_duplicate_rows(tmp_path, outcome):
    repo, home, env_path, original, records, settings = campaign_fixture(tmp_path)
    catalog_path = repo / modes.CATALOG
    rules = yaml.safe_load(catalog_path.read_text(encoding="utf-8"))
    rules.pop("isolated_core_cases", None)
    rules["cases"] = {case_id: "tfp" for case_id in sorted(modes.TFP_CASES)}
    catalog_path.write_text(yaml.safe_dump(rules, sort_keys=False), encoding="utf-8")
    config_path = repo / "deploy/docker/deploy.options"
    config_path.parent.mkdir(parents=True)
    config = b'# retained\ncomponents:\n  - application\nsandboxMode: "lightweight"\nmonitoringProvider: "otlp"\n'
    config_path.write_bytes(config)
    monitoring_path = repo / "deploy/env/monitoring.env"
    monitoring = b"MONITORING_PROVIDER=otlp\nMONITORING_INSTRUMENT_REQUESTS=false\nOTEL_EXPORTER_OTLP_HEADERS=private\n"
    monitoring_path.write_bytes(monitoring)
    (home / "config/secrets.env").write_text(
        "TFP_TRACE_PUBLIC_KEY=a\nTFP_TRACE_SECRET_KEY=b\nTENANT_A_PASSWORD=c\nTENANT_B_PASSWORD=d\n",
        encoding="utf-8",
    )
    (home / "config/users.yaml").write_text(
        "users:\n"
        "  - {id: tenant_a_admin, username: a@example.test, password_env_key: TENANT_A_PASSWORD}\n"
        "  - {id: tenant_b_user, username: b@example.test, password_env_key: TENANT_B_PASSWORD}\n",
        encoding="utf-8",
    )
    kb = {**records[-1], "execution": {"implemented": True}}
    records = [{"case_id": case_id, "stage": case_id.split("-")[1], "status": "active",
                "execution": {"implemented": True}} for case_id in sorted(modes.TFP_CASES)]
    if outcome != "no_kb":
        records.insert(0, kb)
    touched = []
    settings.update(notify=False, command_timeout_seconds=30)
    original_deploy = ["bash", "{repo}/deploy/docker/deploy.sh", "--use-local-config", "--components", "application"]
    settings["hooks"]["deploy"] = [original_deploy]

    def hook(name, hook_settings, _repo, _home, directory, _env):
        if name == "preflight" and directory.name == "restore-local" and outcome == "restore_failed":
            raise RuntimeError("Local services unavailable")
        if name != "deploy":
            return
        touched.append(directory.name)
        if directory.name == "tfp":
            assert hook_settings["hooks"]["deploy"] == [
                [*original_deploy[:-1], "application,monitoring", "--monitoring-provider", "langfuse"]]
            config_path.write_bytes(config.replace(b"  - application", b"  - application\n  - monitoring")
                                    .replace(b"otlp", b"langfuse"))
            assert dict(modes.env_file(env_path)[0], **modes.TFP_MODE) == modes.env_file(env_path)[0]
            workspace = home / "runtime/tfp-workspaces" / directory.parent.name
            assert workspace.is_dir()
            assert "AGENT_WORKSPACE_ROOT" not in modes.env_file(env_path)[0]
            assert b"MONITORING_INSTRUMENT_REQUESTS=true" in monitoring_path.read_bytes()
            assert b"OTEL_EXPORTER_OTLP_HEADERS=private" in monitoring_path.read_bytes()
            monitoring_path.write_bytes(b"rendered-by-deploy")
        elif directory.name == "restore-local":
            assert hook_settings["hooks"]["deploy"] == [original_deploy]
            assert monitoring_path.read_bytes() == monitoring
            assert config_path.read_bytes() == config
            monitoring_path.write_bytes(b"rendered-by-restore")

    def execute(_repo, _home, selected, _settings, *, directory, on_result, deployment_profile=None):
        touched.append(directory.name)
        assert deployment_profile == ("tfp" if directory.name == "tfp" else None)
        if directory.name == "tfp" and outcome == "interrupted":
            raise KeyboardInterrupt
        directory.mkdir(parents=True)
        failed = directory.name == "local" and outcome == "kb_failed"
        rows = [{"case_id": row["case_id"], "stage": row["stage"],
                 "result": "FAIL" if failed else "PASS", "cleanup_exit_code": 0} for row in selected]
        for row in rows:
            save(directory / "cases" / row["case_id"] / "receipt.json", row)
            on_result(dict(row))
        finalize(directory, selected, rows)
        return int(failed)

    env = {} if outcome == "missing" else {"NEXENT_TFP_LANGFUSE_URL": "http://monitor.example.test"}
    with patch.object(modes, "fingerprint", return_value={"head": "fixture"}), \
            patch.object(modes.ModeSwitch, "verify"), \
            patch.object(modes, "apply_tfp_workspace") as overlay, \
            patch("report_ownership.enrich", side_effect=lambda repo, rows, head: (rows, [])):
        assert modes.execute_campaign(repo, home, records, settings, daily=False, publish_latest=False,
                                      execute_one=execute, all_records=records, hook=hook,
                                      machine_env=lambda *args: env) == int(outcome not in {"passed", "no_kb"})
    assert overlay.call_count == int(outcome != "missing")
    directory = next((home / "runs/repository-daily").iterdir())
    assert monitoring_path.read_bytes() == monitoring
    assert config_path.read_bytes() == config
    assert env_path.read_bytes() == original
    assert (home / modes.MARKER).exists() == (outcome == "restore_failed")
    summary = json.loads((directory / "summary.json").read_text())
    state = json.loads((directory / "status.json").read_text())
    assert state["local_restored_and_verified"] == (outcome != "restore_failed")
    assert summary["recorded"] == len(records) and not summary["duplicate_case_ids"]
    assert summary["execution_complete"] == (outcome not in {"interrupted", "restore_failed"})
    assert not (directory / "restore-local/business-smoke.json").exists()
    expected = [] if outcome == "no_kb" else ["local"]
    if outcome != "missing":
        expected.extend(["tfp", "tfp", "restore-local"])
    assert touched == expected
    if outcome == "missing":
        assert summary["counts"] == {"PASS": 1, "BLOCKED_BY_DEPENDENCY": 2}
    elif outcome == "kb_failed":
        assert summary["status"] == "FAILED" and summary["counts"] == {"FAIL": 1, "PASS": 2}


def test_tfp_deploy_keeps_implicit_components_and_overrides_only_monitoring():
    hook = ["bash", "{repo}/deploy/docker/deploy.sh", "--use-local-config", "--monitoring-provider", "otlp"]
    settings = {"hooks": {"deploy": [hook], "preflight": [["probe"]]}}
    original = b'components: [infrastructure, application, data-process]\nsandboxMode: "full"\n'
    scoped = modes.tfp_deploy_settings(settings, original)
    assert scoped["hooks"]["deploy"][0] == [
        *hook[:-1], "langfuse", "--components", "infrastructure,application,data-process,monitoring"]
    assert settings["hooks"]["deploy"][0][-1] == "otlp"


def test_daily_campaign_does_not_abort_all_groups_for_one_unavailable_fixture(tmp_path):
    repo, home, _, _, records, settings = campaign_fixture(tmp_path)
    settings.update(notify=False)
    settings["hooks"]["build"] = [["offline-build"]]
    groups = []

    def execute(repo, home, selected, settings, *, directory, on_result=None):
        groups.append(directory.name)
        directory.mkdir(parents=True)
        rows = [{"case_id": record["case_id"], "stage": record["stage"], "result":
                 "BLOCKED" if record["case_id"] == "PW-KB-LOCAL-01" else "PASS"} for record in selected]
        for row in rows:
            on_result(dict(row))
        finalize(directory, selected, rows)
        return int(any(row["result"] == "BLOCKED" for row in rows))

    with patch.object(modes, "fingerprint", return_value={"head": "fixture"}), \
            patch.object(modes.ModeSwitch, "verify"), \
            patch.object(modes.subprocess, "check_output", return_value=""), \
            patch("report_ownership.enrich", side_effect=lambda repo, rows, head: (rows, [])), \
            patch("static_assets.inventory", return_value=[{"asset_id": "missing", "path": "file.txt", "destination": "MISSING"}]):
        assert modes.execute_campaign(repo, home, records, settings, daily=True, publish_latest=False,
            execute_one=execute, all_records=records, hook=lambda *args: None,
            machine_env=lambda *args: {"NEXENT_TEST_ASSETS_CONTAINER_HOST": "127.0.0.1"}) == 1
    assert groups == ["local", "aidp", "modelengine"]
    directory = next((home / "runs/repository-daily").iterdir())
    summary = json.loads((directory / "summary.json").read_text())
    assert summary["execution_complete"] and summary["counts"] == {"BLOCKED": 1, "PASS": 2}
    assert json.loads((directory / "status.json").read_text())["local_restored_and_verified"]


@pytest.mark.parametrize("marker_timing", ["before", "during"])
def test_fault_marker_does_not_block_build_deploy_groups_or_local_completion(tmp_path, marker_timing):
    repo, home, _, original_env, records, settings = campaign_fixture(tmp_path)
    settings.update(notify=False)
    settings["hooks"]["build"] = [["offline-build"]]
    fault = home / "state/deployment-guard/pending.json"
    content = {"record": {"pending": ["nexent-runtime"]}, "evidence": "original-fault"}
    if marker_timing == "before":
        save(fault, content)
    groups, hooks = [], []

    def execute(repo, home, selected, settings, *, directory, on_result=None):
        groups.append(directory.name)
        directory.mkdir(parents=True)
        rows = [{"case_id": record["case_id"], "stage": record["stage"], "result": "PASS"} for record in selected]
        for row in rows:
            on_result(dict(row))
        if marker_timing == "during" and directory.name == "local":
            save(fault, content)
        finalize(directory, selected, rows)
        return 0

    with patch.object(modes, "fingerprint", return_value={"head": "fixture"}), \
            patch.object(modes.ModeSwitch, "verify"), \
            patch.object(modes.subprocess, "check_output", return_value=""), \
            patch("report_ownership.enrich", side_effect=lambda repo, rows, head: (rows, [])), \
            patch("static_assets.inventory", return_value=[]):
        assert modes.execute_campaign(repo, home, records, settings, daily=True, publish_latest=False,
            execute_one=execute, all_records=records, hook=lambda name, *args: hooks.append(name),
            machine_env=lambda *args: {"NEXENT_TEST_ASSETS_CONTAINER_HOST": "127.0.0.1"}) == 0
    assert hooks[:3] == ["build", "deploy", "preflight"]
    assert groups == ["local", "aidp", "modelengine"]
    assert (repo / "deploy/env/.env").read_bytes() == original_env
    assert json.loads(fault.read_text()) == content
    assert not (home / modes.MARKER).exists()
    directory = next((home / "runs/repository-daily").iterdir())
    summary = json.loads((directory / "summary.json").read_text())
    assert summary["execution_complete"] and summary["counts"] == {"PASS": 3}


@pytest.mark.parametrize("failure", [None, "modelengine", "aidp", "restore-local"])
def test_campaign_restores_on_failures_and_accounts_for_every_case(tmp_path, failure):
    repo, home, env_path, original, records, settings = campaign_fixture(tmp_path)
    # Exercise an early failure with a real deployment still pending.
    catalog = repo / modes.CATALOG
    rules = yaml.safe_load(catalog.read_text())
    rules["profiles"] = {name: rules["profiles"][name] for name in ("modelengine", "aidp")}
    catalog.write_text(yaml.safe_dump(rules, sort_keys=False))
    calls = []

    def hook(name, settings, repo, home, directory, env):
        calls.append((directory.name, name))
        if failure == directory.name and name == "deploy":
            raise RuntimeError("injected deployment failure")

    def execute(repo, home, selected, settings, *, directory, on_result=None):
        assert settings["notify"] is False
        directory.mkdir(parents=True)
        save(directory / "status.json", {})
        results = [{"case_id": r["case_id"], "stage": r["stage"], "result": "PASS", "evidence": []} for r in selected]
        for record in selected:
            case_dir = directory / "cases" / record["case_id"]
            case_dir.mkdir(parents=True)
            (case_dir / "evidence.log").write_text("original evidence path must remain valid")
        for result in results:
            if on_result:
                on_result(dict(result))
                if directory.name != "restore-local":
                    assert (directory.parents[1] / "progress.json").exists()
        finalize(directory, selected, results)
        return 0

    with patch.object(modes, "fingerprint", return_value={"head": "a" * 40}), \
         patch.object(modes.ModeSwitch, "verify"), \
         patch("report_ownership.enrich", side_effect=lambda repo, rows, head: (rows, [])), \
         patch("suite_notify.send_report") as notify:
        result = modes.execute_campaign(repo, home, records[:2], settings, daily=False, publish_latest=False,
            execute_one=execute, all_records=records, hook=hook,
            machine_env=lambda *_: {"NEXENT_CONFIG_URL": "http://localhost:5010", "NEXENT_TEST_ASSETS_CONTAINER_HOST": "host"})
        notify.assert_not_called()
    assert env_path.read_bytes() == original
    directories = list((home / "runs/repository-daily").glob("deployment-*"))
    summary = json.loads((directories[0] / "summary.json").read_text())
    ownership = json.loads((directories[0] / "report-ownership.json").read_text())
    provenance = json.loads((directories[0] / "provenance.json").read_text())
    assert ownership["head"] == provenance["head"] == "a" * 40
    assert {item["case_id"] for item in ownership["cases"]} == {item["case_id"] for item in records[:2]}
    assert summary["recorded"] == summary["planned"] == 2
    assert result == (0 if failure is None else 1)
    assert (home / modes.MARKER).exists() == (failure == "restore-local")
    assert (home / "runtime/deployment-switch-backups" / directories[0].name / "0").read_bytes() == original
    assert ("restore-local", "deploy") in calls
    if failure == "modelengine":
        assert calls == [
            ("modelengine", "deploy"), ("restore-local", "deploy"), ("restore-local", "preflight"),
            ("aidp", "deploy"), ("aidp", "preflight"), ("restore-local", "deploy"), ("restore-local", "preflight"),
        ]
        assert summary["counts"] == {"BLOCKED_BY_DEPENDENCY": 1, "PASS": 1}
        assert summary["status"] == "FAILED" and summary["execution_complete"]
        blocked = json.loads((directories[0] / "cases/CTR-047/receipt.json").read_text())
        assert blocked["result"] == "BLOCKED_BY_DEPENDENCY" and "modelengine" in blocked["reason"]
        assert (directories[0] / "cases/PW-KB-AIDP-01/evidence.log").is_file()
    else:
        original_evidence = directories[0] / "profiles/modelengine/cases/CTR-047/evidence.log"
        assert original_evidence.is_file()
        assert (directories[0] / "cases/CTR-047/evidence.log").read_text() == original_evidence.read_text()


@pytest.mark.parametrize(("first_result", "last_result", "expected_stage"), [
    ("PASS", "NOT_EXECUTED", "INTERRUPTED"),
    ("PASS", "INTERRUPTED", "INTERRUPTED"),
    ("NOT_EXECUTED", "NOT_EXECUTED", "NOT_EXECUTED"),
])
def test_campaign_stage_status_survives_incomplete_child_receipts(tmp_path, first_result, last_result, expected_stage):
    repo, home, _, _, records, settings = campaign_fixture(tmp_path)
    local = [
        {"case_id": case_id, "stage": stage, "status": "active", "execution": {}}
        for case_id, stage in [("FINISHED", "D1"), ("FIRST", "D2"), ("LAST", "D2")]
    ]
    selected = [*local, *records[:2]]

    def execute(_repo, _home, group, _settings, *, directory, on_result):
        assert directory.name == "local"
        directory.mkdir(parents=True)
        results = {"FINISHED": "FAIL", "FIRST": first_result, "LAST": last_result}
        finished = [
            {"case_id": case["case_id"], "stage": case["stage"], "result": results[case["case_id"]]}
            for case in group if results[case["case_id"]] != "NOT_EXECUTED"
        ]
        for row in finished:
            on_result(dict(row))
        finalize(directory, group, finished, "injected interruption")
        return 1

    with patch.object(modes.ModeSwitch, "verify"), \
            patch.object(modes, "fingerprint", return_value={"head": "fixture"}), \
            patch("report_ownership.enrich", side_effect=lambda _repo, rows, _head: (rows, [])):
        assert modes.execute_campaign(repo, home, selected, settings, daily=False, publish_latest=False,
                                      execute_one=execute, all_records=[*local, *records],
                                      hook=lambda *_: None, machine_env=lambda *_: {}) == 1
    batch = next((home / "runs/repository-daily").iterdir())
    summary = json.loads((batch / "summary.json").read_text())
    stages = json.loads((batch / "status.json").read_text())["stages"]
    assert not summary["execution_complete"]
    assert stages["D1"] == "COMPLETE"
    assert stages["D2"] == expected_stage
    assert stages["D3"] == stages["D4"] == "NOT_EXECUTED"
    assert stages["D6"] == "COMPLETE"


@pytest.mark.parametrize("failure", ["build", "deploy", "mode-switch"])
def test_campaign_keeps_first_error_and_recovers_only_after_deployment(tmp_path, monkeypatch, failure):
    repo, home, env_path, original, records, settings = campaign_fixture(tmp_path)
    settings["hooks"]["build"] = [["build"]]
    calls = []

    def hook(name, _settings, _repo, _home, folder, _env):
        calls.append((folder.name, name))
        if name == failure == "deploy":
            env_path.write_bytes(original + b"RENDERED_CONFIG=value\n")
        if (name == failure and folder.name.startswith("deployment-")) or (
            failure == "mode-switch" and folder.name == "modelengine" and name == "deploy"
        ):
            raise RuntimeError("first " + failure + " error")
        if folder.name == "restore-local":
            raise RuntimeError("secondary recovery error")

    def execute(_repo, _home, selected, _settings, *, directory, on_result=None):
        directory.mkdir(parents=True)
        rows = [{"case_id": row["case_id"], "stage": row["stage"], "result": "PASS"} for row in selected]
        for row in rows:
            on_result(dict(row))
        finalize(directory, selected, rows)
        return 0

    monkeypatch.setattr(modes.ModeSwitch, "verify", lambda *_: None)
    monkeypatch.setattr(modes, "fingerprint", lambda *_: {"head": "fixture"})
    monkeypatch.setattr(modes.subprocess, "check_output", lambda *_args, **_kwargs: "")
    with patch("report_ownership.enrich", side_effect=lambda _repo, rows, _head: (rows, [])), \
         patch("static_assets.inventory", return_value=[]), patch("suite_notify.send_report"):
        assert modes.execute_campaign(repo, home, records[:2], settings, daily=True, publish_latest=False,
                                      execute_one=execute, all_records=records, hook=hook,
                                      machine_env=lambda *_: {"NEXENT_TEST_ASSETS_CONTAINER_HOST": "host"}) == 1
    batch = next((home / "runs/repository-daily").iterdir())
    summary = json.loads((batch / "summary.json").read_text())
    state = json.loads((batch / "status.json").read_text())
    assert summary["error"] == "first " + failure + " error"
    assert env_path.read_bytes() == original
    assert (home / modes.MARKER).exists() is (failure != "build")
    assert [call for call in calls if call[0] == "restore-local"] == (
        [("restore-local", "deploy")] if failure == "mode-switch" else [])
    assert state["stages"]["D0"] == ("COMPLETE" if failure == "mode-switch" else "INTERRUPTED")
    assert state["stages"]["D4"] == ("COMPLETE" if failure == "mode-switch" else "NOT_EXECUTED")
    if failure == "build":
        assert json.loads((batch / "restoration.json").read_text())["status"] == "NOT_REQUIRED"
        assert "recovery_error" not in summary
    elif failure == "deploy":
        assert json.loads((batch / "restoration.json").read_text())["status"] == "UNVERIFIED"
        assert "recovery_error" not in summary
    else:
        assert summary["recovery_error"] == "secondary recovery error"
        assert "Local 恢复错误" in (batch / "report.md").read_text(encoding="utf-8")
