# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Real native/text resource flows through managed workers and local protocol servers."""

import asyncio
import json
import socket
import subprocess
import sys
import threading
import time
from contextlib import contextmanager, nullcontext
from functools import wraps
from pathlib import Path
from unittest.mock import Mock

import httpx

from agentos.runtime_metadata import strip_reserved_runtime_metadata_fields
from web.server.mcp_header_passthrough import apply_bound_mcp_headers

if sys.platform == "win32":
    for folder in ("pywin32_system32", "win32", "win32/lib"):
        sys.path.append(str(Path(httpx.__file__).resolve().parents[1] / folder))

from jiuwen_bridge_fixture import profile_for
import nexent.core.tools as nexent_agent
from nexent.core.agents.contracts.config import AgentConfig, ExternalA2AAgentConfig, ModelConfig, ToolConfig
from nexent.core.agents.contracts.run import AgentHistory, AgentRunInfo
from nexent.core.agents.cores.smolagents.core_agent import CoreAgent
from nexent.core.agents.cores.jiuwen.adapter import JiuwenAdapter
from nexent.core.agents.orchestration.entry import agent_run
from nexent.core.concurrency import LanePolicy, ManagedTaskSpec, ThreadManager
from nexent.core.utils.observer import MessageObserver


def read_workspace_evidence(path):
    """Inspect real outputs through Docker when Windows denies Linux-created file ACLs."""
    if not path.exists():
        return ""
    try:
        return path.read_text()
    except PermissionError:
        if sys.platform != "win32":
            raise
        import docker

        client = docker.from_env()
        try:
            return client.containers.run(
                "nexent/nexent-sandbox-full:latest",
                ["-c", "from pathlib import Path; print(Path('/evidence/" + path.name + "').read_text(), end='')"],
                entrypoint="python", user="0", network_disabled=True, remove=True,
                volumes={str(path.parent): {"bind": "/evidence", "mode": "ro"}},
            ).decode()
        finally:
            client.close()


