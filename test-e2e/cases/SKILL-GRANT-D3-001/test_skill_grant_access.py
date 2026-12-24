# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Skill grants through the Management routes.

The real skill router, the real Agent router, the real resource grant router
and the product exception handlers run behind the Gateway identity middleware
against a generated PostgreSQL schema. Every request carries a Gateway
signature of one case account. Everything behind that boundary is product
code: the routes, the skill service, the Agent save, the record layer, the
skill file storage and the grant SDK. The skill files of the case live in a
directory the case owns, in place of the tenant volume of a deployment.
"""

import json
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
from contracts.constants.constants import TENANT_ID
from permission.identity.downstream import IDENTITY_HEADER, sign_identity
from permission.identity.middleware import GatewayIdentityMiddleware
from infrastructure.rdb.account_record import RolePermission, TenantGroupInfo, TenantGroupUser, UserAccount, UserTenant
from infrastructure.rdb.agent_record import AgentInfo
from infrastructure.rdb.base import SCHEMA, TableBase
from infrastructure.rdb.client import db_client, get_db_session
from infrastructure.rdb.resource_grants import ResourceGrant
from infrastructure.rdb.skill_execution_records import SkillInstance, SkillInfo
from infrastructure.rdb.tenant_config_record import TenantConfig
from infrastructure.system_configuration import runtime as configuration
from contracts.system.settings_catalog import DEFAULT_CATALOG
from infrastructure.system_configuration.models import SystemConfiguration
from infrastructure.system_configuration.runtime import SystemConfigurationRuntime
from management.api.agent import configuration as agent_routes
from management.api.permission import grants as grant_routes
from management.api.skill import skill as skill_routes
from management.db.models import SkillRepository, SkillToolRelation, ToolInfo, ToolInstance
from infrastructure.rdb.tag_records import ResourceTagAssignment, TagBucket, TagBucketResourceType, TagDefinition, TagValue
from management.services.skill import files as skill_files
from management.services.skill import local_config as skill_local_config
from nexent.skills import SkillManager
from permission.authorization import grant_storage, rbac
from permission.authorization.grants import ResourceType

pytestmark = [pytest.mark.case_id("SKILL-GRANT-D3-001"), pytest.mark.stage("D3")]

EDITORS, READERS, FOREIGN = 1, 3, 2  # Two groups of the skill tenant and one group of another tenant.
GROUP_NAMES = {EDITORS: "Editors", READERS: "Readers", FOREIGN: "Other tenant"}
OTHER_TENANT = "b"
BODY = "Write the notes down"  # The body of every SKILL.md the case stores.
FOUNDER = "founder"  # The creator of the records the case stores directly; it holds no case account.
UNKNOWN = 10 ** 6  # A skill ID that no route knows.
# The product exception handlers place the detail of every HTTP error under ``message``.
REFUSED = {"message": "Gateway identity required or invalid"}


def missing(identifier):
    """Return the answer of a skill route for a skill that does not exist for the caller."""
    return {"message": f"Skill not found: {identifier}"}


NOT_EDITABLE = {"message": "Not authorized to update this skill"}
ACCESS_FORBIDDEN = {"message": "Not authorized to update skill access"}
DELETE_FORBIDDEN = {"message": "Not authorized to delete this skill"}
INVALID_GRANT = {"message": {"code": "VALIDATION_ERROR"}}  # The grant service's answer to a refused grant.
# The binding checks keep a skill the caller cannot see invisible: the Agent save answers with the binding code,
# and the instance route answers as it does for a draft that does not exist for the caller.
NOT_VISIBLE = {"code": "resource_not_visible"}
AGENT_REFUSED_SKILL = {"message": NOT_VISIBLE}
INSTANCE_REFUSED = {"message": {**NOT_VISIBLE, "message": "The requested draft resource cannot be updated."}}
INSTANCE_REFUSED_FOREIGN_DRAFT = {
    "message": {"code": "agent_not_found", "message": "The requested draft resource cannot be updated."},
}
AGENT_NOT_FOUND = {"message": "Agent not found."}
# Account: (role, tenant). ``point_role`` holds a role whose ``skill:full_scope`` permission point is declared in the
# role catalog of the case; ``admin`` has full scope because its role edits every resource of the tenant;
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
# Callers of the skill tenant who hold no group grant and keep or lose access by their role.
ROLE_ACCESS = {"admin": "EDIT", "point_role": "EDIT", "outsider": None}
MEMBERS = ("owner", "editor", "viewer", "outsider", "ops")  # Accounts that hold a role of the skill tenant only.
INVENTORY_FIELDS = {"skill_id", "name", "description", "source", "tags", "update_time"}


def point(role, kind, subtype):
    """Return one row of the role catalog, where ``role`` holds the permission point ``kind:subtype``."""
    return {
        "user_role": role, "permission_category": "RESOURCE", "permission_type": kind, "permission_subtype": subtype,
    }


# The two permission points the case declares: the full scope of skills for the role DEV and the read-only
# inventory of the tenant resources for the role OPS.
FULL_SCOPE_POINT = point("DEV", "SKILL", "FULL_SCOPE")
INVENTORY_POINT = point("OPS", "RESOURCE.INVENTORY", "READ")
GROUPS = ((EDITORS, TENANT_ID, "/1/"), (READERS, TENANT_ID, "/3/"), (FOREIGN, OTHER_TENANT, "/2/"))
# Every account of the skill tenant owns one Agent draft, which the skill binding needs.
DRAFTS = {user: 900_000 + index for index, user in enumerate(ACCOUNTS) if ACCOUNTS[user][1] == TENANT_ID}


def grant(*items):
    """Build the grant field from ``(group_id, action)`` pairs."""
    return {"scope": "groups", "items": [{"group_id": group_id, "action": action} for group_id, action in items]}


def stored_grants(skill_id):
    """Return the grants of one skill from the grant table."""
    with get_db_session() as session:
        rows = grant_storage.list_for_resource(
            session, tenant_id=TENANT_ID, resource_type=ResourceType.SKILL, resource_id=str(skill_id),
        )
    return sorted(((row.group_id, row.action.value) for row in rows), key=lambda item: (str(item[0]), item[1]))


def skill_row(skill_id):
    """Return the columns the case reads of one skill record, soft-deleted or not."""
    columns = (
        SkillInfo.tenant_id, SkillInfo.created_by, SkillInfo.updated_by, SkillInfo.delete_flag, SkillInfo.skill_name,
        SkillInfo.skill_description, SkillInfo.skill_content, SkillInfo.source, SkillInfo.group_ids,
        SkillInfo.ingroup_permission,
    )
    with get_db_session() as session:
        row = session.execute(select(*columns).where(SkillInfo.skill_id == skill_id)).one()
    return SimpleNamespace(**{column.name: value for column, value in zip(columns, row)})


EDITED = ("skill_description", "skill_content", "updated_by", "group_ids", "ingroup_permission")


def assert_unchanged(skill_id, held):
    """Check that no change reached the skill record since ``held`` was read."""
    row = skill_row(skill_id)
    for column in EDITED:
        assert getattr(row, column) == getattr(held, column), column


def skill_count():
    """Return the number of skill records of every tenant, soft-deleted rows included."""
    with get_db_session() as session:
        return session.query(SkillInfo).count()


def bound(user, skill_id):
    """Return whether ``skill_id`` is enabled on the Agent draft of ``user``; ``None`` when the draft does not bind it."""
    with get_db_session() as session:
        return session.execute(
            select(SkillInstance.enabled).where(
                SkillInstance.agent_id == DRAFTS[user], SkillInstance.skill_id == skill_id,
                SkillInstance.version_no == 0,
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


def assert_grant_list(response, skill_id, grants):
    """Check that the grant list route reports exactly the stored ``grants`` to a reader."""
    assert response.status_code == 200, response.text
    payload = response.json()
    assert isinstance(payload["data"].pop("can_manage_grants"), bool)
    assert payload == {"message": "ok", "data": {
        "resource_type": "skill", "resource_id": str(skill_id), "scope": "groups",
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


def assert_grant_list_missing(response, identifier):
    """Check the answer of the grant list route for a skill the caller does not hold a grant for.

    The route names the skill as the request did, by its ID or by the text of the parameter.
    """
    assert (response.status_code, response.json()) == (404, missing(identifier))


def assert_reads(stack, skill_id, readable, user):
    """Check both detail reads and both file routes of one skill for ``user``."""
    name = stack.names[skill_id]
    answers = (
        (stack.detail(user, skill_id), missing(skill_id)),
        (stack.detail_by_name(user, name), missing(name)),
        (stack.file_tree(user, name), missing(name)),
        (stack.file_content(user, name), missing(name)),
    )
    for response, not_found in answers:
        if readable:
            assert response.status_code == 200, (user, response.text)
        else:
            assert (response.status_code, response.json()) == (404, not_found), user


def assert_access(stack, skill_id, expected, grants=()):
    """Check the list, the selection, the detail reads, the file routes, the changes and the grant list of each account.

    ``expected`` maps an account of the skill tenant to its permission, or to
    ``None`` when it holds no grant. Every route must give the same answer for
    one account. An administrator of another tenant is checked as well: that
    account holds no row of the skill.
    """
    name = stack.names[skill_id]
    for user, permission in expected.items():
        readable = permission is not None
        assert_reads(stack, skill_id, readable, user)
        if readable:
            assert stack.detail_by_name(user, name).json()["skill_id"] == skill_id, user
            assert BODY in stack.file_content(user, name).json()["content"], user
            assert_grant_list(stack.grant_list(user, skill_id), skill_id, grants)
        else:
            assert_grant_list_missing(stack.grant_list(user, skill_id), skill_id)
        # The list and the selection of the Agent configuration name the skill for its readers only and report
        # the same permission.
        listed, offered = stack.listed(user), stack.offered(user)
        assert (skill_id in listed) == readable, user
        assert (skill_id in offered) == readable, user
        if readable:
            assert listed[skill_id]["permission"] == permission, user
            assert offered[skill_id]["permission"] == permission, user
        # Only an editor changes the content of the skill.
        change = stack.update(user, skill_id, description=f"Changed by {user}")
        if permission == "EDIT":
            assert (change.status_code, change.json()["description"]) == (200, f"Changed by {user}"), user
        else:
            refused = (403, NOT_EDITABLE) if readable else (404, missing(skill_id))
            assert (change.status_code, change.json()) == refused, user
    foreign = "foreign_admin"
    assert_reads(stack, skill_id, False, foreign)
    assert_grant_list_missing(stack.grant_list(foreign, skill_id), skill_id)
    assert skill_id not in stack.listed(foreign) and skill_id not in stack.offered(foreign)


class SkillStack:
    """Call the mounted Management routes as one case account.

    Every request carries a Gateway signature of the account, bound to the
    method, the path and the query of that request, and the session header
    the Gateway forwards for the account.
    """

    def __init__(self, client, session_factory, root):
        self.client = client
        self.session_factory = session_factory
        self.root = root  # The skills root the case owns; each tenant has a directory below it.
        self.names = {}  # Skill ID to skill name.
        self.seeded_ids = iter(range(900_001, 900_000 + 500))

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

    def local_dir(self, name):
        """Return the directory that holds the files of the skill ``name``."""
        return os.path.join(self.root, TENANT_ID, name)

    @staticmethod
    def document(name, body=BODY):
        """Return the text of one valid SKILL.md for the skill ``name``."""
        return f"---\nname: {name}\ndescription: The {name} skill\n---\n\n{body}\n"

    def create(self, user, name, items=None, **fields):
        """Create a skill from a JSON request with the case model and return its ID.

        ``items`` are ``(group_id, action)`` grants; ``None`` sends no grant.
        """
        body = {"name": name, "description": f"The {name} skill", "content": f"# {name}\n\n{BODY}", **fields}
        if items is not None:
            body["grant"] = grant(*items)
        response = self.send(user, "POST", "/skills", json=body)
        assert response.status_code == 201, response.text
        skill_id = response.json()["skill_id"]
        self.names[skill_id] = name
        return skill_id

    def upload(self, user, name, items=None, *, grant_text=None, body=BODY):
        """Create a skill from an uploaded SKILL.md.

        ``items`` are ``(group_id, action)`` grants sent as the JSON form
        field of the route. ``grant_text`` sends that field as it is given,
        and no grant is sent when both are ``None``.
        """
        fields = {"skill_name": name}
        if grant_text is None and items is not None:
            grant_text = json.dumps(grant(*items))
        if grant_text is not None:
            fields["grant"] = grant_text
        return self.send(
            user, "POST", "/skills/upload", data=fields,
            files={"file": ("SKILL.md", self.document(name, body).encode("utf-8"), "text/markdown")},
        )

    def replace(self, user, name, body=BODY):
        """Return the response of the route that replaces the content of a skill from an uploaded SKILL.md."""
        return self.send(
            user, "PUT", f"/skills/{name}/upload",
            files={"file": ("SKILL.md", self.document(name, body).encode("utf-8"), "text/markdown")},
        )

    def seed(self, name, *, source="custom", group_ids=None, ingroup_permission=None):
        """Store one skill the way an earlier release did, a record without a grant; return its ID."""
        skill_id = next(self.seeded_ids)
        self.write(insert(SkillInfo).values(
            skill_id=skill_id, skill_name=name, tenant_id=TENANT_ID, skill_description=f"The {name} skill",
            skill_content=f"# {name}\n\n{BODY}", source=source, group_ids=group_ids,
            ingroup_permission=ingroup_permission, created_by=FOUNDER, updated_by=FOUNDER, delete_flag="N",
        ))
        self.store_files(name)
        self.names[skill_id] = name
        return skill_id

    def seed_grant(self, skill_id, items):
        """Store the grants the upgrade writes for the old group columns of a skill."""
        self.write(insert(ResourceGrant).values([
            {
                "tenant_id": TENANT_ID, "resource_type": "skill", "resource_id": str(skill_id), "scope": "groups",
                "group_id": group_id, "action": action, "created_by": FOUNDER, "updated_by": FOUNDER,
                "delete_flag": "N",
            }
            for group_id, action in items
        ]))

    def store_files(self, name):
        """Write the SKILL.md the skill ``name`` is stored with, the way a creation of the product does."""
        os.makedirs(self.local_dir(name), exist_ok=True)
        with open(os.path.join(self.local_dir(name), "SKILL.md"), "w", encoding="utf-8") as stream:
            stream.write(self.document(name))

    def update(self, user, skill_id, **fields):
        """Change a skill by its ID; ``fields`` are the request fields, including ``grant``."""
        return self.send(user, "PUT", f"/skills/{skill_id}", json=fields)

    def update_by_name(self, user, name, **fields):
        """Change a skill by its name; ``fields`` are the request fields, including ``grant``."""
        return self.send(user, "PUT", f"/skills/{name}", json=fields)

    def detail(self, user, skill_id):
        """Return the response of the detail route that names the skill by its ID."""
        return self.send(user, "GET", f"/skills/{skill_id}")

    def detail_by_name(self, user, name):
        """Return the response of the detail route that names the skill by its name."""
        return self.send(user, "GET", f"/skills/{name}")

    def file_tree(self, user, name):
        """Return the response of the file tree route of one skill."""
        return self.send(user, "GET", f"/skills/{name}/files")

    def file_content(self, user, name, path="SKILL.md"):
        """Return the response of the route that reads one file of a skill."""
        return self.send(user, "GET", f"/skills/{name}/files/{path}")

    def delete(self, user, name):
        """Return the response of the delete route for one skill."""
        return self.send(user, "DELETE", f"/skills/{name}")

    def grant_list(self, user, skill_id, **params):
        """Return the response of the grant list route for one skill."""
        return self.send(user, "GET", "/grant/list", params={"resource_type": "skill", "resource_id": skill_id, **params})

    def listed(self, user, **params):
        """Return the skills ``user`` sees in the list, keyed by ID."""
        response = self.send(user, "GET", "/skills", params=params)
        assert response.status_code == 200, response.text
        return {item["skill_id"]: item for item in response.json()["skills"]}

    def offered(self, user, **params):
        """Return the skills the Agent configuration of ``user`` offers for selection, keyed by ID."""
        response = self.send(user, "GET", "/skills", params={"view": "mount", **params})
        assert response.status_code == 200, response.text
        return {item["skill_id"]: item for item in response.json()["skills"]}

    def save_skills(self, user, skills, **fields):
        """Save the skills of the Agent draft of ``user``; ``fields`` are further fields of the same request."""
        body = {"agent_id": DRAFTS[user], "enabled_skill_ids": list(skills), **fields}
        return self.send(user, "POST", "/agent/update", json=body)

    def instance_update(self, user, skill_id, *, enabled=True, agent=None):
        """Enable or disable ``skill_id`` on the Agent draft of ``user``, or of ``agent``, through the instance route."""
        body = {"skill_id": skill_id, "agent_id": DRAFTS[agent or user], "enabled": enabled, "version_no": 0}
        return self.send(user, "POST", "/skills/instance/update", json=body)


@pytest.fixture
def skill_stack(monkeypatch, tmp_path):
    dsn = os.getenv("NEXENT_GRANT_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.fail("Set NEXENT_GRANT_TEST_POSTGRES_DSN to a dedicated PostgreSQL test database")
    schema = f"skill_grant_case_{uuid4().hex}"
    engine = create_engine(dsn, hide_parameters=True, execution_options={"schema_translate_map": {SCHEMA: schema}})
    session_factory = sessionmaker(bind=engine)
    try:
        with engine.begin() as conn:
            conn.execute(CreateSchema(schema))
            # The tables of the routes the requests reach: skill records, their marketplace listings, the bindings
            # the Agent save and the instance route write, the tool catalog and the tool instances the Agent save
            # reads, the drafts of the Agent configuration, tag assignments, the policy tables of the selection,
            # identity, groups, roles and grants.
            TableBase.metadata.create_all(conn, tables=[model.__table__ for model in (
                SkillInfo, SkillInstance, SkillToolRelation, SkillRepository, ToolInfo, ToolInstance, AgentInfo,
                ResourceTagAssignment, TagBucket, TagBucketResourceType, TagDefinition, TagValue,
                SystemConfiguration, TenantConfig, ResourceGrant, RolePermission, UserAccount, UserTenant,
                TenantGroupInfo, TenantGroupUser,
            )])
            conn.execute(insert(RolePermission), [
                # The two permission points the case declares: the full scope of skills for one role and the
                # read-only inventory of the tenant resources for another.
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
        # A deployment loads the process configuration from its database; the skill creation reads the tenant quota
        # and the upload route its size limit.
        runtime = SystemConfigurationRuntime(loader=None)
        runtime.store_snapshot(DEFAULT_CATALOG.defaults)
        monkeypatch.setattr(configuration, "_process_runtime", runtime)
        # The case owns the signing key of its Gateway signatures, as a deployment configures its own.
        monkeypatch.setattr(environment, "GATEWAY_SIGNING_SECRET", token_hex(32))
        # The skill files of a deployment live below the tenant volume named by the process configuration. The
        # product reads that name when the skill modules are imported and binds the process-wide skill manager to
        # it at its first use, so the case points all three at a directory of its own.
        root = str(tmp_path / "skills")
        for module in (environment, skill_files, skill_local_config):
            monkeypatch.setattr(module, "CONTAINER_SKILLS_PATH", root)
        monkeypatch.setattr(SkillManager, "_instance", None)
        SkillManager(root)
        app = FastAPI()
        register_exception_handlers(app)
        app.add_middleware(GatewayIdentityMiddleware, audience="management", required=True)
        app.include_router(skill_routes.router, prefix="/api")
        app.include_router(agent_routes.agent_config_router, prefix="/api")
        app.include_router(grant_routes.router, prefix="/api")
        with TestClient(app) as client:
            yield SkillStack(client, session_factory, root)
        with engine.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
    finally:
        engine.dispose()


def test_the_signed_identity_names_the_caller(skill_stack):
    """Each request is served for the account of its Gateway signature, and only when the signature belongs to it"""
    skill_id = skill_stack.create("owner", "personal_notes")
    detail_path = f"/api/skills/{skill_id}"

    def read(session_user, signature=None):
        """Send the detail request with the session header of ``session_user`` and the given ``signature``."""
        request = skill_stack.client.build_request("GET", detail_path)
        return skill_stack.submit(session_user, request, signature)

    # The session header alone is not served, and neither is a signature of another method, path, query or service.
    unsigned = read("owner")
    assert (unsigned.status_code, unsigned.json()) == (401, REFUSED)
    for signature in (
        skill_stack.signature("owner", "POST", detail_path),
        skill_stack.signature("owner", "GET", "/api/skills"),
        skill_stack.signature("owner", "GET", detail_path, b"tenant_id=TENANT_ID"),
        sign_identity(skill_stack.identity("owner"), "runtime", "GET", detail_path, b""),
    ):
        refused = read("owner", signature)
        assert (refused.status_code, refused.json()) == (401, REFUSED)

    # The caller is the signed account, whatever session header the request carries.
    response = read("outsider", skill_stack.signature("owner", "GET", detail_path))
    assert (response.status_code, response.json()["name"]) == (200, "personal_notes")
    for user in ("outsider", "foreign_admin"):
        response = read("owner", skill_stack.signature(user, "GET", detail_path))
        assert (response.status_code, response.json()) == (404, missing(skill_id))

    # A change is refused for the signed account without a grant, whatever session header it carries.
    def update(session_user, signature=None):
        """Send the change with the session header of ``session_user`` and the given Gateway ``signature``."""
        request = skill_stack.client.build_request("PUT", detail_path, json={"description": "Changed"})
        return skill_stack.submit(session_user, request, signature)

    response = update("owner", skill_stack.signature("outsider", "PUT", detail_path))
    assert (response.status_code, response.json()) == (404, missing(skill_id))
    assert skill_row(skill_id).skill_description == "The personal_notes skill"
    unsigned = update("owner")
    assert (unsigned.status_code, unsigned.json()) == (401, REFUSED)

    # The grant list route sits behind the same boundary.
    request = skill_stack.client.build_request(
        "GET", "/api/grant/list", params={"resource_type": "skill", "resource_id": skill_id},
    )
    unsigned = skill_stack.submit("owner", request)
    assert (unsigned.status_code, unsigned.json()) == (401, REFUSED)
    assert_grant_list(skill_stack.grant_list("owner", skill_id), skill_id, [])


def test_grant_takes_effect_for_every_reader(skill_stack):
    """A saved grant reaches the list, the selection, the detail reads, the file routes, the changes and the grant list"""
    shared = [(EDITORS, "edit"), (READERS, "view")]
    skill_id = skill_stack.create("owner", "team_notes", shared)
    assert stored_grants(skill_id) == shared
    # The grant table describes the sharing; the legacy columns of the record only summarise it.
    row = skill_row(skill_id)
    assert (row.tenant_id, row.created_by, row.delete_flag) == (TENANT_ID, "owner", "N")
    assert (row.group_ids, row.ingroup_permission) == ("1,3", "READ_ONLY")
    assert os.path.isfile(os.path.join(skill_stack.local_dir("team_notes"), "SKILL.md"))
    access = {**ROLE_ACCESS, "owner": "EDIT", "editor": "EDIT", "viewer": "READ_ONLY"}
    assert_access(skill_stack, skill_id, access, shared)
    # The list reports the permission and the legacy summary of the same grants.
    listed = skill_stack.listed("viewer")[skill_id]
    assert (listed["permission"], listed["group_ids"]) == ("READ_ONLY", [1, 3])

    # On request the grant list route serves the grants one page at a time.
    response = skill_stack.grant_list("viewer", skill_id, page=1, page_size=1)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert (data["page"], data["page_size"], data["total"], data["total_pages"]) == (1, 1, 2, 2)
    assert [(item["group_id"], item["action"]) for item in data["items"]] == [(EDITORS, "edit")]

    # A request of an older client that sends the two legacy fields alone stores the same kind of grant.
    legacy_id = skill_stack.create("owner", "legacy_notes", group_ids=[READERS], ingroup_permission="EDIT")
    assert stored_grants(legacy_id) == [(READERS, "edit")]
    assert (skill_row(legacy_id).group_ids, skill_row(legacy_id).ingroup_permission) == ("3", "EDIT")
    assert_access(
        skill_stack, legacy_id, {**ROLE_ACCESS, "owner": "EDIT", "editor": None, "viewer": "EDIT"}, [(READERS, "edit")],
    )

    # Without a grant a skill reaches its creator and the callers with full scope only.
    personal_id = skill_stack.create("editor", "personal_notes")
    assert stored_grants(personal_id) == []
    assert (skill_row(personal_id).group_ids, skill_row(personal_id).ingroup_permission) == ("", "PRIVATE")
    assert_access(skill_stack, personal_id, {**ROLE_ACCESS, "editor": "EDIT", "owner": None, "viewer": None})


def test_revoking_a_grant_ends_access(skill_stack):
    """Changing grants takes effect at once, and only the creator or a caller with full scope changes them"""
    shared = [(EDITORS, "edit"), (READERS, "view")]
    skill_id = skill_stack.create("owner", "team_notes", shared)
    others = {**ROLE_ACCESS, "owner": "EDIT"}

    # A viewer and a caller without a grant are refused before the submitted grant is read.
    for user, refused in (("viewer", (403, NOT_EDITABLE)), ("outsider", (404, missing(skill_id)))):
        response = skill_stack.update(user, skill_id, grant=grant((EDITORS, "edit")))
        assert (response.status_code, response.json()) == refused
    assert stored_grants(skill_id) == shared

    # The creator may change the grants. The revoked group loses access at once.
    response = skill_stack.update("owner", skill_id, grant=grant((EDITORS, "view")))
    assert (response.status_code, response.json()["skill_id"]) == (200, skill_id)
    assert stored_grants(skill_id) == [(EDITORS, "view")]
    row = skill_row(skill_id)
    assert (row.group_ids, row.ingroup_permission) == ("1", "READ_ONLY")
    assert_access(skill_stack, skill_id, {**others, "editor": "READ_ONLY", "viewer": None}, [(EDITORS, "view")])
    # Downgraded to view: the editor can no longer change the content of the skill.
    held = skill_row(skill_id)
    response = skill_stack.update("editor", skill_id, description="Renamed")
    assert (response.status_code, response.json()) == (403, NOT_EDITABLE)
    assert_unchanged(skill_id, held)

    # Clearing every grant leaves the creator and the callers with full scope.
    response = skill_stack.update("owner", skill_id, grant=grant())
    assert response.status_code == 200
    assert stored_grants(skill_id) == []
    row = skill_row(skill_id)
    assert (row.group_ids, row.ingroup_permission) == ("", "PRIVATE")
    assert_access(skill_stack, skill_id, {**others, "editor": None, "viewer": None})

    # One request saves the grants together with a changed field.
    response = skill_stack.update(
        "owner", skill_id, description="Shared with the readers", grant=grant((READERS, "edit")),
    )
    assert (response.status_code, response.json()["description"]) == (200, "Shared with the readers")
    assert_access(skill_stack, skill_id, {**others, "editor": None, "viewer": "EDIT"}, [(READERS, "edit")])

    # A change without a grant field leaves the grants untouched.
    response = skill_stack.update("viewer", skill_id, description="Team notes")
    assert response.status_code == 200
    assert stored_grants(skill_id) == [(READERS, "edit")]
    assert skill_row(skill_id).skill_description == "Team notes"

    # An unknown skill is reported as missing, not as denied, by both routes. The grant list answers an
    # identifier that is not a number the same way.
    response = skill_stack.update("admin", UNKNOWN, grant=grant())
    assert (response.status_code, response.json()) == (404, missing(UNKNOWN))
    assert_grant_list_missing(skill_stack.grant_list("admin", UNKNOWN), UNKNOWN)
    response = skill_stack.grant_list("admin", "team_notes")
    assert (response.status_code, response.json()) == (404, missing("team_notes"))


def test_editing_the_content_and_changing_the_grants_are_separate_rights(skill_stack):
    """An edit grant changes the content of a skill; only the creator or a caller with full scope changes its grants"""
    shared = [(EDITORS, "edit"), (READERS, "view")]
    skill_id = skill_stack.create("owner", "team_notes", shared)
    held = skill_row(skill_id)
    for user, can_manage in (("owner", True), ("point_role", True), ("editor", False), ("viewer", False)):
        response = skill_stack.grant_list(user, skill_id)
        assert response.status_code == 200, response.text
        assert response.json()["data"]["can_manage_grants"] is can_manage

    # A viewer may neither edit the content nor change the grants, on either update route.
    changes = (
        {"description": "Changed"}, {"grant": grant((EDITORS, "edit"))},
        {"description": "Changed", "grant": grant((READERS, "edit"))},
    )
    for fields in changes:
        for response in (
            skill_stack.update("viewer", skill_id, **fields), skill_stack.update_by_name("viewer", "team_notes", **fields),
        ):
            assert (response.status_code, response.json()) == (403, NOT_EDITABLE), fields
    assert_unchanged(skill_id, held)

    # An editor changes the content on both routes.
    response = skill_stack.update("editor", skill_id, description="Changed by an editor")
    assert (response.status_code, response.json()["description"]) == (200, "Changed by an editor")
    rewritten = f"# team_notes\n\n{BODY} once more"
    response = skill_stack.update_by_name("editor", "team_notes", content=rewritten)
    assert response.status_code == 200, response.text
    assert skill_row(skill_id).skill_content == rewritten
    held = skill_row(skill_id)

    # The same editor may not decide who may use the skill: adding a group, upgrading a group, removing a group
    # and clearing every grant are refused on both routes, also together with a change of the content.
    changes = (
        {"grant": grant((EDITORS, "edit"), (READERS, "edit"))},
        {"grant": grant((EDITORS, "edit"), (READERS, "view"), (FOREIGN, "view"))},
        {"grant": grant((EDITORS, "edit"))},
        {"grant": grant()},
        {"description": "Changed again", "grant": grant((EDITORS, "view"), (READERS, "view"))},
    )
    for fields in changes:
        for response in (
            skill_stack.update("editor", skill_id, **fields), skill_stack.update_by_name("editor", "team_notes", **fields),
        ):
            assert (response.status_code, response.json()) == (403, ACCESS_FORBIDDEN), fields
    assert stored_grants(skill_id) == shared
    assert_unchanged(skill_id, held)

    # A request that repeats the stored grants changes no access, so the editor is served and the grant table and
    # the summary columns are left untouched.
    response = skill_stack.update(
        "editor", skill_id, description="Changed once more", grant=grant((READERS, "view"), (EDITORS, "edit")),
    )
    assert (response.status_code, response.json()["description"]) == (200, "Changed once more")
    assert stored_grants(skill_id) == shared
    written = skill_row(skill_id)
    assert (written.group_ids, written.ingroup_permission) == (held.group_ids, held.ingroup_permission)

    # The creator, the tenant admin and the role with the declared full-scope point decide who may use the skill.
    for user, grants in (
        ("admin", [(READERS, "edit")]),
        ("point_role", [(EDITORS, "view"), (READERS, "view")]),
        ("owner", shared),
    ):
        response = skill_stack.update(user, skill_id, grant=grant(*grants))
        assert (response.status_code, response.json()["skill_id"]) == (200, skill_id), user
        assert stored_grants(skill_id) == grants, user
    assert_access(skill_stack, skill_id, {**ROLE_ACCESS, "owner": "EDIT", "editor": "EDIT", "viewer": "READ_ONLY"}, shared)

    # Deleting a skill decides who may use it as well: an editor and a viewer may not.
    for user in ("editor", "viewer"):
        response = skill_stack.delete(user, "team_notes")
        assert (response.status_code, response.json()) == (403, DELETE_FORBIDDEN), user
    assert (skill_row(skill_id).delete_flag, stored_grants(skill_id)) == ("N", shared)
    assert os.path.isdir(skill_stack.local_dir("team_notes"))


def test_cross_tenant_access_is_rejected_without_side_effects(skill_stack):
    """A grant may name active groups of the caller's tenant only, and a role held in another tenant grants nothing"""
    # A grant that names a group of another tenant fails the creation before any row or file is stored.
    rows = skill_count()
    response = skill_stack.send("owner", "POST", "/skills", json={
        "name": "rejected_notes", "description": "Rejected", "content": "# rejected_notes",
        "grant": grant((EDITORS, "view"), (FOREIGN, "edit")),
    })
    assert (response.status_code, response.json()) == (400, INVALID_GRANT)
    assert skill_count() == rows
    assert not os.path.exists(skill_stack.local_dir("rejected_notes"))

    skill_id = skill_stack.create("owner", "team_notes", [(EDITORS, "edit")])
    held = skill_row(skill_id)

    # Each update refuses the grant and leaves the grants and the skill as they were.
    for user in ("owner", "admin", "point_role"):
        response = skill_stack.update(user, skill_id, description="Changed", grant=grant((FOREIGN, "edit")))
        assert (response.status_code, response.json()) == (400, INVALID_GRANT), user
        assert stored_grants(skill_id) == [(EDITORS, "edit")]
        assert_unchanged(skill_id, held)

    # An administrator of another tenant holds no row of the skill and cannot read or change it.
    foreign = "foreign_admin"
    response = skill_stack.detail(foreign, skill_id)
    assert (response.status_code, response.json()) == (404, missing(skill_id))
    assert_grant_list_missing(skill_stack.grant_list(foreign, skill_id), skill_id)
    response = skill_stack.update(foreign, skill_id, description="Changed", grant=grant((FOREIGN, "edit")))
    assert (response.status_code, response.json()) == (404, missing(skill_id))
    assert skill_stack.listed(foreign) == {} and skill_stack.offered(foreign) == {}

    # The tenant parameter of the list route gives that account no role in the tenant of the skill, so the skill
    # stays invisible. A delete request of that account leaves the skill, its grants and its files as they were.
    assert skill_id not in skill_stack.listed(foreign, tenant_id=TENANT_ID)
    assert skill_id not in skill_stack.offered(foreign, tenant_id=TENANT_ID)
    skill_stack.delete(foreign, "team_notes")
    assert (skill_row(skill_id).delete_flag, stored_grants(skill_id)) == ("N", [(EDITORS, "edit")])
    assert os.path.isdir(skill_stack.local_dir("team_notes"))
    assert_access(skill_stack, skill_id, {**ROLE_ACCESS, "owner": "EDIT", "editor": "EDIT", "viewer": None}, [(EDITORS, "edit")])


