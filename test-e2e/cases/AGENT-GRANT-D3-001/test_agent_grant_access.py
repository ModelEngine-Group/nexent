# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Agent grants through the Management routes.

The real Agent router, the real resource grant router and the product
exception handlers run behind the Gateway identity middleware against a
generated PostgreSQL schema. Every request carries a Gateway signature of
one case account. Everything behind that boundary is product code: the
routes, the Agent service, the Agent repository and the grant SDK.
"""

import os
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
from contracts.constants.constants import ASSET_OWNER_ROLE, ASSET_OWNER_TENANT_ID, TENANT_ID
from contracts.errors.exceptions import AgentNotFoundError, WorkbenchError
from permission.identity.downstream import IDENTITY_HEADER, sign_identity
from permission.identity.middleware import GatewayIdentityMiddleware
from permission.authorization.agent_debug import require_agent_runnable
from infrastructure.rdb.account_access import get_user_role_by_tenant
from infrastructure.rdb.account_record import (
    RolePermission, TenantGroupInfo, TenantGroupUser, UserAccount, UserOAuthAccount, UserTenant,
)
from infrastructure.rdb.agent_record import AgentInfo, AgentRelation, AgentVersion
from infrastructure.rdb.agent_snapshot_records import search_agent_info_by_agent_id
from infrastructure.rdb.base import SCHEMA, TableBase
from infrastructure.rdb.client import db_client, get_db_session
from infrastructure.rdb.resource_grants import ResourceGrant
from management.api.agent import configuration as agent_routes
from management.api.permission import grants as grant_routes
from infrastructure.rdb.a2a_execution_records import A2AExternalAgent, A2AExternalAgentRelation, A2AServerAgent
from management.db.agent.models import AgentRepository
from management.db.tag.models import DocumentTagProjection
from infrastructure.rdb.automation_proposal import AgentAutomationProposal
from infrastructure.rdb.automation_ownership import AgentAutomationRun, AgentAutomationTask
from infrastructure.rdb.conversation_record import ConversationRecord
from infrastructure.rdb.knowledge_search_records import KnowledgeRecord
from infrastructure.rdb.model_record import ModelRecord
from infrastructure.rdb.skill_execution_records import SkillInfo, SkillInstance, SkillToolRelation
from infrastructure.rdb.tag_records import (
    ResourceTagAssignment,
    TagBucket,
    TagBucketResourceType,
    TagDefinition,
    TagValue,
)
from infrastructure.rdb.mcp_execution_records import ToolInfo, ToolInstance
from permission.authorization import grant_storage, rbac
from permission.authorization.grants import ResourceType

pytestmark = [pytest.mark.case_id("AGENT-GRANT-D3-001"), pytest.mark.stage("D3")]

EDITORS, READERS, FOREIGN = 1, 3, 2  # Two groups of the Agent tenant and one group of another tenant.
GROUP_NAMES = {EDITORS: "Editors", READERS: "Readers", FOREIGN: "Other tenant"}
OTHER_TENANT = "b"
MODEL = 5  # A chat model of the Agent tenant; it makes a published Agent available for chat.
# The product exception handlers place the detail of every HTTP error under ``message``.
REFUSED = {"message": "Gateway identity required or invalid"}
NOT_ACCESSIBLE = {"message": "Agent is not accessible"}
NOT_EDITABLE = {"message": "You do not have permission to edit this agent"}
NOT_FOUND = {"message": "Agent not found."}
PUBLISHED_NOT_FOUND = {"message": "Published Agent not found."}
GRANT_LIST_DENIED = {"message": "No permission to access this agent"}
GRANT_LIST_MISSING = {"message": "agent not found"}
INVALID_GRANT = {"message": {"code": "VALIDATION_ERROR"}}
# Account: (role, tenant). ``point_role`` holds a role whose ``agent:full_scope`` permission point is declared in
# the role catalog of the case; ``admin`` has full scope because its role edits every resource of the tenant;
# ``asset_owner`` holds the Asset Owner role of the asset tenant, which the platform shares its Agents from.
ACCOUNTS = {
    "owner": ("USER", TENANT_ID),
    "editor": ("USER", TENANT_ID),
    "viewer": ("USER", TENANT_ID),
    "outsider": ("USER", TENANT_ID),
    "admin": ("ADMIN", TENANT_ID),
    "point_role": ("DEV", TENANT_ID),
    "foreign_admin": ("ADMIN", OTHER_TENANT),
    "asset_owner": (ASSET_OWNER_ROLE, ASSET_OWNER_TENANT_ID),
}
# Callers of the Agent tenant who hold no group grant and keep or lose access by their role.
ROLE_ACCESS = {"admin": "EDIT", "point_role": "EDIT", "outsider": None}


def grant(*items):
    """Build the grant field from ``(group_id, action)`` pairs."""
    return {"scope": "groups", "items": [{"group_id": group_id, "action": action} for group_id, action in items]}


def stored_grants(agent_id, *, tenant_id=TENANT_ID):
    """Return the grants of one Agent from the grant table of its ``tenant_id``."""
    with get_db_session() as session:
        rows = grant_storage.list_for_resource(
            session, tenant_id=tenant_id, resource_type=ResourceType.AGENT, resource_id=str(agent_id),
        )
    return sorted((row.group_id, row.action.value) for row in rows)


def agent_row(agent_id):
    """Return the columns the case reads of the draft row of one Agent, soft-deleted or not."""
    columns = (
        AgentInfo.tenant_id, AgentInfo.created_by, AgentInfo.delete_flag, AgentInfo.updated_by,
        AgentInfo.display_name, AgentInfo.group_ids, AgentInfo.ingroup_permission, AgentInfo.current_version_no,
    )
    with get_db_session() as session:
        row = session.execute(
            select(*columns).where(AgentInfo.agent_id == agent_id, AgentInfo.version_no == 0)
        ).one()
    return SimpleNamespace(**{column.name: value for column, value in zip(columns, row)})


def agent_count():
    """Return the number of Agent rows of every tenant, soft-deleted rows included."""
    with get_db_session() as session:
        return session.query(AgentInfo).count()


def assert_grant_list(response, agent_id, grants):
    """Check that the grant list route reports exactly the stored ``grants`` to a reader."""
    assert response.status_code == 200, response.text
    assert response.json() == {"message": "ok", "data": {
        "resource_type": "agent", "resource_id": str(agent_id), "scope": "groups",
        "total": len(grants),
        "total_edit": sum(action == "edit" for _, action in grants),
        "total_view": sum(action == "view" for _, action in grants),
        "items": [
            {"group_id": group_id, "group_name": GROUP_NAMES[group_id], "group_path": GROUP_NAMES[group_id], "action": action}
            for group_id, action in sorted(grants)
        ],
    }}


def assert_grant_list_denied(response):
    """Check the answer of the grant list route for a caller without a grant."""
    assert (response.status_code, response.json()) == (403, GRANT_LIST_DENIED)


def assert_grant_list_missing(response):
    """Check the answer of the grant list route for an Agent the caller's tenant does not hold."""
    assert (response.status_code, response.json()) == (404, GRANT_LIST_MISSING)


