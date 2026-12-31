# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Operations monitoring HTTP routes."""

import logging
from base64 import urlsafe_b64decode, urlsafe_b64encode
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from hmac import digest
from struct import error as StructError
from struct import pack, unpack
from typing import Annotated, Literal

import jwt
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from contracts.monitoring.events import McpServerType
from pydantic import BaseModel, Field

from web.server.northbound import is_northbound_path
from web.server.request_context import get_request_id
from contracts.access.authentication import AuthenticatedIdentity, CredentialKind
from contracts.constants.environment import JWT_SECRET
from contracts.errors.exceptions import UnauthorizedError
from permission.identity.context import trusted_identity
from permission.identity.token_codec import is_local_session_id
from infrastructure.rdb.account_access import filter_tenant_group_ids
from permission.authentication.session import authenticate, extract_session_id_from_authorization
from ops.services.monitoring.agent_tokens import read_agent_tokens
from ops.services.monitoring.compaction import read_compaction
from ops.services.monitoring.latency import METRICS, LatencyMetric, read_latency_percentiles, read_page_latency
from ops.services.monitoring.named_token_usage import read_named_token_usage
from ops.services.monitoring.mcp_tool import summarize as summarize_mcp_tool
from ops.services.monitoring.model import summarize
from ops.services.monitoring.query import (
    ResourceGroup,
    days_inclusive,
    historical_agent_metadata,
    is_local_mcp_tool,
    mcp_server_catalog,
    mcp_server_rows,
    mcp_services_by_tenant,
    mcp_tool_rows,
    metric_value,
    model_rows,
    read_agent_views,
    read_agents,
    read_mcp_tools,
    read_models,
    read_skills,
    read_token_usage,
    skill_metric_value,
    skill_rows,
)
from permission.authorization.models import CurrentUser
from permission.operations.scope import operations_scope

logger = logging.getLogger(__name__)
ops_router = APIRouter(prefix="/ops/v1/monitoring", tags=["model monitoring"])
Metric = Literal["request_count", "total_tokens", "error_rate", "avg_duration_ms", "avg_ttft_ms",
                 "avg_generation_rate"]
PositiveResourceId = Annotated[int, Field(gt=0, le=2**31 - 1)]
ResourceGroupQuery = Annotated[str | None, Query(pattern=r"^(ungrouped|[1-9][0-9]{0,9})$")]
AgentMetric = Literal["execution_count", "avg_duration_ms", "avg_ttft_ms", "total_tokens", "success_rate"]
ToolMetric = Literal["request_count", "error_rate", "avg_duration_ms"]


class MonitoringSelection(BaseModel):
    tenant_id: str | None
    start_date: date
    end_date: date
    group_ids: list[int]
    resource_group: str | None = None


class Selection(MonitoringSelection):
    model_id: int | None
    model_type: str | None
    skill_id: str | None = None
    skill_name: str | None = None


class AgentSelection(MonitoringSelection):
    agent_id: int | None


def _validate_range(start_date: date, end_date: date, group_ids: list[int] | None) -> None:
    if not 0 <= (end_date - start_date).days < 366 or any(group <= 0 for group in group_ids or ()):
        raise HTTPException(422, "Invalid monitoring date range or group ID")


def selection(start_date: date, end_date: date, tenant_id: str | None = None,
              group_ids: Annotated[list[int] | None, Query(max_length=100)] = None,
              resource_group: ResourceGroupQuery = None,
              model_id: Annotated[int | None, Query(gt=0)] = None, model_type: str | None = None,
              skill_id: str | None = None, skill_name: str | None = None):
    _validate_range(start_date, end_date, group_ids)
    return Selection(tenant_id=tenant_id, start_date=start_date, end_date=end_date, group_ids=group_ids or [],
                     resource_group=resource_group, model_id=model_id, model_type=model_type, skill_id=skill_id,
                     skill_name=skill_name)


class OpsPrincipal:
    """Lane-resolved caller: API-key identity on northbound mounts, session user otherwise."""

    __slots__ = ("identity", "kind", "user")

    def __init__(self, *, kind: str, user: CurrentUser | None = None,
                 identity: AuthenticatedIdentity | None = None):
        self.kind = kind
        self.user = user
        self.identity = identity


def _request_path(request: Request) -> str:
    scope_path = request.scope.get("path") if request is not None else ""
    return scope_path or (request.url.path if request is not None else "")


def _submit_api_key_usage(principal: AuthenticatedIdentity, request: Request) -> None:
    """Queue usage accounting on this process's control-io lane; fail-open.

    The ops process owns its own thread manager, so the accounting lands on
    ``app.state.thread_manager`` instead of the management config manager.
    The writer itself is the shared Web-layer function, so the ledger stays
    identical to the management gates' without importing management source.
    """
    from nexent.core.concurrency import ManagedTaskSpec

    from web.server.northbound import record_api_key_usage

    manager = getattr(request.app.state, "thread_manager", None)
    if manager is None:
        return
    try:
        manager.submit("control-io", ManagedTaskSpec(task_name="record-api-key-usage", owner="ops"),
                       record_api_key_usage, principal, request)
    except Exception as exc:
        logger.warning("API key usage accounting dropped: %s", exc)


def _resolve_session_user(request: Request, authorization: str | None) -> CurrentUser:
    """Resolve the session user the way FastAPI would, honoring dependency overrides.

    The principal dependency calls ``authenticate`` directly, so the same
    ``dependency_overrides`` lookup FastAPI applies is mirrored here; test
    fixtures that override ``authenticate`` keep working unchanged. Overrides
    declaring their own parameters are not supported at this call site.
    """
    override = request.app.dependency_overrides.get(authenticate)
    if override is not None:
        return override()
    return authenticate(authorization, _credentials=None)


def ops_principal(request: Request, authorization: str | None = Header(None)) -> OpsPrincipal:
    """Single identity dependency for both mounts of the monitoring router.

    ``/nb`` requests are northbound API-key callers. The gateway is the only
    path to that surface (its credential policy verifies the API key at the
    edge and never lets /nb traffic bypass authentication), so the principal
    is the gateway-signed identity verified by this app's identity middleware
    — the same ``trusted_identity`` read the runtime voice routes use. Usage
    is accounted here, so business code never participates in accounting.
    Every other path keeps the browser session.
    """
    if is_northbound_path(_request_path(request)):
        record = trusted_identity()
        if record is None or record.get("kind") != CredentialKind.API_KEY.value:
            raise UnauthorizedError("Northbound monitoring requires a gateway-verified API key")
        if not record.get("user_id") or not record.get("tenant_id"):
            raise UnauthorizedError("Authenticated principal is incomplete")
        principal = AuthenticatedIdentity(
            user_id=record["user_id"], tenant_id=record["tenant_id"],
            token_id=record.get("token_id"), kind=CredentialKind.API_KEY,
        )
        request.state.authenticated_identity = principal
        request.state.request_id = get_request_id(request)
        _submit_api_key_usage(principal, request)
        return OpsPrincipal(kind="api_key", identity=principal)
    return OpsPrincipal(kind="session", user=_resolve_session_user(request, authorization))


