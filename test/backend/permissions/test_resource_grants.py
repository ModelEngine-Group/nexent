# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Grant list view and the ``GET /api/grant/list`` endpoint of every connected resource type."""

from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, insert
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from ext_components.aidp.consts.aidp_exceptions import AidpKbNotFoundError, AidpKbPermissionDeniedError
from contracts.constants.constants import PERMISSION_READ
from contracts.errors.exceptions import AgentNotFoundError, McpNotFoundError
from infrastructure.rdb.account_record import TenantGroupInfo
from infrastructure.rdb.base import SCHEMA
from infrastructure.rdb.resource_grants import ResourceGrant
from management.api.permission import grants as grant_api
from management.services.knowledge_base import permission as knowledge_permission
from management.services.permission import resource_grants
from permission.authorization.grants import GrantAction, GrantRecord, GrantScope, ResourceType
from permission.authorization.models import CurrentUser

TENANT = "tenant"
KB_ID = "kb-1"
CALLER = CurrentUser("admin", TENANT, "ADMIN")

COMPANY = {"group_id": 1, "group_name": "Company", "group_path": "Company", "action": "edit"}
RESEARCH = {"group_id": 5, "group_name": "Research", "group_path": "Company / Research", "action": "view"}
# The ancestor 9 of this group no longer exists, so only its own name is shown.
ORPHAN = {"group_id": 6, "group_name": "Orphan", "group_path": "Orphan", "action": "view"}
UNPATHED = {"group_id": 7, "group_name": "Unpathed", "group_path": "Unpathed", "action": "edit"}
ITEMS = [COMPANY, RESEARCH, ORPHAN, UNPATHED]

# Grants to the groups above, then to a deleted group (3) and to a group of another tenant (2).
RECORDS = [
    GrantRecord(GrantScope.GROUPS, GrantAction.EDIT, 1),
    GrantRecord(GrantScope.GROUPS, GrantAction.VIEW, 5),
    GrantRecord(GrantScope.GROUPS, GrantAction.VIEW, 6),
    GrantRecord(GrantScope.GROUPS, GrantAction.EDIT, 7),
    GrantRecord(GrantScope.GROUPS, GrantAction.EDIT, 3),
    GrantRecord(GrantScope.GROUPS, GrantAction.EDIT, 2),
]