def assert_access(stack, agent_id, expected, grants=(), *, published=False):
    """Check detail, lists, chat selection, run gate and grant list of each case account.

    ``expected`` maps an account of the Agent tenant to its permission, or to
    ``None`` when it holds no grant; ``published`` tells whether the Agent has
    a published version. An administrator of another tenant is checked as
    well: that account holds no row of the Agent.
    """
    for user, permission in expected.items():
        readable = permission is not None
        detail = stack.detail(user, agent_id)
        grant_list = stack.grant_list(user, agent_id)
        if readable:
            assert detail.status_code == 200, detail.text
            assert detail.json()["permission"] == permission
            assert_grant_list(grant_list, agent_id, grants)
            assert stack.run_gate(user, agent_id) == "RUNNABLE"
        else:
            assert (detail.status_code, detail.json()) == (403, NOT_ACCESSIBLE)
            assert_grant_list_denied(grant_list)
            assert stack.run_gate(user, agent_id) == "AGENT_NOT_RUNNABLE"
        # Both draft lists name the Agent for its readers only and report the same permission.
        for listed in (stack.listed(user), stack.paged(user)):
            assert (agent_id in listed) == readable
            if readable:
                assert listed[agent_id]["permission"] == permission
        # The creator counts of the paged list describe the Agents the caller sees, and no hidden one.
        paged = stack.paged(user)
        created = sum(item["created_by"] == user for item in paged.values())
        assert stack.paged_counts(user) == {"all": len(paged), "created": created, "others": len(paged) - created}
        # The published lists and chat selection answer the same once the Agent is published.
        for listed in (stack.published(user), stack.published_page(user)):
            assert (agent_id in listed) == (readable and published)
        assert stack.selected(user, agent_id) == (readable and published)
    foreign = "foreign_admin"
    response = stack.detail(foreign, agent_id)
    assert (response.status_code, response.json()) == (404, NOT_FOUND)
    assert_grant_list_missing(stack.grant_list(foreign, agent_id))
    assert stack.run_gate(foreign, agent_id) == "AGENT_NOT_FOUND"
    for listed in (stack.listed(foreign), stack.paged(foreign), stack.published(foreign)):
        assert agent_id not in listed
    assert stack.selected(foreign, agent_id) is False


