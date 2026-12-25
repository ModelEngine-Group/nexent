# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read published monitoring metrics and resource coverage."""

from collections import defaultdict
from collections.abc import Collection
from datetime import date, datetime, time, timedelta
from typing import Literal

from sqlalchemy import func, select

from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from contracts.constants.environment import LOCAL_MCP_SERVER
from contracts.monitoring.events import LOCAL_MCP_NAME
from infrastructure.rdb.agent_monitoring import excluded_monitoring_agent_ids, monitored_agent_predicate
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.mcp_execution_records import McpRecord, ToolInfo
from infrastructure.rdb.skill_execution_records import SkillInfo
from infrastructure.rdb.agent_record import AgentInfo
from infrastructure.rdb.model_record import ModelRecord
from infrastructure.rdb.serialization import convert_string_to_list
from ops.services.monitoring.agent import summarize_agent
from ops.services.monitoring.mcp_tool import summarize as summarize_mcp_tool
from ops.services.monitoring.model import summarize
from ops.db.monitoring.index import filters
from ops.services.monitoring.token_usage import PROJECTION as TOKEN_USAGE_PROJECTION, summarize_token_usage


def days_inclusive(start: date, end: date):
    return (start + timedelta(days=offset) for offset in range((end - start).days + 1))


def model_catalog(tenant: str | None) -> list[dict]:
    columns = (ModelRecord.tenant_id, ModelRecord.model_id, ModelRecord.model_name, ModelRecord.display_name,
               ModelRecord.model_type, ModelRecord.model_factory, ModelRecord.connect_status)
    statement = select(*columns).where(ModelRecord.delete_flag == "N")
    if tenant is not None:
        statement = statement.where(ModelRecord.tenant_id == tenant)
    with get_db_session() as session:
        return [dict(row) for row in session.execute(statement).mappings()]


ResourceGroup = int | Literal["ungrouped"]


def matches_resource_group(group_ids: Collection[int] | None, resource_group: ResourceGroup | None) -> bool:
    if resource_group is None:
        return True
    if group_ids is None:
        return False
    return not group_ids if resource_group == "ungrouped" else resource_group in group_ids


def group_scope_ids(tenant: str | None, kind: str, resource_group: ResourceGroup | None) -> set | None:
    """Resolve current resource identities for a tenant-scoped group selection."""
    if resource_group is None:
        return None
    if kind == "agent":
        model, id_column, group_column = AgentInfo, AgentInfo.agent_id, AgentInfo.group_ids
        conditions = [AgentInfo.delete_flag == "N", AgentInfo.version_no == 0,
                      AgentInfo.tenant_id.is_not(None), monitored_agent_predicate()]
        as_string = False
    elif kind == "skill":
        model, id_column, group_column = SkillInfo, SkillInfo.skill_id, SkillInfo.group_ids
        conditions = [SkillInfo.delete_flag != "Y", SkillInfo.source != "official"]
        as_string = True
    else:
        return None
    statement = select(id_column, group_column).where(model.tenant_id == tenant)
    for condition in conditions:
        statement = statement.where(condition)
    with get_db_session() as session:
        return {
            str(resource_id) if as_string else resource_id
            for resource_id, raw in session.execute(statement)
            if matches_resource_group(convert_string_to_list(raw), resource_group)
        }


def _read_published_rows(service, *, tenant, kind, start, end, exclude_system_agents=False,
                         resource_scope=None, projection=None, **criteria):
    rows = []
    with service.publication_snapshot(tenant, kind, start, end) as (states, point):
        published = [row for row in states if row["publish_id"]]
        if point is not None and (resource_scope is None or resource_scope[1]):
            for offset in range(0, len(published), 250):
                selection = {"bool": {"should": [
                    filters(tenant_id=state["tenant_id"], statistic_date=state["statistic_date"].isoformat(),
                            publish_id=str(state["publish_id"]))
                    for state in published[offset:offset + 250]
                ], "minimum_should_match": 1}}
                constraints = filters(fact_kind=projection or kind, **{name: value for name, value in criteria.items() if value})
                if resource_scope is not None:
                    field, ids = resource_scope
                    constraints["bool"]["filter"].append({"terms": {field: sorted(ids)}})
                constraints["bool"]["filter"].append(selection)
                rows.extend(point.documents(constraints))
    if exclude_system_agents and rows:
        excluded = excluded_monitoring_agent_ids()
        rows = [row for row in rows if row.get("agent_id") not in excluded]
    return rows, states, published