def ops_scoped_tenant(principal: OpsPrincipal, tenant_id: str | None = None,
                      permission: str = "ops.dashboard:read") -> str | None:
    """One tenant resolution per lane: northbound callers are locked to their key's tenant."""
    if principal.kind == "api_key":
        locked = principal.identity.tenant_id
        if tenant_id is not None and tenant_id != locked:
            raise HTTPException(403, "Northbound monitoring is limited to the API key's tenant")
        return locked
    return operations_scope(principal.user, tenant_id, permission)


async def nb_action_guard(request: Request,
                          principal: Annotated[OpsPrincipal, Depends(ops_principal)]) -> None:
    """Per-tenant rate limit for northbound action routes; query routes stay unthrottled."""
    if principal.kind == "api_key":
        from web.server.northbound import check_and_consume_rate_limit

        await check_and_consume_rate_limit(principal.identity.tenant_id)


def ops_tenant(scope: Annotated[Selection, Depends(selection)],
               principal: Annotated[OpsPrincipal, Depends(ops_principal)]):
    return ops_scoped_tenant(principal, scope.tenant_id)


def _resource_group(scope, tenant: str | None) -> ResourceGroup | None:
    selected = scope.resource_group
    if selected is None:
        return None
    if tenant is None or scope.group_ids:
        raise HTTPException(422, "Resource group requires a tenant and a single group filter")
    if selected == "ungrouped":
        return selected
    group_id = int(selected)
    if group_id > 2**31 - 1:
        raise HTTPException(422, "Invalid resource group")
    if not filter_tenant_group_ids([group_id], tenant):
        raise HTTPException(404, "Resource group not found in tenant")
    return group_id


@ops_router.get("/latency-percentiles")
def latency_percentiles(
    request: Request, principal: Annotated[OpsPrincipal, Depends(ops_principal)],
    metric: LatencyMetric, start_date: date, end_date: date, tenant_id: str | None = None,
    resource_group: ResourceGroupQuery = None, agent_id: PositiveResourceId | None = None,
    model_id: PositiveResourceId | None = None, server_id: PositiveResourceId | None = None,
    server_type: McpServerType | None = None, tool_name: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
):
    tenant = ops_scoped_tenant(principal, tenant_id)
    _validate_range(start_date, end_date, None)
    kind, _ = METRICS[metric]
    if ((agent_id is not None and kind != "agent") or (model_id is not None and kind != "model")
            or (kind != "mcp_tool" and any(value is not None for value in (server_id, server_type, tool_name)))
            or (kind == "model" and resource_group is not None)):
        raise HTTPException(422, "Resource filters do not match the latency metric")
    scope = MonitoringSelection(tenant_id=tenant_id, start_date=start_date, end_date=end_date, group_ids=[],
                                resource_group=resource_group)
    group = _resource_group(scope, tenant)
    service = getattr(request.app.state, "monitoring", None)
    if service is None:
        raise HTTPException(503, "Latency percentiles are unavailable")
    try:
        data = read_latency_percentiles(
            service, metric=metric, tenant=tenant, start=start_date, end=end_date, resource_group=group,
            agent_id=agent_id, model_id=model_id, server_id=server_id, server_type=server_type, tool_name=tool_name,
        )
    except Exception as error:
        logger.warning("Latency percentile query failed error=%s", type(error).__name__)
        raise HTTPException(503, "Latency percentiles are temporarily unavailable") from None
    return {"data": data}


def _read(request, scope, tenant):
    service = getattr(request.app.state, "monitoring", None)
    if service is None:
        raise HTTPException(503, "Model monitoring is unavailable")
    try:
        return read_models(service, tenant=tenant, start=scope.start_date, end=scope.end_date,
                           groups=scope.group_ids, model_id=scope.model_id, model_type=scope.model_type)
    except Exception as error:
        logger.warning("Model monitoring query failed error=%s", type(error).__name__)
        raise HTTPException(503, "Model monitoring is temporarily unavailable") from None


def _sort_names(items, get_name, descending):
    named = [item for item in items if get_name(item)]
    unnamed = [item for item in items if not get_name(item)]
    return sorted(named, key=lambda item: get_name(item).casefold(), reverse=descending) + unnamed


def _items(rows, catalog, status, metric, search="", descending=True):
    items = model_rows(rows, catalog, covered=status["coverage_state"] == "covered")
    items = [item for item in items if search.casefold() in
             (item.get("display_name") or item.get("model_name") or "").casefold()]
    items.sort(key=lambda item: (item["tenant_id"], item["model_id"]))
    if metric == "name":
        return _sort_names(items, lambda item: item.get("display_name") or item.get("model_name"), descending)
    present = [item for item in items if metric_value(item, metric) is not None]
    missing = [item for item in items if metric_value(item, metric) is None]
    return sorted(present, key=lambda item: metric_value(item, metric), reverse=descending) + missing


def _latency_page(request, scope, tenant, items, metric, **resource_filters):
    if metric is None or not items:
        return items
    resource_group = _resource_group(scope, tenant)
    try:
        return read_page_latency(
            request.app.state.monitoring, metric=metric, tenant=tenant,
            start=scope.start_date, end=scope.end_date, rows=items, resource_group=resource_group,
            groups=scope.group_ids, **resource_filters,
        )
    except Exception as error:
        logger.warning("Resource latency percentile query failed error=%s", type(error).__name__)
        return [{**item, "latency_percentiles": None} for item in items]


@ops_router.get("/models")
def models(request: Request, scope: Annotated[Selection, Depends(selection)],
           tenant: Annotated[str | None, Depends(ops_tenant)],
           page: Annotated[int, Query(ge=1)] = 1, page_size: Annotated[int, Query(ge=1, le=100)] = 20,
           search: Annotated[str, Query(max_length=100)] = "", sort_by: Metric | Literal["name"] = "request_count",
           descending: bool = True, latency_metric: Literal["model_duration", "model_ttft"] | None = None):
    rows, catalog, _, status = _read(request, scope, tenant)
    items = _items(rows, catalog, status, sort_by, search, descending)
    start = (page - 1) * page_size
    results = _latency_page(request, scope, tenant, items[start:start + page_size], latency_metric,
                           model_type=scope.model_type)
    return {"data": {"items": results, "total": len(items)}, **status}


