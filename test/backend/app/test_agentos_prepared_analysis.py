# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from tools.snapshot import compiler as agent_snapshot

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from agentos.protocol import ToolBinding
from agentos.identity import ServicePrincipal
from infrastructure.object_storage.analysis_files import AnalysisFileStorage
from management.services.agent.preparation import evaluation_snapshot
from nexent.core.agents.contracts.config import ToolConfig
from test.common.local_agent_tools import create_local_tool
from test.backend.configuration.helpers import system_config_snapshot

from test.backend.app.test_agentos_prepared_evaluation import model_record


@pytest.mark.parametrize(("name", "class_name", "modality", "slot"), [
    ("analyze_text_file", "AnalyzeTextFileTool", "llm_long_context", "llm"),
    ("analyze_image", "AnalyzeImageTool", "vlm", "vlm"),
    ("analyze_audio", "AnalyzeAudioTool", "vlm", "vlm4"),
    ("analyze_video", "AnalyzeVideoTool", "vlm", "vlm3"),
])
@pytest.mark.parametrize("aliased", [False, True])
@pytest.mark.asyncio
async def test_media_analysis_compiler_uses_model_reference_and_runtime_storage(mocker, name, class_name, modality, slot, aliased):
    from management.services.agent.preparation import tools
    from tools.snapshot import analysis
    from runtime.agentos.prepared import analysis as prepared_analysis

    canonical_name = name
    name = "tenant_" + name if aliased else name
    model = model_record(model_id=9, model_type=slot, api_key="private-analysis-key")
    raw = {"name": name, "class_name": class_name, "source": "local", "params": [
        {"name": "selected_model_id", "default": "9"},
    ]}
    mocker.patch.object(tools, "discover_langchain_tools", return_value=[])
    mocker.patch.object(tools, "_resolve_runtime_tool_records", return_value=[raw])
    mocker.patch.object(tools, "search_agent_info_by_agent_id", return_value={"name": "agent"})
    lookup = mocker.patch.object(analysis, "get_model_by_model_id", return_value=model)

    legacy_text = mocker.patch("nexent.core.model_service.adapters.factory.build_adapter_fresh")
    legacy_media = mocker.patch("nexent.core.model_service.adapters.factory.get_adapter_from_config")
    tool, = await tools.create_tool_config_list(7, "tenant-a", "user-a", portable_evaluation=True)
    lookup.assert_called_once_with(9, "tenant-a")
    legacy_text.assert_not_called()
    legacy_media.assert_not_called()
    reference = agent_snapshot.export_analysis_binding(tool)
    encoded = reference.model_dump_json()
    assert "private-analysis-key" not in encoded
    assert "runtime-processing" not in encoded

    runtime_model = mocker.patch.object(prepared_analysis, "get_model_by_model_id", return_value=model)
    create_adapter = mocker.patch.object(prepared_analysis, "get_adapter_from_config")
    configuration = mocker.patch.object(
        prepared_analysis,
        "get_config_snapshot",
        return_value=system_config_snapshot(MAX_KNOWLEDGE_FILE_SIZE_MB=2),
    )
    mocker.patch.dict("os.environ", {"DATA_PROCESS_SERVICE": "http://runtime-processing"})
    rebound = prepared_analysis.materialize_analysis_tools(
        [ToolBinding.model_validate_json(encoded)], ServicePrincipal("user-a", "tenant-a"), run_id="a" * 32,
    )[reference.tool_id]
    assert rebound.name == name
    runtime_model.assert_called_once_with(9, "tenant-a")
    assert create_adapter.call_args.args == (model, modality, slot, "tenant-a")
    assert isinstance(rebound.metadata["storage_client"], AnalysisFileStorage)
    tool_instance = create_local_tool(rebound)
    assert tool_instance.mm._storage_client is rebound.metadata["storage_client"]
    assert tool_instance.name == canonical_name
    assert tool_instance.selected_model_id == 9
    assert (tool_instance.llm_model if slot == "llm" else tool_instance.vlm_model) is create_adapter.return_value
    if slot == "llm":
        assert callable(tool_instance.text_cleanser)
        assert tool_instance.text_cleanser.run_id == "a" * 32
        assert tool_instance.text_cleanser.max_bytes == 2 * 1024 * 1024
        configuration.assert_called_once_with()
        assert "data_process_service_url" not in rebound.metadata
    else:
        configuration.assert_not_called()
    validate = rebound.metadata["validate_url_access"]
    validate(["/bucket/attachments/user-a/file.txt", "https://example.invalid/image.png"])
    for alias in ("s3://", "s3:/", "/", "//", " s3://"):
        with pytest.raises(PermissionError):
            validate([f"{alias}bucket/attachments/user-b/file.txt"])


@pytest.mark.parametrize(("change", "status"), [
    ("gone", 404), ("other_tenant", 404), ("revision", 409), ("type", 409),
])
@pytest.mark.parametrize("aliased", [False, True])
def test_media_analysis_refuses_invalid_model_before_adapter_creation(mocker, change, status, aliased):
    from tools.snapshot import analysis
    from runtime.agentos.prepared import analysis as prepared_analysis

    record = model_record(model_id=9, model_type="vlm")
    defaults = mocker.patch.object(analysis, "get_bound_model", return_value=record)
    tool = ToolConfig(name="tenant_image" if aliased else "analyze_image", class_name="AnalyzeImageTool", source="local", params={})
    assert analysis.prepare_analysis_tool(tool, "tenant-a")
    defaults.assert_called_once_with("tenant-a", "vlm")
    reference = agent_snapshot.export_analysis_binding(tool)
    result = {
        "gone": None, "other_tenant": record | {"tenant_id": "tenant-b"},
        "revision": record | {"update_time": "changed"}, "type": record | {"model_type": "llm"},
    }[change]
    mocker.patch.object(prepared_analysis, "get_model_by_model_id", return_value=result)
    create_adapter = mocker.patch.object(prepared_analysis, "get_adapter_from_config")
    with pytest.raises(HTTPException) as error:
        prepared_analysis.materialize_analysis_tools([reference], ServicePrincipal("user-a", "tenant-a"))
    assert error.value.status_code == status
    create_adapter.assert_not_called()


def test_media_analysis_keeps_missing_default_model(mocker):
    from tools.snapshot import analysis
    from runtime.agentos.prepared import analysis as prepared_analysis

    mocker.patch.object(analysis, "get_bound_model", return_value={})
    tool = ToolConfig(name="analyze_video", class_name="AnalyzeVideoTool", source="local", params={})
    assert analysis.prepare_analysis_tool(tool, "tenant-a")
    reference = agent_snapshot.export_analysis_binding(tool)
    lookup = mocker.patch.object(prepared_analysis, "get_model_by_model_id")
    rebound = prepared_analysis.materialize_analysis_tools([reference], ServicePrincipal("user-a", "tenant-a"))[tool.name]
    assert rebound.metadata["vlm_model"] is None
    lookup.assert_not_called()


@pytest.mark.parametrize("tool_id", ["sdk_analysis:", "sdk_analysis:analyze_image/", "sdk_analysis:unknown/image"])
def test_malformed_analysis_alias_is_rejected_before_adapter_creation(mocker, tool_id):
    from runtime.agentos.prepared import analysis as prepared_analysis

    adapter = mocker.patch.object(prepared_analysis, "get_adapter_from_config")
    with pytest.raises(ValueError):
        prepared_analysis.materialize_analysis_tools(
            [ToolBinding(tool_id=tool_id, version="1")], ServicePrincipal("user-a", "tenant-a"),
        )
    adapter.assert_not_called()
