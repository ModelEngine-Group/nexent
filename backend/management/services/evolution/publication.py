# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Apply the approved complete candidate using the existing Agent and Workbench writers."""

from collections import defaultdict
from datetime import datetime, timezone
import logging
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError

from contracts.constants.constants import PERMISSION_PRIVATE
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException, WorkbenchConfigVersionConflict
from infrastructure.rdb.resource_versions import pinned_files
from tools.skill.execution import capture_skill_files, derived_skill_name, overlay_skill, skill_path_segment
from management.db.agent.version import (
    draft_bindings, query_current_version_no, require_unmodified_draft, search_version_by_version_no,
)
from management.db.conversation.repository import get_conversation
from management.db.evaluation.runs import get_agent_evaluation
from management.services.evolution.preflight import digest
from management.db.evolution.repository import bound_tools, published_source
from management.db.models import SkillInstance, ToolInstance
from management.db.skill.repository import get_skill_by_id
from management.services.evolution import material
from management.services.evolution.access import authorized
from management.services.evolution.context import conflict, fail, require_edit, tool_targets
from management.services.evolution.decisions import validate_value
from management.services.skill.permission import _can_edit_skill
from nexent.skills.skill_loader import SkillLoader

logger = logging.getLogger(__name__)


def enrich_version(detail, agent_id, version_no, user, tenant):
    """Attach displayable binding fields and the actual release link, if authorized."""
    from infrastructure.rdb.client import get_db_session
    from infrastructure.rdb.resource_versions import checked_version

    for kind, field in (("skill", "skill_version_id"), ("tool", "tool_config_version_id")):
        for binding in detail.get(kind + "s", []):
            if binding.get(field):
                with get_db_session() as session:
                    version = checked_version(session, tenant, kind, binding[kind + "_id"], binding[field])
                    binding["resource_version_no"] = version.version_no
    tools = detail.get("tools", [])
    definitions = bound_tools([row["tool_id"] for row in tools])
    for row in tools:
        definition = definitions.get(row["tool_id"])
        if definition is None:
            continue
        row.update(name=definition.get("origin_name") or definition["name"],
                   parameter_descriptions={}, visible_params={})
        for target in tool_targets(row, definition):
            field = target["field_path"]
            if target["component"] == "tool_description":
                row["description"] = target["value"]
            elif target["component"] == "tool_parameter_description":
                row["parameter_descriptions"][field.split(".")[1]] = target["value"]
            else:
                row["visible_params"][field.removeprefix("params.")] = target["value"]
    for row in detail.get("skills", []):
        skill = get_skill_by_id(row["skill_id"], tenant)
        if skill:
            if row.get("skill_version_id"):
                guide = SkillLoader.parse(pinned_files(tenant, row)["SKILL.md"].decode("utf-8-sig"))
                skill = dict(skill, description=guide["description"], content=guide["content"])
            row.update(name=skill["name"], description=skill["description"])
            if _can_edit_skill(skill, user):
                row["content"] = skill["content"]

    source = published_source(tenant, agent_id, version_no)
    if source:
        try:
            authorized(source, user)
        except AppException as exc:
            if exc.error_code != ErrorCode.COMMON_RESOURCE_NOT_FOUND:
                raise
            return
        detail["evolution_source"] = dict(task_id=source.task_id, candidate_id=source.candidate_id)


def _workbench(task, target, user, tenant):
    row = get_conversation(target["conversation_id"], user, tenant)
    if not row or task.conversation_id != target["conversation_id"]:
        fail("workbench_edit_required", ErrorCode.COMMON_FORBIDDEN)
    if not row["workbench_config"] or row["workbench_config_version"] != target["expected_version"]:
        conflict("workbench_changed")
    return row["workbench_config"]


def check_destination(task, target: dict, user, tenant):
    if target["kind"] == "workbench_mount":
        _workbench(task, target, user, tenant)
        return

    agent_id, base = target["agent_id"], target["base_version"]
    require_edit(agent_id, tenant, user)
    version = search_version_by_version_no(agent_id, tenant, base)
    if (not version or version["status"] == "DISABLED"
            or query_current_version_no(agent_id, tenant) != base):
        conflict("agent_version_changed")