@pytest.fixture
def database(monkeypatch):
    """In-memory groups and the grant rows of one AIDP knowledge base."""
    # The endpoint runs in a worker thread; StaticPool keeps the in-memory database shared with it.
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
        execution_options={"schema_translate_map": {SCHEMA: None}},
    )
    with engine.begin() as connection:
        for model in (TenantGroupInfo, ResourceGrant):
            model.__table__.create(connection)
        # delete_flag is spelled out on every row: a shared default bind would overwrite explicit values.
        connection.execute(insert(TenantGroupInfo), [
            {"group_id": 1, "tenant_id": TENANT, "group_name": "Company", "group_path": "/1/", "delete_flag": "N"},
            {"group_id": 5, "tenant_id": TENANT, "group_name": "Research", "group_path": "/1/5/", "delete_flag": "N"},
            {"group_id": 6, "tenant_id": TENANT, "group_name": "Orphan", "group_path": "/9/6/", "delete_flag": "N"},
            {"group_id": 7, "tenant_id": TENANT, "group_name": "Unpathed", "group_path": None, "delete_flag": "N"},
            {"group_id": 3, "tenant_id": TENANT, "group_name": "Deleted", "group_path": "/1/3/", "delete_flag": "Y"},
            {"group_id": 2, "tenant_id": "other", "group_name": "Foreign", "group_path": "/2/", "delete_flag": "N"},
        ])
        connection.execute(insert(ResourceGrant), [
            {"grant_id": 1, "tenant_id": TENANT, "resource_type": ResourceType.AIDP_KB, "resource_id": KB_ID,
             "scope": GrantScope.GROUPS, "group_id": 1, "action": GrantAction.EDIT, "delete_flag": "N"},
            {"grant_id": 2, "tenant_id": TENANT, "resource_type": ResourceType.AIDP_KB, "resource_id": KB_ID,
             "scope": GrantScope.GROUPS, "group_id": 5, "action": GrantAction.VIEW, "delete_flag": "N"},
            {"grant_id": 3, "tenant_id": TENANT, "resource_type": ResourceType.AIDP_KB, "resource_id": KB_ID,
             "scope": GrantScope.GROUPS, "group_id": 6, "action": GrantAction.VIEW, "delete_flag": "N"},
            {"grant_id": 4, "tenant_id": TENANT, "resource_type": ResourceType.AIDP_KB, "resource_id": KB_ID,
             "scope": GrantScope.GROUPS, "group_id": 7, "action": GrantAction.EDIT, "delete_flag": "N"},
            {"grant_id": 5, "tenant_id": TENANT, "resource_type": ResourceType.AIDP_KB, "resource_id": KB_ID,
             "scope": GrantScope.GROUPS, "group_id": 3, "action": GrantAction.EDIT, "delete_flag": "N"},
            {"grant_id": 6, "tenant_id": TENANT, "resource_type": ResourceType.AIDP_KB, "resource_id": KB_ID,
             "scope": GrantScope.GROUPS, "group_id": 2, "action": GrantAction.EDIT, "delete_flag": "N"},
            {"grant_id": 7, "tenant_id": "other", "resource_type": ResourceType.AIDP_KB, "resource_id": KB_ID,
             "scope": GrantScope.GROUPS, "group_id": 2, "action": GrantAction.EDIT, "delete_flag": "N"},
            # The Agent 42 is granted to the same four visible groups.
            {"grant_id": 11, "tenant_id": TENANT, "resource_type": ResourceType.AGENT, "resource_id": "42",
             "scope": GrantScope.GROUPS, "group_id": 1, "action": GrantAction.EDIT, "delete_flag": "N"},
            {"grant_id": 12, "tenant_id": TENANT, "resource_type": ResourceType.AGENT, "resource_id": "42",
             "scope": GrantScope.GROUPS, "group_id": 5, "action": GrantAction.VIEW, "delete_flag": "N"},
            {"grant_id": 13, "tenant_id": TENANT, "resource_type": ResourceType.AGENT, "resource_id": "42",
             "scope": GrantScope.GROUPS, "group_id": 6, "action": GrantAction.VIEW, "delete_flag": "N"},
            {"grant_id": 14, "tenant_id": TENANT, "resource_type": ResourceType.AGENT, "resource_id": "42",
             "scope": GrantScope.GROUPS, "group_id": 7, "action": GrantAction.EDIT, "delete_flag": "N"},
            # The MCP service 7 is granted to the same four visible groups.
            {"grant_id": 21, "tenant_id": TENANT, "resource_type": ResourceType.MCP, "resource_id": "7",
             "scope": GrantScope.GROUPS, "group_id": 1, "action": GrantAction.EDIT, "delete_flag": "N"},
            {"grant_id": 22, "tenant_id": TENANT, "resource_type": ResourceType.MCP, "resource_id": "7",
             "scope": GrantScope.GROUPS, "group_id": 5, "action": GrantAction.VIEW, "delete_flag": "N"},
            {"grant_id": 23, "tenant_id": TENANT, "resource_type": ResourceType.MCP, "resource_id": "7",
             "scope": GrantScope.GROUPS, "group_id": 6, "action": GrantAction.VIEW, "delete_flag": "N"},
            {"grant_id": 24, "tenant_id": TENANT, "resource_type": ResourceType.MCP, "resource_id": "7",
             "scope": GrantScope.GROUPS, "group_id": 7, "action": GrantAction.EDIT, "delete_flag": "N"},
            # The skill 7 is granted to the same four visible groups.
            {"grant_id": 31, "tenant_id": TENANT, "resource_type": ResourceType.SKILL, "resource_id": "7",
             "scope": GrantScope.GROUPS, "group_id": 1, "action": GrantAction.EDIT, "delete_flag": "N"},
            {"grant_id": 32, "tenant_id": TENANT, "resource_type": ResourceType.SKILL, "resource_id": "7",
             "scope": GrantScope.GROUPS, "group_id": 5, "action": GrantAction.VIEW, "delete_flag": "N"},
            {"grant_id": 33, "tenant_id": TENANT, "resource_type": ResourceType.SKILL, "resource_id": "7",
             "scope": GrantScope.GROUPS, "group_id": 6, "action": GrantAction.VIEW, "delete_flag": "N"},
            {"grant_id": 34, "tenant_id": TENANT, "resource_type": ResourceType.SKILL, "resource_id": "7",
             "scope": GrantScope.GROUPS, "group_id": 7, "action": GrantAction.EDIT, "delete_flag": "N"},
        ])
    monkeypatch.setattr(resource_grants, "get_db_session", lambda: Session(engine))
    yield engine
    engine.dispose()


