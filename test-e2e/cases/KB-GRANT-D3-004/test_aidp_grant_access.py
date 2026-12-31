# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""AIDP knowledge base grants through the Management routes.

The real AIDP Management router, the real resource grant router and the
product exception handlers run behind the Gateway identity middleware
against a generated PostgreSQL schema, and the repository AIDP mock serves
the AIDP protocol on a loopback port. Two boundaries are controlled: every
request carries a Gateway signature of one case account, and the AIDP
address points at the mock. Everything between them is product code.
"""

import importlib.util
import os
import socket
import sys
import threading
import time
from pathlib import Path
from secrets import token_hex
from uuid import uuid4

import httpx
import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, insert, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from web.server.exception_handlers import register_exception_handlers
from contracts.constants import environment
from contracts.constants.constants import TENANT_ID
from ext_components.aidp.apps import aidp_mgmt_app
from ext_components.aidp.database import aidp_permission_db
from ext_components.aidp.database.db_models import AidpKbPermission
from ext_components.aidp.services import aidp_permission_service as perms
from permission.identity.downstream import IDENTITY_HEADER, sign_identity
from permission.identity.middleware import GatewayIdentityMiddleware
from infrastructure.rdb.account_record import RolePermission, TenantGroupInfo, TenantGroupUser, UserAccount, UserTenant
from infrastructure.rdb.base import SCHEMA, TableBase
from infrastructure.rdb.client import db_client, get_db_session
from infrastructure.rdb.resource_grants import ResourceGrant
from infrastructure.rdb.tag_records import ResourceTagAssignment, TagBucket, TagDefinition, TagValue
from management.api.permission import grants as grant_routes
from management.db.models import ConversationRecord, DocumentTagProjection, ToolInfo, ToolInstance, UserOAuthAccount
from permission.authorization import grant_storage, rbac
from permission.authorization.grants import ResourceType

pytestmark = [pytest.mark.case_id("KB-GRANT-D3-004"), pytest.mark.stage("D3")]

MOCK_PATH = (
    Path(__file__).resolve().parents[3]
    / "test" / "ext_components" / "aidp" / "mock_servers" / "aidp_mgmt_mock_server.py"
)
MOCK_MODULE = "kb_grant_d3_004_aidp_mock"
MOCK_API_KEY = "mock-aidp-key"
MOCK_CATALOG_PATH = "/KnowledgeBase/Tenants/aidp/KnowledgeBases"
CATALOG_ONLY_KB = "aidp-kb-product"  # A mock seed that Nexent never registered.
EDITORS, READERS, FOREIGN = 1, 3, 2  # Two groups of the knowledge base tenant and one group of another tenant.
GROUP_NAMES = {EDITORS: "Editors", READERS: "Readers", FOREIGN: "Other tenant"}
OTHER_TENANT = "b"
SEARCH_TOOL_ID = 7  # The ``aidp_search`` tool of the case and its single configuration.
REFUSED = {"message": "Gateway identity required or invalid"}
# Account: (role, tenant). ``point_role`` holds a role whose ``aidp_kb:full_scope`` permission point is declared in the
# role catalog of the case; ``admin`` has full scope because its role edits every resource of the tenant.
ACCOUNTS = {
    "owner": ("USER", TENANT_ID),
    "editor": ("USER", TENANT_ID),
    "viewer": ("USER", TENANT_ID),
    "outsider": ("USER", TENANT_ID),
    "admin": ("ADMIN", TENANT_ID),
    "point_role": ("DEV", TENANT_ID),
    "foreign_admin": ("ADMIN", OTHER_TENANT),
}


def grant(*items):
    return {"scope": "groups", "items": [{"group_id": group_id, "action": action} for group_id, action in items]}


def stored_grants(kds_id):
    """Return the grants of one knowledge base from the grant table."""
    with get_db_session() as session:
        rows = grant_storage.list_for_resource(
            session, tenant_id=TENANT_ID, resource_type=ResourceType.AIDP_KB, resource_id=kds_id,
        )
    return sorted((row.group_id, row.action.value) for row in rows)


def mock_detail(base_url, kds_id):
    """Return one knowledge base as the AIDP endpoint holds it."""
    response = httpx.get(
        f"{base_url}{MOCK_CATALOG_PATH}/{kds_id}",
        headers={"Authorization": f"Bearer {MOCK_API_KEY}"}, trust_env=False,
    )
    assert response.status_code == 200, response.text
    return response.json()


def assert_denied(response, user, kds_id, required):
    """Check the product error of a caller without the required permission."""
    assert response.status_code == 403, response.text
    assert response.json() == {
        "message": f"User {user} lacks {required} permission on {kds_id}",
        "code": "AIDP_PERMISSION_DENIED", "kb_id": kds_id, "required": required,
    }


def assert_missing(response, kds_id, tenant):
    """Check the product error of a caller whose tenant does not hold the knowledge base."""
    assert response.status_code == 404, response.text
    assert response.json() == {
        "message": f"AIDP knowledge base {kds_id} not found in tenant {tenant}",
        "code": "AIDP_KB_NOT_FOUND", "kb_id": kds_id,
    }


def assert_grant_list_missing(response, kds_id, tenant):
    """Check the answer of the grant list route for a knowledge base the tenant does not hold."""
    assert (response.status_code, response.json()) == (
        404, {"message": f"AIDP knowledge base {kds_id} not found in tenant {tenant}"},
    )


def assert_grant_list(stack, user, kds_id, grants):
    """Check that the grant list route reports exactly the stored ``grants`` to a reader."""
    response = stack.grant_list(user, kds_id)
    assert response.status_code == 200, response.text
    assert response.json() == {"message": "ok", "data": {
        "resource_type": "aidp_kb", "resource_id": kds_id, "scope": "groups",
        "total": len(grants),
        "total_edit": sum(action == "edit" for _, action in grants),
        "total_view": sum(action == "view" for _, action in grants),
        "items": [
            {"group_id": group_id, "group_name": GROUP_NAMES[group_id], "group_path": GROUP_NAMES[group_id], "action": action}
            for group_id, action in sorted(grants)
        ],
    }}


def assert_access(stack, kds_id, expected, grants=()):
    """Check detail, list, retrieval whitelist and grant list of each case account.

    ``expected`` maps an account of the knowledge base tenant to its
    permission, or to ``None`` when it has no access. An administrator of
    another tenant is checked as well: that account holds no registry row.
    """
    for user, permission in expected.items():
        response = stack.call(user, "GET", f"/knowledge-bases/{kds_id}")
        denied_list = stack.grant_list(user, kds_id)
        if permission is None:
            assert_denied(response, user, kds_id, "READ")
            assert (denied_list.status_code, denied_list.json()) == (
                403, {"message": f"User {user} lacks READ permission on {kds_id}"},
            )
        else:
            assert response.status_code == 200, response.text
            assert response.json()["permission"] == permission
            assert denied_list.status_code == 200, denied_list.text
            assert_grant_list(stack, user, kds_id, grants)
        assert (kds_id in stack.listed(user)) == (permission is not None)
        if permission is not None:
            assert stack.listed(user)[kds_id]["permission"] == permission
        assert (kds_id in perms.get_allowed_kds_list(user, TENANT_ID)) == (permission is not None)
        names = perms.get_kds_name_to_id_map(user, TENANT_ID)
        assert (kds_id in names.values()) == (permission is not None)
        # A catalog entry without a Nexent registry row is out of reach for everyone.
        assert perms.filter_accessible_kds([kds_id, CATALOG_ONLY_KB], user, TENANT_ID) == (
            [kds_id] if permission is not None else []
        )
    foreign = "foreign_admin"
    assert_missing(stack.call(foreign, "GET", f"/knowledge-bases/{kds_id}"), kds_id, OTHER_TENANT)
    assert_grant_list_missing(stack.grant_list(foreign, kds_id), kds_id, OTHER_TENANT)
    assert stack.listed(foreign) == {}
    assert perms.get_allowed_kds_list(foreign, OTHER_TENANT) == []


def assert_lists_agree(stack):
    """Check that the list, its names and the retrieval whitelist describe the same knowledge bases."""
    for user, (_, tenant) in ACCOUNTS.items():
        listed = stack.listed(user)
        assert sorted(listed) == sorted(perms.get_allowed_kds_list(user, tenant))
        assert {item["kds_name"]: kds_id for kds_id, item in listed.items()} == (
            perms.get_kds_name_to_id_map(user, tenant)
        )
        assert CATALOG_ONLY_KB not in listed


class AidpStack:
    """Call the mounted Management routes as one case account.

    Every request carries a Gateway signature of the account, bound to the
    method, the path and the query of that request, and the session header
    the Gateway forwards for the account.
    """

    def __init__(self, client, base_url, session_factory):
        self.client = client
        self.base_url = base_url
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

    def call(self, user, method, path, **kwargs):
        """Send a request to an AIDP management route as ``user``."""
        return self.send(user, method, f"/aidp-mgmt{path}", **kwargs)

    def create(self, user, name, items=()):
        """Create a knowledge base; ``items`` are ``(group_id, action)`` grants, ``None`` sends no grant field."""
        body = {"name": name, "description": f"Description of {name}", "embedding_model": "case-embedding-model"}
        if items is not None:
            body["grant"] = grant(*items)
        response = self.call(user, "POST", "/knowledge-bases", json=body)
        assert response.status_code == 200, response.text
        assert response.json()["permission"] == "EDIT"
        return response.json()["kds_id"]

    def listed(self, user):
        """Return the knowledge bases ``user`` sees, keyed by ID."""
        response = self.call(user, "GET", "/knowledge-bases", params={"page_size": 100})
        assert response.status_code == 200, response.text
        body = response.json()
        assert (body["has_more"], body["total_count"]) == (False, len(body["value"]))
        return {item["kds_id"]: item for item in body["value"]}

    def grant_list(self, user, kds_id, **params):
        """Return the response of the grant list route for one knowledge base."""
        return self.send(user, "GET", "/grant/list", params={"resource_type": "aidp_kb", "resource_id": kds_id, **params})

    def catalog_ids(self):
        """Return every knowledge base ID the AIDP endpoint holds."""
        response = httpx.get(
            f"{self.base_url}{MOCK_CATALOG_PATH}", params={"page_size": 100},
            headers={"Authorization": f"Bearer {MOCK_API_KEY}"}, trust_env=False,
        )
        assert response.status_code == 200, response.text
        return sorted(item["kds_id"] for item in response.json()["value"])

    def registry_row(self, kds_id):
        """Return the raw registry row of one knowledge base, soft-deleted or not."""
        with self.session_factory() as session:
            return session.execute(
                select(AidpKbPermission).where(AidpKbPermission.kb_id == kds_id)
            ).scalar_one()

    def seed_tool_reference(self, kds_id):
        """Let one retrieval tool configuration of the tenant name ``kds_id``."""
        with self.session_factory() as session:
            session.add(ToolInfo(tool_id=SEARCH_TOOL_ID, name="aidp_search"))
            session.add(ToolInstance(
                tool_instance_id=1, tool_id=SEARCH_TOOL_ID, agent_id=1, user_id="owner", tenant_id=TENANT_ID,
                enabled=True, version_no=0, params={"kds_list": [kds_id]},
            ))
            session.commit()

    def tool_references(self):
        """Return the knowledge bases the retrieval tool configurations name."""
        with self.session_factory() as session:
            params = session.execute(select(ToolInstance.params).where(ToolInstance.tool_id == SEARCH_TOOL_ID)).scalars()
            return [kds_id for values in params for kds_id in (values or {}).get("kds_list", [])]


def start_mock(monkeypatch, tmp_path):
    """Serve the repository AIDP mock with isolated state on a loopback port."""
    monkeypatch.setenv("AIDP_MOCK_STATE_FILE", str(tmp_path / "aidp-mock-state.json"))
    spec = importlib.util.spec_from_file_location(MOCK_MODULE, MOCK_PATH)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, MOCK_MODULE, module)
    spec.loader.exec_module(module)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(module.app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, name=MOCK_MODULE, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            raise RuntimeError("The AIDP mock did not start")
        time.sleep(0.05)
    return server, thread, f"http://127.0.0.1:{port}"


@pytest.fixture
def aidp_stack(monkeypatch, tmp_path):
    dsn = os.getenv("NEXENT_GRANT_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.fail("Set NEXENT_GRANT_TEST_POSTGRES_DSN to a dedicated PostgreSQL test database")
    schema = f"aidp_grant_case_{uuid4().hex}"
    engine = create_engine(dsn, hide_parameters=True, execution_options={"schema_translate_map": {SCHEMA: schema}})
    session_factory = sessionmaker(bind=engine)
    try:
        with engine.begin() as conn:
            conn.execute(CreateSchema(schema))
            # The registry uses its own metadata; the other tables belong to
            # the routes the requests reach (grant list display, tag and
            # binding cleanup of the delete route, creator name display).
            AidpKbPermission.__table__.create(conn)
            TableBase.metadata.create_all(conn, tables=[model.__table__ for model in (
                ResourceGrant, RolePermission, UserAccount, UserTenant, TenantGroupInfo, TenantGroupUser,
                UserOAuthAccount, TagBucket, TagDefinition, TagValue, ResourceTagAssignment,
                DocumentTagProjection, ToolInfo, ToolInstance, ConversationRecord,
            )])
            conn.execute(insert(RolePermission), [
                {"user_role": role, "permission_category": "RESOURCE", "permission_type": "KB", "permission_subtype": action}
                for role in ("USER", "ADMIN") for action in ("VIEW", "EDIT", "CREATE", "DELETE")
            ] + [
                {"user_role": "DEV", "permission_category": "RESOURCE", "permission_type": "AIDP_KB", "permission_subtype": "FULL_SCOPE"},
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
        monkeypatch.setattr(db_client, "session_maker", session_factory)
        monkeypatch.setattr(rbac.authz_table, "_TABLE", None)
        monkeypatch.setattr(rbac.authz_table, "_VERSION_PROBE", None)
        server, thread, base_url = start_mock(monkeypatch, tmp_path)
        monkeypatch.setattr(aidp_mgmt_app, "AIDP_SERVER_URL", base_url)
        monkeypatch.setattr(aidp_mgmt_app, "AIDP_API_KEY", MOCK_API_KEY)
        # The case owns the signing key of its Gateway signatures, as a deployment configures its own.
        monkeypatch.setattr(environment, "GATEWAY_SIGNING_SECRET", token_hex(32))
        app = FastAPI()
        register_exception_handlers(app)
        app.add_middleware(GatewayIdentityMiddleware, audience="management", required=True)
        app.include_router(aidp_mgmt_app.aidp_mgmt_router, prefix="/api")
        app.include_router(grant_routes.router, prefix="/api")
        try:
            with TestClient(app) as client:
                yield AidpStack(client, base_url, session_factory)
        finally:
            server.should_exit = True
            thread.join(timeout=30)
            with engine.begin() as conn:
                conn.execute(DropSchema(schema, cascade=True))
    finally:
        engine.dispose()


def test_the_signed_identity_names_the_caller(aidp_stack):
    """Each request is served for the account of its Gateway signature, and only when the signature is bound to it."""
    kds_id = aidp_stack.create("owner", "Personal notes", None)
    route = f"/api/aidp-mgmt/knowledge-bases/{kds_id}"

    def sent(user, signature=None):
        """Send a reading request with the session header of ``user`` and, when given, a Gateway ``signature``."""
        return aidp_stack.submit(user, aidp_stack.client.build_request("GET", route), signature)

    # The creator's session header alone is not served, and neither is a signature of another request.
    assert (sent("owner").status_code, sent("owner").json()) == (401, REFUSED)
    for signature in (
        aidp_stack.signature("owner", "PUT", route),
        aidp_stack.signature("owner", "GET", route, b"page=1"),
        aidp_stack.signature("owner", "GET", "/api/aidp-mgmt/knowledge-bases"),
        sign_identity(aidp_stack.identity("owner"), "runtime", "GET", route, b""),
    ):
        assert (sent("owner", signature).status_code, sent("owner", signature).json()) == (401, REFUSED)

    # The caller is the signed account. The session header alone grants nothing.
    response = sent("outsider", aidp_stack.signature("owner", "GET", route))
    assert (response.status_code, response.json()["permission"]) == (200, "EDIT")
    response = sent("owner", aidp_stack.signature("outsider", "GET", route))
    assert_denied(response, "outsider", kds_id, "READ")
    response = sent("owner", aidp_stack.signature("foreign_admin", "GET", route))
    assert_missing(response, kds_id, OTHER_TENANT)

    # The grant list route is protected by the same boundary.
    unsigned = aidp_stack.client.build_request(
        "GET", "/api/grant/list", params={"resource_type": "aidp_kb", "resource_id": kds_id},
    )
    response = aidp_stack.submit("owner", unsigned)
    assert (response.status_code, response.json()) == (401, REFUSED)
    response = aidp_stack.grant_list("owner", kds_id)
    assert (response.status_code, response.json()) == (200, {"message": "ok", "data": {
        "resource_type": "aidp_kb", "resource_id": kds_id, "scope": "groups",
        "total": 0, "total_edit": 0, "total_view": 0, "items": [],
    }})


def test_grant_takes_effect_and_lists_agree(aidp_stack):
    """A saved grant reaches the detail, the list, the retrieval whitelist and the grant list alike."""
    # The AIDP catalog alone grants nothing: its seeds are not registered in Nexent.
    assert CATALOG_ONLY_KB in aidp_stack.catalog_ids()
    for user, (_, tenant) in ACCOUNTS.items():
        assert aidp_stack.listed(user) == {}
        assert perms.get_allowed_kds_list(user, tenant) == []

    shared = [(EDITORS, "edit"), (READERS, "view")]
    kds_id = aidp_stack.create("owner", "Handbook", shared)
    assert stored_grants(kds_id) == shared
    record = aidp_permission_db.get_permission_by_kb_id(kds_id, TENANT_ID)
    assert (record["owner_user_id"], record["resource_status"]) == ("owner", "ACTIVE")
    # The grant table describes the sharing; the legacy columns of the registry row do not.
    assert (record["ingroup_permission"], record["group_ids"]) == ("PRIVATE", [])
    assert_access(aidp_stack, kds_id, {
        "owner": "EDIT", "editor": "EDIT", "viewer": "READ_ONLY",
        "outsider": None, "admin": "EDIT", "point_role": "EDIT",
    }, shared)
    assert_lists_agree(aidp_stack)

    response = aidp_stack.call(
        "viewer", "POST", "/knowledge-bases/batch-read",
        json={"kds_ids": [kds_id, kds_id, CATALOG_ONLY_KB]},
    )
    assert response.status_code == 200, response.text
    assert [(item["kds_id"], item["kds_name"]) for item in response.json()["value"]] == [(kds_id, "Handbook")]

    detail = aidp_stack.call("owner", "GET", f"/knowledge-bases/{kds_id}").json()
    assert (detail["kds_id"], detail["permission"], detail["resource_status"]) == (kds_id, "EDIT", "ACTIVE")
    assert (detail["created_by"], detail["document_count"]) == ("owner", 0)
    # The two legacy response fields summarise the grants.
    assert (detail["ingroup_permission"], detail["group_ids"]) == ("READ_ONLY", [EDITORS, READERS])
    # On request the grant list route serves the grants one page at a time.
    response = aidp_stack.grant_list("viewer", kds_id, page=1, page_size=1)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert (data["page"], data["page_size"], data["total"], data["total_pages"]) == (1, 1, 2, 2)
    assert [item["group_id"] for item in data["items"]] == [EDITORS]

    # Without a grant a knowledge base reaches its creator and callers with full scope only.
    personal_id = aidp_stack.create("editor", "Personal notes", None)
    assert stored_grants(personal_id) == []
    assert_access(aidp_stack, personal_id, {
        "editor": "EDIT", "owner": None, "viewer": None,
        "outsider": None, "admin": "EDIT", "point_role": "EDIT",
    })
    assert_lists_agree(aidp_stack)


def test_revoking_a_grant_ends_access(aidp_stack):
    """Changing grants takes effect at once and needs the edit permission."""
    shared = [(EDITORS, "edit"), (READERS, "view")]
    kds_id = aidp_stack.create("owner", "Handbook", shared)
    path = f"/aidp-permissions/{kds_id}"
    everyone = {"owner": "EDIT", "admin": "EDIT", "point_role": "EDIT", "outsider": None}

    # A viewer is denied before the submitted grant is validated.
    assert_denied(
        aidp_stack.call("viewer", "PATCH", path, json={"grant": grant((FOREIGN, "edit"))}),
        "viewer", kds_id, "EDIT",
    )
    assert stored_grants(kds_id) == shared

    # An editor may change the grants. The revoked group loses access at once.
    response = aidp_stack.call("editor", "PATCH", path, json={"grant": grant((EDITORS, "view"))})
    assert response.status_code == 200, response.text
    assert response.json() == {"success": True, "permissions_saved": True, "metadata_status": "unchanged"}
    assert stored_grants(kds_id) == [(EDITORS, "view")]
    assert_access(aidp_stack, kds_id, {**everyone, "editor": "READ_ONLY", "viewer": None}, [(EDITORS, "view")])
    batch = aidp_stack.call("viewer", "POST", "/knowledge-bases/batch-read", json={"kds_ids": [kds_id]})
    assert (batch.status_code, batch.json()) == (200, {"value": []})
    # Downgraded to view: metadata and grants are out of reach for the editor.
    assert_denied(
        aidp_stack.call("editor", "PUT", f"/knowledge-bases/{kds_id}", json={"description": "Changed"}),
        "editor", kds_id, "EDIT",
    )
    assert_denied(
        aidp_stack.call("editor", "PATCH", path, json={"grant": grant((EDITORS, "edit"))}),
        "editor", kds_id, "EDIT",
    )

    # Clearing every grant leaves the creator and the callers with full scope.
    response = aidp_stack.call("owner", "PATCH", path, json={"grant": grant()})
    assert response.status_code == 200, response.text
    assert response.json()["permissions_saved"] is True
    assert stored_grants(kds_id) == []
    assert_access(aidp_stack, kds_id, {**everyone, "editor": None, "viewer": None})
    assert aidp_stack.call("owner", "GET", f"/knowledge-bases/{kds_id}").json()["ingroup_permission"] == "PRIVATE"

    # One request saves the grants and the changed name.
    response = aidp_stack.call("owner", "PATCH", path, json={"name": "Handbook v2", "grant": grant((READERS, "edit"))})
    assert response.status_code == 200, response.text
    assert (response.json()["success"], response.json()["metadata_status"]) == (True, "updated")
    assert aidp_stack.registry_row(kds_id).kds_name == "Handbook v2"
    assert mock_detail(aidp_stack.base_url, kds_id)["kds_name"] == "Handbook v2"
    assert_access(aidp_stack, kds_id, {**everyone, "editor": None, "viewer": "EDIT"}, [(READERS, "edit")])
    assert_lists_agree(aidp_stack)

    # An unknown knowledge base is reported as missing, not as denied, by both routes.
    missing = "aidp-kb-missing"
    response = aidp_stack.call("admin", "PATCH", f"/aidp-permissions/{missing}", json={"grant": grant()})
    assert_missing(response, missing, TENANT_ID)
    assert_grant_list_missing(aidp_stack.grant_list("admin", missing), missing, TENANT_ID)


def test_foreign_group_grant_is_rejected_without_side_effects(aidp_stack):
    """A grant may name active groups of the caller's tenant only."""
    catalog = aidp_stack.catalog_ids()
    response = aidp_stack.call("owner", "POST", "/knowledge-bases", json={
        "name": "Rejected", "description": "Must not exist", "embedding_model": "case-embedding-model",
        "grant": grant((EDITORS, "view"), (FOREIGN, "edit")),
    })
    assert response.status_code == 400, response.text
    assert "are not part of tenant" in response.json()["message"]
    # The request is rejected before AIDP is called and before anything is stored.
    assert aidp_stack.catalog_ids() == catalog
    assert aidp_permission_db.list_all_permissions_by_tenant(tenant_id=TENANT_ID) == []

    shared = [(EDITORS, "edit")]
    kds_id = aidp_stack.create("owner", "Handbook", shared)
    # Each update validates the grant before it changes grants or metadata.
    response = aidp_stack.call(
        "owner", "PUT", f"/knowledge-bases/{kds_id}",
        json={"name": "Renamed", "grant": grant((FOREIGN, "edit"))},
    )
    assert response.status_code == 400, response.text
    assert stored_grants(kds_id) == shared
    assert aidp_stack.registry_row(kds_id).kds_name == "Handbook"
    response = aidp_stack.call(
        "owner", "PATCH", f"/aidp-permissions/{kds_id}",
        json={"description": "Changed", "grant": grant((FOREIGN, "edit"))},
    )
    assert response.status_code == 400, response.text
    assert stored_grants(kds_id) == shared
    assert aidp_stack.registry_row(kds_id).kds_name == "Handbook"

    held = mock_detail(aidp_stack.base_url, kds_id)
    assert (held["kds_name"], held["description"]) == ("Handbook", "Description of Handbook")
    assert_access(aidp_stack, kds_id, {
        "owner": "EDIT", "editor": "EDIT", "viewer": None,
        "outsider": None, "admin": "EDIT", "point_role": "EDIT",
    }, shared)


