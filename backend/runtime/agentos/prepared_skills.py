# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Verify evaluation skill bindings and stage the verified files for SDK tools."""

from hmac import compare_digest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from uuid import uuid4

from fastapi import HTTPException

from contracts.agentos import EvaluationSkillTool, FileToolDescription, WorkbenchDebugSkillLookup, WorkbenchSkillLookup
from contracts.errors.exceptions import ValidationError
from infrastructure.agent_preparation_tools import read_runtime_tool_records
from infrastructure.rdb.skill_execution_records import read_bound_skills
from infrastructure.rdb.workbench_skill_records import read_workbench_skill_rows
from infrastructure.rdb.resource_versions import pinned_files
from infrastructure.skill_execution import (
    capture_skill_files, model_readable_skill_files, skill_execution_revision, skill_path_segment, validate_skill_context,
)
from nexent.core.agents.contracts.config import ToolConfig
from runtime.agentos.prepared_workbench import fetch_workbench_skill_mounts

_stage_lock = Lock()
_stage_directory: TemporaryDirectory | None = None


def skill_stage_path(workspace_path: str, *, create: bool = False) -> Path | None:
    """Keep verified skill files outside the workspace copied or mounted into sandboxes."""
    global _stage_directory
    with _stage_lock:
        if _stage_directory is None:
            if not create:
                return None
            _stage_directory = TemporaryDirectory(prefix="nexent-evaluation-skills-")
        run_path = Path(workspace_path)
        stage_directory = Path(_stage_directory.name).resolve()
        if stage_directory.is_relative_to(run_path.parent.parent.resolve()):
            if create:
                raise ValueError("Skill staging must be outside the run workspace root")
            return None
        return stage_directory / run_path.name