def _publication_status(service, *, kind, start, end, tenants, states, published, write_failed,
                        coverage_starts=None):
    tenants = tenants | {row["tenant_id"] for row in states}
    whole_days = (end - start).days + 1
    coverage = "uncovered"
    if published:
        starts = service.store.coverage_starts(tenants, kind) if coverage_starts is None else coverage_starts
        complete = len(published) == whole_days * len(tenants) and all(
            row["tenant_id"] in starts and starts[row["tenant_id"]] <=
            datetime.combine(row["statistic_date"], time.min, tzinfo=service.zone)
            for row in published
        )
        coverage = "covered" if complete else "partial"
    return {
        "data_as_of": min((row["source_snapshot_at"] for row in published), default=None),
        "coverage_state": coverage,
        "is_stale": write_failed or any(row["source_revision"] != row["published_source_revision"] for row in states),
    }


def read_models(service, *, tenant, start: date, end: date, groups, model_id, model_type):
    write_failed = service.store.has_failed_batches(tenant, "model", start, end)
    rows, states, published = _read_published_rows(
        service, tenant=tenant, kind="model", start=start, end=end,
        initiator_group_ids=groups, model_id=model_id, model_type=model_type,
    )
    available = sorted({row["statistic_date"] for row in published})
    inventory = [row for row in model_catalog(tenant)
                 if (model_id is None or row["model_id"] == model_id)
                 and (model_type is None or row["model_type"] == model_type)]
    tenants = {row["tenant_id"] for row in inventory}
    if tenant is not None:
        tenants.add(tenant)
    status = _publication_status(
        service, kind="model", start=start, end=end, tenants=tenants,
        states=states, published=published, write_failed=write_failed,
    )
    return rows, inventory, available, status


def token_usage_snapshot(service, *, tenant: str, start: date, end: date):
    rows, states, published = _read_published_rows(
        service, tenant=tenant, kind="model", projection=TOKEN_USAGE_PROJECTION, start=start, end=end,
    )
    usage_dates = {date.fromisoformat(row["statistic_date"]) for row in rows}
    # A legacy model publication does not prove coverage of the usage projection.
    usage_publications = [row for row in published if row["statistic_date"] in usage_dates]
    coverage_starts = service.store.coverage_starts({tenant}, "model") if usage_publications else {}
    started = coverage_starts.get(tenant)
    covered_days = {
        day for day in usage_dates
        if started is not None and started <= datetime.combine(day, time.min, tzinfo=service.zone)
    }
    status = _publication_status(
        service, kind="model", start=start, end=end, tenants={tenant}, states=states, published=usage_publications,
        write_failed=service.store.has_failed_batches(tenant, "model", start, end), coverage_starts=coverage_starts,
    )
    return rows, usage_dates, covered_days, status


def read_token_usage(service, *, tenant: str, start: date, end: date):
    rows, usage_dates, _, status = token_usage_snapshot(service, tenant=tenant, start=start, end=end)
    values = summarize_token_usage(rows, covered=status["coverage_state"] == "covered")
    return {"data": {**values, "sample_dates": sorted(usage_dates)}, **status}


def agent_catalog_tenants(agent_id: int | None) -> set[str]:
    """Find current Agent tenants when checking global coverage."""
    statement = select(AgentInfo.tenant_id).where(
        AgentInfo.delete_flag == "N", AgentInfo.tenant_id.is_not(None), monitored_agent_predicate(),
    ).distinct()
    if agent_id is not None:
        statement = statement.where(AgentInfo.agent_id == agent_id)
    with get_db_session() as session:
        return set(session.scalars(statement))