# --- Grant list view ------------------------------------------------------


def test_view_names_every_granted_group_of_the_tenant_with_its_path(database):
    result = resource_grants.build_grant_list(ResourceType.AIDP_KB, KB_ID, TENANT, RECORDS)

    assert result == {
        "resource_type": ResourceType.AIDP_KB, "resource_id": KB_ID, "scope": "groups",
        "total": 4, "total_edit": 2, "total_view": 2, "items": ITEMS,
    }
    assert not {"page", "page_size", "total_pages"} & result.keys()


@pytest.mark.parametrize("group_id", [2, 3, 99])
def test_grants_to_groups_missing_from_the_tenant_are_omitted(database, group_id):
    records = [GrantRecord(GrantScope.GROUPS, GrantAction.EDIT, group_id)]

    result = resource_grants.build_grant_list(ResourceType.AIDP_KB, KB_ID, TENANT, records)

    assert (result["items"], result["total"], result["total_edit"], result["total_view"]) == ([], 0, 0, 0)


@pytest.mark.parametrize("page,page_size,expected", [
    (1, 2, [COMPANY, RESEARCH]),
    (2, 2, [ORPHAN, UNPATHED]),
    (3, 2, []),
    (1, 3, [COMPANY, RESEARCH, ORPHAN]),
    (2, 3, [UNPATHED]),
])
def test_paging_cuts_the_visible_items_only(database, page, page_size, expected):
    result = resource_grants.build_grant_list(
        ResourceType.AIDP_KB, KB_ID, TENANT, RECORDS, page=page, page_size=page_size,
    )

    assert result["items"] == expected
    assert (result["total"], result["total_pages"], result["page"], result["page_size"]) == (4, 2, page, page_size)


@pytest.mark.parametrize("action", [GrantAction.EDIT, GrantAction.VIEW])
def test_view_of_a_tenant_wide_grant_reports_the_everyone_scope_and_its_action(database, action):
    """A platform service shared with its whole tenant has no group rows to list."""
    result = resource_grants.build_grant_list(
        ResourceType.MCP, "7", TENANT, [GrantRecord(GrantScope.ALL, action)], page=1, page_size=2,
    )

    assert result == {
        "resource_type": ResourceType.MCP, "resource_id": "7", "scope": "all", "action": action,
        "total": 0, "total_edit": 0, "total_view": 0, "items": [], "page": 1, "page_size": 2, "total_pages": 0,
    }


# --- GET /api/grant/list --------------------------------------------------

app = FastAPI()
app.include_router(grant_api.router, prefix="/api")
app.dependency_overrides[grant_api.authenticate] = lambda: CALLER
client = TestClient(app)


