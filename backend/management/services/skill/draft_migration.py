# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Move eligible official Skill drafts to shared Tool configuration."""

import re

from sqlalchemy import or_, select
from sqlalchemy.exc import SQLAlchemyError

from contracts.constants import environment
from contracts.errors.exceptions import ResourceBindingError, ValidationError
from contracts.tool import ToolInstanceInfoRequest
from infrastructure.official_skill_packages import OFFICIAL_SINGLE_TOOL_PACKAGES, read_official_declaration
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.skill_execution_records import read_tool_skill_pairs
from infrastructure.shared_tool_configuration import (
    _empty, _public_values, _sensitive, _specs, merge_shared_values, normalize_tool_value,
)
from management.db.agent.version import lock_agent_versions
from management.db.models import AgentInfo, SkillInfo, SkillInstance, ToolInfo
from management.db.tool.repository import create_or_update_tool_by_tool_info
from management.services.configuration.resource_denylist import require_skill_allowed, require_tool_allowed
from management.services.skill import shared_tool


def _usable_value(tool, name, spec, value):
    if _empty(value) or (_sensitive(name) and value == "********"):
        return None
    try:
        return normalize_tool_value(tool, name, spec, value)
    except ValidationError:
        return None


def choose_tool_values(tool, explicit, legacy):
    """Select legal values and return field-only conflict and error details."""
    values, conflicts, unresolved = {}, [], []
    for name, spec in sorted(_specs(tool).items()):
        default = _usable_value(tool, name, spec, spec.get("default"))
        legacy_value = _usable_value(tool, name, spec, legacy.get(name))
        if explicit is None:
            preferred = None
            override = legacy_value
        else:
            explicit_value = _usable_value(tool, name, spec, explicit.get(name))
            preferred = explicit_value if explicit_value is not None else default
            override = explicit_value if preferred is not None else legacy_value
        if preferred is not None and legacy_value is not None and preferred != legacy_value:
            conflicts.append(name)
        if override is not None:
            values[name] = override
        elif default is None and (not spec.get("optional", True) or not _empty(legacy.get(name))
                                  or not _empty((explicit or {}).get(name)) or not _empty(spec.get("default"))):
            unresolved.append(name)
    return values, conflicts, unresolved


def _config(value):
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ResourceBindingError("invalid_configuration_object")
    return value


def _candidates(session, tenant_id, packages, rollback):
    names = sorted(packages)
    official_name = SkillInfo.official_package["name"].astext
    candidates = (
        select(SkillInstance.agent_id, SkillInfo.skill_id)
        .join(SkillInfo, SkillInfo.skill_id == SkillInstance.skill_id)
        .where(
            SkillInstance.tenant_id == tenant_id, SkillInfo.tenant_id == tenant_id,
            SkillInstance.version_no == 0, SkillInstance.delete_flag == "N", SkillInfo.delete_flag == "N",
            or_(official_name.in_(names), SkillInfo.skill_name.in_(names),
                *(SkillInfo.skill_name.startswith(name + "_", autoescape=True) for name in names)),
        )
        .distinct()
        .order_by(SkillInstance.agent_id, SkillInfo.skill_id)
    )
    if rollback:
        candidates = candidates.where(SkillInstance.uses_shared_tool_config.is_(True))
    return session.execute(candidates).all()


def _verified_tool(session, tenant_id, skill, declarations, *, lock):
    identity = skill.official_package
    if not isinstance(identity, dict) or not isinstance(identity.get("name"), str) or not re.fullmatch(
        "[0-9a-f]{64}", str(identity.get("sha256", "")),
    ):
        raise ResourceBindingError("unverified_official_skill")
    declaration = declarations.get(identity.get("name"))
    if declaration is None:
        raise ResourceBindingError("official_package_unavailable")
    tool = shared_tool._dependency(session, tenant_id, skill.skill_id)
    statement = select(ToolInfo.tool_id).where(
        ToolInfo.author == tenant_id, ToolInfo.name == declaration["declared_tool_name"],
        ToolInfo.source == "local", ToolInfo.delete_flag == "N", ToolInfo.is_available.is_(True),
    ).limit(2)
    catalog_ids = list(session.scalars(statement.with_for_update(read=True) if lock else statement))
    if catalog_ids != [tool["tool_id"]]:
        raise ResourceBindingError("official_skill_dependency_unavailable")
    require_skill_allowed(tenant_id, skill.skill_name, skill.skill_id, session=session)
    require_tool_allowed(tenant_id, tool["name"], tool["tool_id"], session=session)
    return tool