def read_agents(service, *, tenant, start: date, end: date, groups, agent_id, resource_group=None):
    scoped = group_scope_ids(tenant, "agent", resource_group) if resource_group is not None else None
    write_failed = service.store.has_failed_batches(tenant, "agent", start, end)
    rows, states, published = _read_published_rows(
        service, tenant=tenant, kind="agent", start=start, end=end,
        initiator_group_ids=groups, agent_id=agent_id, exclude_system_agents=True,
        **({"resource_scope": ("agent_id", scoped)} if scoped is not None else {}),
    )
    if tenant is not None:
        tenants = {tenant}
    else:
        tenants = agent_catalog_tenants(agent_id) if published else set()
    status = _publication_status(
        service, kind="agent", start=start, end=end, tenants=tenants,
        states=states, published=published, write_failed=write_failed,
    )
    values = summarize_agent(rows)
    if not rows and status["coverage_state"] != "covered":
        values = dict.fromkeys(values)
    return values, status


def agent_catalog(tenant: str | None, agent_id: int | None) -> list[dict]:
    """Read current configuration once per Agent, excluding published snapshots."""
    columns = (AgentInfo.tenant_id, AgentInfo.agent_id, AgentInfo.name, AgentInfo.display_name,
               AgentInfo.model_ids, AgentInfo.group_ids, AgentInfo.current_version_no)
    statement = select(*columns).where(
        AgentInfo.delete_flag == "N", AgentInfo.version_no == 0, AgentInfo.tenant_id.is_not(None),
        monitored_agent_predicate(),
    )
    if tenant is not None:
        statement = statement.where(AgentInfo.tenant_id == tenant)
    if agent_id is not None:
        statement = statement.where(AgentInfo.agent_id == agent_id)
    with get_db_session() as session:
        inventory = [dict(row) for row in session.execute(statement).mappings()]
    for item in inventory:
        item["configured_group_ids"] = convert_string_to_list(item.pop("group_ids"))
    return inventory


def historical_agent_metadata(keys) -> dict:
    """Resolve labels for Agents outside the current inventory, including deleted ones.

    Published history keeps rows for Agents that were deleted or disabled after
    execution. Name resolution must not drop them; the deletion flag lets the
    UI mark such rows while keeping the original display name.
    """
    keys = list(keys)
    if not keys:
        return {}
    tenants = sorted({tenant for tenant, _ in keys})
    agent_ids = sorted({agent_id for _, agent_id in keys})
    statement = select(
        AgentInfo.tenant_id, AgentInfo.agent_id, AgentInfo.name,
        AgentInfo.display_name, AgentInfo.delete_flag,
    ).where(
        AgentInfo.tenant_id.in_([*tenants, ASSET_OWNER_TENANT_ID]),
        AgentInfo.agent_id.in_(agent_ids),
        AgentInfo.version_no == 0,
    )
    with get_db_session() as session:
        rows = session.execute(statement).all()
    by_key = {}
    for tenant, agent_id, name, display_name, delete_flag in rows:
        by_key[(tenant, agent_id)] = {
            "name": name,
            "display_name": display_name,
            "agent_deleted": delete_flag == "Y",
        }
    resolved = {}
    for key in keys:
        meta = by_key.get(key) or by_key.get((ASSET_OWNER_TENANT_ID, key[1]))
        if meta is not None:
            resolved[key] = dict(meta)
    return resolved