def read_grants(resource_type, resource_id=KB_ID, **params):
    return client.get("/api/grant/list", params={"resource_type": resource_type, "resource_id": resource_id, **params})


class TestAidpKnowledgeBase:
    """``aidp_kb`` grants are listed for a caller who passes the AIDP permission check."""

    def test_grants_are_listed_for_a_user_who_may_read_the_knowledge_base(self, database, monkeypatch):
        checks = Mock()
        monkeypatch.setattr(resource_grants.aidp_permission_service, "require_permission", checks)

        response = read_grants("aidp_kb")

        assert response.status_code == 200
        assert response.json() == {"message": "ok", "data": {
            "resource_type": "aidp_kb", "resource_id": KB_ID, "scope": "groups",
            "total": 4, "total_edit": 2, "total_view": 2, "items": ITEMS,
        }}
        # Access is decided for the caller of the request, at read level.
        checks.assert_called_once_with(KB_ID, CALLER.user_id, CALLER.tenant_id, "READ")

    def test_a_page_holds_part_of_the_grants(self, database, monkeypatch):
        monkeypatch.setattr(resource_grants.aidp_permission_service, "require_permission", Mock())

        response = read_grants("aidp_kb", page=2, page_size=3)

        assert response.status_code == 200
        assert response.json()["data"] == {
            "resource_type": "aidp_kb", "resource_id": KB_ID, "scope": "groups",
            "total": 4, "total_edit": 2, "total_view": 2,
            "page": 2, "page_size": 3, "total_pages": 2, "items": [UNPATHED],
        }

    def test_knowledge_base_without_read_access_is_forbidden(self, monkeypatch):
        monkeypatch.setattr(
            resource_grants.aidp_permission_service, "require_permission",
            Mock(side_effect=AidpKbPermissionDeniedError(KB_ID, CALLER.user_id, "READ")),
        )

        response = read_grants("aidp_kb")

        assert response.status_code == 403
        assert response.json()["detail"] == f"User {CALLER.user_id} lacks READ permission on {KB_ID}"

    def test_unknown_knowledge_base_is_not_found(self, monkeypatch):
        monkeypatch.setattr(
            resource_grants.aidp_permission_service, "require_permission",
            Mock(side_effect=AidpKbNotFoundError(KB_ID, TENANT)),
        )

        response = read_grants("aidp_kb")

        assert response.status_code == 404
        assert response.json()["detail"] == f"AIDP knowledge base {KB_ID} not found in tenant {TENANT}"


class TestKnowledgeBase:
    """``kb`` keeps its own not-found and permission errors and returns the same list view."""

    RECORD = {"index_name": "handbook", "tenant_id": TENANT, "knowledge_grants": RECORDS}

    def test_grants_are_listed_for_a_user_who_may_read_the_knowledge_base(self, database, monkeypatch):
        access = Mock(return_value={"handbook": "READ_ONLY"})
        monkeypatch.setattr(knowledge_permission, "get_knowledge_record", Mock(return_value=self.RECORD))
        monkeypatch.setattr(knowledge_permission, "resolve_knowledge_base_permissions", access)

        response = read_grants("kb", resource_id="handbook")

        assert response.status_code == 200
        assert response.json() == {"message": "ok", "data": {
            "resource_type": "kb", "resource_id": "handbook", "scope": "groups",
            "total": 4, "total_edit": 2, "total_view": 2, "items": ITEMS,
        }}
        access.assert_called_once_with([self.RECORD], CALLER.user_id, CALLER.tenant_id)

    def test_knowledge_base_without_read_access_is_forbidden(self, monkeypatch):
        monkeypatch.setattr(knowledge_permission, "get_knowledge_record", Mock(return_value=self.RECORD))
        monkeypatch.setattr(knowledge_permission, "resolve_knowledge_base_permissions", Mock(return_value={}))

        response = read_grants("kb", resource_id="handbook")

        assert response.status_code == 403
        assert response.json()["detail"] == "No permission to access this knowledge base"

    def test_unknown_knowledge_base_is_not_found(self, monkeypatch):
        monkeypatch.setattr(knowledge_permission, "get_knowledge_record", Mock(return_value=None))

        response = read_grants("kb", resource_id="handbook")

        assert response.status_code == 404
        assert response.json()["detail"] == "Knowledge base 'handbook' not found"