def test_delete_removes_the_skill_and_its_grants(skill_stack):
    """Deleting a skill removes its grants, its files and every access to it"""
    shared = [(EDITORS, "edit"), (READERS, "view")]
    skill_id = skill_stack.create("owner", "team_notes", shared)

    # The creator deletes the skill; its grants and its files go with it.
    response = skill_stack.delete("owner", "team_notes")
    assert (response.status_code, response.json()) == (200, {"message": "Skill team_notes deleted successfully"})
    row = skill_row(skill_id)
    assert (row.delete_flag, row.updated_by) == ("Y", "owner")
    assert stored_grants(skill_id) == []
    assert not os.path.exists(skill_stack.local_dir("team_notes"))
    for user in ACCOUNTS:
        assert_reads(skill_stack, skill_id, False, user)
        assert_grant_list_missing(skill_stack.grant_list(user, skill_id), skill_id)
        assert skill_id not in skill_stack.listed(user) and skill_id not in skill_stack.offered(user), user

    # Neither the deleted skill nor an unknown skill can be changed any more, and the unknown one is deleted as
    # if it had existed.
    for target in (skill_id, UNKNOWN):
        response = skill_stack.update("admin", target, grant=grant((EDITORS, "edit")))
        assert (response.status_code, response.json()) == (404, missing(target))
    response = skill_stack.update_by_name("admin", "team_notes", grant=grant((EDITORS, "edit")))
    assert (response.status_code, response.json()) == (404, missing("team_notes"))
    response = skill_stack.delete("owner", "missing_notes")
    assert (response.status_code, response.json()) == (200, {"message": "Skill missing_notes deleted successfully"})
    assert stored_grants(skill_id) == []

    # A caller with full scope deletes a skill another account created; its grant is removed with it.
    other_id = skill_stack.create("editor", "other_notes", [(EDITORS, "edit")])
    response = skill_stack.delete("point_role", "other_notes")
    assert (response.status_code, response.json()) == (200, {"message": "Skill other_notes deleted successfully"})
    assert (skill_row(other_id).delete_flag, stored_grants(other_id)) == ("Y", [])
    assert not os.path.exists(skill_stack.local_dir("other_notes"))