@contextmanager
def resource_provider(tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with (tmp_path / "resource-provider.log").open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            [sys.executable, str(Path(__file__).with_name("jiuwen_resource_provider.py")), str(port)],
            stdout=log, stderr=log, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        url = f"http://127.0.0.1:{port}"
        try:
            deadline = time.monotonic() + 30
            with httpx.Client(timeout=.2, trust_env=False) as client:
                while True:
                    if process.poll() is not None:
                        raise AssertionError("Controlled resource server exited")
                    if time.monotonic() >= deadline:
                        raise AssertionError("Controlled resource server did not become ready")
                    try:
                        if client.get(url + "/state").status_code == 200:
                            break
                    except httpx.HTTPError:
                        time.sleep(.05)
            yield url
        finally:
            process.terminate()
            process.wait(timeout=5)


async def run_resources(
    monkeypatch, tmp_path, url, protocol, scenario="normal", *, docker_sandbox=False, verify_sandbox=False,
):
    if verify_sandbox and not docker_sandbox:
        raise ValueError("The sandbox evidence variant requires a Docker sandbox")
    verify_native_file = verify_sandbox and protocol == "native"

    def forbidden(*args, **kwargs):
        raise AssertionError("Native provider client or CodeAgent constructed")

    monkeypatch.setattr("openjiuwen.core.foundation.llm.model.create_model_client", forbidden)
    monkeypatch.setattr(CoreAgent, "__init__", forbidden)
    monitoring = Mock()
    monitoring.trace_llm_request.side_effect = lambda *args, **kwargs: nullcontext(None)
    monkeypatch.setattr("nexent.core.model_service.service.get_monitoring_manager", lambda: monitoring)
    calls, owned_cards = [], []

    class ResourceAddTool:
        name, description = "add", "Add integers"
        inputs = {"a": {"type": "integer"}, "b": {"type": "integer"}}

        def forward(self, a, b):
            calls.append((a, b))
            return a + b

    monkeypatch.setattr(nexent_agent, "ResourceAddTool", ResourceAddTool, raising=False)
    prepare = JiuwenAdapter.prepare

    def track_prepare(adapter):
        prepare(adapter)
        owned_cards.extend(card.id for card in adapter.native_agent.ability_manager.list())

    monkeypatch.setattr(JiuwenAdapter, "prepare", track_prepare)
    close = JiuwenAdapter.close

    def track_close(adapter):
        if adapter.native_agent is not None:
            owned_cards.extend(card.id for card in adapter.native_agent.ability_manager.list())
        close(adapter)

    monkeypatch.setattr(JiuwenAdapter, "close", track_close)
    skill = tmp_path / "skills" / "fixture_skill"
    (skill / "scripts").mkdir(parents=True, exist_ok=True)
    (skill / "SKILL.md").write_text(
        "---\nname: fixture_skill\ndescription: Fixture skill guide\n---\nSKILL_GUIDE_MARKER\n", encoding="utf-8",
    )
    workspace = tmp_path / "run"
    workspace.mkdir(exist_ok=True)
    effect = workspace / "outputs" / "script-effects.txt"
    (skill / "scripts/hello.py").write_text(
        f"from pathlib import Path\nimport os\np=Path(os.environ.get('NEXENT_OUTPUT_DIR', {str(effect.parent)!r}))/"
        "'script-effects.txt'\n"
        "p.write_text(p.read_text()+'x' if p.exists() else 'x')\nprint('SCRIPT_RESULT_MARKER')\n",
        encoding="utf-8",
    )
    hidden = skill.parent / "forbidden_skill"
    hidden.mkdir(exist_ok=True)
    (hidden / "SKILL.md").write_text("---\nname: forbidden_skill\ndescription: SECRET_SKILL\n---\n", encoding="utf-8")
    parameters = {"local_skills_dir": str(skill.parent), "authorized_skill_names": ["fixture_skill"],
                  "isolated_skills_root": True, "workspace_path": str(workspace)}
    sandbox = None
    sandbox_pool = None
    if docker_sandbox:
        from nexent.core.agents.sandbox.config import SandboxConfig, SandboxLevel
        from nexent.core.agents.sandbox.execution import SandboxPoolManager

        sandbox_pool = SandboxPoolManager()
        monkeypatch.setattr(SandboxPoolManager, "_instance", sandbox_pool)
        sandbox = SandboxConfig(level=SandboxLevel.DOCKER, docker_image="nexent/nexent-sandbox-full:latest",
            network_disabled=False, timeout_seconds=30, workspace_mode="bind", container_workspace_root="/work",
            failure_policy="error", extra_kwargs={"workspace_root": str(tmp_path)})
    multiply_inputs = {
        "a": {"type": "integer"}, "b": {"type": "integer"},
        "user_id": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None},
        "payload": {"anyOf": [{"type": "object"}, {"type": "null"}], "default": None},
        "style": {"anyOf": [{"type": "object"}, {"type": "null"}]},
        "mode": {"type": "string", "default": "a"},
        "project_id": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None},
    }
    mcp_url = url + ("/denied-mcp" if scenario == "startup_auth" else "/mcp")
    tools = [ToolConfig(name="add", class_name="ResourceAddTool", source="local", params={}),
             ToolConfig(name="multiply", class_name="multiply_values", origin_name="multiply-values", source="mcp",
                        usage=mcp_url, params={"b": 4}, inputs=json.dumps(multiply_inputs)),
             ToolConfig(name="read_skill_md", class_name="ReadSkillMdTool", source="builtin", params=parameters),
             ToolConfig(name="run_skill_script", class_name="RunSkillScriptTool", source="builtin", params=parameters)]
    if scenario == "parallel":
        tools.append(ToolConfig(name="parallel_executor", class_name="ParallelExecutorTool", source="builtin", params={}))
    manager = ThreadManager("jiuwen-resource-tests", {
        name: LanePolicy(name=name, max_workers=1 if name == "model-tool-io" else 2, max_queue_size=8)
        for name in ("agent-run", "model-tool-io", "mcp-session", "sandbox", "control-io", "background-service")
    })
    manager.start()
    profile = profile_for(url, protocol)
    hosts = [mcp_url]
    runtime_metadata = {}
    if scenario == "metadata":
        primary = url + "/mcp"
        hosts = [{"url": primary, "bypass_proxy": True}, {"url": url + "/other-mcp", "bypass_proxy": True}]
        tools.append(ToolConfig(name="probe_header", class_name="probe_header", origin_name="probe-header",
                                source="mcp", usage=url + "/other-mcp", params={}, inputs="{}"))
        metadata = {
            "project_id": "fixture-project-007",
            "_mcp_headers_by_server": {primary: {"X-Trace-ID": "fixture-scoped-header"}},
        }
        apply_bound_mcp_headers(hosts, metadata, passthrough_allowed=True, agent_id=7, run_id="fixture")
        runtime_metadata = strip_reserved_runtime_metadata_fields(metadata)
    info = AgentRunInfo(
        query="Run the authorized resource chain" + (" BLOCK_MCP_MARKER" if scenario in {"timeout", "cancel"}
                                                     else " PARALLEL_MARKER" if scenario == "parallel" else "")
              + (" MCP_AUTH_MARKER" if scenario == "startup_auth" else "")
              + (" NATIVE_FILE_MARKER" if verify_native_file else "")
              + (" METADATA_MCP_MARKER" if scenario == "metadata" else ""),
        observer=MessageObserver(lang="en"), stop_event=threading.Event(), thread_manager=manager,
        tenant_id="spike-tenant", user_context={"user_id": "captured-user"},
        sandbox_config=sandbox, workspace_path=str(workspace),
        mcp_host=hosts, runtime_metadata=runtime_metadata,
        mcp_request_timeout_seconds=5, mcp_close_timeout_seconds=2,
        mcp_tool_timeout_seconds=.4 if scenario == "timeout" else 10,
        model_config_list=[ModelConfig(cite_name="fixture", model_name=profile.identity.request_model_id,
            url=profile.connection.base_url, api_key="fixture-only", resolved_profile=profile)],
        agent_config=AgentConfig(agent_core="jiuwen", name="resource-runtime", description="Fixture",
                                model_name="fixture", max_steps=6, tools=tools,
                                response_mode="python_workflow" if scenario == "parallel" else "chat"),
    )
    async def consume(run_info):
        events = []
        try:
            async for event in agent_run(run_info, thread_manager=manager):
                events.append(json.loads(event))
        except asyncio.CancelledError:
            if scenario != "cancel" or not run_info.stop_event.is_set():
                raise
            await asyncio.wait_for(asyncio.wrap_future(run_info.thread_future), timeout=5)
            events.extend(json.loads(event) for event in run_info.observer.get_cached_message())
        return events

    async def cancel_when_mcp_started():
        async with httpx.AsyncClient(trust_env=False) as client:
            for _ in range(500):
                state = (await client.get(url + "/state")).json()
                if state["mcp_calls"]:
                    info.stop_event.set()
                    return
                await asyncio.sleep(.01)
        raise AssertionError("MCP did not start")

    canceller = asyncio.create_task(cancel_when_mcp_started()) if scenario == "cancel" else None
    started = time.monotonic()
    try:
        output = await consume(info)
        if canceller:
            await canceller
        elapsed = time.monotonic() - started
        async with httpx.AsyncClient(trust_env=False) as client:
            state = (await client.get(url + "/state")).json()
        if scenario in {"normal", "parallel"}:
            assert info.attempt_outcome == "completed", output[-1:]
            if verify_sandbox:
                assert "actual_backend=docker" in json.dumps(state["requests"])
            if verify_native_file:
                artifact = tmp_path / "run/outputs/native-created.txt"
                assert read_workspace_evidence(artifact) == "NATIVE_SANDBOX_FILE_MARKER"
            previous = (len(calls), state["mcp_calls"], read_workspace_evidence(effect))
            follow_up = info.model_copy(update={
                "query": "What can you do? CURRENT_TASK_ONLY_MARKER", "observer": MessageObserver(lang="en"),
                "stop_event": threading.Event(), "cancellation_scope": None,
                "run_timing": None, "attempt_outcome": None, "run_result": None,
                "history": [AgentHistory(role="user", content=info.query),
                            AgentHistory(role="assistant", content="native_result_20")],
            })
            second = await consume(follow_up)
            assert follow_up.attempt_outcome == "completed", second[-1:]
            assert any("CURRENT_RESPONSE_MARKER" in str(event) for event in second)
            async with httpx.AsyncClient(trust_env=False) as client:
                later = (await client.get(url + "/state")).json()
            assert previous == (len(calls), later["mcp_calls"], read_workspace_evidence(effect))
        return info, state, output, calls, read_workspace_evidence(effect), elapsed
    finally:
        if canceller and not canceller.done():
            canceller.cancel()
            await asyncio.gather(canceller, return_exceptions=True)
        drained = await manager.shutdown(timeout=5)
        assert not drained.stuck_execution_ids
        assert manager.snapshot().active_count == 0
        if sandbox_pool is not None:
            import logging

            sandbox_pool.shutdown(logging.getLogger(__name__))
        from openjiuwen.core.runner import Runner

        assert all(Runner.resource_mgr.get_tool(card_id) is None for card_id in owned_cards)


