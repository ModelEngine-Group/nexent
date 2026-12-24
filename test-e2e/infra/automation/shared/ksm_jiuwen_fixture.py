# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Exercise actual Jiuwen tool dispatch in a test-owned Kubernetes Runtime."""

import json
from contextlib import asynccontextmanager
from unittest.mock import patch

from jiuwen_model_profile import profile_for
from nexent.core.agents.contracts.config import AgentConfig, ModelConfig, ToolConfig
from nexent.core.agents.cores.jiuwen.adapter import JiuwenAdapter
from nexent.core.agents.orchestration.execution import execute_adapter
from nexent.core.agents.sandbox.execution import SandboxPoolManager
from nexent.core.model_service.contracts import AssistantMessage, ModelEvent, ToolCall
from runtime.adapters.nexent.factory import build_run_info
from runtime.sandbox.ownership import get_coordinator


def probe_jiuwen(prepare_run):
    """Keep the actual Runner and Gateway; substitute only model completion."""
    pool = SandboxPoolManager.get_instance()
    coordinator = get_coordinator()
    owner = coordinator.owner
    connection = None

    def snapshot(config):
        with config.runtime_backend.api_factory() as api:
            pods = api.list_namespaced_pod(owner.namespace, label_selector="nexent.ai/sandbox=system").items
        own_pods = [p for p in pods if any(ref.uid == owner.pod_uid for ref in p.metadata.owner_references or [])]
        kernels = []
        if connection is not None:
            response = connection.tls_client.http.get(connection.base_url + "/api/kernels", timeout=5)
            response.raise_for_status()
            kernels = sorted(kernel["id"] for kernel in response.json())
        return {"pods": [p.metadata.uid for p in own_pods], "kernels": kernels}

    def run_scenario(scenario):
        nonlocal connection
        owned = {}
        try:
            _, run_id, scope, config, workspace = prepare_run(owned)
            skill = workspace / ".skills" / "lazy-fixture"
            skill.mkdir()
            (skill / "SKILL.md").write_text(
                "---\nname: lazy-fixture\ndescription: Verification fixture\n---\nSBL_SKILL_READY\n", encoding="utf-8",
            )
            skill_tool = ToolConfig(
                name="read_skill_md", class_name="ReadSkillMdTool", source="builtin",
                params={"authorized_skill_names": ["lazy-fixture"], "local_skills_dir": str(skill.parent),
                        "isolated_skills_root": True},
            )
            profile = profile_for("http://127.0.0.1:5014", "native", tenant_id="fixture-tenant")
            model = ModelConfig(
                cite_name="fixture", model_name=profile.identity.request_model_id, url=profile.connection.base_url,
                api_key="fixture", model_factory="OpenAI", model_type="llm", resolved_profile=profile,
            )
            samples = []
            turns = []
            actions = [("read_skill_md", {"skill_name": "lazy-fixture"})]
            expected_history = ["SBL_SKILL_READY"]
            if scenario == "mixed":
                actions += [
                    ("nexent_execute_python", {"code": 'saved_value = 40\nprint("SBL_FIRST", saved_value + 1)'}),
                    ("nexent_execute_python", {"code": 'print("SBL_SECOND", saved_value + 2)'}),
                ]
                expected_history += ["SBL_FIRST 41", "SBL_SECOND 42"]

            def response(request):
                step = len(turns)
                samples.append(snapshot(config))
                if step:
                    tokens = json.dumps(request.model_dump(mode="json"), ensure_ascii=False)
                    assert expected_history[step - 1] in tokens, {"step": step, "expected": expected_history[step - 1]}
                turns.append(step + 1)
                if step == len(actions):
                    return AssistantMessage(
                        content_parts=[{"type": "text", "text": "SBL_JIUWEN_DONE"}], finish_reason="stop",
                    )
                name, arguments = actions[step]
                return AssistantMessage(finish_reason="tool_calls", tool_calls=[ToolCall(
                    provider_call_id=f"sbl-{scenario}-{step}", index=0, name=name,
                    raw_arguments=json.dumps(arguments), parsed_arguments=arguments,
                )])

            class FixtureModel:
                async def ainvoke(self, request, _profile, **_options):
                    return response(request)

                @asynccontextmanager
                async def astream(self, request, _profile, **_options):
                    message = response(request)

                    async def events():
                        yield ModelEvent(
                            request_id=request.request_id, message_id=message.message_id, sequence=1,
                            type="message_completed", message=message, finish_reason=message.finish_reason,
                        )

                    yield events()

            info = build_run_info(
                language="en", query="Read the authorized fixture and follow the requested steps.",
                model_config_list=[model], model_service=FixtureModel(), stop_event=scope.stop_event,
                cancellation_scope=scope, sandbox_config=config, workspace_path=str(workspace),
                workspace_run_id=run_id, tenant_id="fixture-tenant", user_id="fixture-user",
                agent_config=AgentConfig(
                    name="fixture", description="Jiuwen Kubernetes probe", agent_core="jiuwen",
                    model_name="fixture", tools=[skill_tool], max_steps=7,
                ),
            )
            original_allocate = JiuwenAdapter._allocate_python_executor

            def observe_allocate(adapter, selected_config):
                nonlocal connection
                kernel = original_allocate(adapter, selected_config)
                assert kernel._nexent_backend == "kubernetes"
                connection = kernel._container_executor
                return kernel

            with (
                patch.object(JiuwenAdapter, "_allocate_python_executor", observe_allocate),
                patch.object(pool, "acquire", wraps=pool.acquire) as kernels,
                patch.object(pool, "acquire_environment", wraps=pool.acquire_environment) as borrows,
            ):
                answer = execute_adapter(info)
                assert answer == "SBL_JIUWEN_DONE"
                assert len(turns) == len(actions) + 1
                return {
                    "steps": samples, "after_close": snapshot(config), "kernel_acquisitions": kernels.call_count,
                    "environment_borrows": borrows.call_count, "answer": answer,
                }
        finally:
            if "lease" in owned:
                coordinator.finish(owned["lease"])
    return {scenario: run_scenario(scenario) for scenario in ("cold", "mixed", "warm")}
