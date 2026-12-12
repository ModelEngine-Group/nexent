# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Persist shared configuration for trusted official Skill bindings."""

from sqlalchemy import or_, select

from contracts.constants.constants import SYSTEM_MANAGED_TOOL_NAMES
from contracts.errors.exceptions import AgentDraftEditError, ResourceBindingError, ValidationError
from contracts.tool import ToolInstanceInfoRequest
from infrastructure.official_email_skill import (
    EMAIL_OPERATIONS, email_binding_changes, project_email_configuration, validate_email_tool_parameters,
)
from infrastructure.official_skill_packages import OFFICIAL_EMAIL_PACKAGE
from infrastructure.official_skill_rollout import shared_write_enabled
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.orm import as_dict
from infrastructure.shared_tool_configuration import (
    _public_values, _sensitive, _specs, merge_shared_values as merge_shared_values,
)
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


def _skill_tool_ids(session, skill_id):
    return list(session.scalars(select(SkillToolRelation.tool_id).where(
        SkillToolRelation.skill_id == skill_id, SkillToolRelation.delete_flag == "N",
    ).limit(2)))


def _dependency(session, tenant_id, skill_id):
    ids = _skill_tool_ids(session, skill_id)
    if len(ids) != 1:
        raise ResourceBindingError("official_skill_dependency_unavailable")
    return _local_tool(session, tenant_id, ids[0])


def _email_tools(session, tenant_id, skill_id):
    tools = []
    for tool_id in _skill_tool_ids(session, skill_id):
        try:
            tool = _local_tool(session, tenant_id, tool_id)
            require_tool_allowed(tenant_id, tool["name"], tool_id, session=session)
        except ResourceBindingError:
            continue
        if tool["name"] in EMAIL_OPERATIONS:
            tools.append(tool)
    return [tool for tool in tools if sum(item["name"] == tool["name"] for item in tools) == 1]


def _scoped_tool_skills(session, tenant_id, tool_id):
    return _official_skills(tenant_id).join(
        SkillToolRelation, SkillToolRelation.skill_id == SkillInfo.skill_id,
    ).where(SkillToolRelation.tool_id == tool_id, SkillToolRelation.delete_flag == "N")


def _scoped_tool_ids(session, tenant_id, tool_ids):
    if not tool_ids:
        return set()
    return set(session.scalars(_official_skills(tenant_id).join(
        SkillToolRelation, SkillToolRelation.skill_id == SkillInfo.skill_id,
    ).with_only_columns(SkillToolRelation.tool_id).where(
        SkillToolRelation.tool_id.in_(tool_ids), SkillToolRelation.delete_flag == "N",
    ).distinct()))


def shared_catalog_tool_ids(tenant_id, local_tool_ids):
    if not local_tool_ids:
        return set()
    with get_db_session() as session:
        return _scoped_tool_ids(session, tenant_id, local_tool_ids)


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


def _active_shared_packages(session, tenant_id, agent_id, tool_id):
    return session.scalars(_scoped_tool_skills(session, tenant_id, tool_id).join(
        SkillInstance, SkillInstance.skill_id == SkillInfo.skill_id,
    ).with_only_columns(SkillInfo.official_package["name"].astext).where(
        SkillInstance.tenant_id == tenant_id, SkillInstance.agent_id == agent_id,
        SkillInstance.version_no == 0, SkillInstance.delete_flag == "N", SkillInstance.enabled.is_(True),
        SkillInstance.uses_shared_tool_config.is_(True),
        or_(SkillInstance.selected_tool_ids.is_(None), SkillInstance.selected_tool_ids.contains([tool_id])),
    ).distinct()).all()


