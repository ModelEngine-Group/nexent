# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""MCP service grants through the Management routes.

The real MCP router, the real Agent router, the real tool router, the real
resource grant router and the product exception handlers run behind the
Gateway identity middleware against a generated PostgreSQL schema. Every
request carries a Gateway signature of one case account. Everything behind
that boundary is product code: the routes, the MCP service, the Agent save,
the tool configuration, the record layer, the selection reads of the Agent
configuration and the grant SDK. The MCP protocol endpoints and the Docker
daemon are the controlled external boundaries and are replaced by fakes.
"""

import os
from contextlib import contextmanager
from itertools import count
from secrets import token_hex
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, insert, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from web.server.exception_handlers import register_exception_handlers
from contracts.constants import environment
from contracts.constants.constants import TENANT_ID
from permission.identity.downstream import IDENTITY_HEADER, sign_identity
from permission.identity.middleware import GatewayIdentityMiddleware
from contracts.monitoring.events import LOCAL_MCP_NAME
from infrastructure.rdb.account_record import RolePermission, TenantGroupInfo, TenantGroupUser, UserAccount, UserTenant
from infrastructure.rdb.agent_record import AgentInfo
from infrastructure.rdb.base import SCHEMA, TableBase
from infrastructure.rdb.client import db_client, get_db_session
from infrastructure.rdb.mcp_execution_records import McpMarketRecord, McpRecord
from infrastructure.rdb.nl2agent_binding_records import read_creator_catalog_records
from infrastructure.rdb.nl2agent_installable_records import read_visible_creator_repository_mcps
from infrastructure.rdb.resource_grants import ResourceGrant
from infrastructure.rdb.skill_execution_records import SkillInfo
from infrastructure.rdb.tenant_config_record import TenantConfig
from infrastructure.system_configuration import runtime as configuration
from contracts.system.settings_catalog import DEFAULT_CATALOG
from infrastructure.system_configuration.models import SystemConfiguration
from infrastructure.system_configuration.runtime import SystemConfigurationRuntime
from management.api.agent import configuration as agent_routes
from management.api.mcp import remote_mcp as mcp_routes
from management.api.permission import grants as grant_routes
from management.api.tool import configuration as tool_routes
from infrastructure.rdb.tag_records import ResourceTagAssignment, TagBucket, TagBucketResourceType, TagDefinition, TagValue
from infrastructure.rdb.mcp_execution_records import ToolInfo, ToolInstance
from management.services.mcp import health as mcp_health
from management.services.mcp import registration as mcp_registration
from management.services.mcp import service as mcp_service
from management.services.mcp import tools as mcp_tools
from management.services.tool import discovery as tool_discovery
from permission.authorization import grant_storage, rbac
from permission.authorization.grants import ResourceType

pytestmark = [pytest.mark.case_id("MCP-GRANT-D3-001"), pytest.mark.stage("D3")]

EDITORS, READERS, FOREIGN = 1, 3, 2  # Two groups of the service tenant and one group of another tenant.
GROUP_NAMES = {EDITORS: "Editors", READERS: "Readers", FOREIGN: "Other tenant"}
OTHER_TENANT = "b"
URL = "https://mcp.example.test/service"
# Docker container IDs are 64 hexadecimal characters.
BOX = "a" * 63 + "1"
PACK = "b" * 63 + "2"
FOUNDER = "founder"  # The creator of the records the case stores directly; it holds no case account.
# The containers the Docker daemon reports; the case tenant holds one.
CONTAINERS = [{"container_id": BOX, "container_name": "boxed-tools", "status": "running", "tenant_id": TENANT_ID}]
STOPPED = []  # The containers the case asked the daemon to stop.
# The product exception handlers place the detail of every HTTP error under ``message``.
REFUSED = {"message": "Gateway identity required or invalid"}
NOT_FOUND = {"message": "MCP record not found"}
NOT_EDITABLE = {"message": "No permission to edit this MCP service"}
CONTAINER_NOT_FOUND = {"message": "MCP container not found"}
INVALID_GRANT = {"message": {"code": "VALIDATION_ERROR"}}
UPDATED = {"message": "Successfully updated MCP service", "status": "success"}
DELETED = {"message": "Successfully deleted MCP service", "status": "success"}
REMOVED = {"message": "Container and MCP service stopped successfully", "status": "success"}
# The tools the MCP endpoint of the case lists; the health check reads their names and discovery their definitions.
TOOL_NAMES = ["lookup"]
TOOL = SimpleNamespace(name="lookup", description="Look up one record")
TOOLS = {"tools": [dict(TOOL.__dict__)], "status": "success"}
REFRESHED = {"message": "Tool count refreshed", "status": "success"}
HEALTHY = {"status": "success", "data": {"health_status": "healthy"}}
# The binding check keeps a service the caller cannot see invisible: the Agent save answers with the binding code,
# and the tool route answers as it does for a tool or a draft that does not exist for the caller.
NOT_VISIBLE = {"code": "resource_not_visible"}
AGENT_REFUSED_TOOL = {"message": NOT_VISIBLE}
TOOL_REFUSED = {"message": {**NOT_VISIBLE, "message": "The requested draft resource cannot be updated."}}
TOOL_REFUSED_FOREIGN_DRAFT = {
    "message": {"code": "agent_not_found", "message": "The requested draft resource cannot be updated."},
}
# Account: (role, tenant). ``point_role`` holds a role whose ``mcp:full_scope`` permission point is declared in
# the role catalog of the case; ``admin`` has full scope because its role edits every resource of the tenant;
# ``ops`` holds a role whose ``resource.inventory:read`` point is declared there.
ACCOUNTS = {
    "owner": ("USER", TENANT_ID),
    "editor": ("USER", TENANT_ID),
    "viewer": ("USER", TENANT_ID),
    "outsider": ("USER", TENANT_ID),
    "admin": ("ADMIN", TENANT_ID),
    "point_role": ("DEV", TENANT_ID),
    "ops": ("OPS", TENANT_ID),
    "foreign_admin": ("ADMIN", OTHER_TENANT),
}
# Callers of the service tenant who hold no group grant and keep or lose access by their role.
ROLE_ACCESS = {"admin": "EDIT", "point_role": "EDIT", "outsider": None}
def point(role, kind, subtype):
    """Return one row of the role catalog, where ``role`` holds the permission point ``kind:subtype``."""
    return {
        "user_role": role, "permission_category": "RESOURCE", "permission_type": kind, "permission_subtype": subtype,
    }


# The two permission points the case declares: the full scope of MCP services for the role DEV and the read-only
# inventory of the tenant resources for the role OPS.
FULL_SCOPE_POINT = point("DEV", "MCP", "FULL_SCOPE")
INVENTORY_POINT = point("OPS", "RESOURCE.INVENTORY", "READ")
GROUPS = ((EDITORS, TENANT_ID, "/1/"), (READERS, TENANT_ID, "/3/"), (FOREIGN, OTHER_TENANT, "/2/"))
# Every account of the service tenant owns one Agent draft, which the Agent configuration needs for its reads.
DRAFTS = {user: 900_000 + index for index, user in enumerate(ACCOUNTS) if ACCOUNTS[user][1] == TENANT_ID}


def grant(*items):
    """Build the grant field from ``(group_id, action)`` pairs."""
    return {"scope": "groups", "items": [{"group_id": group_id, "action": action} for group_id, action in items]}


def stored_grants(mcp_id):
    """Return the grants of one MCP service from the grant table, a tenant-wide grant named ``all``."""
    with get_db_session() as session:
        rows = grant_storage.list_for_resource(
            session, tenant_id=TENANT_ID, resource_type=ResourceType.MCP, resource_id=str(mcp_id),
        )
    return sorted(((row.group_id if row.group_id is not None else "all", row.action.value) for row in rows),
                  key=lambda item: (str(item[0]), item[1]))


def service_row(mcp_id):
    """Return the columns the case reads of one service record, soft-deleted or not."""
    columns = (
        McpRecord.tenant_id, McpRecord.created_by, McpRecord.delete_flag, McpRecord.updated_by,
        McpRecord.mcp_name, McpRecord.description, McpRecord.group_ids, McpRecord.ingroup_permission,
        McpRecord.enabled, McpRecord.status,
    )
    with get_db_session() as session:
        row = session.execute(select(*columns).where(McpRecord.mcp_id == mcp_id)).one()
    return SimpleNamespace(**{column.name: value for column, value in zip(columns, row)})


def service_count():
    """Return the number of service records of every tenant, soft-deleted rows included."""
    with get_db_session() as session:
        return session.query(McpRecord).count()


def tool_available(name):
    """Return whether the tool catalog still offers the tool of the service ``name``."""
    with get_db_session() as session:
        return session.execute(select(ToolInfo.is_available).where(ToolInfo.usage == name)).one()[0]


def stored_tools(mcp_id):
    """Return the tool names stored for one MCP service."""
    with get_db_session() as session:
        registry = session.execute(select(McpRecord.registry_json).where(McpRecord.mcp_id == mcp_id)).one()[0]
    return (registry or {}).get("_toolNames")


def tool_id(name):
    """Return the catalog ID of the tool row called ``name``."""
    with get_db_session() as session:
        return session.execute(select(ToolInfo.tool_id).where(ToolInfo.name == name)).scalar_one()


def draft_binding(user, tool):
    """Return whether ``tool`` is enabled on the Agent draft of ``user``; ``None`` when the draft does not bind it."""
    with get_db_session() as session:
        return session.execute(
            select(ToolInstance.enabled).where(
                ToolInstance.agent_id == DRAFTS[user], ToolInstance.tool_id == tool, ToolInstance.version_no == 0,
            )
        ).scalar_one_or_none()


def draft_field(user, column):
    """Return one column of the Agent draft of ``user``."""
    with get_db_session() as session:
        return session.execute(select(getattr(AgentInfo, column)).where(AgentInfo.agent_id == DRAFTS[user])).one()[0]


def agent_count():
    """Return the number of Agent rows of every tenant."""
    with get_db_session() as session:
        return session.query(AgentInfo).count()


def assert_grant_list(response, mcp_id, grants):
    """Check that the grant list route reports exactly the stored ``grants`` to a reader."""
    assert response.status_code == 200, response.text
    assert response.json() == {"message": "ok", "data": {
        "resource_type": "mcp", "resource_id": str(mcp_id), "scope": "groups",
        "total": len(grants),
        "total_edit": sum(action == "edit" for _, action in grants),
        "total_view": sum(action == "view" for _, action in grants),
        "items": [
            {
                "group_id": group_id, "group_name": GROUP_NAMES[group_id], "group_path": GROUP_NAMES[group_id],
                "action": action,
            }
            for group_id, action in grants
        ],
    }}


def assert_grant_list_everyone(response, mcp_id):
    """Check that the grant list route reports one tenant-wide grant and no group rows."""
    assert response.status_code == 200, response.text
    assert response.json() == {"message": "ok", "data": {
        "resource_type": "mcp", "resource_id": str(mcp_id), "scope": "all", "action": "edit",
        "total": 0, "total_edit": 0, "total_view": 0, "items": [],
    }}


def assert_grant_list_missing(response):
    """Check the answer of the grant list route for a service the caller does not hold a grant for."""
    assert (response.status_code, response.json()) == (404, NOT_FOUND)


def assert_access(stack, mcp_id, expected, grants=()):
    """Check the list, the record, the changes, the selection reads and the grant list of each case account.

    ``expected`` maps an account of the service tenant to its permission, or to
    ``None`` when it holds no grant. Every route must give the same answer for
    one account. An administrator of another tenant is checked as well: that
    account holds no row of the service.
    """
    name = stack.names[mcp_id]
    for user, permission in expected.items():
        readable = permission is not None
        record = stack.record(user, mcp_id)
        grant_list = stack.grant_list(user, mcp_id)
        if readable:
            assert (record.status_code, record.json()["mcp_name"]) == (200, name)
            assert_grant_list(grant_list, mcp_id, grants)
        else:
            assert (record.status_code, record.json()) == (404, NOT_FOUND)
            assert_grant_list_missing(grant_list)
        # The list names the service for its readers only and reports the same permission.
        listed = stack.listed(user)
        assert (mcp_id in listed) == readable
        if readable:
            assert listed[mcp_id]["permission"] == permission
        # Both selection reads of the Agent configuration offer the service to its readers only; the repository
        # read knows the services that were installed from the repository.
        assert (name in stack.selected(user)) == readable
        if mcp_id in stack.markets:
            assert (name in stack.repository_selected(user)) == readable
        # Only an editor changes the service and switches its availability.
        change = stack.update(user, mcp_id, description=f"Changed by {user}")
        disabled = stack.enabled(user, mcp_id, False)
        if permission == "EDIT":
            assert (change.status_code, change.json()) == (200, UPDATED)
            assert (disabled.status_code, disabled.json()) == (200, {"status": "success"})
            assert service_row(mcp_id).enabled is False
            assert stack.enabled(user, mcp_id, True).status_code == 200
            assert service_row(mcp_id).enabled is True
        else:
            refused = (403, NOT_EDITABLE) if readable else (404, NOT_FOUND)
            assert (change.status_code, change.json()) == refused
            assert (disabled.status_code, disabled.json()) == refused
    foreign = "foreign_admin"
    response = stack.record(foreign, mcp_id)
    assert (response.status_code, response.json()) == (404, NOT_FOUND)
    assert_grant_list_missing(stack.grant_list(foreign, mcp_id))
    assert mcp_id not in stack.listed(foreign)


class FakeContainerManager:
    """Stand-in for the Docker daemon: it lists the containers of the case and streams one log line."""

    def __init__(self, *args, **kwargs):
        pass

    def list_mcp_containers(self, tenant_id=None):
        return [dict(container) for container in CONTAINERS if container["tenant_id"] == tenant_id]

    async def stop_mcp_container(self, container_id):
        STOPPED.append(container_id)
        return True

    async def stream_container_logs(self, container_id, tail=100, follow=True):
        yield f"log line of {container_id}"


class FakeEndpoint:
    """Stand-in for the MCP endpoint of every service of the case.

    The product asks the endpoint for the names of its tools to check a
    connection, and for the definitions of the tools to read or refresh them.
    While the endpoint is down it answers with no tool at all.
    """

    def __init__(self):
        self.healthy = True
        self.requests = []  # The kind and the URL of every request the product sent to the endpoint.

    async def names(self, url, headers, ssl_verify=True):
        """Answer the protocol health check of the product with the tool names, or with none while down."""
        self.requests.append(("health", url))
        return list(TOOL_NAMES) if self.healthy else []

    async def tools(self, **request):
        """Answer the tool discovery of the product with the tool definitions of the case."""
        self.requests.append(("tools", request.get("remote_mcp_server")))
        return [TOOL]


class McpStack:
    """Call the mounted Management routes as one case account.

    Every request carries a Gateway signature of the account, bound to the
    method, the path and the query of that request, and the session header
    the Gateway forwards for the account.
    """

    def __init__(self, client, session_factory, endpoint):
        self.client = client
        self.session_factory = session_factory
        self.endpoint = endpoint
        self.names = {}  # Service ID to service name.
        self.markets = {}  # Service ID to the repository entry it was installed from.
        self.seeded_ids = count(900_001)

    @contextmanager
    def endpoint_down(self):
        """Let the MCP endpoint refuse every connection, and serve the tools again afterwards."""
        self.endpoint.healthy = False
        try:
            yield
        finally:
            self.endpoint.healthy = True

    @staticmethod
    def identity(user):
        """Return an account as the Gateway identity provider describes it."""
        role, tenant = ACCOUNTS[user]
        return {"user_id": user, "tenant_id": tenant, "role": role, "roles": [role], "kind": "session"}

    def signature(self, user, method, path, query=b""):
        """Sign a request of ``user`` for the Management service; ``query`` is the raw query string."""
        return sign_identity(self.identity(user), "management", method, path, query)

    def submit(self, user, request, signature=None):
        """Send ``request`` with the session header of ``user`` and, when given, the Gateway ``signature``."""
        request.headers["Authorization"] = f"Bearer session-of-{user}"
        if signature is not None:
            request.headers[IDENTITY_HEADER] = signature
        return self.client.send(request)

    def send(self, user, method, path, **kwargs):
        """Send a request to ``/api`` + ``path`` as ``user``.

        The Gateway signature is bound to exactly this request.
        """
        request = self.client.build_request(method, f"/api{path}", **kwargs)
        return self.submit(user, request, self.signature(user, request.method, request.url.path, request.url.query))

    def write(self, statement):
        """Run one statement of the case against the case schema and commit it."""
        with self.session_factory() as session:
            session.execute(statement)
            session.commit()

    def remember(self, mcp_id, name, market_id=None):
        """Keep the name and the repository entry of one service and store the tool the catalog names for it."""
        self.names[mcp_id] = name
        if market_id is not None:
            self.markets[mcp_id] = market_id
        self.store_tool(f"{name}_tool", name)

    def store_tool(self, name, usage, *, origin_name=None):
        """Store one row of the tool catalog the way a tool scan does; return its ID.

        A tool scanned from an MCP service carries the name of that service as
        its ``usage``. The tools of API-type services and the platform tools are
        all served by the tenant MCP server under one shared ``usage``.
        """
        self.write(insert(ToolInfo).values(
            name=name, origin_name=origin_name, source="mcp", author=TENANT_ID, usage=usage, is_available=True,
        ))
        return tool_id(name)

    def tool_of(self, name):
        """Return the catalog ID of the tool of the service ``name``."""
        return tool_id(f"{name}_tool")

    def create(self, user, name, items=None, **fields):
        """Create an MCP service with the case model.

        ``items`` are ``(group_id, action)`` grants; ``None`` sends no grant.
        """
        market_id = 500_000 + len(self.markets)
        body = {"name": name, "server_url": URL, "enabled": True, **fields}
        body.setdefault("market_id", market_id)
        if items is not None:
            body["grant"] = grant(*items)
        response = self.send(user, "POST", "/mcp/add", json=body)
        assert response.status_code == 200, response.text
        mcp_id = response.json()["mcp_id"]
        self.remember(mcp_id, name, body["market_id"])
        return mcp_id

    def seed(self, name, *, container_id=None, group_ids=None, market_id=None, config_json=None):
        """Store one service the way an earlier release did, a record without a grant; return its ID."""
        mcp_id = next(self.seeded_ids)
        self.write(insert(McpRecord).values(
            mcp_id=mcp_id, tenant_id=TENANT_ID, user_id=FOUNDER, created_by=FOUNDER, updated_by=FOUNDER,
            delete_flag="N", mcp_name=name, mcp_server=URL, source="local", status=True, enabled=True,
            container_id=container_id, group_ids=group_ids, market_id=market_id, config_json=config_json,
        ))
        self.remember(mcp_id, name, market_id)
        return mcp_id

    def seed_public(self, name):
        """Store a service without a group restriction and the tenant-wide grant the upgrade writes for it.

        Return the ID of the service.
        """
        mcp_id = self.seed(name, group_ids="", market_id=500_000 + len(self.markets))
        self.write(insert(ResourceGrant).values(
            tenant_id=TENANT_ID, resource_type="mcp", resource_id=str(mcp_id), scope="all", group_id=None,
            action="edit", created_by=FOUNDER, updated_by=FOUNDER, delete_flag="N",
        ))
        return mcp_id

    def update(self, user, mcp_id, **fields):
        """Change an MCP service; ``fields`` are the request fields, including ``grant``.

        The route replaces the stored URL with the sent one, so the current
        URL is sent again with every change. A service the case does not know
        is sent under a name of its own.
        """
        body = {"mcp_id": mcp_id, "name": self.names.get(mcp_id, f"service_{mcp_id}"), "server_url": URL, **fields}
        response = self.send(user, "PUT", "/mcp/update", json=body)
        if response.status_code == 200:
            self.names[mcp_id] = body["name"]
        return response

    def record(self, user, mcp_id, **params):
        """Return the response of the record route for one service."""
        return self.send(user, "GET", f"/mcp/record/{mcp_id}", params=params)

    def delete(self, user, mcp_id):
        """Return the response of the delete route for one service."""
        return self.send(user, "DELETE", f"/mcp/{mcp_id}")

    def grant_list(self, user, mcp_id, **params):
        """Return the response of the grant list route for one service."""
        return self.send(user, "GET", "/grant/list", params={"resource_type": "mcp", "resource_id": mcp_id, **params})

    def listed(self, user, **params):
        """Return the MCP services ``user`` sees in the list, keyed by ID."""
        response = self.send(user, "GET", "/mcp/list", params=params)
        assert response.status_code == 200, response.text
        return {item["mcp_id"]: item for item in response.json()["remote_mcp_server_list"]}

    def tools(self, user, mcp_id):
        """Return the response of the tool route for one service."""
        return self.send(user, "GET", "/mcp/tools", params={"mcp_id": mcp_id})

    def refresh(self, user, mcp_id):
        """Return the response of the tool refresh route for one service."""
        return self.send(user, "POST", "/mcp/refresh-tools", params={"mcp_id": mcp_id})

    def health(self, user, mcp_id):
        """Return the response of the health check route for one service."""
        return self.send(user, "GET", "/mcp/healthcheck", params={"mcp_id": mcp_id})

    def enabled(self, user, mcp_id, value):
        """Return the response of the enable or the disable route for one service."""
        return self.send(user, "POST", "/mcp/enable" if value else "/mcp/disable", json={"mcp_id": mcp_id})

    def containers(self, user):
        """Return the container permissions ``user`` reads, keyed by container ID."""
        response = self.send(user, "GET", "/mcp/containers")
        assert response.status_code == 200, response.text
        return {container["container_id"]: container["permission"] for container in response.json()["containers"]}

    def logs(self, user, container_id):
        """Return the response of the log route for one container."""
        return self.send(user, "GET", f"/mcp/container/{container_id}/logs", params={"follow": "false"})

    def selected(self, user):
        """Return the names of the enabled MCP services the Agent configuration of ``user`` offers in its catalog."""
        return set(read_creator_catalog_records(DRAFTS[user], TENANT_ID, user)["mcp_names"])

    def repository_selected(self, user):
        """Return the names of the installed repository MCP services the Agent configuration of ``user`` offers."""
        rows = read_visible_creator_repository_mcps(DRAFTS[user], TENANT_ID, user, set(self.markets.values()))
        return {row["mcp_name"] for row in rows}

    def save_tools(self, user, tools, **fields):
        """Save the tools of the Agent draft of ``user``; ``fields`` are further fields of the same request."""
        body = {"agent_id": DRAFTS[user], "enabled_tool_ids": list(tools), **fields}
        return self.send(user, "POST", "/agent/update", json=body)

    def switch_tool(self, user, tool, enabled):
        """Enable or disable the tool ``tool`` on the Agent draft of ``user`` through the tool configuration route."""
        body = {"tool_id": tool, "agent_id": DRAFTS[user], "params": {}, "enabled": enabled}
        return self.send(user, "POST", "/tool/update", json=body)

    def palette(self, user):
        """Return the tools the Agent configuration of ``user`` offers, keyed by tool name."""
        response = self.send(user, "GET", "/tool/list")
        assert response.status_code == 200, response.text
        return {tool["name"]: tool for tool in response.json()}

    def marked_tools(self, user):
        """Return the names of the tools the palette of ``user`` marks as not bindable."""
        return {name for name, tool in self.palette(user).items() if tool["mcp_grant_missing"]}


@pytest.fixture
def mcp_stack(monkeypatch):
    dsn = os.getenv("NEXENT_GRANT_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.fail("Set NEXENT_GRANT_TEST_POSTGRES_DSN to a dedicated PostgreSQL test database")
    schema = f"mcp_grant_case_{uuid4().hex}"
    engine = create_engine(dsn, hide_parameters=True, execution_options={"schema_translate_map": {SCHEMA: schema}})
    session_factory = sessionmaker(bind=engine)
    try:
        with engine.begin() as conn:
            conn.execute(CreateSchema(schema))
            # The tables of the routes the requests reach: service records and their repository entries, the tool
            # catalog the selection reads, the palette and the binding check use, the tool instances the Agent
            # save and the tool configuration write, the drafts of the Agent configuration, tag assignments, the
            # policy tables of the catalog read, identity, groups, roles and grants.
            TableBase.metadata.create_all(conn, tables=[model.__table__ for model in (
                McpRecord, McpMarketRecord, ToolInfo, ToolInstance, SkillInfo, AgentInfo, ResourceTagAssignment,
                TagBucket, TagBucketResourceType, TagDefinition, TagValue, SystemConfiguration, TenantConfig,
                ResourceGrant, RolePermission, UserAccount, UserTenant, TenantGroupInfo, TenantGroupUser,
            )])
            conn.execute(insert(RolePermission), [
                # The two permission points the case declares: the full scope of MCP services for one role and
                # the read-only inventory of the tenant resources for another.
                FULL_SCOPE_POINT,
                INVENTORY_POINT,
            ])
            conn.execute(insert(UserAccount), [
                {"user_id": user_id, "user_roles": [role]} for user_id, (role, _) in ACCOUNTS.items()
            ])
            conn.execute(insert(UserTenant), [
                {"user_id": user_id, "tenant_id": tenant} for user_id, (_, tenant) in ACCOUNTS.items()
            ])
            conn.execute(insert(TenantGroupInfo), [
                {"group_id": group_id, "tenant_id": tenant, "group_name": GROUP_NAMES[group_id], "group_path": path,
                 "parent_group_id": None}
                for group_id, tenant, path in GROUPS
            ])
            conn.execute(insert(TenantGroupUser), [
                {"group_id": EDITORS, "user_id": "editor"}, {"group_id": READERS, "user_id": "viewer"},
            ])
            conn.execute(insert(AgentInfo), [
                {"agent_id": DRAFTS[user_id], "version_no": 0, "tenant_id": TENANT_ID, "created_by": user_id}
                for user_id in DRAFTS
            ])
        monkeypatch.setattr(db_client, "session_maker", session_factory)
        monkeypatch.setattr(rbac.authz_table, "_TABLE", None)
        monkeypatch.setattr(rbac.authz_table, "_VERSION_PROBE", None)
        # A deployment loads the process configuration from its database; the service creation reads the tenant quota.
        runtime = SystemConfigurationRuntime(loader=None)
        runtime.store_snapshot(DEFAULT_CATALOG.defaults)
        monkeypatch.setattr(configuration, "_process_runtime", runtime)
        # The case owns the signing key of its Gateway signatures, as a deployment configures its own.
        monkeypatch.setattr(environment, "GATEWAY_SIGNING_SECRET", token_hex(32))
        # The MCP endpoint and the Docker daemon are outside the proof boundary. The health functions, the
        # registration, the tool reads and the tool refresh of the product run against the fake endpoint.
        STOPPED.clear()
        endpoint = FakeEndpoint()
        monkeypatch.setattr(mcp_routes, "MCPContainerManager", FakeContainerManager)
        monkeypatch.setattr(mcp_service, "MCPContainerManager", FakeContainerManager)
        for module in (mcp_health, mcp_registration, mcp_tools):
            monkeypatch.setattr(module, "_mcp_protocol_health_check", endpoint.names)
        monkeypatch.setattr(tool_discovery, "get_tool_from_remote_mcp_server", endpoint.tools)
        app = FastAPI()
        register_exception_handlers(app)
        app.add_middleware(GatewayIdentityMiddleware, audience="management", required=True)
        app.include_router(mcp_routes.router, prefix="/api")
        app.include_router(agent_routes.agent_config_router, prefix="/api")
        app.include_router(tool_routes.router, prefix="/api")
        app.include_router(grant_routes.router, prefix="/api")
        with TestClient(app) as client:
            yield McpStack(client, session_factory, endpoint)
        with engine.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
    finally:
        engine.dispose()


def test_the_signed_identity_names_the_caller(mcp_stack):
    """Each request is served for the account of its Gateway signature, and only when the signature belongs to it"""
    mcp_id = mcp_stack.create("owner", "personal_tools")
    record_path = f"/api/mcp/record/{mcp_id}"

    def read(session_user, signature=None):
        """Send the record request with the session header of ``session_user`` and the given ``signature``."""
        request = mcp_stack.client.build_request("GET", record_path)
        return mcp_stack.submit(session_user, request, signature)

    # The session header alone is not served, and neither is a signature of another method, path, query or service.
    unsigned = read("owner")
    assert (unsigned.status_code, unsigned.json()) == (401, REFUSED)
    for signature in (
        mcp_stack.signature("owner", "POST", record_path),
        mcp_stack.signature("owner", "GET", "/api/mcp/list"),
        mcp_stack.signature("owner", "GET", record_path, b"tenant_id=TENANT_ID"),
        sign_identity(mcp_stack.identity("owner"), "runtime", "GET", record_path, b""),
    ):
        refused = read("owner", signature)
        assert (refused.status_code, refused.json()) == (401, REFUSED)

    # The caller is the signed account, whatever session header the request carries.
    response = read("outsider", mcp_stack.signature("owner", "GET", record_path))
    assert (response.status_code, response.json()) == (200, {
        "mcp_name": "personal_tools", "mcp_server": URL, "authorization_token": None, "custom_headers": None,
        "ssl_verify": True, "status": "success",
    })
    for user in ("outsider", "foreign_admin"):
        response = read("owner", mcp_stack.signature(user, "GET", record_path))
        assert (response.status_code, response.json()) == (404, NOT_FOUND)

    # A change is refused for the signed account without a grant, whatever session header it carries.
    change = {"mcp_id": mcp_id, "name": "personal_tools", "server_url": URL, "description": "Changed"}

    def update(session_user, signature=None):
        """Send the change with the session header of ``session_user`` and the given Gateway ``signature``."""
        request = mcp_stack.client.build_request("PUT", "/api/mcp/update", json=change)
        return mcp_stack.submit(session_user, request, signature)

    response = update("owner", mcp_stack.signature("outsider", "PUT", "/api/mcp/update"))
    assert (response.status_code, response.json()) == (404, NOT_FOUND)
    assert service_row(mcp_id).description is None
    unsigned = update("owner")
    assert (unsigned.status_code, unsigned.json()) == (401, REFUSED)

    # The grant list route sits behind the same boundary.
    request = mcp_stack.client.build_request(
        "GET", "/api/grant/list", params={"resource_type": "mcp", "resource_id": mcp_id},
    )
    unsigned = mcp_stack.submit("owner", request)
    assert (unsigned.status_code, unsigned.json()) == (401, REFUSED)
    assert_grant_list(mcp_stack.grant_list("owner", mcp_id), mcp_id, [])


def test_grant_takes_effect_for_every_reader(mcp_stack):
    """A saved grant reaches the list, the record, the changes, both selection reads and the grant list alike"""
    shared = [(EDITORS, "edit"), (READERS, "view")]
    mcp_id = mcp_stack.create("owner", "team_tools", shared)
    assert stored_grants(mcp_id) == shared
    # The grant table describes the sharing; the legacy columns of the record only summarise it.
    row = service_row(mcp_id)
    assert (row.tenant_id, row.created_by, row.delete_flag) == (TENANT_ID, "owner", "N")
    assert (row.group_ids, row.ingroup_permission) == ("1,3", "READ_ONLY")
    access = {**ROLE_ACCESS, "owner": "EDIT", "editor": "EDIT", "viewer": "READ_ONLY"}
    assert_access(mcp_stack, mcp_id, access, shared)
    # The list reports the permission and the legacy summary of the same grants.
    listed = mcp_stack.listed("viewer")[mcp_id]
    assert (listed["permission"], listed["group_ids"]) == ("READ_ONLY", "1,3")

    # On request the grant list route serves the grants one page at a time.
    response = mcp_stack.grant_list("viewer", mcp_id, page=1, page_size=1)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert (data["page"], data["page_size"], data["total"], data["total_pages"]) == (1, 1, 2, 2)
    assert [(item["group_id"], item["action"]) for item in data["items"]] == [(EDITORS, "edit")]

    # A request of an older client that sends the two legacy fields alone stores the same kind of grant.
    legacy_id = mcp_stack.create("owner", "legacy_tools", group_ids="3", ingroup_permission="EDIT")
    assert stored_grants(legacy_id) == [(READERS, "edit")]
    assert (service_row(legacy_id).group_ids, service_row(legacy_id).ingroup_permission) == ("3", "EDIT")

    # Without a grant a service reaches its creator and the callers with full scope only.
    personal_id = mcp_stack.create("editor", "personal_tools")
    assert stored_grants(personal_id) == []
    assert service_row(personal_id).group_ids is None
    assert_access(mcp_stack, personal_id, {**ROLE_ACCESS, "editor": "EDIT", "owner": None, "viewer": None})


def test_revoking_a_grant_ends_access(mcp_stack):
    """Changing grants takes effect at once and needs the edit permission"""
    shared = [(EDITORS, "edit"), (READERS, "view")]
    mcp_id = mcp_stack.create("owner", "team_tools", shared)
    others = {**ROLE_ACCESS, "owner": "EDIT"}

    # A viewer and a caller without a grant are refused before the submitted grant is read.
    for user, refused in (("viewer", (403, NOT_EDITABLE)), ("outsider", (404, NOT_FOUND))):
        response = mcp_stack.update(user, mcp_id, grant=grant((EDITORS, "edit")))
        assert (response.status_code, response.json()) == refused
    assert stored_grants(mcp_id) == shared

    # An editor may change the grants. The revoked group loses access at once.
    response = mcp_stack.update("editor", mcp_id, grant=grant((EDITORS, "view")))
    assert (response.status_code, response.json()) == (200, UPDATED)
    assert stored_grants(mcp_id) == [(EDITORS, "view")]
    row = service_row(mcp_id)
    assert (row.group_ids, row.ingroup_permission) == ("1", "READ_ONLY")
    assert_access(
        mcp_stack, mcp_id, {**others, "editor": "READ_ONLY", "viewer": None}, [(EDITORS, "view")],
    )
    # Downgraded to view: the editor can no longer change the service or its grants.
    held = service_row(mcp_id).description
    for fields in ({"description": "Renamed"}, {"grant": grant((EDITORS, "edit"))}):
        response = mcp_stack.update("editor", mcp_id, **fields)
        assert (response.status_code, response.json()) == (403, NOT_EDITABLE)
    assert service_row(mcp_id).description == held

    # Clearing every grant leaves the creator and the callers with full scope.
    response = mcp_stack.update("owner", mcp_id, grant=grant())
    assert (response.status_code, response.json()) == (200, UPDATED)
    assert stored_grants(mcp_id) == []
    row = service_row(mcp_id)
    assert (row.group_ids, row.ingroup_permission) == ("", "PRIVATE")
    assert_access(mcp_stack, mcp_id, {**others, "editor": None, "viewer": None})

    # One request saves the grants together with a changed field.
    response = mcp_stack.update("owner", mcp_id, description="Shared with the readers", grant=grant((READERS, "edit")))
    assert (response.status_code, response.json()) == (200, UPDATED)
    assert service_row(mcp_id).description == "Shared with the readers"
    assert_access(mcp_stack, mcp_id, {**others, "editor": None, "viewer": "EDIT"}, [(READERS, "edit")])

    # A change without a grant field leaves the grants untouched.
    response = mcp_stack.update("viewer", mcp_id, description="Team tools")
    assert (response.status_code, response.json()) == (200, UPDATED)
    assert stored_grants(mcp_id) == [(READERS, "edit")]
    assert service_row(mcp_id).description == "Team tools"

    # An unknown service is reported as missing, not as denied, by both routes.
    missing = 10 ** 6
    response = mcp_stack.update("admin", missing, grant=grant())
    assert (response.status_code, response.json()) == (404, NOT_FOUND)
    assert_grant_list_missing(mcp_stack.grant_list("admin", missing))


def test_cross_tenant_access_is_rejected_without_side_effects(mcp_stack):
    """A grant may name active groups of the caller's tenant only, and a role held in another tenant grants nothing"""
    # A grant that names a group of another tenant fails the creation before anything is stored.
    rows = service_count()
    response = mcp_stack.send("owner", "POST", "/mcp/add", json={
        "name": "rejected_tools", "server_url": URL, "grant": grant((EDITORS, "view"), (FOREIGN, "edit")),
    })
    assert (response.status_code, response.json()) == (400, INVALID_GRANT)
    assert service_count() == rows

    shared = [(EDITORS, "edit")]
    mcp_id = mcp_stack.create("owner", "team_tools", shared)
    held = service_row(mcp_id)

    # Each update refuses the grant and leaves the grants and the service as they were.
    for user in ("owner", "editor", "admin"):
        response = mcp_stack.update(user, mcp_id, description="Changed", grant=grant((FOREIGN, "edit")))
        assert (response.status_code, response.json()) == (400, INVALID_GRANT)
        assert stored_grants(mcp_id) == shared
        assert service_row(mcp_id).description == held.description

    # An administrator of another tenant holds no row of the service and cannot change it.
    foreign = "foreign_admin"
    response = mcp_stack.record(foreign, mcp_id)
    assert (response.status_code, response.json()) == (404, NOT_FOUND)
    assert_grant_list_missing(mcp_stack.grant_list(foreign, mcp_id))
    response = mcp_stack.update(foreign, mcp_id, description="Changed", grant=grant((FOREIGN, "edit")))
    assert (response.status_code, response.json()) == (404, NOT_FOUND)
    assert stored_grants(mcp_id) == shared

    # The tenant parameter of the management routes gives that account no role in the tenant of the service.
    response = mcp_stack.record(foreign, mcp_id, tenant_id=TENANT_ID)
    assert (response.status_code, response.json()) == (404, NOT_FOUND)
    response = mcp_stack.send(foreign, "PUT", "/mcp/update", params={"tenant_id": TENANT_ID}, json={
        "mcp_id": mcp_id, "name": "team_tools", "server_url": URL, "description": "Changed",
    })
    assert (response.status_code, response.json()) == (404, NOT_FOUND)
    assert mcp_stack.listed(foreign) == {} and mcp_stack.listed(foreign, tenant_id=TENANT_ID) == {}
    assert service_row(mcp_id).description == held.description
    assert_access(mcp_stack, mcp_id, {**ROLE_ACCESS, "owner": "EDIT", "editor": "EDIT", "viewer": None}, shared)