class AgentStack:
    """Call the mounted Management routes as one case account.

    Every request carries a Gateway signature of the account, bound to the
    method, the path and the query of that request, and the session header
    the Gateway forwards for the account.
    """

    def __init__(self, client, session_factory):
        self.client = client
        self.session_factory = session_factory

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
        """Send a request to ``/api`` + ``path`` as ``user``; the Gateway signature is bound to exactly this request."""
        request = self.client.build_request(method, f"/api{path}", **kwargs)
        return self.submit(user, request, self.signature(user, request.method, request.url.path, request.url.query))

    def create(self, user, name, items=None, **fields):
        """Create an Agent with the case model; ``items`` are ``(group_id, action)`` grants, ``None`` sends no grant field."""
        body = {
            "name": name, "display_name": name.replace("_", " ").title(), "description": f"Description of {name}",
            "model_ids": [MODEL], **fields,
        }
        if items is not None:
            body["grant"] = grant(*items)
        response = self.send(user, "POST", "/agent/update", json=body)
        assert response.status_code == 200, response.text
        return response.json()["agent_id"]

    def update(self, user, agent_id, **fields):
        """Change an Agent; ``fields`` are the request fields, including ``grant``."""
        return self.send(user, "POST", "/agent/update", json={"agent_id": agent_id, **fields})

    def detail(self, user, agent_id):
        """Return the response of the detail route for one Agent."""
        return self.send(user, "POST", "/agent/search_info", json={"agent_id": agent_id, "version_no": 0})

    def delete(self, user, agent_id):
        """Return the response of the delete route for one Agent."""
        return self.send(user, "DELETE", "/agent", json={"agent_id": agent_id})

    def grant_list(self, user, agent_id, **params):
        """Return the response of the grant list route for one Agent."""
        return self.send(user, "GET", "/grant/list", params={"resource_type": "agent", "resource_id": agent_id, **params})

    def listed(self, user):
        """Return the Agents ``user`` sees in the draft list, keyed by ID."""
        response = self.send(user, "GET", "/agent/list")
        assert response.status_code == 200, response.text
        return {item["agent_id"]: item for item in response.json()}

    def paged(self, user):
        """Return the Agents ``user`` sees in the paged draft list, keyed by ID."""
        response = self.send(user, "GET", "/agent/list/page", params={"page_size": 100})
        assert response.status_code == 200, response.text
        return {item["agent_id"]: item for item in response.json()["items"]}

    def paged_counts(self, user):
        """Return the creator counts the paged draft list reports to ``user``."""
        response = self.send(user, "GET", "/agent/list/page", params={"page_size": 100})
        assert response.status_code == 200, response.text
        return response.json()["creator_counts"]

    def publish(self, user, agent_id):
        """Publish the draft of one Agent as ``user``."""
        response = self.send(user, "POST", f"/agent/{agent_id}/publish", json={"version_name": "Release one"})
        assert (response.status_code, response.json()["version_no"]) == (200, 1), response.text

    def published(self, user):
        """Return the published Agents ``user`` sees, keyed by ID."""
        response = self.send(user, "GET", "/agent/published_list")
        assert response.status_code == 200, response.text
        return {item["agent_id"]: item for item in response.json()}

    def published_page(self, user):
        """Return the published Agents ``user`` may choose for chat, keyed by ID."""
        response = self.send(user, "GET", "/agent/published_list/page", params={"page_size": 50})
        assert response.status_code == 200, response.text
        return {item["agent_id"]: item for item in response.json()["items"]}

    def selected(self, user, agent_id):
        """Return whether chat selection resolves one published Agent for ``user``."""
        response = self.send(user, "GET", f"/agent/{agent_id}/published")
        if response.status_code == 404:
            assert response.json() == PUBLISHED_NOT_FOUND
            return False
        assert response.status_code == 200, response.text
        return True

    def run_gate(self, user, agent_id):
        """Return the result of the run entry check of ``user`` on one Agent.

        The check runs on the Agent row and the caller's role as the run
        entry points read them, against the grant table of the case.
        """
        _, tenant = ACCOUNTS[user]
        try:
            agent = search_agent_info_by_agent_id(agent_id, tenant, 0)
        except AgentNotFoundError:
            return "AGENT_NOT_FOUND"
        role = get_user_role_by_tenant(user_id=user, tenant_id=tenant)
        try:
            require_agent_runnable(agent, user_id=user, user_role=role)
        except WorkbenchError as error:
            return error.code
        return "RUNNABLE"


