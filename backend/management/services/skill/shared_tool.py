# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Persist the shared configuration of a trusted, single-tool Skill binding."""

import json
from math import isfinite
from urllib.parse import urlsplit

from sqlalchemy import select

from contracts.constants.constants import SYSTEM_MANAGED_TOOL_NAMES
from contracts.errors.exceptions import AgentDraftEditError, ResourceBindingError, ValidationError
from contracts.tool import ToolInstanceInfoRequest
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.orm import as_dict
from management.db.agent.version import lock_agent_versions
from management.db.models import SkillInfo, SkillInstance, SkillToolRelation, ToolInfo, ToolInstance
from management.db.skill.repository import create_or_update_skill_by_skill_info
from management.db.tool.repository import create_or_update_tool_by_tool_info
from management.services.configuration.resource_denylist import require_skill_allowed, require_tool_allowed


def _official_skills(tenant_id):
    return select(SkillInfo).where(
        SkillInfo.tenant_id == tenant_id, SkillInfo.delete_flag == "N",
        SkillInfo.official_package["name"].astext.is_not(None),
    )


def _local_tool(session, tenant_id, tool_id):
    tool = session.scalar(select(ToolInfo).where(
        ToolInfo.tool_id == tool_id, ToolInfo.author == tenant_id,
        ToolInfo.delete_flag == "N", ToolInfo.is_available.is_(True), ToolInfo.source == "local",
    ))
    if tool is None or tool.name in SYSTEM_MANAGED_TOOL_NAMES:
        raise ResourceBindingError("official_skill_dependency_unavailable")
    return as_dict(tool)


def _dependency(session, tenant_id, skill_id):
    ids = list(session.scalars(select(SkillToolRelation.tool_id).where(
        SkillToolRelation.skill_id == skill_id, SkillToolRelation.delete_flag == "N",
    ).limit(2)))
    if len(ids) != 1:
        raise ResourceBindingError("official_skill_dependency_unavailable")
    return _local_tool(session, tenant_id, ids[0])


def _scoped_tool_skills(session, tenant_id, tool_id):
    return _official_skills(tenant_id).join(
        SkillToolRelation, SkillToolRelation.skill_id == SkillInfo.skill_id,
    ).where(SkillToolRelation.tool_id == tool_id, SkillToolRelation.delete_flag == "N")


def _instances(model, tenant_id, agent_id, version_no):
    return select(model).where(
        model.tenant_id == tenant_id, model.agent_id == agent_id,
        model.version_no == version_no, model.delete_flag == "N",
    )


def _single_instance(session, statement):
    records = session.scalars(statement.limit(2)).all()
    if len(records) > 1:
        raise ResourceBindingError("duplicate_resource_binding")
    return records[0] if records else None


def _tool_instance(session, tenant_id, agent_id, tool_id, version_no=0):
    return _single_instance(session, _instances(ToolInstance, tenant_id, agent_id, version_no).where(
        ToolInstance.tool_id == tool_id,
    ))


def _sensitive(name):
    key = "".join(character for character in name.lower() if character.isalnum())
    return any(marker in key for marker in ("apikey", "password", "token", "secret", "authorization", "credential"))


def _specs(tool):
    return {spec["name"]: spec for spec in tool.get("params") or [] if spec.get("name")}


def _empty(value):
    return value is None or value == [] or (isinstance(value, str) and not value.strip())


def _valid_type(kind, value):
    if kind == "integer":
        return type(value) is int
    if kind in ("number", "float"):
        return type(value) in (int, float) and isfinite(value)
    expected = {"string": str, "boolean": bool, "array": list, "object": dict}.get(kind)
    return expected is None or isinstance(value, expected)


