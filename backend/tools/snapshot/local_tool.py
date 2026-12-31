# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Export enabled SDK tool references from an authorized Agent configuration."""

import logging

from agentos.protocol import (
    LocalSearchOverrides, RevisionedModelBinding, ScopedSharedAidpBinding, ScopedSharedAidpOptions,
    SkillDerivedLocalToolBinding,
    StoredLocalToolBinding, ToolBinding,
)
from contracts.model.selection import model_record_revision
from tools.local.catalog import apply_local_tool_descriptions, get_local_tools_description_zh
from tools.local.execution import (
    LOCAL_PARAMETER_OVERRIDES_METADATA, LOCAL_SEARCH_TUNING_METADATA, apply_local_parameter_overrides,
    apply_local_search_overrides, apply_local_tool_description_fallback, build_local_tool, local_tool_binding_id,
    local_tool_rerank_name, local_tool_revision,
)
from tools.local.overrides import seal_tool_overrides
from infrastructure.rdb.local_tool_records import read_shared_aidp_catalog_tool, read_workbench_scoped_aidp_tool
from infrastructure.rdb.model_bindings import get_bound_model
from infrastructure.rdb.execution_models import get_model_records
from tools.local.aidp import SCOPED_SHARED_AIDP_CATALOG_ID, scoped_shared_aidp_revision
from nexent.core.agents.contracts.config import ToolConfig


logger = logging.getLogger(__name__)


def _rerank_bindings(tenant_id: str, model_name: str):
    try:
        records = get_model_records({"model_type": "rerank"}, tenant_id)
        selected = next((
            record for record in records
            if "/".join(filter(None, (record.get("model_repo"), record["model_name"]))) == model_name
        ), None)
    except Exception:
        logger.warning("Unable to resolve named rerank model for evaluation", exc_info=True)
        selected = None
    default = get_bound_model(tenant_id, "rerank")
    if default and default.get("model_type") != "rerank":
        default = None
    return tuple(
        RevisionedModelBinding(model_id=row["model_id"], revision=model_record_revision(row)) if row else None
        for row in (selected, default)
    )


def export_scoped_shared_aidp(
    tool: ToolConfig, agent_id: int, version_no: int, tenant_id: str, language: str,
    *, allow_workbench_default_aidp: bool = False,
) -> ToolBinding:
    catalog_id = tool.metadata[SCOPED_SHARED_AIDP_CATALOG_ID]
    row = None
    if type(catalog_id) is int and catalog_id > 0:
        row = read_shared_aidp_catalog_tool(catalog_id, tenant_id)
        if row is None and allow_workbench_default_aidp:
            row = read_workbench_scoped_aidp_tool(catalog_id, agent_id, version_no)
    if row is None:
        raise ValueError("Scoped shared AIDP requires an available tenant catalog tool")
    params = dict(tool.params)
    # Some catalogs record the variadic constructor argument as an empty default.
    if params.get("kwargs") is None:
        params.pop("kwargs", None)
    options = ScopedSharedAidpOptions.model_validate(params)
    base = apply_local_tool_description_fallback(build_local_tool(row, language, None, row["inputs"]), row)
    expected = base.model_copy(update={"params": options.model_dump(), "metadata": tool.metadata})
    actual = tool.model_copy(update={"params": params})
    if expected != actual:
        sdk_info = get_local_tools_description_zh().get(row["name"])
        if sdk_info is not None:
            localized = {"inputs": row["inputs"]}
            apply_local_tool_descriptions(localized, sdk_info)
            expected = expected.model_copy(update=localized)
        if expected != actual:
            raise ValueError("Scoped shared AIDP differs from its catalog tool")
    binding = ScopedSharedAidpBinding(
        catalog_tool_id=catalog_id, revision=scoped_shared_aidp_revision(tenant_id, agent_id, version_no, row),
        options=options,
    )
    return ToolBinding(tool_id=tool.name, version="3", parameters=binding.model_dump(mode="json"))


def export_local_tool(
    tool: ToolConfig, candidates: list[dict], agent_id: int, version_no: int, tenant_id: str, language: str,
    *, user_id: str | None = None,
) -> ToolBinding:
    matches = [row for row in candidates if row["name"] == tool.name]
    if len(matches) != 1:
        raise ValueError("Local SDK tool does not have one enabled instance")
    row = matches[0]
    persisted = build_local_tool(row, language, row.get("description_zh"), tool.inputs)
    metadata = tool.metadata or {}
    raw_overrides = metadata.get(LOCAL_SEARCH_TUNING_METADATA)
    parameters = metadata.get(LOCAL_PARAMETER_OVERRIDES_METADATA)
    overrides = None
    if raw_overrides:
        try:
            overrides = LocalSearchOverrides.model_validate(raw_overrides)
            effective = apply_local_search_overrides(persisted, overrides)
        except ValueError:
            if user_id is None:
                raise
            parameters = raw_overrides
            overrides = None
    if parameters is not None:
        if not user_id or not isinstance(parameters, dict):
            raise ValueError("Local tool parameter overrides require an authenticated owner")
        effective = apply_local_parameter_overrides(persisted, parameters)
    elif overrides is None:
        effective = persisted
    expected = apply_local_tool_description_fallback(effective, row)
    if (metadata.keys() - {LOCAL_SEARCH_TUNING_METADATA, LOCAL_PARAMETER_OVERRIDES_METADATA}
            or expected != tool.model_copy(update={"metadata": None})):
        raise ValueError("Local SDK tool differs from its persisted instance")
    rerank_name = local_tool_rerank_name(effective)
    selected, default = _rerank_bindings(tenant_id, rerank_name) if rerank_name else (None, None)
    options = {
        "revision": local_tool_revision(tenant_id, agent_id, version_no, row, persisted),
        "description_zh": persisted.description_zh,
        "inputs": persisted.inputs,
        "reranker": selected,
        "default_reranker": default,
    }
    if overrides is not None:
        options["search_overrides"] = overrides
    if "workbench_skill_ids" in row:
        binding = SkillDerivedLocalToolBinding(tool_id=row["tool_id"], **options)
        version = "4"
    elif "skill_instance_ids" in row:
        binding = SkillDerivedLocalToolBinding(tool_id=row["tool_id"], **options)
        version = "2"
    else:
        binding = StoredLocalToolBinding(instance_id=row["tool_instance_id"], **options)
        version = "1"
    credential_ref = None
    if parameters is not None:
        scope = (tenant_id, user_id, agent_id, version_no, persisted.name, binding.revision)
        credential_ref = seal_tool_overrides(scope, parameters)
    return ToolBinding(
        tool_id=local_tool_binding_id(persisted), version=version, parameters=binding.model_dump(mode="json", exclude_unset=True),
        credential_ref=credential_ref,
    )