def test_a_skill_shared_before_the_upgrade_follows_its_backfilled_grant(skill_stack):
    """A skill shared before grants existed follows the grants the upgrade wrote, and its old columns alone grant nothing"""
    # The upgrade writes one grant per group of the old columns, with the permission of the old column.
    shared_id = skill_stack.seed("old_notes", group_ids="1,3", ingroup_permission="EDIT")
    skill_stack.seed_grant(shared_id, [(EDITORS, "edit"), (READERS, "edit")])
    shared = [(EDITORS, "edit"), (READERS, "edit")]
    assert stored_grants(shared_id) == shared
    assert_access(
        skill_stack, shared_id, {**ROLE_ACCESS, "owner": None, "editor": "EDIT", "viewer": "EDIT"}, shared,
    )

    # A read-only sharing of the earlier release becomes a view grant for its group.
    read_id = skill_stack.seed("old_readme", group_ids="1", ingroup_permission="READ_ONLY")
    skill_stack.seed_grant(read_id, [(EDITORS, "view")])
    assert skill_stack.listed("editor")[read_id]["permission"] == "READ_ONLY"
    response = skill_stack.update("editor", read_id, description="Changed")
    assert (response.status_code, response.json()) == (403, NOT_EDITABLE)

    # The two columns of the row grant nothing on their own: a skill that holds them without a grant row reaches
    # its creator and the callers with full scope only.
    unmigrated_id = skill_stack.seed("unmigrated_notes", group_ids="1", ingroup_permission="EDIT")
    assert stored_grants(unmigrated_id) == []
    assert_access(
        skill_stack, unmigrated_id, {**ROLE_ACCESS, "owner": None, "editor": None, "viewer": None},
    )


