# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Read and update the explicitly supported NL2Agent configuration sections."""

from nexent.core.concurrency import run_blocking

from contracts.agent.requests import AgentInfoRequest
from contracts.errors.exceptions import AgentRelationConflict
from contracts.nl2agent.configuration import ConfigurationSection, PATCH_MODELS
from contracts.system.tag import AuthenticatedCaller
from permission.authorization.agent_debug import read_agent_grant_items, resolve_agent_grants
from tools.nl2agent.configuration_fields import (
    ConfigurationError,
    permission_grant_items,
    prepare_direct_patch,
    read_direct_section,
)
from infrastructure.rdb.client import get_db_session
from management.db.agent.repository import (
    is_system_agent,
    query_all_agent_info_by_tenant_id,
    query_sub_agent_relations,
    update_agent_draft_fields,
    update_related_agents,
)
from infrastructure.rdb.agent_snapshot_records import query_current_version_no
from management.db.identity.group import query_group_ids_by_user_in_tenant, query_groups_by_tenant
from infrastructure.rdb.model_records import get_model_records
from management.services.agent.authorization import require_agent_draft_edit
from management.services.agent.configuration import _validate_agent_relationships
from management.services.tag.library import TagManagementService


def _draft(caller: AuthenticatedCaller, agent_id: int) -> dict:
    # ``require_agent_draft_edit`` already required an editing grant.
    draft = require_agent_draft_edit(agent_id=agent_id, tenant_id=caller.authenticated_tenant_id,
                                    user_id=caller.user_id)
    if is_system_agent(agent_id, caller.authenticated_tenant_id):
        raise ConfigurationError("system_agent_read_only")
    return draft


def _available_models(tenant_id: str) -> list[dict]:
    return [
        {"model_id": model["model_id"], "name": model["display_name"] or model["model_name"]}
        for model in get_model_records({"model_type": "llm"}, tenant_id)
        if str(model.get("connect_status", "")).lower() == "available"
    ]


def _visible_collaborators(caller: AuthenticatedCaller, agent_id: int) -> list[dict]:
    """Return the tenant's other Agents the caller may see, decided by grant."""
    tenant = caller.authenticated_tenant_id
    rows = [
        row for row in query_all_agent_info_by_tenant_id(tenant)
        if row["agent_id"] != agent_id and row.get("agent_origin") != "SYSTEM"
    ]
    grants = resolve_agent_grants(rows, user_id=caller.user_id, user_role=caller.role)
    return [
        {"agent_id": row["agent_id"], "name": row.get("display_name") or row["name"]}
        for row in rows if grants.get(row["agent_id"]) is not None
    ]


def _agent_grants(agent_id: int, tenant_id: str) -> list[dict]:
    with get_db_session() as session:
        return read_agent_grant_items(session, tenant_id=tenant_id, agent_id=agent_id)


def _relations(tenant_id: str, agent_id: int) -> dict[int, int | None]:
    return {
        row["selected_agent_id"]: row["selected_agent_version_no"]
        for row in query_sub_agent_relations(agent_id, tenant_id)
    }


def _groups(tenant_id: str) -> list[dict]:
    return [
        {"group_id": row["group_id"], "name": row["group_name"]}
        for row in query_groups_by_tenant(tenant_id, page=None)["groups"]
    ]


def _tag_options(tenant_id: str) -> list[dict]:
    return [
        {"value_id": value["value_id"], "name": value["display_value"], "definition": definition["definition_name"]}
        for library in TagManagementService.list_libraries(tenant_id) if "agent" in library["resource_types"]
        for definition in TagManagementService.list_definitions(tenant_id, library["bucket_id"])
        if definition.get("status") == "active"
        for value in definition.get("values") or [] if value.get("status") == "active"
    ]


def _read_section(caller: AuthenticatedCaller, agent_id: int, section: ConfigurationSection, draft: dict) -> dict:
    tenant = caller.authenticated_tenant_id
    if section == "collaborators":
        options = []
        for row in _visible_collaborators(caller, agent_id):
            version_no = query_current_version_no(row["agent_id"], tenant)
            if version_no and version_no > 0:
                options.append({**row, "versions": [version_no]})
        return {
            "related_agents": [{"agent_id": key, "version_no": value} for key, value in _relations(tenant, agent_id).items()],
            "options": options,
        }
    if section == "tags":
        return {"options": _tag_options(tenant)}
    return read_direct_section(
        section, draft, models=lambda: _available_models(tenant), groups=lambda: _groups(tenant),
        grants=lambda: _agent_grants(agent_id, tenant),
    )