@pytest.fixture
def agent_stack(monkeypatch):
    dsn = os.getenv("NEXENT_GRANT_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.fail("Set NEXENT_GRANT_TEST_POSTGRES_DSN to a dedicated PostgreSQL test database")
    schema = f"agent_grant_case_{uuid4().hex}"
    engine = create_engine(dsn, hide_parameters=True, execution_options={"schema_translate_map": {SCHEMA: schema}})
    session_factory = sessionmaker(bind=engine)
    try:
        with engine.begin() as conn:
            conn.execute(CreateSchema(schema))
            # The tables of the routes the requests reach: Agent rows, versions and
            # relations, tool and skill bindings, model and tag projection, the
            # A2A and automation cleanup of the delete route, identity, groups and grants.
            TableBase.metadata.create_all(conn, tables=[model.__table__ for model in (
                AgentInfo, AgentVersion, AgentRelation, AgentRepository, ResourceGrant,
                RolePermission, UserAccount, UserTenant, UserOAuthAccount, TenantGroupInfo, TenantGroupUser,
                ToolInfo, ToolInstance, SkillInfo, SkillInstance, SkillToolRelation, ModelRecord, KnowledgeRecord,
                ConversationRecord,
                A2AServerAgent, A2AExternalAgent, A2AExternalAgentRelation,
                AgentAutomationTask, AgentAutomationRun, AgentAutomationProposal,
                TagBucket, TagBucketResourceType, TagDefinition, TagValue, ResourceTagAssignment, DocumentTagProjection,
            )])
            conn.execute(insert(RolePermission), [
                {"user_role": role, "permission_category": "RESOURCE", "permission_type": "AGENT", "permission_subtype": action}
                for role in ("USER", "ADMIN", "DEV", "ASSET_OWNER") for action in ("VIEW", "EDIT", "CREATE", "DELETE")
            ] + [
                {"user_role": role, "permission_category": "RESOURCE", "permission_type": "MODEL", "permission_subtype": "USE"}
                for role in ("USER", "ADMIN", "DEV", "ASSET_OWNER")
            ] + [
                {"user_role": "DEV", "permission_category": "RESOURCE", "permission_type": "AGENT", "permission_subtype": "FULL_SCOPE"},
            ])
            conn.execute(insert(UserAccount), [
                {"user_id": user_id, "user_roles": [role]} for user_id, (role, _) in ACCOUNTS.items()
            ])
            conn.execute(insert(UserTenant), [
                {"user_id": user_id, "tenant_id": tenant} for user_id, (_, tenant) in ACCOUNTS.items()
            ])
            conn.execute(insert(TenantGroupInfo), [
                {"group_id": EDITORS, "tenant_id": TENANT_ID, "group_name": "Editors", "group_path": "/1/", "parent_group_id": None},
                {"group_id": READERS, "tenant_id": TENANT_ID, "group_name": "Readers", "group_path": "/3/", "parent_group_id": None},
                {"group_id": FOREIGN, "tenant_id": OTHER_TENANT, "group_name": "Other tenant", "group_path": "/2/", "parent_group_id": None},
            ])
            conn.execute(insert(TenantGroupUser), [
                {"group_id": EDITORS, "user_id": "editor"}, {"group_id": READERS, "user_id": "viewer"},
            ])
            conn.execute(insert(ModelRecord), [{
                "model_id": MODEL, "model_name": "case-model", "model_type": "llm", "display_name": "Case model",
                "tenant_id": TENANT_ID, "delete_flag": "N",
            }])
        monkeypatch.setattr(db_client, "session_maker", session_factory)
        monkeypatch.setattr(rbac.authz_table, "_TABLE", None)
        monkeypatch.setattr(rbac.authz_table, "_VERSION_PROBE", None)
        # The case owns the signing key of its Gateway signatures, as a deployment configures its own.
        monkeypatch.setattr(environment, "GATEWAY_SIGNING_SECRET", token_hex(32))
        app = FastAPI()
        register_exception_handlers(app)
        app.add_middleware(GatewayIdentityMiddleware, audience="management", required=True)
        app.include_router(agent_routes.agent_config_router, prefix="/api")
        app.include_router(grant_routes.router, prefix="/api")
        with TestClient(app) as client:
            yield AgentStack(client, session_factory)
        with engine.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
    finally:
        engine.dispose()


def test_the_signed_identity_names_the_caller(agent_stack):
    """Each request is served for the account of its Gateway signature, and only when the signature is bound to it"""
    agent_id = agent_stack.create("owner", "personal_notes")
    detail_path = "/api/agent/search_info"
    body = {"agent_id": agent_id, "version_no": 0}

    def read(session_user, signature=None):
        """Send the detail request with the session header of ``session_user`` and, when given, a Gateway ``signature``."""
        request = agent_stack.client.build_request("POST", detail_path, json=body)
        return agent_stack.submit(session_user, request, signature)

    # The session header alone is not served, and neither is a signature of another method, path, query or service.
    unsigned = read("owner")
    assert (unsigned.status_code, unsigned.json()) == (401, REFUSED)
    for signature in (
        agent_stack.signature("owner", "GET", detail_path),
        agent_stack.signature("owner", "POST", "/api/agent/list"),
        agent_stack.signature("owner", "POST", detail_path, b"version_no=1"),
        sign_identity(agent_stack.identity("owner"), "runtime", "POST", detail_path, b""),
    ):
        refused = read("owner", signature)
        assert (refused.status_code, refused.json()) == (401, REFUSED)

    # The caller is the signed account, whatever session header the request carries.
    response = read("outsider", agent_stack.signature("owner", "POST", detail_path))
    assert (response.status_code, response.json()["permission"]) == (200, "EDIT")
    response = read("owner", agent_stack.signature("outsider", "POST", detail_path))
    assert (response.status_code, response.json()) == (403, NOT_ACCESSIBLE)
    response = read("owner", agent_stack.signature("foreign_admin", "POST", detail_path))
    assert (response.status_code, response.json()) == (404, NOT_FOUND)

    # A change is refused for the signed account without a grant, whatever session header it carries.
    change = {"agent_id": agent_id, "display_name": "Renamed"}
    request = agent_stack.client.build_request("POST", "/api/agent/update", json=change)
    response = agent_stack.submit("owner", request, agent_stack.signature("outsider", "POST", "/api/agent/update"))
    assert (response.status_code, response.json()) == (403, NOT_EDITABLE)
    assert agent_row(agent_id).display_name == "Personal Notes"
    request = agent_stack.client.build_request("POST", "/api/agent/update", json=change)
    unsigned = agent_stack.submit("owner", request)
    assert (unsigned.status_code, unsigned.json()) == (401, REFUSED)

    # The grant list route sits behind the same boundary.
    request = agent_stack.client.build_request(
        "GET", "/api/grant/list", params={"resource_type": "agent", "resource_id": agent_id},
    )
    unsigned = agent_stack.submit("owner", request)
    assert (unsigned.status_code, unsigned.json()) == (401, REFUSED)
    assert_grant_list(agent_stack.grant_list("owner", agent_id), agent_id, [])


def test_grant_takes_effect_for_every_reader(agent_stack):
    """A saved grant reaches the detail, the draft lists, the published lists, chat selection, the run gate and the grant list alike"""
    shared = [(EDITORS, "edit"), (READERS, "view")]
    agent_id = agent_stack.create("owner", "handbook", shared)
    assert stored_grants(agent_id) == shared
    # The grant table describes the sharing; the legacy columns of the Agent row only summarise it.
    row = agent_row(agent_id)
    assert (row.tenant_id, row.created_by, row.delete_flag) == (TENANT_ID, "owner", "N")
    assert (row.group_ids, row.ingroup_permission) == ("1,3", "READ_ONLY")
    access = {**ROLE_ACCESS, "owner": "EDIT", "editor": "EDIT", "viewer": "READ_ONLY"}
    assert_access(agent_stack, agent_id, access, shared)
    # Without a published version the Agent reaches no published list and cannot be selected for chat.
    for user in ACCOUNTS:
        assert agent_stack.published(user) == {} and agent_stack.published_page(user) == {}

    # Publishing does not change who may see the Agent; from then on its readers may also select it for chat.
    assert agent_row(agent_id).current_version_no in (None, 0)
    agent_stack.publish("owner", agent_id)
    assert agent_row(agent_id).current_version_no == 1
    assert_access(agent_stack, agent_id, access, shared, published=True)
    for user, permission in access.items():
        if permission is not None:
            assert agent_stack.published(user)[agent_id]["permission"] == permission
    # The draft list reports the permission and the legacy summary of the same grants.
    listed = agent_stack.listed("viewer")[agent_id]
    assert (listed["permission"], listed["group_ids"]) == ("READ_ONLY", [EDITORS, READERS])

    # On request the grant list route serves the grants one page at a time.
    response = agent_stack.grant_list("viewer", agent_id, page=1, page_size=1)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert (data["page"], data["page_size"], data["total"], data["total_pages"]) == (1, 1, 2, 2)
    assert [(item["group_id"], item["action"]) for item in data["items"]] == [(EDITORS, "edit")]

    # Omitted grants share the Agent with the creator's own groups for viewing.
    personal_id = agent_stack.create("editor", "personal_notes")
    assert stored_grants(personal_id) == [(EDITORS, "view")]
    row = agent_row(personal_id)
    assert (row.group_ids, row.ingroup_permission) == (str(EDITORS), "READ_ONLY")
    assert_access(
        agent_stack, personal_id, {**ROLE_ACCESS, "editor": "EDIT", "owner": None, "viewer": None},
        [(EDITORS, "view")],
    )


def test_revoking_a_grant_ends_access(agent_stack):
    """Changing grants takes effect at once and needs the edit permission"""
    shared = [(EDITORS, "edit"), (READERS, "view")]
    agent_id = agent_stack.create("owner", "handbook", shared)
    agent_stack.publish("owner", agent_id)
    others = {**ROLE_ACCESS, "owner": "EDIT"}

    # A viewer and a caller without a grant are refused before the submitted grant is read.
    for user in ("viewer", "outsider"):
        response = agent_stack.update(user, agent_id, grant=grant((EDITORS, "edit")))
        assert (response.status_code, response.json()) == (403, NOT_EDITABLE)
    assert stored_grants(agent_id) == shared

    # An editor may change the grants. The revoked group loses access at once.
    response = agent_stack.update("editor", agent_id, grant=grant((EDITORS, "view")))
    assert (response.status_code, response.json()) == (200, {"agent_id": agent_id})
    assert stored_grants(agent_id) == [(EDITORS, "view")]
    row = agent_row(agent_id)
    assert (row.group_ids, row.ingroup_permission) == ("1", "READ_ONLY")
    assert_access(
        agent_stack, agent_id, {**others, "editor": "READ_ONLY", "viewer": None}, [(EDITORS, "view")], published=True,
    )
    # Downgraded to view: the editor can no longer change the Agent or its grants.
    for fields in ({"display_name": "Renamed"}, {"grant": grant((EDITORS, "edit"))}):
        response = agent_stack.update("editor", agent_id, **fields)
        assert (response.status_code, response.json()) == (403, NOT_EDITABLE)
    assert agent_stack.detail("editor", agent_id).json()["display_name"] == "Handbook"

    # Clearing every grant leaves the creator and the callers with full scope.
    response = agent_stack.update("owner", agent_id, grant=grant())
    assert (response.status_code, response.json()) == (200, {"agent_id": agent_id})
    assert stored_grants(agent_id) == []
    row = agent_row(agent_id)
    assert (row.group_ids, row.ingroup_permission) == ("", "PRIVATE")
    assert_access(agent_stack, agent_id, {**others, "point_role": None, "editor": None, "viewer": None}, published=True)

    # One request saves the grants together with a changed field.
    response = agent_stack.update("owner", agent_id, display_name="Handbook v2", grant=grant((READERS, "edit")))
    assert (response.status_code, response.json()) == (200, {"agent_id": agent_id})
    assert agent_row(agent_id).display_name == "Handbook v2"
    assert_access(agent_stack, agent_id, {**others, "editor": None, "viewer": "EDIT"}, [(READERS, "edit")], published=True)

    # A change without a grant field leaves the grants untouched.
    response = agent_stack.update("viewer", agent_id, display_name="Handbook v3")
    assert (response.status_code, response.json()) == (200, {"agent_id": agent_id})
    assert stored_grants(agent_id) == [(READERS, "edit")]
    assert agent_row(agent_id).display_name == "Handbook v3"

    # An unknown Agent is reported as missing, not as denied, by both routes.
    missing = 10 ** 6
    response = agent_stack.update("admin", missing, grant=grant())
    assert (response.status_code, response.json()) == (404, NOT_FOUND)
    assert_grant_list_missing(agent_stack.grant_list("admin", missing))


def test_cross_tenant_access_is_rejected_without_side_effects(agent_stack):
    """A grant may name active groups of the caller's tenant only, and an Agent stays inside its tenant"""
    # A grant that names a group of another tenant fails the creation before anything is stored.
    rows = agent_count()
    response = agent_stack.send("owner", "POST", "/agent/update", json={
        "name": "rejected", "display_name": "Rejected", "grant": grant((EDITORS, "view"), (FOREIGN, "edit")),
    })
    assert (response.status_code, response.json()) == (400, INVALID_GRANT)
    assert agent_count() == rows

    shared = [(EDITORS, "edit")]
    agent_id = agent_stack.create("owner", "handbook", shared)
    held = agent_row(agent_id)

    # Each update refuses the grant and leaves the grants and the Agent as they were.
    for user in ("owner", "editor", "admin"):
        response = agent_stack.update(user, agent_id, display_name="Renamed", grant=grant((FOREIGN, "edit")))
        assert (response.status_code, response.json()) == (400, INVALID_GRANT)
        assert stored_grants(agent_id) == shared
        assert agent_row(agent_id).display_name == held.display_name

    # An administrator of another tenant holds no row of the Agent and cannot change it.
    foreign = "foreign_admin"
    response = agent_stack.detail(foreign, agent_id)
    assert (response.status_code, response.json()) == (404, NOT_FOUND)
    assert_grant_list_missing(agent_stack.grant_list(foreign, agent_id))
    response = agent_stack.update(foreign, agent_id, display_name="Renamed", grant=grant((FOREIGN, "edit")))
    assert (response.status_code, response.json()) == (404, NOT_FOUND)
    assert stored_grants(agent_id) == shared
    # The delete route reports success for that tenant and still changes nothing.
    response = agent_stack.delete(foreign, agent_id)
    assert (response.status_code, response.json()) == (200, {})
    row = agent_row(agent_id)
    assert (row.display_name, row.delete_flag) == (held.display_name, "N")
    assert stored_grants(agent_id) == shared
    assert_access(agent_stack, agent_id, {**ROLE_ACCESS, "owner": "EDIT", "editor": "EDIT", "viewer": None}, shared)


def test_delete_removes_the_agent_and_its_grants(agent_stack):
    """Deleting an Agent removes its grants and every access to it"""
    agent_id = agent_stack.create("owner", "handbook", [(EDITORS, "edit"), (READERS, "view")])
    agent_stack.publish("owner", agent_id)

    # The creator deletes the Agent; its grants go with it.
    response = agent_stack.delete("owner", agent_id)
    assert (response.status_code, response.json()) == (200, {})
    row = agent_row(agent_id)
    assert (row.delete_flag, row.updated_by) == ("Y", "owner")
    assert stored_grants(agent_id) == []
    for user in ACCOUNTS:
        response = agent_stack.detail(user, agent_id)
        assert (response.status_code, response.json()) == (404, NOT_FOUND)
        assert_grant_list_missing(agent_stack.grant_list(user, agent_id))
        assert agent_stack.listed(user) == {} and agent_stack.paged(user) == {}
        assert agent_stack.published(user) == {} and agent_stack.published_page(user) == {}
        assert agent_stack.selected(user, agent_id) is False
        assert agent_stack.run_gate(user, agent_id) == "AGENT_NOT_FOUND"

    # Neither the deleted Agent nor an unknown Agent can be changed any more.
    for target in (agent_id, 10 ** 6):
        response = agent_stack.update("admin", target, grant=grant((EDITORS, "edit")))
        assert (response.status_code, response.json()) == (404, NOT_FOUND)
    assert stored_grants(agent_id) == []


def test_an_asset_tenant_agent_stays_read_only(agent_stack):
    """Every role but the asset owner reads an Agent of the asset tenant; grants decide its lists and runs"""
    asset_id = agent_stack.create("asset_owner", "platform_helper", model_ids=[])
    row = agent_row(asset_id)
    assert (row.tenant_id, row.created_by) == (ASSET_OWNER_TENANT_ID, "asset_owner")
    assert stored_grants(asset_id, tenant_id=ASSET_OWNER_TENANT_ID) == []

    # The kept rule of the Agent module: such an Agent is read-only for every other account, grants aside.
    # Built-in administrators list every Agent of their tenant and of the asset tenant; other accounts
    # find only granted Agents there, so without a grant the Agent stays out of their lists and runs.
    full_scope = {user for user, (role, _) in ACCOUNTS.items() if role == "ADMIN"}
    for user in (user for user in ACCOUNTS if user != "asset_owner"):
        response = agent_stack.detail(user, asset_id)
        assert (response.status_code, response.json()["permission"]) == (200, "READ_ONLY"), user
        assert_grant_list(agent_stack.grant_list(user, asset_id), asset_id, [])
        # The draft write lookup is tenant-local even when the asset is readable.
        for fields in ({"display_name": "Renamed"}, {"grant": grant((EDITORS, "edit"))}):
            response = agent_stack.update(user, asset_id, **fields)
            assert (response.status_code, response.json()) == (404, NOT_FOUND), user
        assert agent_row(asset_id).display_name == row.display_name
        for listed in (agent_stack.listed(user), agent_stack.paged(user)):
            if user in full_scope:
                assert listed[asset_id]["permission"] == "READ_ONLY", user
            else:
                assert asset_id not in listed, user
        assert asset_id not in agent_stack.published(user)
        assert agent_stack.run_gate(user, asset_id) == ("RUNNABLE" if user in full_scope else "AGENT_NOT_RUNNABLE")
    assert stored_grants(asset_id, tenant_id=ASSET_OWNER_TENANT_ID) == []

    # The asset owner edits the Agent; of the other accounts only built-in administrators list or run it.
    response = agent_stack.detail("asset_owner", asset_id)
    assert (response.status_code, response.json()["permission"]) == (200, "EDIT")
    assert agent_stack.listed("asset_owner")[asset_id]["permission"] == "EDIT"
    assert agent_stack.run_gate("asset_owner", asset_id) == "RUNNABLE"
    response = agent_stack.update("asset_owner", asset_id, display_name="Platform Helper v2")
    assert (response.status_code, response.json()) == (200, {"agent_id": asset_id})
    assert agent_row(asset_id).display_name == "Platform Helper v2"