def materialize_skill_tools(
    resource, actor, workspace_path: str, *, publish_artifacts: bool = False,
    public_reference=None, workbench_version: int | None = None,
    debug_run_id: str | None = None, evaluation_probe=None,
) -> tuple[dict[str, ToolConfig], list[dict]]:
    bindings = [binding for binding in resource.tools if binding.tool_id in set(EvaluationSkillTool)]
    context_items = resource.evaluation_options.context_items if resource.evaluation_options is not None else None
    workbench_refs = resource.workbench_skill_refs
    persisted_scope = public_reference is not None and workbench_version is not None
    if workbench_refs and (resource.skill_refs or not (persisted_scope or debug_run_id) or resource.origin != "SYSTEM"):
        raise ValueError("Workbench Skills require the admitted Workbench root")
    refs = workbench_refs or resource.skill_refs
    draft = evaluation_probe.scope.new_skill if evaluation_probe else None
    if not refs and not bindings and not draft:
        validate_skill_context(context_items, [])
        return {}, []
    ids = {ref.skill_id for ref in workbench_refs} if workbench_refs else {ref.instance_id for ref in refs}
    if (not refs and not draft) or len(ids) != len(refs):
        raise ValueError("Inconsistent evaluation skill references")
    if refs and {binding.tool_id for binding in bindings} != set(EvaluationSkillTool):
        raise ValueError("Inconsistent evaluation skill bindings")
    if refs and len(bindings) != len(EvaluationSkillTool):
        raise ValueError("Duplicate evaluation skill tool")

    tenant = actor.tenant_id
    if workbench_refs:
        try:
            root = {"agent_id": resource.agent_id, "agent_version": resource.version_no}
            if debug_run_id is not None:
                lookup = WorkbenchDebugSkillLookup(run_id=debug_run_id, **root)
            else:
                lookup = WorkbenchSkillLookup(
                    **public_reference.model_dump(), **root, workbench_version=workbench_version,
                )
            mounts = fetch_workbench_skill_mounts(lookup, actor)
            rows = read_workbench_skill_rows(resource.agent_id, resource.version_no, actor, mounts, ids)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail={"code": "AGENTOS_SKILL_REVISION_MISMATCH"}) from exc
    elif not refs:
        rows = {}
    else:
        rows = {
            row["instance_id"]: row for row in read_bound_skills(resource.agent_id, resource.version_no, tenant)
            if row["instance_id"] in ids
        }
    if rows.keys() != ids:
        raise HTTPException(status_code=404, detail={"code": "AGENTOS_SKILL_NOT_FOUND"})

    if not workbench_refs and any(row.get("uses_shared_tool_config") for row in rows.values()):
        try:
            read_runtime_tool_records(resource.agent_id, tenant, version_no=resource.version_no)
        except ValidationError as exc:
            raise HTTPException(status_code=409, detail={"code": "AGENTOS_SKILL_TOOL_REVISION_MISMATCH"}) from exc

    if len({row["name"] for row in rows.values()}) != len(rows):
        raise ValueError("Duplicate evaluation skill name")
    validate_skill_context(context_items, rows.values())
    stage_root = skill_stage_path(workspace_path, create=True)
    stage = stage_root / uuid4().hex
    configs = {}
    stage.mkdir(parents=True, mode=0o700)
    for ref in refs:
        row = rows[ref.skill_id if workbench_refs else ref.instance_id]
        name = row["name"]
        try:
            revision_row = dict(row)
            owner = revision_row.pop("owner_tenant_id") if workbench_refs else tenant
            files = model_readable_skill_files(
                (pinned_files(owner, row) if row.get("skill_version_id") else capture_skill_files(owner, name)), shared=bool(row.get("shared_tool") or row.get("uses_shared_tool_config")),
            )
            revision = skill_execution_revision(tenant, resource.agent_id, resource.version_no, revision_row, files)
        except (KeyError, OSError, TypeError, ValueError) as exc:
            raise HTTPException(status_code=409, detail={"code": "AGENTOS_SKILL_REVISION_MISMATCH"}) from exc
        if not compare_digest(revision, ref.revision):
            raise HTTPException(status_code=409, detail={"code": "AGENTOS_SKILL_REVISION_MISMATCH"})
        if evaluation_probe is not None:
            effective_row = dict(row, instance_id=row["skill_id"]) if workbench_refs else row
            files = evaluation_probe.stage_skill(effective_row, files)
            name = evaluation_probe.names[name]
        if name in configs:
            raise ValueError("Duplicate evaluation skill name")
        configs[name] = row["config"]
        root = stage / skill_path_segment(tenant) / skill_path_segment(name)
        for relative_path, contents in files.items():
            path = root / relative_path
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            path.write_bytes(contents)

    if draft:
        name = skill_path_segment(draft.name)
        if name in configs:
            raise ValueError("Duplicate evaluation skill name")
        guide = evaluation_probe.install_skill(tenant)
        root = stage / skill_path_segment(tenant) / name
        root.mkdir(parents=True, mode=0o700)
        for relative_path, contents in guide.items():
            path = root / relative_path
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            path.write_bytes(contents)
        configs[name] = {}
        bindings = [binding for binding in resource.tools if binding.tool_id in set(EvaluationSkillTool)]
    metadata = {"agent_id": resource.agent_id, "version_no": resource.version_no, "tenant_id": tenant}
    params = {"local_skills_dir": str(stage), "isolated_skills_root": True, "authorized_skill_names": sorted(configs)}
    names = evaluation_probe.names if evaluation_probe else {}
    skill_name_to_id = {
        names.get(row["name"], row["name"]): row["skill_id"]
        for row in rows.values()
        if row.get("name") and row.get("skill_id") is not None
    }
    if skill_name_to_id:
        params["skill_name_to_id"] = skill_name_to_id
    tools = {}
    for binding in bindings:
        if binding.version != "1" or binding.credential_ref is not None:
            raise ValueError("Unsupported evaluation skill tool binding")
        builtin = EvaluationSkillTool(binding.tool_id)
        builtin_params = dict(params)
        if builtin is EvaluationSkillTool.SCRIPT:
            builtin_params["workspace_path"] = workspace_path
            if publish_artifacts:
                builtin_params["publish_file_artifacts"] = True
        if builtin is EvaluationSkillTool.CONFIG:
            builtin_params["config_overrides"] = configs
        tools[binding.tool_id] = ToolConfig(
            class_name=builtin.class_name, name=builtin.value, source="builtin", usage="builtin",
            params=builtin_params, metadata=metadata, **FileToolDescription.model_validate(binding.parameters).model_dump(),
        )
    return tools, list(rows.values()) if workbench_refs else []