def test_declared_permission_points_take_effect(skill_stack):
    """A declared full-scope point edits every skill and decides its grants, and a declared inventory point reads them"""
    shared_id = skill_stack.create("owner", "team_notes", [(EDITORS, "edit"), (READERS, "view")])
    personal_id = skill_stack.create("editor", "personal_notes")
    held = {shared_id: [(EDITORS, "edit"), (READERS, "view")], personal_id: []}

    # The role that declares the full-scope point of skills edits a skill it holds no grant for, reads its
    # grants and decides them.
    for target, grants in held.items():
        assert skill_stack.listed("point_role")[target]["permission"] == "EDIT"
        response = skill_stack.update("point_role", target, description="Changed")
        assert response.status_code == 200, response.text
        assert_grant_list(skill_stack.grant_list("point_role", target), target, grants)
    response = skill_stack.update("point_role", shared_id, grant=grant((READERS, "edit")))
    assert response.status_code == 200, response.text
    assert stored_grants(shared_id) == [(READERS, "edit")]

    # The role that declares the inventory point lists every skill of the tenant without the permission field,
    # and reads both detail views and the files of each without a grant.
    for target in held:
        assert set(skill_stack.listed("ops")[target]) == INVENTORY_FIELDS
        assert set(skill_stack.offered("ops")[target]) == INVENTORY_FIELDS | {"group_ids"}
        assert_reads(skill_stack, target, True, "ops")

    # The inventory point is no grant: the grant list, the changes, the binding and the delete keep their answers.
    for target in held:
        assert_grant_list_missing(skill_stack.grant_list("ops", target), target)
        response = skill_stack.update("ops", target, description="Changed")
        assert (response.status_code, response.json()) == (404, missing(target))
        response = skill_stack.save_skills("ops", [target])
        assert (response.status_code, response.json()) == (400, AGENT_REFUSED_SKILL)
        response = skill_stack.instance_update("ops", target)
        assert (response.status_code, response.json()) == (404, INSTANCE_REFUSED)
        assert bound("ops", target) is None
    response = skill_stack.delete("ops", "team_notes")
    assert (response.status_code, response.json()) == (403, DELETE_FORBIDDEN)
    assert skill_row(shared_id).delete_flag == "N"