def _save_tool(session, tool, incoming, tenant_id, user_id, *, from_skill=False, from_email_skill=False):
    agent_id, tool_id = incoming.agent_id, incoming.tool_id
    current = _tool_instance(session, tenant_id, agent_id, tool_id)
    params = current.params if current else {}
    dependency_only = bool(current and current.is_skill_dependency_only)
    if incoming.enabled:
        require_tool_allowed(tenant_id, tool["name"], tool_id, session=session)
        if incoming.params and any(
            not shared_write_enabled(tenant_id, package)
            for package in _active_shared_packages(session, tenant_id, agent_id, tool_id)
        ):
            raise ResourceBindingError("official_skill_rollout_disabled")
        if tool["name"] in ("dify_search", "idata_search") and params.get("api_key"):
            identity_fields = ("server_url", "user_id") if tool["name"] == "idata_search" else ("server_url",)
            changed = any(key in incoming.params and incoming.params[key] != params.get(key)
                          for key in identity_fields)
            if changed and incoming.params.get("api_key") in (None, "", "********"):
                raise ValidationError("Provide an API key when changing the provider connection")
        params = merge_shared_values(tool, params, incoming.params)
        if from_email_skill or (tool["name"] in EMAIL_OPERATIONS
                                and OFFICIAL_EMAIL_PACKAGE in _active_shared_packages(session, tenant_id, agent_id, tool_id)):
            validate_email_tool_parameters(tool, params)
        _validate_tool_references(tool, params, incoming.params, tenant_id, user_id)
        dependency_only = from_skill and not (current and current.enabled and not dependency_only)
    elif _active_shared_packages(session, tenant_id, agent_id, tool_id):
        incoming = incoming.model_copy(update={"enabled": True})
        dependency_only = True
    return create_or_update_tool_by_tool_info(
        incoming.model_copy(update={"params": params or {}}), tenant_id, user_id, db_session=session,
        is_skill_dependency_only=dependency_only,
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
            email = skill.official_package["name"] == OFFICIAL_EMAIL_PACKAGE
            previous_tool_ids = set((getattr(current, "selected_tool_ids", None) or []) if current else [])
            submitted = fields.get("config_values") or {}
            if (email and current is not None and current.enabled and not current.uses_shared_tool_config
                    and fields.get("enabled", True) and not any(key.startswith("email_") for key in submitted)):
                return as_dict(current)
            if fields.get("enabled", True):
                require_skill_allowed(tenant_id, skill.skill_name, skill.skill_id, session=session)
                if not shared_write_enabled(tenant_id, skill.official_package["name"]):
                    if current is not None and current.enabled and not fields.get("config_values"):
                        return as_dict(current)
                    raise ResourceBindingError("official_skill_rollout_disabled")
                if email:
                    tools = _email_tools(session, tenant_id, skill.skill_id)
                    patches = email_binding_changes(tools, previous_tool_ids, submitted)
                    for tool in tools:
                        if tool["tool_id"] in patches:
                            request = ToolInstanceInfoRequest(
                                tool_id=tool["tool_id"], agent_id=fields["agent_id"],
                                params=patches[tool["tool_id"]], enabled=True,
                            )
                            _save_tool(session, tool, request, tenant_id, user_id, from_skill=True, from_email_skill=True)
                    fields["selected_tool_ids"] = sorted(patches)
                else:
                    tool = _dependency(session, tenant_id, skill.skill_id)
                    request = ToolInstanceInfoRequest(
                        tool_id=tool["tool_id"], agent_id=fields["agent_id"], params=submitted, enabled=True,
                    )
                    _save_tool(session, tool, request, tenant_id, user_id, from_skill=True)
            fields = {**fields, "config_values": None,
                      "uses_shared_tool_config": fields.get("enabled", True)
                      or bool(current and current.uses_shared_tool_config)}
        instance = create_or_update_skill_by_skill_info(fields, tenant_id, user_id, db_session=session)
        if skill is not None:
            removed = (previous_tool_ids - set(fields.get("selected_tool_ids") or [])) if email else set()
            if not fields.get("enabled", True):
                removed = set(_skill_tool_ids(session, skill.skill_id))
            for tool_id in sorted(removed):
                linked = _tool_instance(session, tenant_id, fields["agent_id"], tool_id)
                if (linked is not None and linked.enabled and linked.is_skill_dependency_only
                        and not _active_shared_packages(session, tenant_id, fields["agent_id"], tool_id)):
                    linked.enabled = False
                    linked.updated_by = user_id
        return instance


def project_skill_config(skill, tenant_id, *, agent_id=None, version_no=0, instance=None):
    if skill.get("config_source") != "tool" or (version_no and not (instance or {}).get("uses_shared_tool_config")):
        return None
    with get_db_session() as session:
        if skill.get("official_package_name") == OFFICIAL_EMAIL_PACKAGE:
            if version_no and (instance or {}).get("selected_tool_ids") is None:
                return None
            tools = _email_tools(session, tenant_id, skill["skill_id"])
            rows = []
            for tool in tools:
                current = (_tool_instance(session, tenant_id, agent_id, tool["tool_id"], version_no)
                           if agent_id is not None else None)
                rows.append((tool, current.params if current else {}))
            schemas, values, configured = project_email_configuration(rows, (instance or {}).get("selected_tool_ids") or ())
            return {"config_source": "tool", "config_schemas": schemas, "config_values": values,
                    "configured_fields": configured}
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


def saved_knowledge_connection(request, tenant_id):
    """Return a scoped draft connection for provider discovery, never for serialization."""
    with get_db_session() as session:
        if session.scalar(_scoped_tool_skills(session, tenant_id, request.tool_id).limit(1)) is None:
            raise ResourceBindingError("resource_not_visible")
        tool = _local_tool(session, tenant_id, request.tool_id)
        require_tool_allowed(tenant_id, tool["name"], request.tool_id, session=session)
        instance = _tool_instance(session, tenant_id, request.agent_id, request.tool_id)
        params = dict(instance.params or {}) if instance is not None else {}
        if (tool["name"] != request.provider or not params.get("api_key")
                or params.get("server_url") != request.server_url
                or (request.provider == "idata_search" and (
                    not params.get("user_id") or params["user_id"] != request.provider_user))):
            raise ResourceBindingError("resource_not_visible")
        return params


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
    enabled = [instance for instance in skills if instance.get("enabled")]
    if not enabled:
        return
    bound = session.scalars(select(SkillInfo).where(
        SkillInfo.tenant_id == tenant_id, SkillInfo.delete_flag == "N",
        SkillInfo.skill_id.in_({instance["skill_id"] for instance in enabled}),
    ).order_by(SkillInfo.skill_id).with_for_update())
    official = {
        skill.skill_id: skill for skill in bound
        if isinstance(skill.official_package, dict) and skill.official_package.get("name")
    }
    seen = set()
    for instance in enabled:
        skill_id = instance["skill_id"]
        if skill_id not in official and not instance.get("uses_shared_tool_config"):
            continue
        if skill_id not in official:
            raise ResourceBindingError("official_skill_dependency_unavailable")
        skill = official[skill_id]
        if instance.get("uses_shared_tool_config") and not shared_write_enabled(tenant_id, skill.official_package["name"]):
            raise ResourceBindingError("official_skill_rollout_disabled")
        if skill_id in seen:
            raise ResourceBindingError("duplicate_resource_binding")
        seen.add(skill_id)
        require_skill_allowed(tenant_id, skill.skill_name, skill_id, session=session)
        email = skill.official_package["name"] == OFFICIAL_EMAIL_PACKAGE
        if email and not instance.get("uses_shared_tool_config"):
            continue
        if email:
            selected = set(instance.get("selected_tool_ids") or [])
            tools = [tool for tool in _email_tools(session, tenant_id, skill_id) if tool["tool_id"] in selected]
            if not selected or {tool["tool_id"] for tool in tools} != selected:
                raise ResourceBindingError("official_skill_dependency_unavailable")
        else:
            tools = [_dependency(session, tenant_id, skill_id)]
        for tool in tools:
            linked = _tool_instance(session, tenant_id, agent_id, tool["tool_id"])
            if linked is None or not linked.enabled:
                raise ResourceBindingError("official_skill_requires_tool")
            require_tool_allowed(tenant_id, tool["name"], tool["tool_id"], session=session)
            params = merge_shared_values(tool, linked.params, {})
            if email:
                validate_email_tool_parameters(tool, params)


def apply_bulk_shared_bindings(
    agent_id, tenant_id, user_id, requested_skills, enabled_skill_ids, enabled_tool_ids, shared_tool_params=None,
):
    """Apply the shared subset of an Agent resource save and return the handled IDs."""
    shared_tool_params = shared_tool_params or {}
    selected_tools = set(enabled_tool_ids or [])
    if shared_tool_params.keys() - selected_tools:
        raise ValidationError("Shared Tool settings require a selected Tool")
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
        if shared_tool_params.keys() - _scoped_tool_ids(session, tenant_id, shared_tool_params.keys()):
            raise ValidationError("Settings must belong to a shared Tool")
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
            config_values = None
            if enabled:
                official = session.scalar(_official_skills(tenant_id).where(SkillInfo.skill_id == skill_id))
                package = getattr(official, "official_package", None)
                if isinstance(package, dict) and package.get("name") == OFFICIAL_EMAIL_PACKAGE:
                    config_values = (item.config_values or {}) if item else {}
                else:
                    tool_id = _dependency(session, tenant_id, skill_id)["tool_id"]
                    required_tools.add(tool_id)
                    config_values = {**((item.config_values or {}) if item else {}), **shared_tool_params.get(tool_id, {})}
            if replacing_skills:
                save_skill_binding(
                    SkillInstanceInfoRequest(
                        agent_id=agent_id,
                        skill_id=skill_id,
                        enabled=enabled,
                        config_values=config_values,
                    ),
                    tenant_id, user_id, db_session=session,
                )
        handled_tools = set(required_tools)
        if enabled_tool_ids is not None:
            old_tools = set(session.scalars(
                _instances(ToolInstance, tenant_id, agent_id, 0).with_only_columns(ToolInstance.tool_id),
            ))
            scoped_ids = _scoped_tool_ids(session, tenant_id, selected_tools | old_tools)
            for tool_id in sorted(scoped_ids):
                request = ToolInstanceInfoRequest(
                    tool_id=tool_id, agent_id=agent_id, enabled=tool_id in selected_tools,
                    params={} if replacing_skills and tool_id in required_tools else shared_tool_params.get(tool_id, {}),
                )
                _save_tool(session, _local_tool(session, tenant_id, tool_id), request, tenant_id, user_id)
            handled_tools.update(scoped_ids)
        return managed, handled_tools