def test_delete_removes_the_service_and_its_grants(mcp_stack):
    """Deleting an MCP service removes its grants, its tools and every access to it"""
    mcp_id = mcp_stack.create("owner", "team_tools", [(EDITORS, "edit"), (READERS, "view")])

    # The creator deletes the service by its ID; its grants and the tool that reached it go with it.
    response = mcp_stack.delete("owner", mcp_id)
    assert (response.status_code, response.json()) == (200, DELETED)
    row = service_row(mcp_id)
    assert (row.delete_flag, row.updated_by) == ("Y", "owner")
    assert stored_grants(mcp_id) == []
    assert tool_available("team_tools") is False
    for user in ACCOUNTS:
        response = mcp_stack.record(user, mcp_id)
        assert (response.status_code, response.json()) == (404, NOT_FOUND)
        assert_grant_list_missing(mcp_stack.grant_list(user, mcp_id))
        assert mcp_stack.listed(user) == {}
    for user in DRAFTS:
        assert "team_tools" not in mcp_stack.selected(user)

    # Neither the deleted service nor an unknown service can be changed any more.
    for target in (mcp_id, 10 ** 6):
        response = mcp_stack.update("admin", target, grant=grant((EDITORS, "edit")))
        assert (response.status_code, response.json()) == (404, NOT_FOUND)
    response = mcp_stack.delete("owner", 10 ** 6)
    assert (response.status_code, response.json()) == (404, NOT_FOUND)
    assert stored_grants(mcp_id) == []

    # A service that runs in a container is stopped with it, whichever delete route removes it.
    boxed_id = mcp_stack.seed("boxed_tools", container_id=BOX)
    packed_id = mcp_stack.seed("packed_tools", container_id=PACK)
    for target in (boxed_id, packed_id):
        mcp_stack.update("admin", target, grant=grant((READERS, "edit")))
        assert stored_grants(target) == [(READERS, "edit")]
    assert mcp_stack.delete("owner", boxed_id).status_code == 200
    response = mcp_stack.send("owner", "DELETE", f"/mcp/container/{PACK}")
    assert (response.status_code, response.json()) == (200, REMOVED)
    assert STOPPED == [BOX, PACK]
    for target, name in ((boxed_id, "boxed_tools"), (packed_id, "packed_tools")):
        assert service_row(target).delete_flag == "Y"
        assert stored_grants(target) == []
        assert tool_available(name) is False