class TestAgent:
    """``agent`` grants are listed for a caller who holds a grant on the Agent."""

    AGENT = {"agent_id": 42, "tenant_id": TENANT, "created_by": "author"}

    @pytest.fixture(autouse=True)
    def agent(self, monkeypatch):
        lookup = Mock(return_value=dict(self.AGENT))
        monkeypatch.setattr(resource_grants, "search_agent_info_by_agent_id", lookup)
        monkeypatch.setattr(resource_grants, "get_user_role_by_tenant", Mock(return_value="USER"))
        self.access = Mock(return_value=PERMISSION_READ)
        monkeypatch.setattr(resource_grants, "resolve_agent_list_permission", self.access)
        return lookup

    def test_grants_are_listed_for_a_user_who_holds_a_grant(self, database):
        response = read_grants("agent", resource_id="42")

        assert response.status_code == 200
        assert response.json()["data"] == {
            "resource_type": "agent", "resource_id": "42", "scope": "groups",
            "total": 4, "total_edit": 2, "total_view": 2, "items": ITEMS,
        }
        # Access is decided for the caller on the draft row of the Agent.
        self.access.assert_called_once()
        assert self.access.call_args.args == ("USER", self.AGENT, CALLER.user_id)

    def test_a_page_holds_part_of_the_grants(self, database):
        response = read_grants("agent", resource_id="42", page=2, page_size=3)

        assert response.status_code == 200
        data = response.json()["data"]
        assert (data["total"], data["page"], data["page_size"], data["total_pages"]) == (4, 2, 3, 2)
        assert data["items"] == [UNPATHED]

    def test_agent_without_a_grant_is_forbidden(self, database):
        self.access.return_value = None

        response = read_grants("agent", resource_id="42")

        assert response.status_code == 403
        assert response.json()["detail"] == "No permission to access this agent"

    def test_an_agent_of_the_asset_tenant_is_read_for_every_role_but_the_asset_owner(self, database):
        """The detail route answers read-only for such an Agent, so its grants are listed as well."""
        self.access.return_value = PERMISSION_READ

        response = read_grants("agent", resource_id="42")

        assert response.status_code == 200
        # The answer of the detail route is reused; no second access decision is made.
        assert self.access.call_args.args == ("USER", self.AGENT, CALLER.user_id)

    def test_unknown_agent_is_not_found(self, database, agent):
        agent.side_effect = AgentNotFoundError("agent not found")

        response = read_grants("agent", resource_id="42")

        assert response.status_code == 404
        assert response.json()["detail"] == "agent not found"
        self.access.assert_not_called()

    def test_non_numeric_agent_id_is_not_found(self, database, agent):
        response = read_grants("agent", resource_id="handbook")

        assert response.status_code == 404
        assert response.json()["detail"] == "agent not found"
        # The identifier is refused before any row is read.
        agent.assert_not_called()
        self.access.assert_not_called()

    def test_grants_are_read_for_the_tenant_of_the_agent(self, database, agent, monkeypatch):
        """An Agent shared from another tenant keeps its grants in that tenant."""
        agent.return_value = {**self.AGENT, "tenant_id": "asset-owner"}
        read = Mock(wraps=resource_grants.grant_storage.list_for_resource)
        monkeypatch.setattr(resource_grants.grant_storage, "list_for_resource", read)

        response = read_grants("agent", resource_id="42")

        assert response.status_code == 200
        assert read.call_args.kwargs == {
            "tenant_id": "asset-owner", "resource_type": ResourceType.AGENT, "resource_id": "42",
        }