def read_agent_views(service, *, tenant, start: date, end: date, groups, agent_id, resource_group=None):
    """Join current inventory to one consistent published Agent snapshot."""
    inventory = agent_catalog(tenant, agent_id)
    scoped = group_scope_ids(tenant, "agent", resource_group) if resource_group is not None else None
    if scoped is not None:
        inventory = [item for item in inventory if item.get("agent_id") in scoped]
    write_failed = service.store.has_failed_batches(tenant, "agent", start, end)
    rows, states, published = _read_published_rows(
        service, tenant=tenant, kind="agent", start=start, end=end,
        initiator_group_ids=groups, agent_id=agent_id, exclude_system_agents=True,
        **({"resource_scope": ("agent_id", scoped)} if scoped is not None else {}),
    )
    tenants = {item["tenant_id"] for item in inventory} | {state["tenant_id"] for state in states}
    if tenant is not None:
        tenants.add(tenant)
    starts = service.store.coverage_starts(tenants, "agent") if published else {}
    complete = {(state["tenant_id"], state["statistic_date"]) for state in published
                if state["tenant_id"] in starts and starts[state["tenant_id"]] <=
                datetime.combine(state["statistic_date"], time.min, tzinfo=service.zone)}
    all_dates = set(days_inclusive(start, end))
    by_agent = defaultdict(list)
    by_date = defaultdict(list)
    identities = {(item["tenant_id"], item["agent_id"]): {**item, "is_current": True} for item in inventory}
    for row in rows:
        key = row["tenant_id"], row["agent_id"]
        identities.setdefault(key, {"tenant_id": key[0], "agent_id": key[1], "is_current": False})
        by_agent[key].append(row)
        by_date[date.fromisoformat(row["statistic_date"])].append(row)
    # Deleted or disabled Agents keep their historical labels instead of bare IDs.
    historical_keys = [key for key, item in identities.items() if not item.get("is_current")]
    for key, meta in historical_agent_metadata(historical_keys).items():
        identities[key].update(meta)
    items = []
    for key, metadata in identities.items():
        covered = all((key[0], day) in complete for day in all_dates)
        metrics = summarize_agent(by_agent[key]) if covered or key in by_agent else None
        items.append({**metadata, "metrics": metrics})
    published_days = {state["statistic_date"] for state in published}
    history = []
    for day in sorted(all_dates):
        covered = bool(tenants) and all((scope, day) in complete for scope in tenants)
        coverage = "covered" if covered else "partial" if day in published_days else "uncovered"
        values = summarize_agent(by_date[day])
        if not by_date[day] and not covered:
            values = dict.fromkeys(values)
        history.append({"statistic_date": day, **values, "coverage_state": coverage})
    coverage = "uncovered"
    if published:
        coverage = "covered" if len(complete) == len(tenants) * len(all_dates) else "partial"
    status = {
        "data_as_of": min((state["source_snapshot_at"] for state in published), default=None),
        "coverage_state": coverage,
        "is_stale": write_failed or any(state["source_revision"] != state["published_source_revision"] for state in states),
    }
    return items, len(inventory), history, status


def model_rows(rows, inventory, *, covered):
    by_model = defaultdict(list)
    identities = {(model["tenant_id"], model["model_id"]): model for model in inventory}
    for row in rows:
        key = row["tenant_id"], row.get("model_id")
        if key[1] is None:
            continue
        by_model[key].append(row)
        identities.setdefault(key, {"tenant_id": key[0], "model_id": key[1], "model_type": row.get("model_type")})
    return [{**model, "metrics": summarize(by_model[key]) if covered or key in by_model else None}
            for key, model in identities.items()]


def metric_value(row, metric):
    value = (row["metrics"] or {}).get(metric)
    if isinstance(value, dict):
        return int(value["value"]) if value["value"] is not None else None
    return value


def _parse_mcp_group_ids(raw: str | None) -> tuple[int, ...] | None:
    """Parse configured access groups and preserve NULL in the catalog response."""
    if raw is None:
        return None
    groups = []
    for part in raw.split(","):
        part = part.strip()
        if part.isdigit() and 0 < int(part) <= 2147483647:
            groups.append(int(part))
    return tuple(dict.fromkeys(groups))


def _mcp_group_allowed(record_groups: tuple[int, ...] | None, requested: list[int]) -> bool:
    """Match a group filter against explicitly configured access groups only.

    NULL and empty configurations have no explicit groups. Creator and PRIVATE
    visibility rules from the management surface stay out of monitoring.
    """
    return bool(set(record_groups or ()) & set(requested))


