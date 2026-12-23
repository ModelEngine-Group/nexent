# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Publish immutable resources and explicitly adopt them on one editable draft."""

from datetime import timezone

from sqlalchemy import func, select

from contracts.constants.constants import CAN_EDIT_ALL_USER_ROLES, PERMISSION_PRIVATE
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AgentNotFoundError
from contracts.access.roles import has_any_role
from infrastructure.rdb.account_access import query_group_ids_by_user_in_tenant
from infrastructure.rdb.agent_snapshot_records import search_agent_info_by_agent_id
from infrastructure.rdb.client import bound_ambient_session, get_db_session
from infrastructure.rdb.mcp_execution_records import ToolInfo, ToolInstance
from infrastructure.rdb.resource_versions import (
    ResourceEvent, ResourceVersion, checked_version, encode_files, file_manifest, fingerprint, tool_signature, unpack,
)
from infrastructure.rdb.skill_execution_records import SkillInfo, SkillInstance
from tools.skill.execution import capture_skill_files
from permission.authorization.workbench_skills import _to_group_id_set
from management.db.agent.version import lock_agent_versions
from management.db.evolution.repository import bound_tools
from management.db.identity.group import query_group_ids_by_user
from management.db.identity.user_tenant import get_user_role_by_tenant
from management.db.skill.repository import get_skill_by_id
from management.services.evolution.context import conflict, fail, require_edit, tool_targets
from management.services.skill.permission import _can_edit_skill, _can_manage_skill_access
from permission.authorization.workbench_skills import can_view_skill
from nexent.skills.skill_loader import SkillLoader

KINDS = {
    "skill": (SkillInstance, SkillInfo, "skill_version_id"),
    "tool": (ToolInstance, ToolInfo, "tool_config_version_id"),
}


def tool_manifest(row, tool):
    manifest = dict(name=tool.get("origin_name") or tool["name"], description="", parameters={},
                    contract=tool_signature(tool))
    for target in tool_targets(row, tool):
        path, value = target["field_path"], target["value"]
        if path == "description":
            manifest["description"] = value
        elif path.startswith("inputs."):
            manifest["parameters"][path.split(".")[1]] = value
    return manifest


def _tool_fields(manifest):
    return {"description": manifest["description"], **{
        f"inputs.{key}.description": value for key, value in manifest["parameters"].items()
    }}


def _with_display(manifest, previous, translations):
    # Only inherit a translation if the exact runtime instruction is unchanged.
    old = _tool_fields(previous) if previous else {}
    for locale in ("display_zh", "display_en"):
        labels = (previous or {}).get(locale, {})
        display = {}
        for path, raw in _tool_fields(manifest).items():
            label = labels.get(path) if old.get(path) == raw else None
            label = label or translations.get(locale, {}).get(path)
            if label:
                display[path] = label
        if display:
            manifest[locale] = display
    return manifest


def skill_contract(skill):
    return fingerprint([skill.get("config_schemas"), sorted(skill.get("tool_ids") or [])])


def skill_manifest(skill, files, verified=None):
    guide = SkillLoader.parse(files["SKILL.md"].decode("utf-8-sig"))
    if guide["name"] != skill["name"]:
        conflict("skill_identity_changed")
    hashes = file_manifest(files)
    return dict(name=guide["name"], description=guide["description"], files=hashes,
                contract=skill_contract(skill), verified=verified or {})


def safe_files(files):
    """Never distribute the source binding's private configuration."""
    return {path: data for path, data in files.items()
            if path.casefold() not in {"config/config.yaml", "config/config.yml", ".env"}
            and not path.casefold().endswith((".pem", ".key", "/.env"))}


def event(session, version, agent, user, action, previous=None):
    session.add(ResourceEvent(tenant_id=version.tenant_id, agent_id=agent, created_by=user,
                              version_id=version.id, action=action, previous_id=previous))


def eligible(session, version, agent):
    if version.shared or version.agent_id == agent:
        return True
    return _previously_published(session, version, agent)


def _previously_published(session, version, agent):
    model, _, field = KINDS[version.kind]
    return session.scalar(select(model.version_no).where(
        model.tenant_id == version.tenant_id, model.agent_id == agent, model.version_no > 0,
        model.delete_flag == "N", getattr(model, field) == version.id,
    ).limit(1)) is not None