def test_a_grant_lets_a_reader_bind_a_skill(skill_stack):
    """Any grant, view or edit, lets its holder bind a skill to an Agent draft, as full scope or creating it does"""
    shared_id = skill_stack.create("owner", "team_notes", [(EDITORS, "edit"), (READERS, "view")])
    personal_id = skill_stack.create("editor", "personal_notes")

    # Saving an Agent draft binds the skill for a viewer and for an editor of the skill alike.
    for user in ("viewer", "editor"):
        response = skill_stack.save_skills(user, [shared_id], display_name=f"Draft of {user}")
        assert (response.status_code, response.json()) == (200, {"agent_id": DRAFTS[user]}), user
        assert bound(user, shared_id) is True, user
        assert draft_field(user, "display_name") == f"Draft of {user}", user

    # The creator and a caller with full scope bind a skill that holds no grant for them.
    for user in ("editor", "admin", "point_role"):
        response = skill_stack.save_skills(user, [personal_id])
        assert (response.status_code, response.json()) == (200, {"agent_id": DRAFTS[user]}), user
        assert bound(user, personal_id) is True, user

    # The instance route of the skill follows the same rule: a viewer binds the skill and reads its fields, and
    # a caller with full scope binds a skill that holds no grant for that caller.
    response = skill_stack.instance_update("viewer", shared_id)
    assert response.status_code == 200, response.text
    assert response.json()["instance"]["skill_name"] == "team_notes"
    assert bound("viewer", shared_id) is True
    response = skill_stack.instance_update("point_role", personal_id)
    assert response.status_code == 200, response.text
    assert bound("point_role", personal_id) is True