def merge_shared_values(tool, previous, changes):
    """Apply submitted fields and validate the resulting constructor options."""
    from management.services.tool.configuration import _apply_param_constraints

    specs = _specs(tool)
    if changes.keys() - specs.keys():
        raise ValidationError("Unknown Tool configuration field")
    result = {name: value for name, value in (previous or {}).items() if name in specs}
    for name, value in changes.items():
        if value is None:
            result.pop(name, None)
        elif not (_sensitive(name) and value == "********"):
            result[name] = value
    for name, spec in specs.items():
        value = result.get(name, spec.get("default"))
        if name == "dataset_ids" and tool["name"] == "dify_search" and not _empty(value):
            try:
                ids = json.loads(value) if isinstance(value, str) else value
                if not isinstance(ids, list) or not ids or not all(isinstance(item, str) and item.strip() for item in ids):
                    raise ValueError
            except ValueError:
                raise ValidationError("dataset_ids must be a non-empty array of IDs") from None
            value = json.dumps(ids)
            if name in result:
                result[name] = value
        if _empty(value):
            if not spec.get("optional", True):
                raise ValidationError(f"Missing required Tool configuration field: {name}")
            continue
        if isinstance(value, str) and spec.get("type") in ("array", "object"):
            try:
                value = json.loads(value)
            except ValueError:
                raise ValidationError(f"Invalid Tool configuration field: {name}") from None
            if name in result:
                result[name] = value
        if not _valid_type(spec.get("type"), value):
            raise ValidationError(f"Invalid Tool configuration field: {name}")
        if spec.get("enum") and value not in spec["enum"]:
            raise ValidationError(f"Invalid Tool configuration field: {name}")
        if spec.get("constraints"):
            _apply_param_constraints(tool["name"], name, spec.get("type") or "", value, spec["constraints"])
    return result


def _public_values(tool, params):
    values, configured = {}, []
    for name, spec in _specs(tool).items():
        value = (params or {}).get(name, spec.get("default"))
        secret_url = False
        if name.endswith("url") and isinstance(value, str):
            try:
                url = urlsplit(value)
                secret_url = bool(url.username or url.password or url.query or url.fragment)
            except ValueError:
                secret_url = True
        if _sensitive(name) or secret_url:
            if not _empty(value):
                configured.append(name)
        elif value is not None:
            values[name] = value
    return values, configured


def _lock(session, agent_id, tenant_id):
    if not lock_agent_versions(session, agent_id, tenant_id, 0):
        raise AgentDraftEditError("agent_not_found")


def _validate_tool_references(tool, params, changes, tenant_id, user_id):
    if tool["name"] == "knowledge_base_search" and "index_names" in changes:
        from infrastructure.agent_knowledge_scope import filter_accessible_local_indices

        indices = params.get("index_names") or []
        if indices and set(indices) - set(filter_accessible_local_indices(indices, user_id, tenant_id)):
            raise ResourceBindingError("knowledge_scope_forbidden")
    if tool["name"] in {"analyze_image", "analyze_text_file"} and (model_id := params.get("selected_model_id")):
        from infrastructure.rdb.model_records import get_model_by_model_id

        model = get_model_by_model_id(model_id, tenant_id) or {}
        expected_type = "vlm" if tool["name"] == "analyze_image" else "llm"
        if model.get("model_type") != expected_type:
            raise ValidationError("Selected model is unavailable for this Tool")


def _save_tool(session, tool, incoming, tenant_id, user_id):
    agent_id, tool_id = incoming.agent_id, incoming.tool_id
    current = _tool_instance(session, tenant_id, agent_id, tool_id)
    params = current.params if current else {}
    if incoming.enabled:
        require_tool_allowed(tenant_id, tool["name"], tool_id, session=session)
        params = merge_shared_values(tool, params, incoming.params)
        _validate_tool_references(tool, params, incoming.params, tenant_id, user_id)
    else:
        bound = session.scalar(_scoped_tool_skills(session, tenant_id, tool_id).join(
            SkillInstance, SkillInstance.skill_id == SkillInfo.skill_id,
        ).where(
            SkillInstance.tenant_id == tenant_id, SkillInstance.agent_id == agent_id,
            SkillInstance.version_no == 0, SkillInstance.delete_flag == "N", SkillInstance.enabled.is_(True),
            SkillInstance.uses_shared_tool_config.is_(True),
        ).limit(1))
        if bound is not None:
            raise ResourceBindingError("official_skill_requires_tool")
    return create_or_update_tool_by_tool_info(
        incoming.model_copy(update={"params": params or {}}), tenant_id, user_id, db_session=session,
    )