def test_a_service_public_before_the_upgrade_stays_editable_by_everyone(mcp_stack):
    """A service the whole tenant used before grants existed keeps that access from one tenant-wide grant"""
    # The upgrade stores one tenant-wide grant for every service that had no group restriction.
    public_id = mcp_stack.seed_public("public_tools")
    assert stored_grants(public_id) == [("all", "edit")]

    # Every member of the tenant edits the service, and the grant list reports the tenant-wide grant.
    for user in ("owner", "editor", "viewer", "outsider"):
        response = mcp_stack.record(user, public_id)
        assert (response.status_code, response.json()["mcp_name"]) == (200, "public_tools")
        assert mcp_stack.listed(user)[public_id]["permission"] == "EDIT"
        assert_grant_list_everyone(mcp_stack.grant_list(user, public_id), public_id)
        assert mcp_stack.update(user, public_id, description=f"Changed by {user}").status_code == 200
        assert "public_tools" in mcp_stack.selected(user)
    assert_grant_list_missing(mcp_stack.grant_list("foreign_admin", public_id))

    # Newly requested tenant access is view-only, unlike the migrated edit grant.
    new_id = mcp_stack.create("owner", "tenant_tools", grant={"scope": "all", "items": []})
    assert stored_grants(new_id) == [("all", "view")]
    assert mcp_stack.listed("outsider")[new_id]["permission"] == "READ_ONLY"
    assert "tenant_tools" in mcp_stack.selected("outsider")
    assert_grant_list_missing(mcp_stack.grant_list("foreign_admin", new_id))

    # Unknown scopes are still rejected before the route runs.
    rows = service_count()
    response = mcp_stack.send("owner", "POST", "/mcp/add", json={
        "name": "everyone_tools", "server_url": URL, "grant": {"scope": "unknown", "items": []},
    })
    assert response.status_code == 422
    assert service_count() == rows

    # A change without a grant field leaves the tenant-wide grant in place, and a group grant replaces it.
    response = mcp_stack.update("viewer", public_id, description="Changed again")
    assert (response.status_code, response.json()) == (200, UPDATED)
    assert stored_grants(public_id) == [("all", "edit")]
    response = mcp_stack.update("outsider", public_id, grant=grant((READERS, "view")))
    assert (response.status_code, response.json()) == (200, UPDATED)
    assert stored_grants(public_id) == [(READERS, "view")]
    assert_access(
        mcp_stack, public_id, {**ROLE_ACCESS, "owner": None, "editor": None, "viewer": "READ_ONLY", "outsider": None},
        [(READERS, "view")],
    )