def mcp_server_inventory(tenant: str | None) -> list[dict]:
    """Read the registered MCP server inventory with parsed access groups.

    Mirrors ``skill_catalog``: rows come from ``McpRecord`` including
    never-called servers, and the tenant-local endpoint is synthesized per
    tenant when configured. Group filtering stays with ``read_mcp_tools``.
    """
    from tools.snapshot.monitoring import is_container_record
    columns = (McpRecord.tenant_id, McpRecord.mcp_id, McpRecord.mcp_name, McpRecord.container_id,
               McpRecord.config_json, McpRecord.group_ids, McpRecord.registry_json)
    statement = select(*columns).where(McpRecord.delete_flag == "N")
    if tenant is not None:
        statement = statement.where(McpRecord.tenant_id == tenant)
    with get_db_session() as session:
        records = [dict(row) for row in session.execute(statement).mappings()]
    inventory = [{
        "tenant_id": record["tenant_id"],
        "mcp_server_id": record["mcp_id"],
        "mcp_server_name": record["mcp_name"],
        "mcp_server_type": "container" if is_container_record(record) else "remote",
        "group_ids": _parse_mcp_group_ids(record["group_ids"]),
        "tool_names": _mcp_snapshot_names(record.get("registry_json")),
    } for record in records]
    if LOCAL_MCP_SERVER:
        tenants = {tenant} if tenant is not None else {entry["tenant_id"] for entry in inventory}
        inventory.extend({
            "tenant_id": scope,
            "mcp_server_id": None,
            "mcp_server_name": LOCAL_MCP_NAME,
            "mcp_server_type": "builtin",
            "group_ids": None,
        } for scope in sorted(tenants))
    return inventory


def _mcp_snapshot_names(snapshot: dict | None) -> tuple[str, ...] | None:
    """Read the persisted snapshot, distinguishing an empty snapshot from an old record."""
    if not isinstance(snapshot, dict):
        return None
    names = snapshot.get("_toolNames")
    if not isinstance(names, list):
        tools = snapshot.get("tools")
        if not isinstance(tools, list):
            return None
        names = [tool.get("name") for tool in tools if isinstance(tool, dict)]
    return tuple(sorted({name for name in names if isinstance(name, str) and name.strip()}))


def _legacy_mcp_tool_names(server_ids: list[int]) -> dict[int, set[str]]:
    """Read legacy tools for selected registrations using the catalog's tenant/service key."""
    tool = ToolInfo
    statement = (
        select(McpRecord.mcp_id, tool.name)
        .select_from(McpRecord)
        .join(tool, (tool.author == McpRecord.tenant_id) & (tool.usage == McpRecord.mcp_name))
        .where(
            McpRecord.mcp_id.in_(server_ids), McpRecord.delete_flag == "N",
            tool.source == "mcp", tool.delete_flag != "Y", tool.is_available.is_not(False),
            tool.name.is_not(None),
        )
    )
    names = defaultdict(set)
    with get_db_session() as session:
        for server_id, name in session.execute(statement):
            if name.strip():
                names[server_id].add(name)
    return names


def _mcp_tool_inventory(inventory, tool_name):
    registered = [entry for entry in inventory if entry["mcp_server_id"] is not None]
    legacy_ids = [entry["mcp_server_id"] for entry in registered if entry.get("tool_names") is None]
    legacy = _legacy_mcp_tool_names(legacy_ids) if legacy_ids else {}
    result = []
    for entry in inventory:
        server_id = entry["mcp_server_id"]
        if server_id is None:
            result.append(entry)
            continue
        names = entry.get("tool_names")
        if names is None:
            names = sorted(legacy.get(server_id, ()))
        result.append({**entry, "tool_names": tuple(name for name in names if not tool_name or name == tool_name)})
    return result


def _filtered_mcp_inventory(tenant, groups, server_id, server_type, resource_group=None):
    """Apply the monitoring selection to the registered server inventory."""
    inventory = mcp_server_inventory(tenant)
    if resource_group is not None:
        inventory = [entry for entry in inventory if entry["mcp_server_id"] is not None
                     and matches_resource_group(entry["group_ids"] or (), resource_group)]
    elif groups:
        inventory = [entry for entry in inventory if _mcp_group_allowed(entry["group_ids"], groups)]
    if server_id is not None:
        inventory = [entry for entry in inventory if entry["mcp_server_id"] == server_id]
    if server_type is not None:
        if server_type in ("container", "remote", "builtin"):
            inventory = [entry for entry in inventory if entry["mcp_server_type"] == server_type]
        else:
            # api_convert and unknown are fact-row types without registered inventory entries.
            inventory = []
    return inventory