@ops_router.get("/models/summary")
def summary(request: Request, scope: Annotated[Selection, Depends(selection)],
            tenant: Annotated[str | None, Depends(ops_tenant)]):
    rows, catalog, available, status = _read(request, scope, tenant)
    values = summarize(rows) if available else dict.fromkeys(summarize(()))
    return {"data": {"current_model_count": len(catalog), **values}, **status}


@ops_router.get("/models/rankings")
def rankings(request: Request, scope: Annotated[Selection, Depends(selection)],
             tenant: Annotated[str | None, Depends(ops_tenant)],
             metric: Literal["request_count", "total_tokens"] = "request_count"):
    rows, catalog, _, status = _read(request, scope, tenant)
    items = _items(rows, catalog, status, metric)
    return {"data": [item for item in items if metric_value(item, metric) is not None][:5], **status}


@ops_router.get("/models/trends")
def trends(request: Request, scope: Annotated[Selection, Depends(selection)],
           tenant: Annotated[str | None, Depends(ops_tenant)]):
    rows, _, available, status = _read(request, scope, tenant)
    by_date = {}
    for row in rows:
        by_date.setdefault(row["statistic_date"], []).append(row)
    published = set(available)
    missing_metrics = dict.fromkeys(summarize(()))
    history = []
    for day in days_inclusive(scope.start_date, scope.end_date):
        metrics = summarize(by_date.get(day.isoformat(), ())) if day in published else missing_metrics
        history.append({"statistic_date": day, **metrics})
    return {"data": history, **status}


def _read_skill(request, scope, tenant):
    resource_group = _resource_group(scope, tenant)
    service = getattr(request.app.state, "monitoring", None)
    if service is None:
        raise HTTPException(503, "Skill monitoring is unavailable")
    try:
        return read_skills(service, tenant=tenant, start=scope.start_date, end=scope.end_date,
                           groups=scope.group_ids, skill_id=scope.skill_id, skill_name=scope.skill_name,
                           resource_group=resource_group)
    except Exception as error:
        logger.warning("Skill monitoring query failed error=%s", type(error).__name__)
        raise HTTPException(503, "Skill monitoring is temporarily unavailable") from None


def _skill_items(rows, catalog, status, search="", descending=True, sort_by="usage_count"):
    items = skill_rows(rows, catalog, covered=status["coverage_state"] == "covered")
    needle = search.casefold()
    items = [item for item in items if needle in (item.get("skill_name") or "").casefold()]
    items.sort(key=lambda item: (item["tenant_id"] or "", item["skill_id"]))
    if sort_by == "name":
        return _sort_names(items, lambda item: item.get("skill_name"), descending)
    present = [item for item in items if skill_metric_value(item) is not None]
    missing = [item for item in items if skill_metric_value(item) is None]
    return sorted(present, key=skill_metric_value, reverse=descending) + missing


@ops_router.get("/skills", tags=["skill monitoring"])
def skills(request: Request, scope: Annotated[Selection, Depends(selection)],
           tenant: Annotated[str | None, Depends(ops_tenant)],
           page: Annotated[int, Query(ge=1)] = 1, page_size: Annotated[int, Query(ge=1, le=100)] = 20,
           search: Annotated[str, Query(max_length=100)] = "", descending: bool = True,
           sort_by: Literal["usage_count", "name"] = "usage_count"):
    rows, catalog, _, status = _read_skill(request, scope, tenant)
    items = _skill_items(rows, catalog, status, search, descending, sort_by)
    start = (page - 1) * page_size
    return {"data": {"items": items[start:start + page_size], "total": len(items)}, **status}


@ops_router.get("/skills/summary", tags=["skill monitoring"])
def skill_summary(request: Request, scope: Annotated[Selection, Depends(selection)],
                  tenant: Annotated[str | None, Depends(ops_tenant)]):
    rows, catalog, _, status = _read_skill(request, scope, tenant)
    items = skill_rows(rows, catalog, covered=status["coverage_state"] == "covered")
    return {"data": {"current_skill_count": len(catalog),
                      "usage_count": sum(skill_metric_value(item) or 0 for item in items),
                      "skill_count": sum(skill_metric_value(item) is not None for item in items)}, **status}


@ops_router.get("/skills/rankings", tags=["skill monitoring"])
def skill_rankings(request: Request, scope: Annotated[Selection, Depends(selection)],
                   tenant: Annotated[str | None, Depends(ops_tenant)]):
    rows, catalog, _, status = _read_skill(request, scope, tenant)
    items = _skill_items(rows, catalog, status)
    return {"data": [item for item in items if skill_metric_value(item) is not None][:5], **status}


@ops_router.get("/skills/trends", tags=["skill monitoring"])
def skill_trends(request: Request, scope: Annotated[Selection, Depends(selection)],
                 tenant: Annotated[str | None, Depends(ops_tenant)]):
    rows, _, available, status = _read_skill(request, scope, tenant)
    by_date = defaultdict(int)
    for row in rows:
        by_date[row["statistic_date"]] += row.get("usage_count", 0)
    published = set(available)
    history = [{"statistic_date": day,
                "usage_count": by_date.get(day.isoformat(), 0) if day in published else None}
               for day in days_inclusive(scope.start_date, scope.end_date)]
    return {"data": history, **status}


def agent_selection(
    start_date: date, end_date: date,
    tenant_id: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
    group_ids: Annotated[list[PositiveResourceId] | None, Query(max_length=100)] = None,
    resource_group: ResourceGroupQuery = None,
    agent_id: Annotated[int | None, Query(gt=0, le=2**31 - 1)] = None,
):
    _validate_range(start_date, end_date, group_ids)
    return AgentSelection(tenant_id=tenant_id, start_date=start_date, end_date=end_date,
                          group_ids=group_ids or [], resource_group=resource_group, agent_id=agent_id)


@ops_router.get("/token-usage/summary")
def token_usage_summary(
    request: Request, principal: Annotated[OpsPrincipal, Depends(ops_principal)],
    start_date: date, end_date: date, tenant_id: Annotated[str, Query(min_length=1, max_length=100)],
):
    tenant = ops_scoped_tenant(principal, tenant_id)
    _validate_range(start_date, end_date, None)
    service = getattr(request.app.state, "monitoring", None)
    if service is None:
        raise HTTPException(503, "Token usage monitoring is unavailable")
    try:
        return read_token_usage(service, tenant=tenant, start=start_date, end=end_date)
    except Exception as error:
        logger.warning("Token usage query failed error=%s", type(error).__name__)
        raise HTTPException(503, "Token usage is temporarily unavailable") from None