def test_declared_permission_points_take_effect(mcp_stack):
    """A declared full-scope point edits every service, and a declared inventory point reads them without a grant"""
    shared_id = mcp_stack.create("owner", "team_tools", [(EDITORS, "edit"), (READERS, "view")])
    personal_id = mcp_stack.create("editor", "personal_tools")
    held = {shared_id: [(EDITORS, "edit"), (READERS, "view")], personal_id: []}

    # The role that declares the full-scope point of MCP services edits a service it holds no grant for.
    for mcp_id, grants in held.items():
        assert mcp_stack.listed("point_role")[mcp_id]["permission"] == "EDIT"
        assert mcp_stack.update("point_role", mcp_id, description="Changed").status_code == 200
        assert_grant_list(mcp_stack.grant_list("point_role", mcp_id), mcp_id, grants)

    # The role that declares the inventory point lists every service read-only and without credentials,
    # and its tool, refresh and health routes serve every service of the tenant.
    for mcp_id in held:
        item = mcp_stack.listed("ops")[mcp_id]
        assert item["permission"] == "READ_ONLY"
        assert "authorization_token" not in item and "custom_headers" not in item
        assert (mcp_stack.tools("ops", mcp_id).status_code, mcp_stack.tools("ops", mcp_id).json()) == (200, TOOLS)
        assert (mcp_stack.refresh("ops", mcp_id).json()) == REFRESHED
        assert (mcp_stack.health("ops", mcp_id).json()) == HEALTHY
    # Its health check reports the state of the endpoint and does not write it to the service.
    status = service_row(shared_id).status
    with mcp_stack.endpoint_down():
        response = mcp_stack.health("ops", shared_id)
        assert (response.status_code, response.json()) == (503, {"message": "MCP connection failed"})
    assert service_row(shared_id).status == status

    # The inventory point is no grant: the routes that need one keep their answers.
    for mcp_id in held:
        response = mcp_stack.record("ops", mcp_id)
        assert (response.status_code, response.json()) == (404, NOT_FOUND)
        assert_grant_list_missing(mcp_stack.grant_list("ops", mcp_id))
        response = mcp_stack.update("ops", mcp_id, description="Changed")
        assert (response.status_code, response.json()) == (404, NOT_FOUND)
        response = mcp_stack.enabled("ops", mcp_id, False)
        assert (response.status_code, response.json()) == (404, NOT_FOUND)
    assert mcp_stack.selected("ops") == set()


