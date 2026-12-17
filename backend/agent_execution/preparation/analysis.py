# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Compile analysis tool model selections without constructing adapters."""

from agentos.protocol import AnalysisToolBinding, EvaluationAnalysisTool, FileToolDescription, RevisionedModelBinding
from contracts.errors.exceptions import RunModelControlsError
from agent_execution.preparation.model_config import model_record_revision
from infrastructure.rdb.model_bindings import get_bound_model
from infrastructure.rdb.execution_models import get_model_by_model_id
from nexent.core.agents.contracts.config import ToolConfig


def prepare_analysis_tool(tool: ToolConfig, tenant_id: str) -> bool:
    kind = EvaluationAnalysisTool.for_class_name(tool.class_name)
    params = tool.params or {}
    if kind is None or tool.source != "local" or set(params) - {"selected_model_id"}:
        return False
    selected = params.get("selected_model_id")
    if selected is not None and type(selected) not in {int, str}:
        return False
    if selected:
        record = get_model_by_model_id(int(selected), tenant_id)
        if not record:
            raise RunModelControlsError("analysis_model_not_available")
        if record.get("model_type") != kind.slot:
            type_label = "an LLM" if kind.slot == "llm" else f"a {kind.slot}"
            raise ValueError(f"Selected model {selected} is not {type_label} model")
    else:
        record = get_bound_model(tenant_id, kind.slot)
    if record and (record.get("model_type") != kind.slot or not record.get("model_id")):
        return False
    model = RevisionedModelBinding(
        model_id=record["model_id"], revision=model_record_revision(record),
    ) if record else None
    tool.metadata = {"prepared_analysis": AnalysisToolBinding(
        description=FileToolDescription(**{
            name: getattr(tool, name) for name in FileToolDescription.model_fields
        }),
        selected_model_id=int(selected) if selected else None,
        model=model,
        usage=tool.usage,
    ).model_dump(mode="json")}
    return True