class TestMcp:
    """``mcp`` grants are listed for a caller who holds a grant on the service."""

    SERVICE = {"mcp_id": 7, "tenant_id": TENANT, "created_by": "author"}

    @pytest.fixture(autouse=True)
    def service(self, monkeypatch):
        """The visibility check accepts the caller as an editor of the service."""
        lookup = Mock(return_value=(dict(self.SERVICE), GrantAction.EDIT))
        monkeypatch.setattr(resource_grants, "load_visible_mcp_record", lookup)
        return lookup

    def test_grants_are_listed_for_a_user_who_holds_a_grant(self, database, service):
        response = read_grants("mcp", resource_id="7")

        assert response.status_code == 200
        assert response.json() == {"message": "ok", "data": {
            "resource_type": "mcp", "resource_id": "7", "scope": "groups",
            "total": 4, "total_edit": 2, "total_view": 2, "items": ITEMS,
        }}
        # Access is decided for the caller of the request on the record of the service.
        service.assert_called_once_with(7, CALLER.tenant_id, CALLER.user_id)

    def test_a_viewer_may_list_the_grants(self, database, service):
        """Reading the grants needs any grant, like the other reads of a service."""
        service.return_value = (dict(self.SERVICE), GrantAction.VIEW)

        response = read_grants("mcp", resource_id="7")

        assert response.status_code == 200
        assert response.json()["data"]["total"] == 4

    def test_a_page_holds_part_of_the_grants(self, database):
        response = read_grants("mcp", resource_id="7", page=2, page_size=3)

        assert response.status_code == 200
        data = response.json()["data"]
        assert (data["total"], data["page"], data["page_size"], data["total_pages"]) == (4, 2, 3, 2)
        assert data["items"] == [UNPATHED]

    def test_service_without_a_grant_is_not_found(self, database, service):
        """A service the caller cannot see is unknown, as on the MCP management routes."""
        service.side_effect = McpNotFoundError("MCP record not found")

        response = read_grants("mcp", resource_id="7")

        assert response.status_code == 404
        assert response.json()["detail"] == "MCP record not found"

    def test_non_numeric_service_id_is_not_found(self, database, service):
        response = read_grants("mcp", resource_id="handbook")

        assert response.status_code == 404
        assert response.json()["detail"] == "MCP record not found"
        # The identifier is refused before any row is read.
        service.assert_not_called()

    def test_a_padded_service_id_reads_the_grants_of_its_record(self, database, service):
        """The visibility check and the grant read name the same record."""
        response = read_grants("mcp", resource_id="007")

        assert response.status_code == 200
        assert (response.json()["data"]["resource_id"], response.json()["data"]["total"]) == ("7", 4)
        service.assert_called_once_with(7, CALLER.tenant_id, CALLER.user_id)

    def test_grants_are_read_for_the_tenant_of_the_request(self, database, monkeypatch):
        read = Mock(wraps=resource_grants.grant_storage.list_for_resource)
        monkeypatch.setattr(resource_grants.grant_storage, "list_for_resource", read)

        response = read_grants("mcp", resource_id="7")

        assert response.status_code == 200
        assert read.call_args.kwargs == {
            "tenant_id": TENANT, "resource_type": ResourceType.MCP, "resource_id": "7",
        }