def test_tool_and_container_routes_follow_the_same_grants(mcp_stack):
    """The tool, health, container and log routes answer like the list for every case account"""
    mcp_id = mcp_stack.create("owner", "team_tools", [(EDITORS, "edit"), (READERS, "view")])

    # Tools, a refresh and a health check need the visibility of the service, so a viewer may ask for them too.
    access = {**ROLE_ACCESS, "owner": "EDIT", "editor": "EDIT", "viewer": "READ_ONLY"}
    for user, permission in access.items():
        answers = (
            (mcp_stack.tools(user, mcp_id), TOOLS),
            (mcp_stack.refresh(user, mcp_id), REFRESHED),
            (mcp_stack.health(user, mcp_id), HEALTHY),
        )
        for response, body in answers:
            expected = (404, NOT_FOUND) if permission is None else (200, body)
            assert (response.status_code, response.json()) == expected, user
    # The refresh stores the tools the endpoint lists, and a refused request never reaches that endpoint.
    assert stored_tools(mcp_id) == TOOL_NAMES
    sent = len(mcp_stack.endpoint.requests)
    for user in ACCOUNTS:
        response = mcp_stack.tools(user, 10 ** 6)
        assert (response.status_code, response.json()) == (404, NOT_FOUND), user
    for user in ("outsider", "foreign_admin"):
        refused = (mcp_stack.tools(user, mcp_id), mcp_stack.refresh(user, mcp_id), mcp_stack.health(user, mcp_id))
        for response in refused:
            assert (response.status_code, response.json()) == (404, NOT_FOUND), user
    assert len(mcp_stack.endpoint.requests) == sent

    # A container belongs to the service that runs in it: the grants of that service decide who may
    # edit the container and read its logs.
    boxed_id = mcp_stack.seed("boxed_tools", container_id=BOX)
    assert mcp_stack.update("admin", boxed_id, grant=grant((READERS, "edit"))).status_code == 200
    expected = {
        "viewer": "EDIT", "admin": "EDIT", "point_role": "EDIT",
        "editor": "READ_ONLY", "owner": "READ_ONLY", "outsider": "READ_ONLY", "ops": "READ_ONLY",
    }
    for user, permission in expected.items():
        assert mcp_stack.containers(user) == {BOX: permission}, user
    assert mcp_stack.containers("foreign_admin") == {}
    # The logs need the visibility of the service only. A reader of the tenant inventory reads the logs of
    # every container the daemon reports for the tenant.
    for user in ("viewer", "admin", "ops"):
        response = mcp_stack.logs(user, BOX)
        assert response.status_code == 200, user
        assert '"status": "connected"' in response.text and f"log line of {BOX}" in response.text
    for user in ("editor", "outsider", "foreign_admin"):
        response = mcp_stack.logs(user, BOX)
        assert (response.status_code, response.json()) == (404, CONTAINER_NOT_FOUND), user

    # Revoking the grant ends the access to the container at once; the inventory reader keeps reading the logs.
    response = mcp_stack.update("viewer", boxed_id, grant=grant())
    assert (response.status_code, response.json()) == (200, UPDATED)
    assert mcp_stack.containers("viewer") == {BOX: "READ_ONLY"}
    response = mcp_stack.logs("viewer", BOX)
    assert (response.status_code, response.json()) == (404, CONTAINER_NOT_FOUND)
    assert mcp_stack.logs("ops", BOX).status_code == 200