def mcp_fact_constraints(tenant, groups, server_id, server_type, tool_name, resource_group, *, inventory=None):
    """Apply the same registered-service and built-in scope to daily rows and facts.

    Note that any group filter (``groups`` or ``resource_group``) implicitly
    restricts the fact query to currently registered server IDs, so rows for
    servers whose registration is gone are dropped whenever a group is selected.
    """
    criteria = []
    if groups or resource_group is not None:
        if inventory is None:
            inventory = _filtered_mcp_inventory(tenant, groups, server_id, server_type, resource_group)
        allowed = sorted({entry["mcp_server_id"] for entry in inventory if entry["mcp_server_id"] is not None})
        criteria.append({"terms": {"mcp_server_id": allowed}})
    if server_id is not None:
        criteria.append({"term": {"mcp_server_id": server_id}})
    if tool_name:
        criteria.append({"term": {"tool_name": tool_name}})
    if server_id is None and server_type == "builtin":
        criteria.append({"bool": {"should": [
            {"term": {"mcp_server_type": "builtin"}},
            {"bool": {"filter": [
                {"term": {"mcp_server_type": "api_convert"}},
                {"term": {"mcp_server_name": LOCAL_MCP_NAME}},
            ], "must_not": [{"exists": {"field": "mcp_server_id"}}]}},
        ], "minimum_should_match": 1}})
    elif server_type:
        criteria.append({"term": {"mcp_server_type": server_type}})
    return criteria


def read_mcp_tools(service, *, tenant, start: date, end: date, groups, server_id, server_type, tool_name,
                   resource_group=None, include_tool_directory=False):
    """Read published MCP daily documents and the selected registered inventory.

    Group filters restrict the Elasticsearch query to current registered server IDs.
    Detail and summary reads also resolve the current tool directory for those servers.
    """
    write_failed = service.store.has_failed_batches(tenant, "mcp_tool", start, end)
    inventory = _filtered_mcp_inventory(tenant, groups, server_id, server_type, resource_group)
    criteria = mcp_fact_constraints(tenant, groups, server_id, server_type, tool_name, resource_group,
                                    inventory=inventory)
    rows = []
    with service.publication_snapshot(tenant, "mcp_tool", start, end) as (states, point):
        published = [row for row in states if row["publish_id"]]
        if point is not None and (resource_group is None or inventory):
            for offset in range(0, len(published), 250):
                selection = {"bool": {"should": [
                    filters(tenant_id=state["tenant_id"], statistic_date=state["statistic_date"].isoformat(),
                            publish_id=str(state["publish_id"]))
                    for state in published[offset:offset + 250]
                ], "minimum_should_match": 1}}
                constraints = filters(fact_kind="mcp_tool")
                constraints["bool"]["filter"].extend(criteria)
                constraints["bool"]["filter"].append(selection)
                rows.extend(point.documents(constraints))
    available = sorted({row["statistic_date"] for row in published})
    tenants = {row["tenant_id"] for row in inventory}
    if tenant is not None:
        tenants.add(tenant)
    status = _publication_status(
        service, kind="mcp_tool", start=start, end=end, tenants=tenants,
        states=states, published=published, write_failed=write_failed,
    )
    if include_tool_directory:
        inventory = _mcp_tool_inventory(inventory, tool_name)
    return rows, inventory, available, status


def is_local_mcp_tool(row: dict) -> bool:
    return (row.get("mcp_server_id") is None
            and row.get("mcp_server_name") == LOCAL_MCP_NAME
            and row.get("mcp_server_type") in ("builtin", "api_convert"))