async def run_native_parallel_resources(monkeypatch, tmp_path, url):
    from openjiuwen.core.runner import Runner

    from nexent.core.agents.sandbox import execution as sandbox
    from nexent.core.tools.create_file_tool import CreateFileTool
    from nexent.core.tools.delete_file_tool import DeleteFileTool
    from nexent.core.tools.read_skill_config_tool import ReadSkillConfigTool
    from nexent.core.tools.read_skill_md_tool import ReadSkillMdTool

    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    skill_barrier = threading.Barrier(2, timeout=5)
    upload_barrier = threading.Barrier(2, timeout=5)
    file_barrier = threading.Barrier(3, timeout=5)
    trace = []

    def measure(tool_class, label, barrier):
        forward = tool_class.forward

        @wraps(forward)
        def wrapped(self, **kwargs):
            trace.append((label, "start"))
            if barrier is not None:
                barrier.wait()
            result = forward(self, **kwargs)
            trace.append((label, "end"))
            return result

        monkeypatch.setattr(tool_class, "forward", wrapped)

    measure(ReadSkillMdTool, "skill-md", skill_barrier)
    measure(ReadSkillConfigTool, "skill-config", skill_barrier)
    measure(CreateFileTool, "file-create", file_barrier)
    measure(DeleteFileTool, "file-delete", None)
    execute = sandbox._execute_with_tool_context

    def measured_python(*args, **kwargs):
        trace.append(("parent-python", "start"))
        result = execute(*args, **kwargs)
        trace.append(("parent-python", "end"))
        return result

    monkeypatch.setattr(sandbox, "_execute_with_tool_context", measured_python)

    class Storage:
        default_bucket = "fixture"

        def upload_fileobj(self, stream, key):
            label = stream.read().decode()
            name = Path(key).name
            trace.append((f"{name}:{label}", "start"))
            if name != "combined.txt":
                upload_barrier.wait()
            else:
                time.sleep(.04)
            trace.append((f"{name}:{label}", "end"))
            return True, key

        def get_file_size(self, key, bucket):
            return 4

        def download_file(self, key, target, bucket):
            label = "file-download-" + Path(key).stem
            trace.append((label, "start"))
            file_barrier.wait()
            Path(target).write_text(label, encoding="utf-8")
            trace.append((label, "end"))
            return True, key

    files = tmp_path / "workspace"
    files.mkdir()
    for label in ("left", "right"):
        (files / f"{label}.txt").write_text(label, encoding="utf-8")
    skill_root = tmp_path / "skills"
    skill = skill_root / "spike-tenant" / "fixture_skill"
    (skill / "config").mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: fixture_skill\ndescription: Fixture\n---\nPARALLEL_SKILL_GUIDE\n",
                                   encoding="utf-8")
    (skill / "config/config.yaml").write_text("fixture_value: PARALLEL_SKILL_CONFIG\n", encoding="utf-8")
    skill_parameters = {"local_skills_dir": str(skill_root), "authorized_skill_names": [skill.name],
                        "isolated_skills_root": True}
    def validate_download(paths):
        if any(not path.startswith("s3://fixture/inputs/") for path in paths):
            raise PermissionError("Object is outside the authorized test inputs")

    metadata = {"minio_client": Storage(), "user_id": "caller", "run_id": "fixtures",
                "validate_url_access": validate_download}
    tools = [ToolConfig(name=name, class_name=cls, source="builtin", params=skill_parameters,
                        metadata={"tenant_id": "spike-tenant"})
             for name, cls in (("read_skill_md", "ReadSkillMdTool"), ("read_skill_config", "ReadSkillConfigTool"))]
    tools.extend(ToolConfig(name=name, class_name=cls, source="builtin", params={"workspace_path": str(files)},
                            metadata=metadata) for name, cls in (
        ("download_from_s3", "DownloadFromS3Tool"), ("upload_to_s3", "UploadToS3Tool"),
    ))
    tools.extend(ToolConfig(name=name, class_name=cls, source="local", params={"init_path": str(files)})
                 for name, cls in (("create_file", "CreateFileTool"), ("read_file", "ReadFileTool"),
                                   ("delete_file", "DeleteFileTool")))
    for name, fields in (("parallel_read", ("label", "user_id")), ("parallel_write", ("label",))):
        tools.append(ToolConfig(name=name, class_name=name, origin_name=name.replace("_", "-"), source="mcp",
                                usage=url + "/mcp", inputs=json.dumps({field: {"type": "string"} for field in fields})))
    externals = [ExternalA2AAgentConfig(agent_id=label, name=f"remote_{label}", url=url + f"/parallel-remote/{label}")
                 for label in ("a", "b")]
    manager = ThreadManager("jiuwen-native-resources", {
        name: LanePolicy(name=name, max_workers=4, max_queue_size=8)
        for name in ("agent-run", "model-tool-io", "mcp-session", "sandbox", "control-io", "background-service")
    })
    manager.start()
    profile = profile_for(url, "native")
    info = AgentRunInfo(query="Verify the independent calls. PARALLEL_RESOURCE_BATCH_MARKER",
        observer=MessageObserver(lang="en"), stop_event=threading.Event(), thread_manager=manager,
        tenant_id="spike-tenant", user_context={"user_id": "captured-user"},
        mcp_host=[{"url": url + "/mcp", "bypass_proxy": True}],
        tool_call_timeout_seconds=12, mcp_tool_timeout_seconds=10,
        model_config_list=[ModelConfig(cite_name="fixture", model_name=profile.identity.request_model_id,
            url=profile.connection.base_url, api_key="fixture-only", resolved_profile=profile)],
        agent_config=AgentConfig(agent_core="jiuwen", name="parallel-resources", description="Fixture",
            model_name="fixture", max_steps=8, tools=tools, external_a2a_agents=externals),
    )
    cards = []
    connect = JiuwenAdapter._connect_mcp
    monitoring = Mock()
    monitoring.trace_llm_request.side_effect = lambda *args, **kwargs: nullcontext(None)
    monkeypatch.setattr("nexent.core.model_service.service.get_monitoring_manager", lambda: monitoring)

    def record_owned(adapter):
        connect(adapter)
        cards.extend(adapter.native_agent.ability_manager.list())

    monkeypatch.setattr(JiuwenAdapter, "_connect_mcp", record_owned)
    try:
        output = [json.loads(event) async for event in agent_run(info, thread_manager=manager)]
        async with httpx.AsyncClient(trust_env=False) as client:
            state = (await client.get(url + "/state")).json()
        return info, state, output, trace, files
    finally:
        drained = await manager.shutdown(timeout=5)
        assert not drained.stuck_execution_ids and manager.snapshot().active_count == 0
        from openjiuwen.core.single_agent import AgentCard

        assert info.attempt_outcome != "completed" or cards
        for card in cards:
            removed = await Runner.resource_mgr.get_agent(card.id) if isinstance(card, AgentCard) \
                else Runner.resource_mgr.get_tool(card.id)
            assert removed is None, card.name