def compatible(kind, manifest, current):
    if manifest["contract"] != current["contract"] or manifest["name"] != current["name"]:
        return "resource_interface_changed"
    if kind == "skill":
        for path in set(manifest["files"]) | set(current["files"]):
            old, new = current["files"].get(path), manifest["files"].get(path)
            if path.startswith("scripts/") and new != old and new and manifest["verified"].get(path) != new:
                return "script_verification_required"
    return None


def definition(kind, rid, tenant):
    if kind == "skill":
        value = get_skill_by_id(rid, tenant)
    else:
        value = bound_tools([rid]).get(rid)
        if value and value.get("source") == "mcp" and value.get("author") != tenant:
            value = None
    if not value:
        conflict("resource_unavailable")
    return value


def new_version(session, row, kind, manifest, files, user, candidate):
    _, info, field = KINDS[kind]
    rid, tenant = row[kind + "_id"], row["tenant_id"]
    # Serialize the counter on the catalog row, including the first release.
    session.execute(select(getattr(info, kind + "_id")).filter_by(**{kind + "_id": rid}).with_for_update()).one()
    scope = dict(tenant_id=tenant, kind=kind, resource_id=rid)
    previous = row.get(field)
    last = session.scalar(select(func.max(ResourceVersion.version_no)).filter_by(**scope))
    version = ResourceVersion(
        **scope, shared=True, version_no=(last or 0) + 1, parent_id=previous, agent_id=row["agent_id"],
        binding_id=row[kind + "_instance_id"], created_by=user, candidate_id=candidate,
        digest=fingerprint(manifest), manifest=manifest, files=encode_files(files) if files else None,
    )
    session.add(version)
    session.flush()
    event(session, version, row["agent_id"], user, "release", previous)
    return version


def binding_rows(tools, skills):
    for kind, rows in (("skill", skills), ("tool", tools)):
        for row in sorted(rows, key=lambda r: r.get(kind + "_id") or 0):
            if (row.get("enabled") and not row.get("uses_shared_tool_config")
                    and not row.get("is_skill_dependency_only") and KINDS[kind][2] in row):
                yield kind, row


def check_binding(session, row, kind, source):
    pin = row.get(KINDS[kind][2])
    if not pin:
        return None
    version = checked_version(session, row["tenant_id"], kind, row[kind + "_id"], pin, lock=True)
    if not eligible(session, version, row["agent_id"]):
        conflict("resource_version_unavailable")
    signature = skill_contract(source) if kind == "skill" else tool_signature(source)
    if signature != version.manifest["contract"] or (kind == "skill" and source["name"] != version.manifest["name"]):
        conflict("resource_interface_changed")
    return version


def validate_restore(session, tools, skills):
    for kind, row in binding_rows(tools, skills):
        if row.get(KINDS[kind][2]):
            source = definition(kind, row[kind + "_id"], row["tenant_id"])
            version = check_binding(session, row, kind, source)
            if kind == "skill":
                unpack(version)


def publish_bindings(session, tools, skills, user, *, candidate=None, edits=None):
    """Pin the same resource on draft and published snapshot within the publishing transaction."""
    changes = []
    for kind, row in binding_rows(tools, skills):
        model, _, field = KINDS[kind]
        rid, bid = row[kind + "_id"], row[kind + "_instance_id"]
        source = definition(kind, rid, row["tenant_id"])
        version = check_binding(session, row, kind, source)
        if (kind == "tool" and version and version.agent_id != row["agent_id"]
                and not _previously_published(session, version, row["agent_id"])
                and not _can_read_source(version.agent_id, row["tenant_id"], user,
                                         get_user_role_by_tenant(user_id=user, tenant_id=row["tenant_id"]))):
            conflict("resource_version_unavailable")
        edit = (edits or {}).get((kind, bid))
        files = None
        if kind == "skill":
            files = unpack(version) if version else safe_files(capture_skill_files(row["tenant_id"], source["name"]))
            verified = dict(version.manifest["verified"]) if version else {}
            if edit:
                files = safe_files(edit["files"])
                for path in edit["validated"]:
                    verified[path] = file_manifest(files)[path]
            manifest = skill_manifest(source, files, verified)
        else:
            manifest = tool_manifest(row, source)
            if version:
                # Legacy releases include presets in their signed snapshot. Compare descriptions only.
                previous = {key: value for key, value in version.manifest.items() if key not in {"presets", "display_zh", "display_en"}}
                if not edit or manifest == previous:
                    continue
            _with_display(manifest, version.manifest if version else None, edit if isinstance(edit, dict) else {})
        if not version or fingerprint(manifest) != version.digest:
            previous_no = version.version_no if version else None
            version = new_version(session, row, kind, manifest, files, user, candidate if edit else None)
            if kind == "skill" and not previous_no and version.version_no == 1:
                version.catalog = True
                session.flush()
            changes.append(dict(kind=kind, binding_id=bid, previous_id=row.get(field),
                                name=manifest["name"], previous_no=previous_no,
                                version_id=version.id, version_no=version.version_no, digest=version.digest))
            row[field] = version.id
            binding = session.get(model, {kind + "_instance_id": bid, "version_no": 0})
            if not binding or binding.agent_id != row["agent_id"] or binding.tenant_id != row["tenant_id"]:
                conflict("draft_changed")
            setattr(binding, field, version.id)
            if kind == "tool":
                row["description_override"] = binding.description_override = manifest["description"] or None
                row["parameter_description_overrides"] = binding.parameter_description_overrides = manifest["parameters"]
    return changes