def mcp_tool_rows(rows, inventory=None, *, covered=False):
    """Build directory details or, when no inventory is supplied, published activity rows."""
    by_tool = defaultdict(list)
    identities = {}
    registered = {}
    for entry in inventory or ():
        names = entry.get("tool_names")
        if entry["mcp_server_id"] is None or names is None:
            continue
        server_key = (entry["tenant_id"], entry["mcp_server_id"])
        registered[server_key] = (entry["mcp_server_name"], entry["mcp_server_type"])
        for name in names:
            key = (*server_key, *registered[server_key], name)
            identities[key] = None

    for row in rows:
        server_key = (row["tenant_id"], row.get("mcp_server_id"))
        name_and_type = registered.get(server_key, (row.get("mcp_server_name"), row.get("mcp_server_type")))
        key = (*server_key, *name_and_type, row["tool_name"])
        if inventory is not None and key not in identities and not is_local_mcp_tool(row):
            continue
        by_tool[key].append(row)
        identities[key] = None

    empty_metrics = summarize_mcp_tool(()) if covered else dict.fromkeys(summarize_mcp_tool(()))
    items = []
    for key in identities:
        tenant, server, name, kind, tool = key
        items.append({
            "tenant_id": tenant, "mcp_server_id": server, "mcp_server_name": name, "mcp_server_type": kind,
            "tool_name": tool, "metrics": summarize_mcp_tool(by_tool[key]) if key in by_tool else empty_metrics,
        })
    return items


def mcp_server_rows(rows, inventory, *, covered):
    """Aggregate published MCP daily documents per (tenant, server) for the service view.

    ``active_tools`` counts the distinct tools with calls inside the requested
    window; metric sums merge across the server's tools without rounding. The
    registered inventory seeds never-called servers with empty metrics — zero
    counters once the window is covered, null counters otherwise — while rows
    keep history for servers whose registration is no longer current.
    """
    by_server = defaultdict(list)
    tools = defaultdict(set)
    identities = {}
    registered = {}
    for entry in inventory or ():
        key = (entry["tenant_id"], entry["mcp_server_id"], entry["mcp_server_name"], entry["mcp_server_type"])
        if key[1] is not None:
            registered[key[:2]] = key
        identities.setdefault(key, {"tenant_id": key[0], "mcp_server_id": key[1], "mcp_server_name": key[2],
                                    "mcp_server_type": key[3]})
    for row in rows:
        key = (row["tenant_id"], row.get("mcp_server_id"), row.get("mcp_server_name"),
               "builtin" if is_local_mcp_tool(row) else row.get("mcp_server_type"))
        key = registered.get(key[:2], key)
        by_server[key].append(row)
        tools[key].add(row["tool_name"])
        identities.setdefault(key, {"tenant_id": key[0], "mcp_server_id": key[1], "mcp_server_name": key[2],
                                    "mcp_server_type": key[3]})
    empty_metrics = summarize_mcp_tool(()) if covered else dict.fromkeys(summarize_mcp_tool(()))
    return [{**identity, "active_tools": len(tools[key]) if covered or key in by_server else None,
             "metrics": summarize_mcp_tool(by_server[key]) if key in by_server else empty_metrics}
            for key, identity in identities.items()]


def mcp_server_catalog(tenant: str | None, groups: list[int] | None = None) -> list[dict]:
    """List MCP servers for filter dropdowns, including never-called ones.

    The type here is a coarse container/remote split for display only; fact
    rows carry the authoritative normalized ``mcp_server_type``. The view is a
    projection of ``mcp_server_inventory``: an active group filter keeps only
    servers explicitly configured for the requested groups, and the per-tenant
    local endpoint collapses into one selectable entry. This is a
    registered-inventory view: the summary endpoint's ``current_service_count``
    reports the same registered scope, while its ``service_count`` additionally
    keeps published history for servers whose registration is no longer current.

    Registered services carry the DB-derived ``tool_names`` directory
    (registry snapshot with the tool-table cache as the legacy fallback), so
    monitoring filters never depend on live MCP server connectivity. The
    tenant-local endpoint keeps no directory: converted tools come from the
    local server config, not the registry.
    """
    servers = []
    builtin = None
    for entry in _mcp_tool_inventory(mcp_server_inventory(tenant), None):
        if groups and not _mcp_group_allowed(entry["group_ids"], groups):
            continue
        server_id = entry["mcp_server_id"]
        if server_id is None and builtin is not None:
            builtin["instance_count"] += 1
            continue
        group_ids = entry["group_ids"]
        server = {"service_id": server_id, "name": entry["mcp_server_name"],
                  "type": entry["mcp_server_type"],
                  "group_ids": None if group_ids is None else list(group_ids)}
        if server_id is None:
            server["instance_count"] = 1
            builtin = server
        else:
            server["tool_names"] = list(entry["tool_names"])
        servers.append(server)
    return servers