def checked_report(task, candidate, tenant):
    validation = candidate.validation
    report_id = (validation.get("full") or validation["joint"])["report_evaluation_id"]
    try:
        private = {"private_task_id": task.task_id} if (getattr(task, "snapshot", None) or {}).get("private_set") else {}
        report = get_agent_evaluation(report_id, tenant, **private)
    except AppException as exc:
        if exc.error_code == ErrorCode.COMMON_RESOURCE_NOT_FOUND:
            conflict("validation_changed")
        raise
    identity = ((report or {}).get("evaluator_config") or {}).get("evolution") or {}
    expected = dict(task_id=task.task_id, attempt_id=candidate.attempt_id,
                    candidate_id=candidate.candidate_id, phase="FULL_EVAL")
    if not report or report["status"] != "COMPLETED" or any(identity.get(k) != v for k, v in expected.items()):
        conflict("validation_changed")
    return report_id


async def _check_environment(task, candidate, user, tenant):
    if task.kind == "online":
        from management.services.evolution.online_validation import prepare_validation

        v = candidate.validation
        request = {key: v[key] for key in ("evaluation_set_id", "primary_evaluator_id", "required_evaluator_ids")}
        request.update(target=candidate.approved_target, content_digest=candidate.content_digest)
        if v.get("case_groups"):
            if not v.get("auto_grouped"):
                request["case_groups"] = v["case_groups"]
        else:
            request["target_case_ids"] = v["target_ids"]
        fresh = await prepare_validation(task, candidate, request, user, tenant)
        if fresh["request_digest"] != v["environment_digest"]:
            conflict("environment_changed")
        return

    from management.services.evolution.execution import freeze_execution

    snapshot = task.snapshot
    cases = material.read(tenant, snapshot["dataset_ref"])["cases"]
    try:
        current = await freeze_execution(
            agent_id=task.agent_id, agent_version_no=task.base_version, cases=cases,
            user_id=user, tenant_id=tenant, target=candidate.approved_target,
        )
    except ValueError:
        conflict("environment_changed")
    if any(snapshot[key] != current[key] for key in ("asset_digest", "core", "runtime_build")):
        conflict("environment_changed")


def apply_tool(row, definition, changes):
    """Use exactly the same available fields, values and limits as preflight."""
    binding = dict(tool_instance_id=row.tool_instance_id, description_override=row.description_override,
                   parameter_description_overrides=row.parameter_description_overrides, params=row.params)
    targets = {(t["component"], t["field_path"]): t for t in tool_targets(binding, definition)}
    for change in changes:
        component, path = change["component"], change["field_path"]
        target = targets.get((component, path))
        if (not target or change["tool_id"] != row.tool_id or change["binding_id"] != row.tool_instance_id
                or target["value"] != change["before"]):
            conflict("tool_binding_changed")
        after = validate_value(target, change["after"])
        if component == "tool_description":
            row.description_override = after
        elif component == "tool_parameter_description":
            key = path.split(".")[1]
            row.parameter_description_overrides = {**(row.parameter_description_overrides or {}), key: after}
        else:
            row.params = {**row.params, path.removeprefix("params."): after}


def skill_copy(changes, candidate_id, user, tenant, binding=None):
    """Derive one resource per binding, preserving the other field and its bundled files."""
    first = changes[0]
    if first["component"] == "new_skill":
        from contracts.evolution_skill import SkillDraft

        draft = SkillDraft.model_validate(first["after"])
        return draft.model_dump(exclude_none=True, exclude={"files"}), {
            path: code.encode() for path, code in (draft.files or {}).items()
        }
    source = get_skill_by_id(first["skill_id"], tenant)
    if not source or not _can_edit_skill(source, user):
        fail("skill_edit_required", ErrorCode.COMMON_FORBIDDEN)
    name = source["name"]
    files = (pinned_files(tenant, vars(binding)) if binding is not None and binding.skill_version_id
             else capture_skill_files(tenant, name))
    original = files
    text = files["SKILL.md"].decode("utf-8-sig")
    fields = SkillLoader.parse(text)
    _, content = SkillLoader._split_frontmatter(text)
    data = {k: source[k] for k in ("config_schemas", "config_values", "tool_ids", "tags") if k in source}
    data.update(name=derived_skill_name(name, candidate_id, first["binding_id"]),
                description=fields["description"], content=content.strip())
    from hashlib import sha256

    source_digest = digest({k: sha256(v).hexdigest() for k, v in files.items()})
    files = files.copy()
    for change in changes:
        if change["component"] == "skill_script":
            path = change["field_path"]
            if (change["skill_id"] != source["skill_id"] or change["name"] != name or fields["name"] != name
                    or change["asset_digest"] != source_digest or files.get(path) != change["before"].encode()):
                conflict("skill_binding_changed")
            files[path] = validate_value(change, change["after"]).encode()
            continue
        key = "description" if change["component"] == "skill_description" else "content"
        if (change["skill_id"] != source["skill_id"] or change["name"] != name or fields["name"] != name
                or data[key] != change["before"]):
            conflict("skill_binding_changed")
        data[key] = validate_value(change, change["after"])
    if binding is not None:
        rendered = overlay_skill(dict(instance_id=first["binding_id"], skill_id=source["skill_id"], name=name),
                                 original, changes)
        return {"files": rendered, "validated": [c["field_path"] for c in changes if c["component"] == "skill_script"]}
    return data, {k: v for k, v in files.items() if k != "SKILL.md"}