def _visible(manifest, files, show_body):
    if files is None:
        return {k: manifest[k] for k in ("description", "parameters")}
    values = dict(description=manifest["description"])
    if show_body:
        values["body"] = SkillLoader.parse(files["SKILL.md"].decode("utf-8-sig"))["content"]
    values["files"] = {k: v[:12] for k, v in manifest["files"].items() if k != "SKILL.md" or not show_body}
    return values


def _tool_text(manifest):
    return dict(_visible(manifest, None, False), display_zh=manifest.get("display_zh", {}),
                display_en=manifest.get("display_en", {}))


def _can_read_source(source_id, tenant, user, role):
    """An installed tool must not expose descriptions from an unrelated private agent."""
    try:
        source = search_agent_info_by_agent_id(source_id, tenant)
    except AgentNotFoundError:
        return False
    return source.get("tenant_id") == tenant and (
        has_any_role(role, CAN_EDIT_ALL_USER_ROLES)
        or str(source.get("created_by")) == str(user)
        or (source.get("ingroup_permission") != PERMISSION_PRIVATE
            and bool(_to_group_id_set(source.get("group_ids")).intersection(
                query_group_ids_by_user_in_tenant(user, tenant)
            )))
    )


def _review(session, agent, tenant, user, kind, binding, live, request, role, groups, allowed_sources=None):
    from infrastructure.rdb.orm import as_dict

    model, _, field = KINDS[kind]
    row = as_dict(binding)
    rid, bid = row[kind + "_id"], row[kind + "_instance_id"]
    source = definition(kind, rid, tenant)
    manager = has_any_role(role, CAN_EDIT_ALL_USER_ROLES)
    show_body = False
    if kind == "skill":
        if not can_view_skill(skill=source, user_id=user, user_role=role, user_group_ids=groups):
            return None
        manager = _can_manage_skill_access(source, user)
        show_body = _can_edit_skill(source, user)
    scope = dict(tenant_id=tenant, kind=kind, resource_id=rid, delete_flag="N")
    versions = session.scalars(select(ResourceVersion).filter_by(**scope).order_by(
        ResourceVersion.version_no.desc())).all()
    used = set(session.scalars(select(getattr(model, field)).where(
        model.tenant_id == tenant, model.agent_id == agent, model.version_no > 0, model.delete_flag == "N",
        getattr(model, kind + "_id") == rid,
    )))
    if allowed_sources is None:
        allowed_sources = {}
    visible = []
    for version in versions:
        if version.agent_id == agent or version.id in used:
            visible.append(version)
        elif version.shared:
            if kind == "tool":
                if version.agent_id not in allowed_sources:
                    allowed_sources[version.agent_id] = _can_read_source(version.agent_id, tenant, user, role)
                if not allowed_sources[version.agent_id]:
                    continue
            visible.append(version)
    numbers = {v.id: v.version_no for v in visible}
    references = {}
    if manager and numbers:
        pin = getattr(model, field)
        references = dict(session.execute(select(pin, func.count(func.distinct(model.agent_id))).where(
            model.tenant_id == tenant, model.delete_flag == "N", pin.in_(numbers),
        ).group_by(pin)).all())
    online = session.get(model, {kind + "_instance_id": bid, "version_no": live}) if live else None
    online_pin = getattr(online, field) if online and online.agent_id == agent and online.tenant_id == tenant else None
    revision = fingerprint([row, live, online_pin, [(v.id, v.shared, v.disabled) for v in visible]])
    summary = dict(kind=kind, resource_id=rid, binding_id=bid, name=source.get("origin_name") or source["name"],
                   draft_id=row[field], live_id=online_pin, revision=revision, versions=[
                       dict(id=v.id, number=v.version_no, parent=numbers.get(v.parent_id),
                            references=references.get(v.id, 0) if manager and v.agent_id == agent else None,
                            shared=v.shared, disabled=v.disabled, own=v.agent_id == agent,
                            managed=manager and v.agent_id == agent, created=v.create_time.replace(tzinfo=timezone.utc).isoformat(),
                            manual=v.agent_id is None and v.candidate_id is None, evolved=v.candidate_id is not None) for v in visible
                   ])
    if not request:
        if kind == "tool":
            pin = next((v for v in visible if v.id == row[field]), None)
            if not row[field] or (pin and not pin.disabled and fingerprint(pin.manifest) == pin.digest):
                current = pin.manifest if pin else tool_manifest(row, source)
                summary["tool_text"] = _tool_text(current)
        return summary
    if request.revision != revision:
        conflict("draft_changed")
    target = next((v for v in visible if v.id == request.version_id), None)
    if not target:
        fail("resource_version_unavailable", ErrorCode.COMMON_RESOURCE_NOT_FOUND)
    session.refresh(target, with_for_update=True)
    if request.action in {"disable", "enable"}:
        if not manager or target.agent_id != agent:
            fail("resource_manager_required", ErrorCode.COMMON_FORBIDDEN)
        target.disabled = request.action == "disable"
        target.updated_by = user
        event(session, target, agent, user, request.action)
        return {"saved": True}
    if not eligible(session, target, agent):
        conflict("resource_version_unavailable")
    target = checked_version(session, tenant, kind, rid, target.id, lock=True)
    current_files = target_files = None
    if kind == "skill":
        existing = session.get(ResourceVersion, row[field]) if row[field] else None
        if existing and (existing.tenant_id, existing.kind, existing.resource_id) != (tenant, kind, rid):
            conflict("resource_version_unavailable")
        current_files = unpack(existing) if existing else safe_files(capture_skill_files(tenant, source["name"]))
        current = skill_manifest(source, current_files)
        target_files = unpack(target)
    else:
        current = tool_manifest(row, source)
    issue = compatible(kind, target.manifest, current)
    token = fingerprint([revision, current, target.id, target.digest, target.shared])
    if request.action == "preview":
        return dict(before=_visible(current, current_files, show_body),
                    after=_visible(target.manifest, target_files, show_body),
                    overrides={}, issue=issue, token=token,
                    **({"tool_text": _tool_text(target.manifest)} if kind == "tool" else {}))
    if request.action != "apply":
        fail("invalid_resource_action")
    if issue or request.token != token:
        conflict(issue or "draft_changed")
    if kind == "tool":
        binding.description_override = target.manifest["description"] or None
        binding.parameter_description_overrides = target.manifest["parameters"]
    setattr(binding, field, target.id)
    binding.updated_by = user
    event(session, target, agent, user, "apply", row[field])
    return {"saved": True}