def save_scoped_tool(incoming, tenant_id, user_id):
    """Return a shared Tool response, or defer an unrelated Tool to its existing path."""
    with get_db_session() as session:
        if session.scalar(_scoped_tool_skills(session, tenant_id, incoming.tool_id).limit(1)) is None:
            return None
        _lock(session, incoming.agent_id, tenant_id)
        tool = _local_tool(session, tenant_id, incoming.tool_id)
        instance = _save_tool(session, tool, incoming, tenant_id, user_id)
        instance["params"], fields = _public_values(tool, instance.get("params"))
        return {"tool_instance": instance, "config_source": "tool", "configured_fields": fields}


def save_skill_binding(incoming, tenant_id, user_id, *, db_session=None, version_no=0):
    """Commit the Skill binding and its explicit Tool together in the Agent draft."""
    fields = incoming if isinstance(incoming, dict) else incoming.model_dump()
    version_no = fields.get("version_no", version_no)
    if version_no:
        return create_or_update_skill_by_skill_info(incoming, tenant_id, user_id, version_no=version_no)
    with get_db_session(db_session) if db_session is not None else get_db_session() as session:
        if db_session is None:
            _lock(session, fields["agent_id"], tenant_id)
        skill = session.scalar(_official_skills(tenant_id).where(
            SkillInfo.skill_id == fields["skill_id"],
        ).with_for_update())
        if skill is not None:
            current = _single_instance(session, _instances(SkillInstance, tenant_id, fields["agent_id"], version_no).where(
                SkillInstance.skill_id == skill.skill_id,
            ))
            if fields.get("enabled", True):
                require_skill_allowed(tenant_id, skill.skill_name, skill.skill_id, session=session)
                tool = _dependency(session, tenant_id, skill.skill_id)
                request = ToolInstanceInfoRequest(
                    tool_id=tool["tool_id"], agent_id=fields["agent_id"],
                    params=fields.get("config_values") or {}, enabled=True,
                )
                _save_tool(session, tool, request, tenant_id, user_id)
            fields = {**fields, "config_values": None,
                      "uses_shared_tool_config": fields.get("enabled", True)
                      or bool(current and current.uses_shared_tool_config)}
        return create_or_update_skill_by_skill_info(fields, tenant_id, user_id, db_session=session)


def project_skill_config(skill, tenant_id, *, agent_id=None, version_no=0, instance=None):
    if skill.get("config_source") != "tool" or (version_no and not (instance or {}).get("uses_shared_tool_config")):
        return None
    with get_db_session() as session:
        tool = _dependency(session, tenant_id, skill["skill_id"])
        existing = _tool_instance(session, tenant_id, agent_id, tool["tool_id"], version_no) if agent_id is not None else None
        params, fields = _public_values(tool, existing.params if existing else {})
        schemas = [
            {"name": name, "type": {"integer": "number", "float": "number"}.get(spec.get("type"), spec.get("type", "string")),
             "required": not spec.get("optional", True), "sensitive": _sensitive(name) or name in fields,
             "configured": name in fields, "value": params.get(name),
             "description_en": spec.get("description"), "description_zh": spec.get("description_zh")}
            for name, spec in _specs(tool).items()
        ]
        return {"config_source": "tool", "config_schemas": schemas, "config_values": params,
                "configured_fields": fields, "tool_id": tool["tool_id"]}


def project_tool_config(tool_id, tenant_id, params):
    # Shared projection only returns a redacted view of the Tool's effective values.
    with get_db_session() as session:
        if session.scalar(_scoped_tool_skills(session, tenant_id, tool_id).limit(1)) is None:
            return None
        tool = session.get(ToolInfo, tool_id)
        return _public_values(as_dict(tool), params) if tool is not None else ({}, [])