def test_delete_removes_the_knowledge_base_and_its_grants(aidp_stack):
    """Deleting a knowledge base removes its registry row, its grants, its tool references and every access."""
    shared = [(EDITORS, "edit"), (READERS, "view")]
    kds_id = aidp_stack.create("owner", "Handbook", shared)
    path = f"/knowledge-bases/{kds_id}"
    aidp_stack.seed_tool_reference(kds_id)

    # Viewing a knowledge base does not allow deleting it.
    assert_denied(aidp_stack.call("viewer", "DELETE", path), "viewer", kds_id, "EDIT")
    assert aidp_stack.registry_row(kds_id).delete_flag == "N"
    assert stored_grants(kds_id) == shared
    assert aidp_stack.tool_references() == [kds_id]
    assert kds_id in aidp_stack.catalog_ids()

    # Editing it does.
    response = aidp_stack.call("editor", "DELETE", path)
    assert (response.status_code, response.json()) == (200, {"success": True})
    assert (aidp_stack.registry_row(kds_id).delete_flag, aidp_stack.registry_row(kds_id).updated_by) == ("Y", "editor")
    assert aidp_permission_db.get_permission_by_kb_id(kds_id, TENANT_ID) is None
    assert stored_grants(kds_id) == []
    assert aidp_stack.tool_references() == []
    assert kds_id not in aidp_stack.catalog_ids()
    for user, (_, tenant) in ACCOUNTS.items():
        response = aidp_stack.call(user, "GET", path)
        assert (response.status_code, response.json()["code"]) == (404, "AIDP_KB_NOT_FOUND")
        assert_grant_list_missing(aidp_stack.grant_list(user, kds_id), kds_id, tenant)
        assert aidp_stack.listed(user) == {}
        assert perms.get_allowed_kds_list(user, tenant) == []
        assert perms.get_kds_name_to_id_map(user, tenant) == {}

    # Neither an unknown nor an unregistered catalog knowledge base can be deleted.
    for missing in ("aidp-kb-missing", CATALOG_ONLY_KB):
        response = aidp_stack.call("admin", "DELETE", f"/knowledge-bases/{missing}")
        assert (response.status_code, response.json()["code"]) == (404, "AIDP_KB_NOT_FOUND")
    assert CATALOG_ONLY_KB in aidp_stack.catalog_ids()