def mcp_services_by_tenant(tenant: str | None) -> list[dict]:
    """Count registered remote/container MCP servers per tenant for the overview card.

    Registered inventory only: the tenant-local endpoint is intentionally
    excluded because every tenant carries one.
    """
    statement = (select(McpRecord.tenant_id, func.count().label("service_count"))
                 .where(McpRecord.delete_flag == "N").group_by(McpRecord.tenant_id))
    if tenant is not None:
        statement = statement.where(McpRecord.tenant_id == tenant)
    with get_db_session() as session:
        return [dict(row) for row in session.execute(statement).mappings()]

def skill_catalog(tenant: str | None) -> list[dict]:
    columns = (SkillInfo.tenant_id, SkillInfo.skill_id, SkillInfo.skill_name, SkillInfo.source)
    statement = select(*columns).where(SkillInfo.delete_flag != "Y", SkillInfo.tenant_id.is_not(None))
    if tenant is not None:
        statement = statement.where(SkillInfo.tenant_id == tenant)
    with get_db_session() as session:
        return [dict(row) for row in session.execute(statement).mappings()]


def read_skills(service, *, tenant, start: date, end: date, groups, skill_id, skill_name, resource_group=None):
    scoped = group_scope_ids(tenant, "skill", resource_group) if resource_group is not None else None
    write_failed = service.store.has_failed_batches(tenant, "skill", start, end)
    rows, states, published = _read_published_rows(
        service, tenant=tenant, kind="skill", start=start, end=end,
        initiator_group_ids=groups, skill_id=skill_id, skill_name=skill_name,
        **({"resource_scope": ("skill_id", scoped)} if scoped is not None else {}),
    )
    available = sorted({row["statistic_date"] for row in published})
    inventory = [dict(row, skill_id=str(row["skill_id"])) for row in skill_catalog(tenant)
                 if (skill_id is None or str(row["skill_id"]) == str(skill_id))
                 and (skill_name is None or row["skill_name"] == skill_name)]
    if scoped is not None:
        inventory = [row for row in inventory if row.get("skill_id") in scoped]
    tenants = {row["tenant_id"] for row in inventory}
    if tenant is not None:
        tenants.add(tenant)
    status = _publication_status(
        service, kind="skill", start=start, end=end, tenants=tenants,
        states=states, published=published, write_failed=write_failed,
    )
    return rows, inventory, available, status


def skill_rows(rows, inventory, *, covered):
    by_skill = defaultdict(list)
    identities = {(row["tenant_id"], row["skill_id"]): row for row in inventory}
    for row in rows:
        raw_skill_id = row.get("skill_id")
        if raw_skill_id is None:
            continue
        key = row["tenant_id"], str(raw_skill_id)
        by_skill[key].append(row)
        identities.setdefault(key, {"tenant_id": key[0], "skill_id": key[1],
                                    "skill_name": row.get("skill_name")})
    result = []
    for key, skill in identities.items():
        usage_rows = by_skill.get(key, ())
        usage_count = sum(row.get("usage_count", 0) for row in usage_rows)
        result.append({**skill, "metrics": {"usage_count": usage_count}
                       if covered or key in by_skill else None})
    return result


def skill_metric_value(row):
    return (row["metrics"] or {}).get("usage_count")