class TestSkill:
    """``skill`` grants are listed for a caller who may read the skill."""

    SKILL = {"skill_id": 7, "name": "handbook", "tenant_id": TENANT, "created_by": "author", "source": "custom"}

    @pytest.fixture(autouse=True)
    def skill(self, monkeypatch):
        lookup = Mock(return_value=dict(self.SKILL))
        monkeypatch.setattr(resource_grants, "get_skill_by_id", lookup)
        self.access = Mock(return_value=GrantAction.EDIT)
        monkeypatch.setattr(resource_grants, "skill_access", self.access)
        self.can_manage = Mock(return_value=False)
        monkeypatch.setattr(resource_grants, "_can_manage_skill_access", self.can_manage)
        return lookup

    def test_grants_are_listed_for_a_user_who_may_read_the_skill(self, database, skill):
        response = read_grants("skill", resource_id="7")

        assert response.status_code == 200
        assert response.json() == {"message": "ok", "data": {
            "resource_type": "skill", "resource_id": "7", "scope": "groups",
            "total": 4, "total_edit": 2, "total_view": 2, "items": ITEMS, "can_manage_grants": False,
        }}
        # Access is decided for the caller of the request on the row of the skill, as the detail route decides it.
        skill.assert_called_once_with(7, CALLER.tenant_id)
        self.access.assert_called_once_with(dict(self.SKILL), CALLER.user_id, CALLER.tenant_id)

    def test_a_viewer_may_list_the_grants(self, database):
        """Reading the grants needs any access, like the detail route."""
        self.access.return_value = GrantAction.VIEW

        response = read_grants("skill", resource_id="7")

        assert response.status_code == 200
        assert response.json()["data"]["total"] == 4
        assert response.json()["data"]["can_manage_grants"] is False
        self.can_manage.assert_not_called()

    def test_a_grant_manager_can_manage_the_listed_grants(self, database):
        self.can_manage.return_value = True

        response = read_grants("skill", resource_id="7")

        assert response.status_code == 200
        assert response.json()["data"]["can_manage_grants"] is True
        self.can_manage.assert_called_once_with(dict(self.SKILL), CALLER.user_id, CALLER.tenant_id)

    def test_a_page_holds_part_of_the_grants(self, database):
        response = read_grants("skill", resource_id="7", page=2, page_size=3)

        assert response.status_code == 200
        data = response.json()["data"]
        assert (data["total"], data["page"], data["page_size"], data["total_pages"]) == (4, 2, 3, 2)
        assert data["items"] == [UNPATHED]

    def test_skill_without_a_grant_is_not_found(self, database):
        """A skill the caller may not read is unknown, as on the skill detail route."""
        self.access.return_value = None

        response = read_grants("skill", resource_id="7")

        assert response.status_code == 404
        assert response.json()["detail"] == "Skill not found: 7"

    def test_unknown_skill_is_not_found(self, database, skill):
        skill.return_value = None

        response = read_grants("skill", resource_id="7")

        assert response.status_code == 404
        assert response.json()["detail"] == "Skill not found: 7"
        self.access.assert_not_called()

    def test_non_numeric_skill_id_is_not_found(self, database, skill):
        response = read_grants("skill", resource_id="handbook")

        assert response.status_code == 404
        assert response.json()["detail"] == "Skill not found: handbook"
        # The identifier is refused before any row is read.
        skill.assert_not_called()

    def test_a_padded_skill_id_reads_the_grants_of_its_row(self, database, skill):
        """The visibility check and the grant read name the same row."""
        response = read_grants("skill", resource_id="007")

        assert response.status_code == 200
        assert (response.json()["data"]["resource_id"], response.json()["data"]["total"]) == ("7", 4)
        skill.assert_called_once_with(7, CALLER.tenant_id)

    def test_grants_are_read_for_the_tenant_of_the_request(self, database, monkeypatch):
        read = Mock(wraps=resource_grants.grant_storage.list_for_resource)
        monkeypatch.setattr(resource_grants.grant_storage, "list_for_resource", read)

        response = read_grants("skill", resource_id="7")

        assert response.status_code == 200
        assert read.call_args.kwargs == {
            "tenant_id": TENANT, "resource_type": ResourceType.SKILL, "resource_id": "7",
        }


