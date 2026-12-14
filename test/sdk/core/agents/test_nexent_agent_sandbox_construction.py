# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Construction and fallback preserve the run's mapping and resource ownership."""

from concurrent.futures import CancelledError
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from nexent.core.agents.contracts.config import AgentConfig, ToolConfig
from nexent.core.agents.cores.smolagents import agent as agent_module
from nexent.core.agents.cores.smolagents.agent import NexentAgent
from nexent.core.agents.resources import workspace as workspace_resources
from nexent.core.agents.sandbox import execution as sandbox
from nexent.core.utils.observer import MessageObserver


@pytest.fixture
def factory(tmp_path):
    config = sandbox.SandboxConfig(
        level=sandbox.SandboxLevel.DOCKER, workspace_mode='bind',
        container_workspace_root='/mnt/work', failure_policy='error',
        extra_kwargs={'workspace_root': str(tmp_path)},
    )
    return NexentAgent(
        observer=Mock(spec=MessageObserver), model_config_list=[], stop_event=Event(),
        sandbox_config=config, workspace_path=str(tmp_path / 'run'), workspace_run_id='run',
        tool_fastpath_enabled=False,
    )


def test_constructor_creates_run_scoped_mapping(factory, tmp_path):
    assert factory.workspace_mapping.host_root == tmp_path / 'run'
    assert str(factory.workspace_mapping.container_root) == '/mnt/work/run'


@pytest.mark.parametrize('history_enabled', [False, True])
@pytest.mark.parametrize('deferred', [False, True])
def test_execution_reader_enables_host_bridge_without_business_tools(construction, mocker, history_enabled, deferred):
    from nexent.core.agents.context.execution_history import ExecutionHistory

    c = construction
    c.factory.observer.execution_history = ExecutionHistory() if history_enabled else None
    c.factory.tool_fastpath_enabled = deferred
    mocker.patch.object(c.factory, '_push_file_workspace_to_sandbox')
    mocker.patch.object(c.factory, '_initialize_sandbox_workspaces')
    c.factory.create_single_agent(c.config)
    if deferred:
        wrapper = c.core.call_args.kwargs['executor']
        wrapper.send_tools({})
        wrapper('import math')
    assert c.build.call_args.kwargs['host_tools_exist'] is history_enabled


def test_explicit_local_bind_config_keeps_mapping_disabled(tmp_path):
    config = sandbox.SandboxConfig(workspace_mode='bind', container_workspace_root='/mnt/work')
    agent = NexentAgent(Mock(spec=MessageObserver), [], Event(), sandbox_config=config, workspace_path=str(tmp_path))
    assert agent.workspace_mapping is None


@pytest.mark.parametrize('class_name', [
    'CreateFileTool', 'ReadFileTool', 'DeleteFileTool', 'DownloadFromS3Tool', 'UploadToS3Tool', 'OtherTool',
])
def test_tool_binding_preserves_each_tools_directory(factory, mocker, class_name):
    tool = SimpleNamespace(init_path='original')
    mocker.patch.object(factory, 'create_local_tool', return_value=tool)
    config = ToolConfig(name=class_name, class_name=class_name, source='local', params={})
    assert factory.create_tool(config) is tool
    if class_name == 'OtherTool':
        assert not hasattr(tool, 'workspace_mapping')
    else:
        assert tool.workspace_mapping is factory.workspace_mapping
    expected = str(factory.workspace_mapping.host_root / 'outputs') if class_name in {
        'CreateFileTool', 'ReadFileTool', 'DeleteFileTool',
    } else 'original'
    assert tool.init_path == expected


@pytest.fixture
def construction(factory, mocker):
    mocker.patch.object(factory, 'create_model', return_value=Mock())
    executor = Mock(_nexent_backend='docker', _nexent_session_container_group=None)
    build = mocker.patch.object(sandbox, 'build_python_executor', return_value=executor)
    core = mocker.patch.object(agent_module, 'CoreAgent', return_value=SimpleNamespace(enable_planning=False))
    cleanup = mocker.patch.object(factory, '_cleanup_sandbox')
    config = AgentConfig(name='agent', description='test', model_name='model', tools=[], managed_agents=[])
    return SimpleNamespace(factory=factory, executor=executor, core=core, cleanup=cleanup, config=config, build=build)