def named_token_selection(
    principal: Annotated[OpsPrincipal, Depends(ops_principal)], start_date: date, end_date: date,
    tenant_id: Annotated[str, Query(min_length=1, max_length=100)], resource_group: ResourceGroupQuery = None,
) -> MonitoringSelection:
    if principal.kind != "session":
        raise HTTPException(403, "Named Token usage requires an operations session")
    tenant = ops_scoped_tenant(principal, tenant_id)
    _validate_range(start_date, end_date, None)
    return MonitoringSelection(tenant_id=tenant, start_date=start_date, end_date=end_date,
                               group_ids=[], resource_group=resource_group)


def _named_token_result(request: Request, scope: MonitoringSelection, **selection):
    group = _resource_group(scope, scope.tenant_id)
    service = getattr(request.app.state, "monitoring", None)
    if service is None:
        raise HTTPException(503, "Token usage monitoring is unavailable")
    session_id = extract_session_id_from_authorization(request.headers.get("Authorization"))
    try:
        result = read_named_token_usage(
            service, tenant=scope.tenant_id, start=scope.start_date, end=scope.end_date,
            group=group, cas_viewer=bool(session_id) and not is_local_session_id(session_id), **selection,
        )
    except Exception as error:
        logger.warning("Named Token usage query failed error=%s", type(error).__name__)
        raise HTTPException(503, "Token usage is temporarily unavailable") from None
    if result is None:
        raise HTTPException(404, "User not found in this scope")
    return result