def test_a_grant_lets_a_reader_bind_the_tools_of_the_service(mcp_stack):
    """Any grant, view or edit, lets its holder bind the tools of the service, as a full-scope role does"""
    mcp_stack.create("owner", "team_tools", [(EDITORS, "edit"), (READERS, "view")])
    mcp_stack.create("editor", "personal_tools")
    shared, personal = mcp_stack.tool_of("team_tools"), mcp_stack.tool_of("personal_tools")
    catalog = {"team_tools_tool", "personal_tools_tool"}

    # The palette offers every tool and marks those of the services the caller holds neither a grant nor full
    # scope for.
    marked = {
        "owner": {"personal_tools_tool"}, "editor": set(), "viewer": {"personal_tools_tool"},
        "admin": set(), "point_role": set(), "outsider": catalog, "ops": catalog,
    }
    for user, names in marked.items():
        assert set(mcp_stack.palette(user)) == catalog, user
        assert mcp_stack.marked_tools(user) == names, user

    # Saving an Agent draft binds the tool for a viewer and for an editor of the service alike.
    for user in ("viewer", "editor"):
        response = mcp_stack.save_tools(user, [shared], display_name=f"Draft of {user}")
        assert (response.status_code, response.json()) == (200, {"agent_id": DRAFTS[user]}), user
        assert draft_binding(user, shared) is True, user
        assert draft_field(user, "display_name") == f"Draft of {user}", user

    # The creator and a caller with full scope bind the tool of a service that holds no grant for them.
    for user, tool in (("owner", shared), ("editor", personal), ("point_role", personal)):
        response = mcp_stack.save_tools(user, [tool])
        assert (response.status_code, response.json()) == (200, {"agent_id": DRAFTS[user]}), user
        assert draft_binding(user, tool) is True, user

    # The tool configuration route follows the same rule: a viewer switches the tool, and a caller with full
    # scope binds the tool of a service that holds no grant for that caller.
    for enabled in (False, True):
        response = mcp_stack.switch_tool("viewer", shared, enabled)
        assert response.status_code == 200, response.text
        assert draft_binding("viewer", shared) is enabled
    response = mcp_stack.switch_tool("admin", personal, True)
    assert response.status_code == 200, response.text
    assert draft_binding("admin", personal) is True