def _create_skill(data, files, user, tenant, *, catalog_candidate=None):
    from management.services.skill.service import SkillService

    skill_path_segment(data["name"])
    service = SkillService(tenant_id=tenant)
    saved = service.create_skill(data, tenant_id=tenant, user_id=user, defer_version=True)
    if files:
        root = Path(service.skill_manager.resolve_skill_dir(data["name"], tenant_id=tenant))
        for relative, content in files.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
    if catalog_candidate is not None:
        from infrastructure.rdb.client import get_db_session
        from management.services.skill.versions import record_catalog

        with get_db_session() as session:
            skill = get_skill_by_id(saved["skill_id"], tenant)
            record_catalog(session, skill, capture_skill_files(tenant, skill["name"]), user,
                           candidate=catalog_candidate)
    return saved["skill_id"]


def replace_mount(config, source_id, new_id):
    mounts = list(config["skill_mounts"])
    if source_id is None:
        mounts.append({"skill_id": new_id, "config_values": {}})
    else:
        index = next((i for i, item in enumerate(mounts) if item["skill_id"] == source_id), None)
        if index is None:
            conflict("skill_binding_changed")
        mounts[index] = {**mounts[index], "skill_id": new_id}
    return {**config, "skill_mounts": mounts}


def _bind_agent(session, draft, changes, bindings, created, note, user, tenant, candidate=None, edits=None):
    from management.services.agent.versions import publish_version_impl

    edits = dict(edits or {})
    by_tool = defaultdict(list)
    for change in changes:
        if change["component"] == "prompt":
            if draft.prompt != change["before"]:
                conflict("draft_changed")
            draft.prompt = change["after"]
        elif change["component"].startswith("tool_"):
            by_tool[change["binding_id"]].append(change)
    if by_tool:
        tools = {t.tool_instance_id: t for t in draft_bindings(session, ToolInstance, draft.agent_id, tenant)}
        definitions = bound_tools([row.tool_id for row in tools.values()])
        for binding, tool_edits in by_tool.items():
            tool = tools.get(binding)
            if not tool or tool.tool_id not in definitions:
                conflict("tool_binding_changed")
            apply_tool(tool, definitions[tool.tool_id], tool_edits)
            tool.updated_by = user
            if any(change["component"] != "tool_config" for change in tool_edits):
                edits.setdefault(("tool", binding), True)
    for key, skill_id in created.items():
        if key is None:
            session.add(SkillInstance(agent_id=draft.agent_id, tenant_id=tenant, skill_id=skill_id, user_id=user,
                                      version_no=0, enabled=True, created_by=user, updated_by=user))
        else:
            bindings[key].skill_id, bindings[key].updated_by = skill_id, user
    draft.updated_by = user
    session.flush()
    if None in created:
        binding = next(b for b in draft_bindings(session, SkillInstance, draft.agent_id, tenant)
                       if b.skill_id == created[None])
        files = capture_skill_files(tenant, get_skill_by_id(binding.skill_id, tenant)["name"])
        approved = next(change["after"] for change in changes if change["component"] == "new_skill")
        scripts = {path: code.encode() for path, code in (approved.get("files") or {}).items()
                   if path.startswith("scripts/")}
        if scripts != {path: data for path, data in files.items() if path.startswith("scripts/")}:
            conflict("skill_binding_changed")
        edits[("skill", binding.skill_instance_id)] = dict(files=files, validated=list(scripts))
    try:
        result = publish_version_impl(agent_id=draft.agent_id, tenant_id=tenant, user_id=user,
                                      release_note=note, resource_candidate=candidate, resource_edits=edits)
    except ValueError as exc:
        raise AppException(ErrorCode.AGENT_EVOLUTION_INVALID, details={"reason": "invalid_agent_version"}) from exc
    return {"agent_version_no": result["version_no"], "resource_versions": result.get("resource_versions", [])}