@pytest.mark.parametrize("authority", ["platform", "tenant"])
def test_smolagents_injects_nl2agent_code_protocol_only_for_the_platform_creator(construction, mocker, authority):
    from nexent.core.agents.context import ContextItemInput, ContextItemType
    from nexent.core.agents.cores.nl2agent_prompt import NL2AGENT_PROMPT_ID

    c = construction
    mocker.patch.object(c.factory, '_push_file_workspace_to_sandbox')
    mocker.patch.object(c.factory, '_initialize_sandbox_workspaces')
    context = ContextItemInput(
        id=NL2AGENT_PROMPT_ID, type=ContextItemType.SYSTEM, source=("fixture",), content={"text": "Business rules"},
        metadata={"authority": authority, "creator_tools": {"save_tool_name": "save_draft", "wrapper_name": "ask"}},
    )

    c.factory.create_single_agent(c.config, context_items_override=(context,))

    items = c.core.call_args.kwargs["context_runtime"].items
    protocol = next((item.content["text"] for item in items if item.id == "system:nl2agent_protocol"), None)
    if authority == "platform":
        assert all(marker in protocol for marker in ("<code>", "save_draft(", "<final_answer>"))
    else:
        assert protocol is None


@pytest.mark.parametrize('error', [RuntimeError('warm failed'), CancelledError('cancelled')])
def test_strict_warmup_failure_releases_acquired_executor(construction, error):
    c = construction
    c.executor.side_effect = error
    expected = CancelledError if isinstance(error, CancelledError) else ValueError
    with pytest.raises(expected):
        c.factory.create_single_agent(c.config)
    c.cleanup.assert_called_once()
    c.core.assert_not_called()


def test_strict_mode_rejects_unexpected_local_executor(construction):
    c = construction
    c.executor._nexent_backend = 'local'
    with pytest.raises(ValueError, match='configured isolated backend'):
        c.factory.create_single_agent(c.config)
    c.cleanup.assert_called_once()


def test_cleanup_failure_does_not_hide_construction_failure(construction, caplog):
    c = construction
    c.executor.side_effect = RuntimeError('warm failed')
    c.cleanup.side_effect = RuntimeError('cleanup failed')
    with pytest.raises(ValueError, match='phase=warmup'):
        c.factory.create_single_agent(c.config)
    assert 'Failed to release sandbox resources' in caplog.text


@pytest.mark.parametrize("level", [sandbox.SandboxLevel.DOCKER, sandbox.SandboxLevel.KUBERNETES])
def test_eager_python_rejects_local_fallback_and_keeps_run_mapping(construction, mocker, level):
    c = construction
    c.factory.sandbox_config.level = level
    c.factory.sandbox_config.scope = sandbox.SandboxScope.SYSTEM
    c.factory.sandbox_config.failure_policy = 'local'
    c.executor._nexent_backend = 'local'
    tool = Mock(name='file-tool')
    tool.name = 'read'
    tool.workspace_mapping = c.factory.workspace_mapping
    plain_tool = Mock(name='plain-tool', workspace_mapping=None)
    plain_tool.name = 'plain_tool'
    c.config.tools = [
        ToolConfig(name='read', class_name='ReadFileTool', source='local', params={}),
        ToolConfig(name='plain_tool', class_name='PlainTool', source='local', params={}),
    ]
    mocker.patch.object(c.factory, 'create_tool', side_effect=[tool, plain_tool])
    mocker.patch.object(agent_module, '_wrap_tool_with_monitoring', side_effect=lambda tool, _, *, observer=None: tool)
    with pytest.raises(ValueError, match='configured isolated backend'):
        c.factory.create_single_agent(c.config)
    assert c.build.call_args.kwargs['config'].failure_policy == 'error'
    assert c.factory.workspace_mapping is tool.workspace_mapping
    c.executor.assert_not_called()
    c.core.assert_not_called()
    c.cleanup.assert_called_once()


@pytest.mark.parametrize('error', [RuntimeError('warm failed'), CancelledError('cancelled')])
def test_deferred_strict_warmup_failure_releases_executor(construction, mocker, error):
    c = construction
    c.factory.tool_fastpath_enabled = True
    release = mocker.patch.object(sandbox, 'cleanup_executor')
    c.executor.side_effect = error
    c.factory.create_single_agent(c.config)
    wrapper = c.core.call_args.kwargs['executor']
    wrapper.send_tools({})
    wrapper('print("ready")')
    c.build.assert_not_called()
    expected = CancelledError if isinstance(error, CancelledError) else RuntimeError
    with pytest.raises(expected, match='cancelled|phase=warmup'):
        wrapper('import math')
    c.build.assert_called_once()
    assert wrapper.remote is None
    assert c.factory._sandbox_executors == []
    assert c.factory._sandbox_skill_runners == []
    release.assert_called_once_with(c.executor, workspace_resources.logger, timeout=5.0)
    wrapper.cleanup()
    release.assert_called_once()