def test_a_caller_without_a_grant_cannot_bind_the_tools_of_the_service(mcp_stack):
    """A caller without a grant binds no tool of the service; every route that binds refuses before any write"""
    mcp_stack.create("owner", "team_tools", [(EDITORS, "edit"), (READERS, "view")])
    tool = mcp_stack.tool_of("team_tools")

    # The palette still names the tool, so that it can be removed from an Agent, and marks it.
    offered = mcp_stack.palette("outsider")["team_tools_tool"]
    assert (offered["is_available"], offered["mcp_grant_missing"]) == (True, True)

    # The Agent save refuses the new binding and stores nothing else the request carried.
    response = mcp_stack.save_tools("outsider", [tool], display_name="Refused")
    assert (response.status_code, response.json()) == (400, AGENT_REFUSED_TOOL)
    assert draft_binding("outsider", tool) is None
    assert draft_field("outsider", "display_name") is None

    # The same request that creates an Agent stores no Agent.
    rows = agent_count()
    response = mcp_stack.send(
        "outsider", "POST", "/agent/update", json={"name": "refused", "enabled_tool_ids": [tool]}
    )
    assert (response.status_code, response.json()) == (400, AGENT_REFUSED_TOOL)
    assert agent_count() == rows

    # The tool configuration route answers as it does for an unknown tool and writes no instance.
    response = mcp_stack.switch_tool("outsider", tool, True)
    assert (response.status_code, response.json()) == (404, TOOL_REFUSED)
    assert draft_binding("outsider", tool) is None

    # An administrator of another tenant finds none of the tools of this tenant, and neither route binds one of
    # them onto a draft of this tenant.
    assert mcp_stack.palette("foreign_admin") == {}
    foreign = {"tool_id": tool, "agent_id": DRAFTS["owner"], "params": {}, "enabled": True}
    response = mcp_stack.send("foreign_admin", "POST", "/tool/update", json=foreign)
    assert (response.status_code, response.json()) == (404, TOOL_REFUSED_FOREIGN_DRAFT)
    body = {"agent_id": DRAFTS["owner"], "enabled_tool_ids": [tool]}
    response = mcp_stack.send("foreign_admin", "POST", "/agent/update", json=body)
    assert (response.status_code, response.json()) == (404, {"message": "Agent not found."})
    assert draft_binding("owner", tool) is None
    assert draft_field("owner", "updated_by") is None