def _change_draft(session, tenant_id, agent_id, skill_id, declarations, actor, apply, rollback):
    if apply:
        agents = lock_agent_versions(session, agent_id, tenant_id, 0)
        agent = agents[0] if len(agents) == 1 else None
    else:
        agent = session.scalar(shared_tool._instances(AgentInfo, tenant_id, agent_id, 0))
    if agent is None or agent.agent_origin != "USER":
        raise ResourceBindingError("tenant_agent_draft_unavailable")
    statement = select(SkillInfo).where(
        SkillInfo.skill_id == skill_id, SkillInfo.tenant_id == tenant_id, SkillInfo.delete_flag == "N",
    )
    skill = session.scalar(statement.with_for_update() if apply else statement)
    instance = shared_tool._single_instance(session, shared_tool._instances(
        SkillInstance, tenant_id, agent_id, 0,
    ).where(SkillInstance.skill_id == skill_id))
    if skill is None or instance is None:
        raise ResourceBindingError("skill_binding_unavailable")
    if not rollback and not instance.enabled:
        return {"status": "skill_disabled"}

    tool = _verified_tool(session, tenant_id, skill, declarations, lock=apply)
    current = shared_tool._tool_instance(session, tenant_id, agent_id, tool["tool_id"])
    current_enabled = current is not None and current.enabled
    current_params = _config(current.params) if current is not None else {}
    if instance.uses_shared_tool_config:
        if instance.enabled and not current_enabled:
            raise ResourceBindingError("official_skill_requires_tool")
        if instance.enabled:
            merge_shared_values(tool, current_params, {})
        if not rollback:
            return {"status": "already_shared"}
    elif rollback:
        return {"status": "already_compatible"}

    legacy_override = _config(instance.config_values)
    skill_values = {key: value for key, value in legacy_override.items() if key not in _specs(tool)}
    if rollback:
        compatible, _ = _public_values(tool, current_params)
        skill_values.update(compatible)
        if apply:
            instance.config_values = skill_values or None
            instance.uses_shared_tool_config = False
            instance.updated_by = actor
        return {"status": "restored" if apply else "would_restore"}

    if apply and not shared_tool.shared_write_enabled(tenant_id, skill.official_package["name"]):
        raise ResourceBindingError("official_skill_rollout_disabled")

    if not current_enabled:
        contributors = read_tool_skill_pairs(agent_id, 0, tenant_id, db_session=session)
        if sum(tool["tool_id"] in record["tool_ids"] for _, record in contributors) != 1:
            raise ResourceBindingError("ambiguous_implicit_tool_binding")
    legacy = {**_config(skill.config_values), **legacy_override}
    values, conflicts, unresolved = choose_tool_values(tool, current_params if current_enabled else None, legacy)
    if unresolved:
        return {"status": "blocked", "reason": "invalid_or_missing_tool_fields", "fields": unresolved,
                "conflict_fields": conflicts}
    effective = {name: values.get(name, spec.get("default")) for name, spec in _specs(tool).items()}
    shared_tool._validate_tool_references(tool, effective, effective, tenant_id, agent.created_by or instance.user_id)
    if apply:
        create_or_update_tool_by_tool_info(
            ToolInstanceInfoRequest(tool_id=tool["tool_id"], agent_id=agent_id, params=values, enabled=True),
            tenant_id, actor, db_session=session,
        )
        instance.config_values = skill_values or None
        instance.uses_shared_tool_config = True
        instance.updated_by = actor
    return {"status": "migrated" if apply else "would_migrate", "conflict_fields": conflicts}


def run_draft_migration(tenant_id, *, package=None, apply=False, rollback=False, actor=None, archive_dir=None):
    """Process each draft under its normal edit lock and return a value-free report."""
    if not tenant_id or (package is not None and package not in OFFICIAL_SINGLE_TOOL_PACKAGES):
        raise ValueError("A tenant and a supported official package scope are required")
    if apply and not actor:
        raise ValueError("An audit actor is required for writes")
    packages = {package} if package else OFFICIAL_SINGLE_TOOL_PACKAGES
    archive_dir = archive_dir or environment.OFFICIAL_SKILLS_ZIP_PATH
    declarations = {name: read_official_declaration(archive_dir, name) for name in packages}
    with get_db_session() as session:
        candidates = _candidates(session, tenant_id, packages, rollback)

    rows = []
    for agent_id, skill_id in candidates:
        try:
            with get_db_session() as session:
                result = _change_draft(session, tenant_id, agent_id, skill_id, declarations, actor, apply, rollback)
        except ResourceBindingError as error:
            result = {"status": "blocked", "reason": error.code}
        except (ValidationError, ValueError):
            result = {"status": "blocked", "reason": "tool_validation_failed"}
        except SQLAlchemyError:
            result = {"status": "blocked", "reason": "database_error"}
        rows.append({"agent_id": agent_id, "skill_id": skill_id, **result})
    return {"tenant_id": tenant_id, "mode": "rollback" if rollback else "migrate", "dry_run": not apply, "rows": rows}