def test_a_caller_without_a_grant_cannot_bind_a_skill(skill_stack):
    """A caller without a grant binds no skill; every route that binds refuses before any write"""
    skill_id = skill_stack.create("owner", "team_notes", [(EDITORS, "edit"), (READERS, "view")])

    # The selection of the Agent configuration does not offer the skill to an unrelated member.
    assert skill_id not in skill_stack.offered("outsider")

    # The Agent save refuses the new binding and stores nothing else the request carried.
    response = skill_stack.save_skills("outsider", [skill_id], display_name="Refused")
    assert (response.status_code, response.json()) == (400, AGENT_REFUSED_SKILL)
    assert bound("outsider", skill_id) is None
    assert draft_field("outsider", "display_name") is None

    # The same selection in a request that creates an Agent stores no Agent.
    rows = agent_count()
    response = skill_stack.send("outsider", "POST", "/agent/update", json={"name": "refused", "enabled_skill_ids": [skill_id]})
    assert (response.status_code, response.json()) == (400, AGENT_REFUSED_SKILL)
    assert agent_count() == rows

    # The instance route answers with the binding code and writes no instance.
    response = skill_stack.instance_update("outsider", skill_id)
    assert (response.status_code, response.json()) == (404, INSTANCE_REFUSED)
    assert bound("outsider", skill_id) is None

    # An administrator of another tenant binds nothing onto a draft of this tenant.
    response = skill_stack.instance_update("foreign_admin", skill_id, agent="owner")
    assert (response.status_code, response.json()) == (404, INSTANCE_REFUSED_FOREIGN_DRAFT)
    body = {"agent_id": DRAFTS["owner"], "enabled_skill_ids": [skill_id]}
    response = skill_stack.send("foreign_admin", "POST", "/agent/update", json=body)
    assert (response.status_code, response.json()) == (404, AGENT_NOT_FOUND)
    assert bound("owner", skill_id) is None
    assert draft_field("owner", "updated_by") is None