def resource_versions(agent, tenant, user, request=None):
    """Operate on existing bindings only. A preview never mutates the draft."""
    draft_info = require_edit(agent, tenant, user)
    if draft_info.get("origin") == "SYSTEM":
        fail("agent_edit_required", ErrorCode.COMMON_FORBIDDEN)
    role = get_user_role_by_tenant(user_id=user, tenant_id=tenant)
    groups = set(query_group_ids_by_user(user) or [])
    result = []
    allowed_sources = {}
    with get_db_session() as session, bound_ambient_session(session):
        draft = lock_agent_versions(session, agent, tenant, 0)
        if not draft:
            conflict("draft_changed")
        for kind, (model, _, _) in KINDS.items():
            if request and kind != request.kind:
                continue
            query = select(model).filter_by(agent_id=agent, tenant_id=tenant, enabled=True, version_no=0, delete_flag="N")
            if request:
                query = query.filter_by(**{kind + "_instance_id": request.binding_id}).with_for_update()
            for binding in session.scalars(query):
                if (getattr(binding, "uses_shared_tool_config", False)
                        or getattr(binding, "is_skill_dependency_only", False)):
                    continue
                item = _review(session, agent, tenant, user, kind, binding, draft[0].current_version_no,
                               request, role, groups, allowed_sources)
                if item and request:
                    return item
                if item:
                    result.append(item)
    if request:
        fail("resource_version_unavailable", ErrorCode.COMMON_RESOURCE_NOT_FOUND)
    return {"items": result}