@pytest.mark.parametrize("params", [{"page": 1}, {"page_size": 10}])
def test_page_and_page_size_are_provided_together(params, monkeypatch):
    checks = Mock()
    monkeypatch.setattr(resource_grants.aidp_permission_service, "require_permission", checks)

    response = read_grants("aidp_kb", **params)

    assert response.status_code == 422
    assert response.json() == {"detail": "Provide page and page_size together"}
    # The request is refused before any knowledge base is looked up.
    checks.assert_not_called()


@pytest.mark.parametrize("params", [{"page": 0, "page_size": 10}, {"page": 1, "page_size": 101}])
def test_page_and_page_size_stay_within_their_bounds(params):
    assert read_grants("aidp_kb", **params).status_code == 422


def test_only_connected_resource_types_are_accepted():
    assert read_grants("knowledge").status_code == 422


def test_model_grant_list_exposes_use_scope_and_enforces_tenant(database, monkeypatch):
    monkeypatch.setattr(grant_api, "has_permission", lambda _, name, tenant_id=None: name == "model:view")
    lookup = Mock(return_value={"model_id": 7})
    monkeypatch.setattr(resource_grants, "get_model_by_model_id", lookup)
    with database.begin() as connection:
        connection.execute(insert(ResourceGrant), {
            "grant_id": 41, "tenant_id": TENANT, "resource_type": ResourceType.MODEL, "resource_id": "7",
            "scope": GrantScope.ALL, "action": GrantAction.USE, "delete_flag": "N",
        })

    response = read_grants("model", resource_id="7")

    assert response.status_code == 200
    assert response.json()["data"] == {
        "resource_type": "model", "resource_id": "7", "scope": "all", "total": 0, "items": [], "action": "use",
    }
    assert read_grants("model", resource_id="7", tenant_id="other").status_code == 403
    lookup.assert_called_once_with(7, TENANT)


def test_model_grant_list_requires_model_permission(monkeypatch):
    monkeypatch.setattr(grant_api, "has_permission", lambda *_, tenant_id=None: False)
    assert read_grants("model", resource_id="7").status_code == 403


def test_resource_type_is_required():
    assert client.get("/api/grant/list", params={"resource_id": KB_ID}).status_code == 422


@pytest.mark.parametrize("resource_id", [None, "", "x" * 129])
def test_resource_id_is_required_within_its_length(resource_id):
    params = {} if resource_id is None else {"resource_id": resource_id}

    response = client.get("/api/grant/list", params={"resource_type": "aidp_kb", **params})

    assert response.status_code == 422


def test_grant_options_of_an_aidp_knowledge_base_offers_groups_with_view_and_edit():
    response = client.get("/api/grant/config", params={"resource_type": "aidp_kb"})

    assert response.status_code == 200
    data = response.json()["data"]
    assert [scope["code"] for scope in data["scopes"]] == ["groups"]
    assert [action["code"] for action in data["actions"]] == ["view", "edit"]
    assert (data["default_scope"], data["default_action"]) == ("groups", "view")


def test_grant_options_of_an_mcp_service_offers_groups_with_view_and_edit():
    """The form of an MCP service offers tenant-wide view as an explicit option."""
    response = client.get("/api/grant/config", params={"resource_type": "mcp"})

    assert response.status_code == 200
    data = response.json()["data"]
    assert [scope["code"] for scope in data["scopes"]] == ["groups", "all"]
    assert [action["code"] for action in data["actions"]] == ["view", "edit"]
    assert (data["default_scope"], data["default_action"]) == ("groups", "view")


def test_grant_options_of_a_skill_offer_groups_with_view_and_edit():
    """The form of a skill offers tenant-wide view as an explicit option."""
    response = client.get("/api/grant/config", params={"resource_type": "skill"})

    assert response.status_code == 200
    data = response.json()["data"]
    assert [scope["code"] for scope in data["scopes"]] == ["groups", "all"]
    assert [action["code"] for action in data["actions"]] == ["view", "edit"]
    assert (data["default_scope"], data["default_action"]) == ("groups", "view")