def test_revoking_a_grant_ends_the_right_to_bind_and_keeps_a_bound_skill(skill_stack):
    """After a grant is revoked a skill can no longer be bound, and a skill that is already bound is kept"""
    skill_id = skill_stack.create("owner", "team_notes", [(READERS, "view")])

    # The instance route: a viewer binds the skill, and the selection offers it. After the creator clears the
    # grant the selection no longer offers the skill and the route refuses it, also for a bound instance.
    response = skill_stack.instance_update("viewer", skill_id)
    assert response.status_code == 200, response.text
    assert bound("viewer", skill_id) is True
    assert skill_id in skill_stack.offered("viewer")
    response = skill_stack.update("owner", skill_id, grant=grant())
    assert response.status_code == 200, response.text
    assert skill_id not in skill_stack.offered("viewer")
    response = skill_stack.instance_update("viewer", skill_id, enabled=False)
    assert (response.status_code, response.json()) == (404, INSTANCE_REFUSED)
    assert bound("viewer", skill_id) is True

    # The Agent save: the bound skill is kept when the revoked viewer saves the draft again, and unselecting it
    # still works.
    response = skill_stack.save_skills("viewer", [skill_id], display_name="Notes")
    assert (response.status_code, response.json()) == (200, {"agent_id": DRAFTS["viewer"]})
    assert bound("viewer", skill_id) is True
    response = skill_stack.save_skills("viewer", [])
    assert (response.status_code, response.json()) == (200, {"agent_id": DRAFTS["viewer"]})
    assert bound("viewer", skill_id) is False

    # Binding the skill again is refused, and the refusal stores nothing else the request carried.
    response = skill_stack.save_skills("viewer", [skill_id], display_name="Refused")
    assert (response.status_code, response.json()) == (400, AGENT_REFUSED_SKILL)
    assert bound("viewer", skill_id) is False
    assert draft_field("viewer", "display_name") == "Notes"

    # A new grant restores the right to bind on both routes.
    response = skill_stack.update("owner", skill_id, grant=grant((READERS, "edit")))
    assert response.status_code == 200, response.text
    response = skill_stack.save_skills("viewer", [skill_id])
    assert (response.status_code, response.json()) == (200, {"agent_id": DRAFTS["viewer"]})
    assert bound("viewer", skill_id) is True
    response = skill_stack.instance_update("viewer", skill_id, enabled=False)
    assert response.status_code == 200, response.text
    assert bound("viewer", skill_id) is False