def test_revoking_a_grant_ends_the_right_to_bind_and_keeps_bound_tools(mcp_stack):
    """After a grant is revoked the tools of the service can no longer be bound, and a bound tool is kept"""
    mcp_id = mcp_stack.create("owner", "team_tools", [(READERS, "view")])
    tool = mcp_stack.tool_of("team_tools")

    # The tool configuration route: a reader binds the tool, and loses the right to bind it again when the
    # creator clears the grant. Switching a bound tool off still works.
    assert mcp_stack.switch_tool("viewer", tool, True).status_code == 200
    assert draft_binding("viewer", tool) is True
    assert mcp_stack.marked_tools("viewer") == set()
    response = mcp_stack.update("owner", mcp_id, grant=grant())
    assert (response.status_code, response.json()) == (200, UPDATED)
    assert mcp_stack.marked_tools("viewer") == {"team_tools_tool"}
    assert mcp_stack.switch_tool("viewer", tool, False).status_code == 200
    assert draft_binding("viewer", tool) is False
    response = mcp_stack.switch_tool("viewer", tool, True)
    assert (response.status_code, response.json()) == (404, TOOL_REFUSED)
    assert draft_binding("viewer", tool) is False

    # A new grant restores the right to bind.
    response = mcp_stack.update("owner", mcp_id, grant=grant((READERS, "edit")))
    assert (response.status_code, response.json()) == (200, UPDATED)
    assert mcp_stack.marked_tools("viewer") == set()
    assert mcp_stack.switch_tool("viewer", tool, True).status_code == 200
    assert draft_binding("viewer", tool) is True

    # The Agent save: the bound tool is kept when the revoked reader saves the draft again, and unselecting it
    # still works.
    assert mcp_stack.update("owner", mcp_id, grant=grant()).status_code == 200
    assert mcp_stack.marked_tools("viewer") == {"team_tools_tool"}
    response = mcp_stack.save_tools("viewer", [tool], display_name="Notes")
    assert (response.status_code, response.json()) == (200, {"agent_id": DRAFTS["viewer"]})
    assert draft_binding("viewer", tool) is True
    response = mcp_stack.save_tools("viewer", [])
    assert (response.status_code, response.json()) == (200, {"agent_id": DRAFTS["viewer"]})
    assert draft_binding("viewer", tool) is False

    # Binding the tool again is refused, and the refusal stores nothing else the request carried.
    response = mcp_stack.save_tools("viewer", [tool], display_name="Refused")
    assert (response.status_code, response.json()) == (400, AGENT_REFUSED_TOOL)
    assert draft_binding("viewer", tool) is False
    assert draft_field("viewer", "display_name") == "Notes"
    response = mcp_stack.switch_tool("viewer", tool, True)
    assert (response.status_code, response.json()) == (404, TOOL_REFUSED)
    assert draft_binding("viewer", tool) is False

    # A new grant restores the right to bind on this route as well.
    assert mcp_stack.update("owner", mcp_id, grant=grant((READERS, "view"))).status_code == 200
    assert mcp_stack.marked_tools("viewer") == set()
    response = mcp_stack.save_tools("viewer", [tool])
    assert (response.status_code, response.json()) == (200, {"agent_id": DRAFTS["viewer"]})
    assert draft_binding("viewer", tool) is True


def test_an_inventory_reader_binds_nothing_and_a_tenant_wide_grant_binds_for_everyone(mcp_stack):
    """The inventory point is no right to bind a tool, and a tenant-wide grant binds the tool for every member"""
    shared_id = mcp_stack.create("owner", "team_tools", [(EDITORS, "edit")])
    personal_id = mcp_stack.create("editor", "personal_tools")
    catalog = {"team_tools_tool", "personal_tools_tool"}

    # The inventory reader lists every service of the tenant; the palette marks all of their tools and both
    # routes refuse to bind any of them.
    assert set(mcp_stack.listed("ops")) == {shared_id, personal_id}
    assert mcp_stack.marked_tools("ops") == catalog
    for service in ("team_tools", "personal_tools"):
        tool = mcp_stack.tool_of(service)
        response = mcp_stack.save_tools("ops", [tool])
        assert (response.status_code, response.json()) == (400, AGENT_REFUSED_TOOL)
        response = mcp_stack.switch_tool("ops", tool, True)
        assert (response.status_code, response.json()) == (404, TOOL_REFUSED)
        assert draft_binding("ops", tool) is None

    # The tenant-wide grant of a service that the whole tenant used before grants existed binds its tool for
    # every member of the tenant.
    mcp_stack.seed_public("public_tools")
    public = mcp_stack.tool_of("public_tools")
    for user in ("viewer", "outsider"):
        assert "public_tools_tool" not in mcp_stack.marked_tools(user), user
        response = mcp_stack.save_tools(user, [public])
        assert (response.status_code, response.json()) == (200, {"agent_id": DRAFTS[user]}), user
        assert draft_binding(user, public) is True, user


def test_the_tools_of_an_api_type_service_follow_its_grant(mcp_stack):
    """The tools an API-type service serves through the tenant MCP server follow the grants of that service"""
    api_id = mcp_stack.seed("weather_api", config_json={"openapi": "3.0.0", "paths": {}})
    assert mcp_stack.update("admin", api_id, grant=grant((READERS, "view"))).status_code == 200
    # A regular service whose name starts like the name of the API-type service takes no part in the attribution.
    mcp_stack.create("editor", "weather")
    # Every tool the tenant MCP server serves carries one shared usage. Such a tool belongs to the API-type
    # service its name starts with; a platform tool belongs to no service.
    lookup = mcp_stack.store_tool("weather_api_lookup", LOCAL_MCP_NAME, origin_name="weather_api_lookup")
    platform = mcp_stack.store_tool("knowledge_base_search", LOCAL_MCP_NAME, origin_name="knowledge_base_search")

    # The palette marks the tool of the service for a caller without a grant only.
    for user, marked in (("viewer", False), ("outsider", True)):
        palette = mcp_stack.palette(user)
        assert palette["weather_api_lookup"]["mcp_grant_missing"] is marked, user
        assert palette["knowledge_base_search"]["mcp_grant_missing"] is False, user

    # A reader of the service binds its tool; a caller without a grant does not.
    response = mcp_stack.switch_tool("viewer", lookup, True)
    assert response.status_code == 200, response.text
    assert draft_binding("viewer", lookup) is True
    response = mcp_stack.switch_tool("outsider", lookup, True)
    assert (response.status_code, response.json()) == (404, TOOL_REFUSED)
    assert draft_binding("outsider", lookup) is None

    # The platform tools of the tenant MCP server belong to no service and every member of the tenant binds them.
    for user in ("viewer", "outsider"):
        response = mcp_stack.save_tools(user, [platform])
        assert (response.status_code, response.json()) == (200, {"agent_id": DRAFTS[user]}), user
        assert draft_binding(user, platform) is True, user