def redact_exported_tools(tenant_id, tools):
    names = {tool.name for tool in tools if tool.source == "local"}
    if not names:
        return
    with get_db_session() as session:
        definitions = session.scalars(_official_skills(tenant_id).join(
            SkillToolRelation, SkillToolRelation.skill_id == SkillInfo.skill_id,
        ).join(ToolInfo, ToolInfo.tool_id == SkillToolRelation.tool_id).with_only_columns(ToolInfo).where(
            ToolInfo.name.in_(names), ToolInfo.author == tenant_id, ToolInfo.source == "local",
        ))
        by_name = {row.name: as_dict(row) for row in definitions}
    for tool in tools:
        if tool.source == "local" and tool.name in by_name:
            tool.params, _ = _public_values(by_name[tool.name], tool.params)
            tool.metadata = {}


def validate_publication(session, tenant_id, agent_id, skills):
    for instance in skills:
        if not instance.get("enabled") or not instance.get("uses_shared_tool_config"):
            continue
        tool = _dependency(session, tenant_id, instance["skill_id"])
        linked = _tool_instance(session, tenant_id, agent_id, tool["tool_id"])
        if linked is None or not linked.enabled:
            raise ResourceBindingError("official_skill_requires_tool")
        require_tool_allowed(tenant_id, tool["name"], tool["tool_id"], session=session)
        merge_shared_values(tool, linked.params, {})


def apply_bulk_shared_bindings(agent_id, tenant_id, user_id, requested_skills, enabled_skill_ids, enabled_tool_ids):
    """Apply the shared subset of an Agent resource save and return the handled IDs."""
    if requested_skills is None and enabled_skill_ids is None and enabled_tool_ids is None:
        return set(), set()
    from contracts.skill import SkillInstanceInfoRequest

    selected = (
        {item.skill_id: item for item in requested_skills}
        if requested_skills is not None
        else {skill_id: None for skill_id in enabled_skill_ids or []}
    )
    replacing_skills = requested_skills is not None or enabled_skill_ids is not None
    with get_db_session() as session:
        _lock(session, agent_id, tenant_id)
        previous = {
            row.skill_id: row for row in session.scalars(
                _instances(SkillInstance, tenant_id, agent_id, 0).where(SkillInstance.uses_shared_tool_config.is_(True)),
            )
        }
        relevant = previous.keys() | selected.keys()
        managed = set(session.scalars(
            _official_skills(tenant_id).with_only_columns(SkillInfo.skill_id).where(SkillInfo.skill_id.in_(relevant)),
        )) if relevant else set()
        required_tools = set()
        for skill_id in sorted(managed):
            item = selected.get(skill_id)
            enabled = (skill_id in selected and (item is None or item.enabled)) if replacing_skills else previous[skill_id].enabled
            if enabled:
                required_tools.add(_dependency(session, tenant_id, skill_id)["tool_id"])
            if replacing_skills:
                save_skill_binding(
                    item or SkillInstanceInfoRequest(agent_id=agent_id, skill_id=skill_id, enabled=enabled),
                    tenant_id, user_id, db_session=session,
                )
        handled_tools = set(required_tools)
        if enabled_tool_ids is not None:
            selected_tools = set(enabled_tool_ids)
            old_tools = set(session.scalars(
                _instances(ToolInstance, tenant_id, agent_id, 0).with_only_columns(ToolInstance.tool_id),
            ))
            candidates = (selected_tools | old_tools) - required_tools
            scoped_ids = set(session.scalars(_official_skills(tenant_id).join(
                SkillToolRelation, SkillToolRelation.skill_id == SkillInfo.skill_id,
            ).with_only_columns(SkillToolRelation.tool_id).where(
                SkillToolRelation.tool_id.in_(candidates), SkillToolRelation.delete_flag == "N",
            ))) if candidates else set()
            for tool_id in sorted(scoped_ids):
                request = ToolInstanceInfoRequest(tool_id=tool_id, agent_id=agent_id, enabled=tool_id in selected_tools, params={})
                _save_tool(session, _local_tool(session, tenant_id, tool_id), request, tenant_id, user_id)
            handled_tools.update(scoped_ids)
        return managed, handled_tools