def test_an_upload_saves_its_grant_and_a_replacement_keeps_the_grants(skill_stack):
    """The grant of an upload is stored, an invalid grant refuses the upload before any write, and a replacement
    keeps the stored grants"""
    shared = [(EDITORS, "edit"), (READERS, "view")]

    # The grant field of the upload form is stored like the grant of a JSON request.
    response = skill_stack.upload("owner", "uploaded_notes", shared)
    assert response.status_code == 201, response.text
    skill_id = response.json()["skill_id"]
    skill_stack.names[skill_id] = "uploaded_notes"
    assert stored_grants(skill_id) == shared
    assert os.path.isfile(os.path.join(skill_stack.local_dir("uploaded_notes"), "SKILL.md"))
    assert_access(
        skill_stack, skill_id, {**ROLE_ACCESS, "owner": "EDIT", "editor": "EDIT", "viewer": "READ_ONLY"}, shared,
    )

    # An upload without a grant reaches its creator and the callers with full scope only.
    response = skill_stack.upload("editor", "personal_notes")
    assert response.status_code == 201, response.text
    personal_id = response.json()["skill_id"]
    skill_stack.names[personal_id] = "personal_notes"
    assert stored_grants(personal_id) == []
    assert_access(skill_stack, personal_id, {**ROLE_ACCESS, "editor": "EDIT", "owner": None, "viewer": None})

    # An invalid grant field, and a scope the skill form does not offer, are refused before the file is parsed or
    # written.
    rows = skill_count()
    for text in ("{not json", json.dumps({"scope": "unknown", "items": []})):
        response = skill_stack.upload("owner", "invalid_notes", grant_text=text)
        assert response.status_code == 422, response.text
    assert skill_count() == rows
    assert not os.path.exists(skill_stack.local_dir("invalid_notes"))

    # A grant that names a group of another tenant is refused before any row or file is written.
    response = skill_stack.upload("owner", "foreign_notes", [(EDITORS, "view"), (FOREIGN, "edit")])
    assert (response.status_code, response.json()) == (400, INVALID_GRANT), response.text
    assert skill_count() == rows
    assert not os.path.exists(skill_stack.local_dir("foreign_notes"))

    # Replacing the content from a file keeps the grants: an editor replaces the content and a viewer may not.
    replaced = f"{BODY} after the replacement"
    response = skill_stack.replace("editor", "uploaded_notes", body=replaced)
    assert response.status_code == 200, response.text
    assert stored_grants(skill_id) == shared
    assert replaced in skill_stack.file_content("viewer", "uploaded_notes").json()["content"]
    response = skill_stack.replace("viewer", "uploaded_notes")
    assert (response.status_code, response.json()) == (403, NOT_EDITABLE)
    response = skill_stack.replace("outsider", "uploaded_notes")
    assert (response.status_code, response.json()) == (404, missing("uploaded_notes"))
    assert replaced in skill_stack.file_content("editor", "uploaded_notes").json()["content"]


def test_an_official_skill_stays_readable_for_every_member(skill_stack):
    """An official skill that holds no grant stays readable for every member of the tenant, and only full scope edits it"""
    official_id = skill_stack.seed("official_notes", source="official")
    assert stored_grants(official_id) == []

    # The rule the Skill module keeps for its official skills: every member of the tenant reads one, also a
    # member who holds no grant; the reader of the tenant inventory reads it without the permission field.
    for user in MEMBERS:
        listed, offered = skill_stack.listed(user)[official_id], skill_stack.offered(user)[official_id]
        assert_reads(skill_stack, official_id, True, user)
        if user == "ops":
            assert set(listed) == INVENTORY_FIELDS and set(offered) == INVENTORY_FIELDS | {"group_ids"}
        else:
            assert (listed["permission"], offered["permission"]) == ("READ_ONLY", "READ_ONLY"), user
    assert_grant_list(skill_stack.grant_list("viewer", official_id), official_id, [])

    # Reading is no right to change: only the creator and the callers with full scope edit, decide the grants or
    # delete an official skill.
    for user in ("editor", "viewer", "outsider"):
        response = skill_stack.update(user, official_id, description="Changed")
        assert (response.status_code, response.json()) == (403, NOT_EDITABLE), user
        response = skill_stack.update(user, official_id, grant=grant((EDITORS, "edit")))
        assert (response.status_code, response.json()) == (403, NOT_EDITABLE), user
        response = skill_stack.delete(user, "official_notes")
        assert (response.status_code, response.json()) == (403, DELETE_FORBIDDEN), user
    response = skill_stack.update("admin", official_id, description="Changed by the admin")
    assert (response.status_code, response.json()["description"]) == (200, "Changed by the admin")

    # A custom skill without a grant is not readable, and an administrator of another tenant does not read the
    # official skill of this tenant through the detail routes.
    personal_id = skill_stack.create("owner", "personal_notes")
    assert personal_id not in skill_stack.listed("viewer")
    assert_reads(skill_stack, official_id, False, "foreign_admin")