async def read_configuration(caller: AuthenticatedCaller, agent_id: int, section: ConfigurationSection) -> dict:
    draft = await run_blocking("nl2agent-config-draft", _draft, caller, agent_id, lane="control-io")
    values = await run_blocking("nl2agent-config-read", _read_section, caller, agent_id, section, draft,
                                lane="control-io")
    if section == "tags":
        tags = await TagManagementService.get_resource_assignments(caller, "agent", str(agent_id))
        values["assignments"] = tags["assignments"]
    return values


def _update_collaboration(caller: AuthenticatedCaller, agent_id: int, patch: dict) -> None:
    tenant = caller.authenticated_tenant_id
    current = _relations(tenant, agent_id)
    add = patch.get("add", [])
    remove = set(patch.get("remove", []))
    requested = {row["agent_id"]: row.get("version_no") for row in add}
    if (not requested and not remove) or len(requested) != len(add) or set(requested) & remove:
        raise ConfigurationError("invalid_collaborators")
    additions = {}
    if requested:
        visible = {row["agent_id"] for row in _visible_collaborators(caller, agent_id)}
        if not set(requested) <= visible:
            raise ConfigurationError("invalid_collaborators")
        for child, requested_version in requested.items():
            if child in current:
                if requested_version is not None and (requested_version <= 0 or requested_version != current[child]):
                    raise ConfigurationError("invalid_collaborators")
                continue
            version_no = query_current_version_no(child, tenant)
            if not version_no or version_no <= 0 or requested_version not in (None, version_no):
                raise ConfigurationError("invalid_collaborators")
            additions[child] = version_no
    merged = {**{key: version for key, version in current.items() if key not in remove}, **additions}
    request = AgentInfoRequest(agent_id=agent_id, related_agents=[
        {"agent_id": key, "version_no": value} for key, value in merged.items()
    ])
    related = _validate_agent_relationships(request, tenant, expected=current)
    try:
        updated = update_related_agents(
            agent_id, tenant, caller.user_id, related_agents=related,
            expected_relations=current, require_current_targets=True,
        )
    except AgentRelationConflict as exc:
        raise ConfigurationError("configuration_changed") from exc
    if not updated:
        raise ConfigurationError("configuration_changed")


def _apply(
    caller: AuthenticatedCaller, agent_id: int, section: ConfigurationSection, patch: dict, draft: dict,
) -> list[str]:
    tenant = caller.authenticated_tenant_id
    if section == "collaborators":
        _update_collaboration(caller, agent_id, patch)
        return ["related_agents"]
    grant_items = permission_grant_items(patch, groups=lambda: _groups(tenant)) if section == "permissions" else None
    row_fields = prepare_direct_patch(
        section, patch, draft, models=lambda: _available_models(tenant), groups=lambda: _groups(tenant),
    )
    expected = {key: draft.get(key) for key in {*row_fields, "group_ids", "ingroup_permission"}}
    count = update_agent_draft_fields(
        agent_id, tenant, {**row_fields, "updated_by": caller.user_id},
        expected_fields=expected, grant_items=grant_items,
    )
    if count != 1:
        raise ConfigurationError("configuration_changed")
    # Report the row fields that changed and ``grant`` when the grants were replaced.
    return [*row_fields, *(["grant"] if grant_items is not None else [])]


async def save_configuration(
    caller: AuthenticatedCaller, agent_id: int, section: ConfigurationSection, changes: dict,
) -> list[str]:
    patch = PATCH_MODELS[section].model_validate(changes).model_dump(mode="json", exclude_unset=True)
    draft = await run_blocking("nl2agent-config-draft", _draft, caller, agent_id, lane="control-io")
    if section == "tags":
        add, remove = patch.get("add", []), patch.get("remove", [])
        if (not add and not remove) or set(add).intersection(remove):
            raise ConfigurationError("invalid_tag_changes")
        await TagManagementService.replace_resource_assignments(
            caller, "agent", str(agent_id), add, remove_value_ids=remove,
        )
        return ["tags"]
    return await run_blocking("nl2agent-config-update", _apply, caller, agent_id, section, patch, draft,
                              lane="control-io")