async def publish(session, task, candidate, changes: list[dict], user: str, tenant: str) -> dict:
    """Caller holds the task lock and owns this ambient transaction."""
    target = candidate.approved_target
    report_id = checked_report(task, candidate, tenant)
    await _check_environment(task, candidate, user, tenant)
    workbench = target["kind"] == "workbench_mount"
    by_skill = defaultdict(list)
    for change in changes:
        if change["component"] in {"new_skill", "skill_description", "skill_content", "skill_script"}:
            by_skill[change.get("binding_id")].append(change)

    if workbench:
        config = _workbench(task, target, user, tenant)
        source = changes[0].get("skill_id")
        if source and not any(m["skill_id"] == source for m in config["skill_mounts"]):
            conflict("skill_binding_changed")
    else:
        draft = require_unmodified_draft(session, target["agent_id"], tenant, target["base_version"])
        bindings = {b.skill_instance_id: b for b in draft_bindings(session, SkillInstance, draft.agent_id, tenant)}
        for key, edits in by_skill.items():
            if key is not None and (key not in bindings or bindings[key].skill_id != edits[0]["skill_id"]):
                conflict("skill_binding_changed")

    pinned = {}
    for locale in ("display_zh", "display_en"):
        for key, labels in (getattr(candidate, "validation", None) or {}).get("tool_" + locale, {}).items():
            pinned.setdefault(("tool", int(key)), {})[locale] = labels
    copies = {}
    for key, edits in by_skill.items():
        if workbench or key is None:
            copies[key] = skill_copy(edits, candidate.candidate_id, user, tenant)
        else:
            pinned[("skill", key)] = skill_copy(edits, candidate.candidate_id, user, tenant, bindings[key])
    if not workbench and None in copies:
        # A new catalog entry must not inherit edit access for all creator groups.
        copies[None][0]["ingroup_permission"] = PERMISSION_PRIVATE
    created = {key: _create_skill(data, files, user, tenant,
                                  catalog_candidate=candidate.candidate_id if workbench else None)
               for key, (data, files) in copies.items()}
    release = {"report_evaluation_id": report_id, "components": list(dict.fromkeys(c["component"] for c in changes))}
    if created:
        release.update(skill_id=next(iter(created.values())), skill_ids=list(created.values()))

    # Keep successfully created skills if the existing target writer cannot bind them.
    try:
        with session.begin_nested():
            for key, (data, files) in copies.items():
                if any(d["component"] == "skill_script" or (d["component"] == "new_skill" and files)
                       for d in by_skill[key]):
                    written_files = capture_skill_files(tenant, data["name"])
                    guide = SkillLoader.parse(written_files.pop("SKILL.md").decode("utf-8-sig"))
                    if (files != written_files or guide["name"] != data["name"]
                            or guide["description"] != data["description"] or guide["content"].strip() != data["content"].strip()):
                        conflict("skill_binding_changed")
            if workbench:
                from management.services.conversation.service import update_conversation_workbench_config_service

                result = update_conversation_workbench_config_service(
                    target["conversation_id"], replace_mount(config, source, release["skill_id"]),
                    target["expected_version"], user,
                )
                written = {"workbench_version": result["workbench_config_version"]}
            else:
                written = _bind_agent(session, draft, changes, bindings, created, candidate.release_note, user, tenant,
                                      candidate.candidate_id, pinned)
    except (AppException, WorkbenchConfigVersionConflict, SQLAlchemyError, ValueError, OSError) as exc:
        if not created:
            raise
        logger.warning("Evolution candidate %s failed to bind (%s)", candidate.candidate_id, type(exc).__name__)
        return dict(release, reason=(getattr(exc, "details", None) or {}).get("reason") or type(exc).__name__)
    return dict(release, **written, published_by=user, published_at=datetime.now(timezone.utc).isoformat())