@ops_router.get("/token-usage/users")
def token_usage_users(
    request: Request, scope: Annotated[MonitoringSelection, Depends(named_token_selection)],
    search: Annotated[str, Query(max_length=255)] = "",
    page: Annotated[int, Query(ge=1, le=2**31 - 1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    return _named_token_result(request, scope, search=search, page=page, page_size=page_size)


@ops_router.get("/token-usage/users/{user_id}")
def token_usage_user_detail(
    request: Request, scope: Annotated[MonitoringSelection, Depends(named_token_selection)], user_id: str,
):
    if not 1 <= len(user_id) <= 100:
        raise HTTPException(422, "Invalid user ID")
    return _named_token_result(request, scope, user_id=user_id)


@ops_router.get("/compaction/summary")
def compaction_summary(request: Request, principal: Annotated[OpsPrincipal, Depends(ops_principal)],
                       scope: Annotated[AgentSelection, Depends(agent_selection)]):
    tenant = ops_scoped_tenant(principal, scope.tenant_id)
    if scope.group_ids:
        raise HTTPException(422, "Select a resource group for compaction monitoring")
    resource_group = _resource_group(scope, tenant)
    service = getattr(request.app.state, "monitoring", None)
    if service is None:
        raise HTTPException(503, "Context compaction monitoring is unavailable")
    try:
        return read_compaction(
            service, tenant=tenant, start=scope.start_date, end=scope.end_date,
            agent_id=scope.agent_id, resource_group=resource_group,
        )
    except Exception as error:
        logger.warning("Context compaction query failed error=%s", type(error).__name__)
        raise HTTPException(503, "Context compaction monitoring is temporarily unavailable") from None


@ops_router.get("/agents/summary", tags=["agent monitoring"])
def agent_summary(request: Request, scope: Annotated[AgentSelection, Depends(agent_selection)],
                  principal: Annotated[OpsPrincipal, Depends(ops_principal)]):
    tenant = ops_scoped_tenant(principal, scope.tenant_id)
    resource_group = _resource_group(scope, tenant)
    service = getattr(request.app.state, "monitoring", None)
    if service is None:
        raise HTTPException(503, "Agent monitoring is unavailable")
    try:
        values, status = read_agents(service, tenant=tenant, start=scope.start_date, end=scope.end_date,
                                     groups=scope.group_ids, agent_id=scope.agent_id, resource_group=resource_group)
        token_usage = read_agent_tokens(service, tenant=tenant, start=scope.start_date, end=scope.end_date,
                                        groups=scope.group_ids, agent_id=scope.agent_id, resource_group=resource_group)
    except Exception as error:
        logger.warning("Agent monitoring query failed error=%s", type(error).__name__)
        raise HTTPException(503, "Agent monitoring is temporarily unavailable") from None
    return {"data": values, **status, "tokens": token_usage.tokens, "token_status": token_usage.status}


def _read_agent_views(request, scope, principal, *, include_tokens=True):
    tenant = ops_scoped_tenant(principal, scope.tenant_id)
    resource_group = _resource_group(scope, tenant)
    service = getattr(request.app.state, "monitoring", None)
    if service is None:
        raise HTTPException(503, "Agent monitoring is unavailable")
    try:
        items, current_count, history, status = read_agent_views(
            service, tenant=tenant, start=scope.start_date, end=scope.end_date,
            groups=scope.group_ids, agent_id=scope.agent_id, resource_group=resource_group,
        )
        if not include_tokens:
            return items, current_count, history, status
        resources = {(item["tenant_id"], item["agent_id"]): dict(item) for item in items}
        token_usage = read_agent_tokens(service, tenant=tenant, start=scope.start_date, end=scope.end_date,
                                        groups=scope.group_ids, agent_id=scope.agent_id, identities=resources,
                                        resource_group=resource_group)
        for key, usage in token_usage.agents.items():
            resources.setdefault(key, {"tenant_id": key[0], "agent_id": key[1], "is_current": False, "metrics": None})
            resources[key].update(usage)
        # Token-only historical identities still need labels for deleted Agents.
        unnamed = [key for key, item in resources.items() if "name" not in item]
        for key, meta in historical_agent_metadata(unnamed).items():
            resources[key].update(meta)
        history = [{**row, **token_usage.days[row["statistic_date"]]} for row in history]
        return list(resources.values()), current_count, history, {**status, "token_status": token_usage.status}
    except Exception as error:
        logger.warning("Agent monitoring view failed error=%s", type(error).__name__)
        raise HTTPException(503, "Agent monitoring is temporarily unavailable") from None


def _agent_metric_value(item, metric):
    if metric == "total_tokens":
        return metric_value({"metrics": item.get("tokens")}, metric)
    return metric_value(item, metric)


def _agent_items(items, metric, search="", descending=True):
    needle = search.casefold()
    items = [item for item in items if any(needle in (item.get(name) or "").casefold()
                                         for name in ("name", "display_name"))]
    items.sort(key=lambda item: (item["tenant_id"], item["agent_id"]))
    if metric == "name":
        return _sort_names(items, lambda item: item.get("display_name") or item.get("name"), descending)
    present = [item for item in items if _agent_metric_value(item, metric) is not None]
    missing = [item for item in items if _agent_metric_value(item, metric) is None]
    return sorted(present, key=lambda item: _agent_metric_value(item, metric), reverse=descending) + missing


@ops_router.get("/agents", tags=["agent monitoring"])
def agents(request: Request, scope: Annotated[AgentSelection, Depends(agent_selection)],
           principal: Annotated[OpsPrincipal, Depends(ops_principal)],
           page: Annotated[int, Query(ge=1)] = 1, page_size: Annotated[int, Query(ge=1, le=100)] = 20,
           search: Annotated[str, Query(max_length=100)] = "", sort_by: AgentMetric | Literal["name"] = "execution_count",
           descending: bool = True, latency_metric: Literal["agent_duration", "agent_ttft"] | None = None):
    items, current_count, _, status = _read_agent_views(request, scope, principal)
    items = _agent_items(items, sort_by, search, descending)
    start = (page - 1) * page_size
    results = items[start:start + page_size]
    if latency_metric is not None:
        tenant = ops_scoped_tenant(principal, scope.tenant_id)
        results = _latency_page(request, scope, tenant, results, latency_metric)
    return {"data": {"items": results, "total": len(items),
                     "current_agent_count": current_count}, **status}


@ops_router.get("/agents/trends", tags=["agent monitoring"])
def agent_trends(request: Request, scope: Annotated[AgentSelection, Depends(agent_selection)],
                 principal: Annotated[OpsPrincipal, Depends(ops_principal)]):
    _, _, history, status = _read_agent_views(request, scope, principal)
    return {"data": history, **status}


@ops_router.get("/agents/rankings", tags=["agent monitoring"])
def agent_rankings(request: Request, scope: Annotated[AgentSelection, Depends(agent_selection)],
                   principal: Annotated[OpsPrincipal, Depends(ops_principal)],
                   metric: Literal["execution_count", "total_tokens", "success_rate"] = "execution_count"):
    items, _, _, status = _read_agent_views(request, scope, principal, include_tokens=metric == "total_tokens")
    ordered = _agent_items(items, metric)
    ranked = [item for item in ordered if _agent_metric_value(item, metric) is not None][:5]
    if metric == "success_rate":
        ranked = [{**item, "metrics": {**item["metrics"], "success_sample_count":
                   item["metrics"]["succeeded_count"] + item["metrics"]["failed_count"]}} for item in ranked]
    return {"data": ranked, **status}


class RefreshSelection(BaseModel):
    tenant_id: str | None = None
    start_date: date
    end_date: date


def _refresh_key(kind="model"):
    return digest(JWT_SECRET.encode(), f"ops-{kind}-monitoring-refresh".encode(), sha256)


@ops_router.post("/models/refresh", status_code=202)
def refresh_models(request: Request, scope: RefreshSelection,
                   principal: Annotated[OpsPrincipal, Depends(ops_principal)]):
    tenant = ops_scoped_tenant(principal, scope.tenant_id, permission="ops.dashboard:update")
    if tenant is None or not 0 <= (scope.end_date - scope.start_date).days < 366:
        raise HTTPException(422, "Refresh requires a single tenant and a valid date range")
    service = getattr(request.app.state, "monitoring", None)
    if service is None or not JWT_SECRET:
        raise HTTPException(503, "Model monitoring refresh is unavailable")
    try:
        rows = service.store.states(tenant, "model", scope.start_date, scope.end_date)
    except Exception:
        raise HTTPException(503, "Model monitoring refresh is temporarily unavailable") from None
    revisions = {row["statistic_date"].isoformat(): row["source_revision"] for row in rows}
    dates = [day.isoformat() for day in days_inclusive(scope.start_date, scope.end_date)]
    missing_dates = [day for day in dates if day not in revisions]
    if missing_dates:
        raise HTTPException(409, {"code": "MONITORING_DATES_UNCOVERED", "missing_dates": missing_dates})
    now = datetime.now(timezone.utc)
    # Keep the path-sized token bounded even with a full year of PostgreSQL BIGINT revisions.
    revision_bytes = pack(f"!{len(dates)}Q", *(revisions[day] for day in dates))
    token = jwt.encode({
        "aud": "ops-model-monitoring-refresh", "tenant": tenant,
        "start": scope.start_date.isoformat(), "end": scope.end_date.isoformat(),
        "revisions": {},  # An older worker can report the target as uncovered during a rollout.
        "revision_bytes": urlsafe_b64encode(revision_bytes).decode("ascii"),
        "requested": now.timestamp(), "exp": now + timedelta(minutes=10),
    }, _refresh_key("model"), algorithm="HS256")
    return {"data": {"refresh_id": token, "status": "queued"}}


@ops_router.get("/models/refreshes/{refresh_id}")
def model_refresh_status(request: Request, refresh_id: str,
                         principal: Annotated[OpsPrincipal, Depends(ops_principal)]):
    service = getattr(request.app.state, "monitoring", None)
    if service is None or not JWT_SECRET:
        raise HTTPException(503, "Model monitoring refresh is unavailable")
    try:
        target = jwt.decode(refresh_id, _refresh_key("model"), algorithms=["HS256"], audience="ops-model-monitoring-refresh")
        tenant_id = target["tenant"]
        start, end = date.fromisoformat(target["start"]), date.fromisoformat(target["end"])
        if not 0 <= (end - start).days < 366:
            raise ValueError("Invalid signed refresh date range")
        dates = [day.isoformat() for day in days_inclusive(start, end)]
        encoded = target.get("revision_bytes")
        if encoded is None:
            revisions = target["revisions"]
            if not isinstance(revisions, dict):
                raise ValueError("Invalid signed refresh revisions")
        else:
            versions = unpack(f"!{len(dates)}Q", urlsafe_b64decode(encoded))
            revisions = dict(zip(dates, versions, strict=True))
    except (jwt.InvalidTokenError, KeyError, TypeError, ValueError, StructError):
        raise HTTPException(404, "Monitoring refresh was not found") from None
    if principal.kind == "api_key" and tenant_id != principal.identity.tenant_id:
        # A foreign tenant's token stays indistinguishable from a missing one.
        raise HTTPException(404, "Monitoring refresh was not found")
    tenant = ops_scoped_tenant(principal, tenant_id, permission="ops.dashboard:update")
    try:
        rows = service.store.states(tenant, "model", start, end)
    except Exception:
        raise HTTPException(503, "Model monitoring refresh is temporarily unavailable") from None
    available = {row["statistic_date"].isoformat(): row["published_source_revision"] for row in rows}
    if set(dates) - (available.keys() & revisions.keys()):
        status = "uncovered"
    elif all(available[day] is not None and available[day] >= revisions[day] for day in dates):
        status = "completed"
    else:
        elapsed = datetime.now(timezone.utc).timestamp() - target["requested"]
        status = "timed_out" if elapsed >= 5 else "running"
    snapshot_at = min((row["source_snapshot_at"] for row in rows if row["source_snapshot_at"]), default=None)
    return {"data": {"status": status, "data_as_of": snapshot_at}}


@ops_router.post("/skills/refresh", status_code=202, tags=["skill monitoring"])
def refresh_skills(request: Request, scope: RefreshSelection,
                   principal: Annotated[OpsPrincipal, Depends(ops_principal)]):
    tenant = ops_scoped_tenant(principal, scope.tenant_id, permission="ops.dashboard:update")
    if tenant is None or not 0 <= (scope.end_date - scope.start_date).days < 366:
        raise HTTPException(422, "Refresh requires a single tenant and a valid date range")
    service = getattr(request.app.state, "monitoring", None)
    if service is None or not JWT_SECRET:
        raise HTTPException(503, "Skill monitoring refresh is unavailable")
    try:
        rows = service.store.states(tenant, "skill", scope.start_date, scope.end_date)
    except Exception:
        raise HTTPException(503, "Skill monitoring refresh is temporarily unavailable") from None
    revisions = {row["statistic_date"].isoformat(): row["source_revision"] for row in rows}
    dates = [day.isoformat() for day in days_inclusive(scope.start_date, scope.end_date)]
    missing_dates = [day for day in dates if day not in revisions]
    if missing_dates:
        raise HTTPException(409, {"code": "MONITORING_DATES_UNCOVERED", "missing_dates": missing_dates})
    now = datetime.now(timezone.utc)
    revision_bytes = pack(f"!{len(dates)}Q", *(revisions[day] for day in dates))
    token = jwt.encode({
        "aud": "ops-skill-monitoring-refresh", "tenant": tenant,
        "start": scope.start_date.isoformat(), "end": scope.end_date.isoformat(),
        "revisions": {}, "revision_bytes": urlsafe_b64encode(revision_bytes).decode("ascii"),
        "requested": now.timestamp(), "exp": now + timedelta(minutes=10),
    }, _refresh_key("skill"), algorithm="HS256")
    return {"data": {"refresh_id": token, "status": "queued"}}


@ops_router.get("/skills/refreshes/{refresh_id}", tags=["skill monitoring"])
def skill_refresh_status(request: Request, refresh_id: str,
                         principal: Annotated[OpsPrincipal, Depends(ops_principal)]):
    service = getattr(request.app.state, "monitoring", None)
    if service is None or not JWT_SECRET:
        raise HTTPException(503, "Skill monitoring refresh is unavailable")
    try:
        target = jwt.decode(refresh_id, _refresh_key("skill"), algorithms=["HS256"],
                           audience="ops-skill-monitoring-refresh")
        tenant_id = target["tenant"]
        start, end = date.fromisoformat(target["start"]), date.fromisoformat(target["end"])
        if not 0 <= (end - start).days < 366:
            raise ValueError("Invalid signed refresh date range")
        dates = [day.isoformat() for day in days_inclusive(start, end)]
        encoded = target.get("revision_bytes")
        if encoded is None:
            revisions = target["revisions"]
            if not isinstance(revisions, dict):
                raise ValueError("Invalid signed refresh revisions")
        else:
            versions = unpack(f"!{len(dates)}Q", urlsafe_b64decode(encoded))
            revisions = dict(zip(dates, versions, strict=True))
    except (jwt.InvalidTokenError, KeyError, TypeError, ValueError, StructError):
        raise HTTPException(404, "Monitoring refresh was not found") from None
    if principal.kind == "api_key" and tenant_id != principal.identity.tenant_id:
        # A foreign tenant's token stays indistinguishable from a missing one.
        raise HTTPException(404, "Monitoring refresh was not found")
    tenant = ops_scoped_tenant(principal, tenant_id, permission="ops.dashboard:update")
    try:
        rows = service.store.states(tenant, "skill", start, end)
    except Exception:
        raise HTTPException(503, "Skill monitoring refresh is temporarily unavailable") from None
    available = {row["statistic_date"].isoformat(): row["published_source_revision"] for row in rows}
    if set(dates) - (available.keys() & revisions.keys()):
        status = "uncovered"
    elif all(available[day] is not None and available[day] >= revisions[day] for day in dates):
        status = "completed"
    else:
        elapsed = datetime.now(timezone.utc).timestamp() - target["requested"]
        status = "timed_out" if elapsed >= 5 else "running"
    snapshot_at = min((row["source_snapshot_at"] for row in rows if row["source_snapshot_at"]), default=None)
    return {"data": {"status": status, "data_as_of": snapshot_at}}

class ToolSelection(BaseModel):
    tenant_id: str | None
    start_date: date
    end_date: date
    # Explicit group IDs match registered service configuration.
    # The ungrouped selection is expressed through resource_group.
    group_ids: list[int]
    resource_group: str | None = None
    server_id: int | None
    # Same normalized values the fact contract carries; an unknown filter value
    # is a client error instead of a silently empty result.
    server_type: McpServerType | None
    tool_name: str | None


def tool_selection(start_date: date, end_date: date, tenant_id: str | None = None,
                   group_ids: Annotated[list[int] | None, Query(max_length=100)] = None,
                   resource_group: ResourceGroupQuery = None,
                   server_id: Annotated[int | None, Query(gt=0)] = None,
                   server_type: McpServerType | None = None,
                   tool_name: Annotated[str | None, Query(max_length=200)] = None):
    if not 0 <= (end_date - start_date).days < 366 or any(group <= 0 for group in group_ids or ()):
        raise HTTPException(422, "Invalid monitoring date range or group ID")
    return ToolSelection(tenant_id=tenant_id, start_date=start_date, end_date=end_date, group_ids=group_ids or [],
                         resource_group=resource_group, server_id=server_id, server_type=server_type, tool_name=tool_name)


def _read_tools(request, scope, tenant, *, include_tool_directory=False):
    resource_group = _resource_group(scope, tenant)
    service = getattr(request.app.state, "monitoring", None)
    if service is None:
        raise HTTPException(503, "MCP tool monitoring is unavailable")
    try:
        return read_mcp_tools(service, tenant=tenant, start=scope.start_date, end=scope.end_date,
                              groups=scope.group_ids, server_id=scope.server_id, server_type=scope.server_type,
                              tool_name=scope.tool_name, include_tool_directory=include_tool_directory,
                              **({"resource_group": resource_group} if resource_group is not None else {}))
    except Exception as error:
        logger.warning("MCP tool monitoring query failed error=%s", type(error).__name__)
        raise HTTPException(503, "MCP tool monitoring is temporarily unavailable") from None


def _tool_items(rows, metric, search="", descending=True, *, inventory=None, covered=False):
    items = mcp_tool_rows(rows, inventory, covered=covered)
    items = [item for item in items if search.casefold() in (item.get("tool_name") or "").casefold()]
    items.sort(key=lambda item: (item["tenant_id"], item.get("mcp_server_id") or 0, item["tool_name"]))
    if metric == "name":
        return _sort_names(items, lambda item: item.get("tool_name"), descending)
    present = [item for item in items if metric_value(item, metric) is not None]
    missing = [item for item in items if metric_value(item, metric) is None]
    return sorted(present, key=lambda item: metric_value(item, metric), reverse=descending) + missing


def _server_items(rows, inventory, status, metric, search="", descending=True):
    covered = status["coverage_state"] == "covered"
    items = mcp_server_rows(rows, inventory, covered=covered)
    items = [item for item in items if search.casefold() in (item.get("mcp_server_name") or "").casefold()]
    items.sort(key=lambda item: (item["tenant_id"], item.get("mcp_server_id") or 0))
    if metric == "name":
        return _sort_names(items, lambda item: item.get("mcp_server_name"), descending)
    present = [item for item in items if metric_value(item, metric) is not None]
    missing = [item for item in items if metric_value(item, metric) is None]
    return sorted(present, key=lambda item: metric_value(item, metric), reverse=descending) + missing


@ops_router.get("/mcp-tools")
def mcp_tools(request: Request, scope: Annotated[ToolSelection, Depends(tool_selection)],
              tenant: Annotated[str | None, Depends(ops_tenant)],
              dimension: Literal["tools", "services"] = "services",
              page: Annotated[int, Query(ge=1)] = 1, page_size: Annotated[int, Query(ge=1, le=100)] = 20,
              search: Annotated[str, Query(max_length=100)] = "", sort_by: ToolMetric | Literal["name"] = "request_count",
              descending: bool = True, latency_metric: Literal["mcp_duration"] | None = None):
    rows, inventory, _, status = _read_tools(request, scope, tenant, include_tool_directory=dimension == "tools")
    if dimension == "services":
        items = _server_items(rows, inventory, status, sort_by, search, descending)
    else:
        items = _tool_items(rows, sort_by, search, descending, inventory=inventory,
                            covered=status["coverage_state"] == "covered")
    start = (page - 1) * page_size
    results = items[start:start + page_size]
    if dimension == "services":
        results = _latency_page(request, scope, tenant, results, latency_metric, server_id=scope.server_id,
                               server_type=scope.server_type, tool_name=scope.tool_name)
    return {"data": {"items": results, "total": len(items)}, **status}


def _registered_server_keys(inventory) -> set[tuple]:
    """Identity keys of currently registered services, mirroring server-row identities."""
    return {(entry["tenant_id"], entry["mcp_server_id"],
             entry["mcp_server_name"], entry["mcp_server_type"]) for entry in inventory or ()}


@ops_router.get("/mcp-tools/summary")
def mcp_tools_summary(request: Request, scope: Annotated[ToolSelection, Depends(tool_selection)],
                      tenant: Annotated[str | None, Depends(ops_tenant)]):
    """MCP monitoring summary with two count scopes.

    ``service_count``/``active_services`` count registered services plus services
    that only carry published history inside the window; ``current_service_count``/
    ``current_active_services`` count the registered inventory only, matching the
    catalog view (including one builtin local endpoint per tenant).
    """
    rows, inventory, available, status = _read_tools(request, scope, tenant, include_tool_directory=True)
    covered = status["coverage_state"] == "covered"
    servers = mcp_server_rows(rows, inventory, covered=covered)
    registered = _registered_server_keys(inventory)
    current_servers = [server for server in servers
                       if (server["tenant_id"], server["mcp_server_id"],
                           server["mcp_server_name"], server["mcp_server_type"]) in registered]
    tools = mcp_tool_rows(rows)
    if available and (covered or rows):
        values = summarize_mcp_tool(rows)
        active_servers = sum(1 for server in servers if server["metrics"]["request_count"])
        current_active_services = sum(1 for server in current_servers
                                      if server["metrics"]["request_count"])
        active_tools = sum(1 for tool in tools if tool["metrics"]["request_count"])
    else:
        values = dict.fromkeys(summarize_mcp_tool(()))
        active_servers = current_active_services = active_tools = 0
    tool_count = sum(len(entry.get("tool_names") or ()) for entry in inventory)
    tool_count += sum(is_local_mcp_tool(tool) for tool in tools)
    return {"data": {"service_count": len(servers), "active_services": active_servers,
                     "current_service_count": len(current_servers),
                     "current_active_services": current_active_services,
                     "tool_count": tool_count, "active_tools": active_tools, **values}, **status}


@ops_router.get("/mcp-tools/rankings")
def mcp_tools_rankings(request: Request, scope: Annotated[ToolSelection, Depends(tool_selection)],
                       tenant: Annotated[str | None, Depends(ops_tenant)],
                       dimension: Literal["tools", "services"] = "services",
                       metric: ToolMetric = "request_count"):
    rows, inventory, _, status = _read_tools(request, scope, tenant)
    if dimension == "services":
        items = _server_items(rows, inventory, status, metric)
    else:
        items = _tool_items(rows, metric)
    return {"data": [item for item in items if metric_value(item, metric) is not None][:5], **status}


@ops_router.get("/mcp-tools/trends")
def mcp_tools_trends(request: Request, scope: Annotated[ToolSelection, Depends(tool_selection)],
                     tenant: Annotated[str | None, Depends(ops_tenant)]):
    rows, _, available, status = _read_tools(request, scope, tenant)
    by_date = {}
    for row in rows:
        by_date.setdefault(row["statistic_date"], []).append(row)
    published = set(available)
    missing_metrics = dict.fromkeys(summarize_mcp_tool(()))
    history = []
    for day in days_inclusive(scope.start_date, scope.end_date):
        metrics = summarize_mcp_tool(by_date.get(day.isoformat(), ())) if day in published else missing_metrics
        history.append({"statistic_date": day, **metrics})
    return {"data": history, **status}


def _tool_refresh_key():
    return digest(JWT_SECRET.encode(), b"ops-mcp-tool-monitoring-refresh", sha256)


@ops_router.post("/mcp-tools/refresh", status_code=202)
def refresh_mcp_tools(request: Request, scope: RefreshSelection,
                      principal: Annotated[OpsPrincipal, Depends(ops_principal)]):
    tenant = ops_scoped_tenant(principal, scope.tenant_id, permission="ops.dashboard:update")
    if tenant is None or not 0 <= (scope.end_date - scope.start_date).days < 366:
        raise HTTPException(422, "Refresh requires a single tenant and a valid date range")
    service = getattr(request.app.state, "monitoring", None)
    if service is None or not JWT_SECRET:
        raise HTTPException(503, "MCP tool monitoring refresh is unavailable")
    try:
        rows = service.store.states(tenant, "mcp_tool", scope.start_date, scope.end_date)
    except Exception:
        raise HTTPException(503, "MCP tool monitoring refresh is temporarily unavailable") from None
    revisions = {row["statistic_date"].isoformat(): row["source_revision"] for row in rows}
    dates = [day.isoformat() for day in days_inclusive(scope.start_date, scope.end_date)]
    missing_dates = [day for day in dates if day not in revisions]
    if missing_dates:
        raise HTTPException(409, {"code": "MONITORING_DATES_UNCOVERED", "missing_dates": missing_dates})
    now = datetime.now(timezone.utc)
    revision_bytes = pack(f"!{len(dates)}Q", *(revisions[day] for day in dates))
    token = jwt.encode({
        "aud": "ops-mcp-tool-monitoring-refresh", "tenant": tenant,
        "start": scope.start_date.isoformat(), "end": scope.end_date.isoformat(),
        "revisions": {},  # An older worker can report the target as uncovered during a rollout.
        "revision_bytes": urlsafe_b64encode(revision_bytes).decode("ascii"),
        "requested": now.timestamp(), "exp": now + timedelta(minutes=10),
    }, _tool_refresh_key(), algorithm="HS256")
    return {"data": {"refresh_id": token, "status": "queued"}}


@ops_router.get("/mcp-tools/refreshes/{refresh_id}")
def mcp_tool_refresh_status(request: Request, refresh_id: str,
                            principal: Annotated[OpsPrincipal, Depends(ops_principal)]):
    service = getattr(request.app.state, "monitoring", None)
    if service is None or not JWT_SECRET:
        raise HTTPException(503, "MCP tool monitoring refresh is unavailable")
    try:
        target = jwt.decode(refresh_id, _tool_refresh_key(), algorithms=["HS256"],
                            audience="ops-mcp-tool-monitoring-refresh")
        tenant_id = target["tenant"]
        start, end = date.fromisoformat(target["start"]), date.fromisoformat(target["end"])
        if not 0 <= (end - start).days < 366:
            raise ValueError("Invalid signed refresh date range")
        dates = [day.isoformat() for day in days_inclusive(start, end)]
        encoded = target.get("revision_bytes")
        if encoded is None:
            revisions = target["revisions"]
            if not isinstance(revisions, dict):
                raise ValueError("Invalid signed refresh revisions")
        else:
            versions = unpack(f"!{len(dates)}Q", urlsafe_b64decode(encoded))
            revisions = dict(zip(dates, versions, strict=True))
    except (jwt.InvalidTokenError, KeyError, TypeError, ValueError, StructError):
        raise HTTPException(404, "Monitoring refresh was not found") from None
    if principal.kind == "api_key" and tenant_id != principal.identity.tenant_id:
        # A foreign tenant's token stays indistinguishable from a missing one.
        raise HTTPException(404, "Monitoring refresh was not found")
    tenant = ops_scoped_tenant(principal, tenant_id, permission="ops.dashboard:update")
    try:
        rows = service.store.states(tenant, "mcp_tool", start, end)
    except Exception:
        raise HTTPException(503, "MCP tool monitoring refresh is temporarily unavailable") from None
    available = {row["statistic_date"].isoformat(): row["published_source_revision"] for row in rows}
    if set(dates) - (available.keys() & revisions.keys()):
        status = "uncovered"
    elif all(available[day] is not None and available[day] >= revisions[day] for day in dates):
        status = "completed"
    else:
        elapsed = datetime.now(timezone.utc).timestamp() - target["requested"]
        status = "timed_out" if elapsed >= 5 else "running"
    snapshot_at = min((row["source_snapshot_at"] for row in rows if row["source_snapshot_at"]), default=None)
    return {"data": {"status": status, "data_as_of": snapshot_at}}


@ops_router.get("/mcp-tools/catalog")
def mcp_tools_catalog(principal: Annotated[OpsPrincipal, Depends(ops_principal)],
                      tenant_id: Annotated[str | None, Query(max_length=100)] = None,
                      group_ids: Annotated[list[int] | None, Query(max_length=100)] = None):
    if any(group <= 0 for group in group_ids or ()):
        raise HTTPException(422, "Invalid monitoring group ID")
    tenant = ops_scoped_tenant(principal, tenant_id)
    return {"data": mcp_server_catalog(tenant, group_ids)}


@ops_router.get("/mcp-tools/overview")
def mcp_tools_overview(request: Request, scope: Annotated[ToolSelection, Depends(tool_selection)],
                       tenant: Annotated[str | None, Depends(ops_tenant)]):
    """Platform overview inputs: per-tenant server inventory and daily call volume.

    ``tenant`` is ``None`` for SU readers (whole platform) and the caller's
    tenant otherwise; the trend carries ``None`` for unpublished days, mirroring
    the trends endpoint.
    """
    rows, _, available, status = _read_tools(request, scope, tenant)
    by_date = {}
    for row in rows:
        by_date.setdefault(row["statistic_date"], []).append(row)
    published = set(available)
    missing_metrics = dict.fromkeys(summarize_mcp_tool(()))
    trend = []
    for day in days_inclusive(scope.start_date, scope.end_date):
        metrics = summarize_mcp_tool(by_date.get(day.isoformat(), ())) if day in published else missing_metrics
        trend.append({"statistic_date": day, "request_count": metrics["request_count"]})
    return {"data": {"services_by_tenant": mcp_services_by_tenant(tenant), "calls_trend": trend}, **status}