async def run_native_a2a_image_inspection(monkeypatch, url, *, shared_budget):
    from openjiuwen.core.runner import Runner
    from openjiuwen.core.single_agent import AgentCard

    from tools.snapshot.a2a import build_external_agent_config

    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    endpoint = url + "/quality-agent"
    monkeypatch.delenv("NEXENT_JIUWEN_A2A_PARALLEL_POLICIES", raising=False)
    external = build_external_agent_config({
        "external_agent_id": "quality", "name": "quality_inspector",
        "raw_card": {"capabilities": {"streaming": True}},
    }, endpoint)
    profile = profile_for(url, "native")
    manager = ThreadManager("jiuwen-image-inspection", {
        name: LanePolicy(name=name, max_workers=4 if shared_budget or name != "model-tool-io" else 6, max_queue_size=8)
        for name in ("agent-run", "model-tool-io", "mcp-session", "sandbox", "control-io", "background-service")
    })
    manager.start()
    info = AgentRunInfo(
        query=("Inspect the images individually and summarize. IMAGE_QUALITY_BATCH_MARKER"
               + (" SHARED_MODEL_IO_BUDGET" if shared_budget else "")),
        observer=MessageObserver(lang="en"), stop_event=threading.Event(), thread_manager=manager,
        tenant_id="spike-tenant", user_context={"user_id": "quality-user"},
        collaboration_timeout_seconds=20, tool_call_timeout_seconds=20,
        model_config_list=[ModelConfig(cite_name="fixture", model_name=profile.identity.request_model_id,
            url=profile.connection.base_url, api_key="fixture-only", resolved_profile=profile)],
        agent_config=AgentConfig(agent_core="jiuwen", name="image-inspection", description="Fixture",
            model_name="fixture", max_steps=4, tools=[], external_a2a_agents=[external]),
    )
    monitoring = Mock()
    monitoring.trace_llm_request.side_effect = lambda *args, **kwargs: nullcontext(None)
    monkeypatch.setattr("nexent.core.model_service.service.get_monitoring_manager", lambda: monitoring)
    prepare = JiuwenAdapter.prepare
    cards = []

    def observe_prepare(adapter):
        prepare(adapter)
        cards.extend(card.id for card in adapter.native_agent.ability_manager.list() if isinstance(card, AgentCard))

    monkeypatch.setattr(JiuwenAdapter, "prepare", observe_prepare)
    release_peer = threading.Event()
    try:
        if shared_budget:
            loop = asyncio.get_running_loop()
            peer_started = asyncio.Event()

            def occupy_model_io():
                loop.call_soon_threadsafe(peer_started.set)
                release_peer.wait()

            manager.submit("model-tool-io", ManagedTaskSpec(task_name="peer-tool", owner="image-fixture",
                                                            close_hook=release_peer.set), occupy_model_io)
            await asyncio.wait_for(peer_started.wait(), timeout=3)
        output = [json.loads(event) async for event in agent_run(info, thread_manager=manager)]
        async with httpx.AsyncClient(trust_env=False) as client:
            state = (await client.get(url + "/state")).json()
        return info, state, output
    finally:
        release_peer.set()
        drained = await manager.shutdown(timeout=5)
        assert not drained.stuck_execution_ids and manager.snapshot().active_count == 0
        assert len(cards) == 1 and await Runner.resource_mgr.get_agent(cards[0]) is None