def test_kubernetes_cold_path_and_cleanup_never_initialize_unavailable_backend(construction):
    c = construction
    c.factory.sandbox_config.level = sandbox.SandboxLevel.KUBERNETES
    c.factory.sandbox_config.scope = sandbox.SandboxScope.SYSTEM
    c.factory.tool_fastpath_enabled = True
    c.factory.workspace_mapping = None
    c.build.side_effect = sandbox.SandboxBackendUnavailableError('T02 backend unavailable')
    c.factory.create_single_agent(c.config)
    wrapper = c.core.call_args.kwargs['executor']
    wrapper.send_tools({})
    wrapper('print("cold")')
    c.build.assert_not_called()
    with pytest.raises(sandbox.SandboxBackendUnavailableError, match='T02'):
        wrapper('import math')
    assert wrapper.remote is None
    wrapper.cleanup()
    c.build.assert_called_once()


def test_deferred_strict_mode_rejects_local_executor(construction, mocker):
    c = construction
    c.factory.tool_fastpath_enabled = True
    c.executor._nexent_backend = 'local'
    release = mocker.patch.object(sandbox, 'cleanup_executor')
    c.factory.create_single_agent(c.config)
    wrapper = c.core.call_args.kwargs['executor']
    c.build.assert_not_called()
    with pytest.raises(RuntimeError, match='configured isolated backend'):
        wrapper('import math')
    assert wrapper.remote is None
    assert c.factory._sandbox_executors == []
    release.assert_called_once()


def test_deferred_local_fallback_is_rejected_without_changing_mapping(construction, mocker):
    c = construction
    c.factory.tool_fastpath_enabled = True
    c.factory.sandbox_config.failure_policy = 'local'
    c.executor._nexent_backend = 'local'
    tool = Mock(name='file-tool', workspace_mapping=c.factory.workspace_mapping)
    tool.name = 'read'
    c.config.tools = [ToolConfig(name='read', class_name='ReadFileTool', source='local', params={})]
    mocker.patch.object(c.factory, 'create_tool', return_value=tool)
    mocker.patch.object(agent_module, '_wrap_tool_with_monitoring', side_effect=lambda tool, _, *, observer=None: tool)
    mocker.patch.object(c.factory, '_push_file_workspace_to_sandbox')
    mocker.patch.object(c.factory, '_initialize_sandbox_workspaces')
    release = mocker.patch.object(sandbox, 'cleanup_executor')
    c.factory.create_single_agent(c.config)
    wrapper = c.core.call_args.kwargs['executor']
    assert c.factory.workspace_mapping is not None
    c.build.assert_not_called()
    with pytest.raises(RuntimeError, match='configured isolated backend'):
        wrapper('import math')
    assert c.build.call_args.kwargs['config'].failure_policy == 'error'
    assert wrapper.remote is None
    assert c.factory.workspace_mapping is tool.workspace_mapping
    c.executor.assert_not_called()
    wrapper.cleanup()
    release.assert_called_once()


def test_deferred_activation_preserves_workspace_and_factory_contract(construction, mocker):
    c = construction
    c.factory.tool_fastpath_enabled = True
    runner = mocker.patch.object(sandbox, 'SandboxSkillScriptRunner')
    push = mocker.patch.object(c.factory, '_push_file_workspace_to_sandbox')
    initialize = mocker.patch.object(c.factory, '_initialize_sandbox_workspaces')
    release = mocker.patch.object(sandbox, 'cleanup_executor')
    c.factory.create_single_agent(c.config)
    wrapper = c.core.call_args.kwargs['executor']
    c.build.assert_not_called()
    runner.assert_not_called()
    wrapper('import math')
    assert c.build.call_args.kwargs['worker_agents_exist'] is False
    assert 'managed_agents_exist' not in c.build.call_args.kwargs
    runner.assert_not_called()
    push.assert_called_once_with(containers=[c.executor.container])
    initialize.assert_called_once_with(executors=[c.executor])
    wrapper('print(1)')
    c.build.assert_called_once()
    wrapper.cleanup()
    release.assert_called_once()
