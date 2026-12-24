# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Skill routes against the real grant resolver and the real request-to-grant conversion.

Who may read a skill comes from the grant table, an inventory reader excepted.
The ``grant`` field of a request reaches the service as ``(group_id, action)``
pairs; the skill service itself is replaced.
"""

import json

import httpx
import pytest
from fastapi import FastAPI

import permission.authorization.rbac as rbac
from web.server.exception_handlers import register_exception_handlers
from contracts.errors.exceptions import ForbiddenError, SkillException, ValidationError
from contracts.access.resource_grant import ResourceGrantRequest
from management.api.skill import skill as module
from management.services.skill import permission as skill_policy
from permission.authorization.grants import GrantAction
from test.common.skill_grants import SkillGrants

TENANT = "a"
GRANT = {"scope": "groups", "items": [{"group_id": 7, "action": "edit"}, {"group_id": 8, "action": "view"}]}
SKILL = {
    "skill_id": 7,
    "name": "shared",
    "tenant_id": TENANT,
    "created_by": "owner",
    "source": "custom",
    "description": "A shared skill",
    "content": "# Shared",
}
# (method, path, identifier the not-found answer names)
DETAIL_ROUTES = [
    ("GET", "/skills/shared", "shared"),
    ("GET", "/skills/7", 7),
    ("GET", "/skills/shared/files", "shared"),
    ("GET", "/skills/shared/files/SKILL.md", "shared"),
]
UPLOAD = {"file": ("skill.md", b"---\nname: uploaded\n---\n# Content", "text/markdown")}


@pytest.fixture(autouse=True)
def grants(mocker, monkeypatch):
    """Serve full scope from an in-memory catalog and grants from memory; the real lookups run."""
    monkeypatch.setattr(rbac, "_points_for", lambda roles, tenant_id=None: frozenset())
    monkeypatch.setattr(rbac, "_ensure_loaded", lambda: None)
    mocker.patch.object(skill_policy, "get_user_role_by_tenant", return_value="USER")
    return SkillGrants(mocker, full_scope_roles=None)


@pytest.fixture(autouse=True)
async def client():
    app = FastAPI()
    app.include_router(module.router)
    register_exception_handlers(app)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield client


@pytest.fixture(autouse=True)
def service(mocker, client):
    """Every request comes from an ordinary tenant member who reads no inventory.

    The skill service is replaced; the access decision in front of it is not,
    so no test reaches a database.
    """
    mocker.patch.object(module, "get_current_user_id", return_value=("reader", TENANT))
    mocker.patch.object(module, "resource_read_tenant", return_value=None)
    service = mocker.patch.object(module, "SkillService").return_value
    service.get_skill.return_value = dict(SKILL)
    service.get_skill_visibility_metadata.return_value = {
        key: SKILL.get(key) for key in ("tenant_id", "skill_id", "created_by", "source")
    }
    service.get_skill_by_id.return_value = dict(SKILL)
    service.get_skill_file_tree.return_value = [{"name": "SKILL.md", "type": "file"}]
    service.get_skill_file_content.return_value = "# Shared"
    service.create_skill.return_value = dict(SKILL)
    service.create_skill_from_file.return_value = dict(SKILL)
    service.update_skill.return_value = dict(SKILL, description="New")
    service.update_skill_by_id.return_value = dict(SKILL, description="New")
    return service


class TestDetailRoutes:
    @pytest.mark.parametrize(("method", "path", "identifier"), DETAIL_ROUTES)
    async def test_an_invisible_skill_is_answered_as_not_found(self, client, service, method, path, identifier):
        response = await client.request(method, path)

        assert response.status_code == 404
        assert response.json() == {"message": f"Skill not found: {identifier}"}
        service.get_skill_file_tree.assert_not_called()
        service.get_skill_file_content.assert_not_called()

    @pytest.mark.parametrize(("method", "path", "_"), DETAIL_ROUTES)
    @pytest.mark.parametrize("action", [GrantAction.VIEW, GrantAction.EDIT])
    async def test_a_grant_opens_the_route_until_it_is_revoked(self, client, grants, method, path, _, action):
        grants.grant(7, action, tenant_id=TENANT, user_id="reader")

        assert (await client.request(method, path)).status_code == 200

        grants.revoke(7, tenant_id=TENANT)

        assert (await client.request(method, path)).status_code == 404

    @pytest.mark.parametrize(("method", "path", "_"), DETAIL_ROUTES)
    async def test_a_grant_kept_for_another_tenant_grants_nothing(self, client, grants, method, path, _):
        grants.grant(7, GrantAction.EDIT, tenant_id="other-tenant", user_id="reader")

        assert (await client.request(method, path)).status_code == 404

    async def test_a_group_named_by_the_legacy_columns_grants_nothing(self, client, service, grants):
        service.get_skill_by_id.return_value = dict(SKILL, group_ids=[7], ingroup_permission="EDIT")
        grants.join("reader", 7, tenant_id=TENANT)

        assert (await client.get("/skills/7")).status_code == 404

    @pytest.mark.parametrize("caller", ["owner", "admin"])
    async def test_the_creator_and_a_full_scope_role_read_a_skill_they_hold_no_grant_for(
        self, client, mocker, caller
    ):
        mocker.patch.object(module, "get_current_user_id", return_value=(caller, TENANT))
        mocker.patch.object(skill_policy, "get_user_role_by_tenant", return_value="ADMIN" if caller == "admin" else "USER")

        assert (await client.get("/skills/7")).status_code == 200

    async def test_an_inventory_reader_reads_a_skill_without_a_grant(self, client, mocker):
        inventory = mocker.patch.object(module, "resource_read_tenant", return_value=TENANT)

        response = await client.get("/skills/7")

        assert response.status_code == 200
        assert response.json() == SKILL
        inventory.assert_called_once()
        assert inventory.call_args.kwargs == {"shared": True}

    async def test_an_official_skill_stays_readable_for_tenant_members_without_a_grant(self, client, service):
        service.get_skill_by_id.return_value = dict(SKILL, source="official")

        assert (await client.get("/skills/7")).status_code == 200

    async def test_a_missing_skill_is_answered_as_not_found(self, client, service):
        service.get_skill_by_id.return_value = None

        response = await client.get("/skills/7")

        assert response.status_code == 404
        assert response.json() == {"message": "Skill not found: 7"}


class TestInstanceRoutes:
    INSTANCE = {"skill_instance_id": 1, "agent_id": 3, "skill_id": 7, "config_values": {"key": "chosen"}}

    async def test_an_instance_row_stays_while_the_skills_fields_follow_the_grant(self, client, service, grants):
        # The route enriches the row it is handed, so every request must get a row of its own.
        service.get_skill_instance.side_effect = lambda **_kwargs: dict(self.INSTANCE)
        service.get_skill_by_id.return_value = dict(SKILL, config_schemas=[], config_values={"key": "default"})
        params = {"agent_id": 3, "skill_id": 7}

        # Without a grant the row is returned alone, so it can still be removed from the Agent.
        response = await client.get("/skills/instance", params=params)
        assert response.status_code == 200
        assert response.json() == self.INSTANCE

        grants.grant(7, GrantAction.VIEW, tenant_id=TENANT, user_id="reader")
        response = await client.get("/skills/instance", params=params)
        assert response.json() == {
            **self.INSTANCE,
            "skill_name": "shared",
            "skill_description": "A shared skill",
            "skill_content": "# Shared",
            "config_schemas": [],
            "config_values": {"key": "chosen"},
        }

        grants.revoke(7, tenant_id=TENANT)
        response = await client.get("/skills/instance", params=params)
        assert response.json() == self.INSTANCE

    async def test_a_list_keeps_every_instance_row_and_enriches_the_granted_ones(self, client, service, grants):
        hidden, visible = dict(self.INSTANCE, skill_id=7), dict(self.INSTANCE, skill_instance_id=2, skill_id=8)
        service.list_skill_instances.return_value = [hidden, visible]
        service.get_skill_by_id.side_effect = lambda skill_id, _tenant: dict(SKILL, skill_id=skill_id)
        grants.grant(8, GrantAction.VIEW, tenant_id=TENANT, user_id="reader")

        response = await client.get("/skills/instance/list", params={"agent_id": 3})

        assert response.status_code == 200
        assert [row["skill_id"] for row in response.json()["instances"]] == [7, 8]
        assert "skill_name" not in response.json()["instances"][0]
        assert response.json()["instances"][1]["skill_name"] == "shared"


class TestCreateRoutes:
    async def test_create_hands_the_converted_grant_to_the_service(self, client, service):
        body = {"name": "new", "description": "A skill", "content": "# Content", "grant": GRANT}

        response = await client.post("/skills", json=body)

        assert response.status_code == 201
        assert service.create_skill.call_args.args[0] == {
            "name": "new",
            "description": "A skill",
            "content": "# Content",
            "tool_ids": [],
            "tags": [],
            "source": "custom",
            "config_schemas": None,
            "config_values": None,
            "files": [],
        }
        assert service.create_skill.call_args.kwargs == {
            "tenant_id": TENANT,
            "user_id": "reader",
            "grant_items": [(7, "edit"), (8, "view")],
        }

    @pytest.mark.parametrize(
        ("fields", "expected"),
        [
            ({}, None),
            ({"group_ids": [7], "ingroup_permission": "READ_ONLY"}, [(7, "view")]),
            ({"grant": {"scope": "groups", "items": []}}, []),
        ],
        ids=["nothing", "legacy-fields", "empty-grant"],
    )
    async def test_the_other_grant_shapes_reach_the_service_converted(self, client, service, fields, expected):
        body = {"name": "new", "description": "A skill", "content": "# Content", **fields}

        response = await client.post("/skills", json=body)

        assert response.status_code == 201
        assert service.create_skill.call_args.kwargs["grant_items"] == expected
        # The grant fields never reach the skill row as they come in.
        assert not {"grant", "group_ids", "ingroup_permission"} & service.create_skill.call_args.args[0].keys()

    @pytest.mark.parametrize(
        "grant",
        [
            {"scope": "all"},
            {"scope": "groups", "items": [{"group_id": "seven", "action": "edit"}]},
            {"scope": "groups", "items": [{"group_id": 7, "action": "view"}, {"group_id": 7, "action": "edit"}]},
            {"scope": "groups", "items": [{"group_id": 7, "action": "edit"}], "tenant_id": "other"},
        ],
    )
    async def test_an_invalid_grant_is_refused_before_the_service_runs(self, client, service, grant):
        body = {"name": "new", "description": "A skill", "content": "# Content", "grant": grant}

        response = await client.post("/skills", json=body)

        assert response.status_code == 422
        service.create_skill.assert_not_called()

    async def test_a_grant_the_grant_service_refuses_keeps_its_validation_answer(self, client, service):
        """The answer is the validation answer of the grant service, as it is for every other resource type."""
        service.create_skill.side_effect = ValidationError("Grant groups must be active and belong to the resource tenant")

        response = await client.post(
            "/skills", json={"name": "new", "description": "A skill", "content": "# Content", "grant": GRANT},
        )

        assert (response.status_code, response.json()) == (400, {"message": {"code": "VALIDATION_ERROR"}})


class TestUploadRoutes:
    async def test_the_form_grant_is_converted_and_handed_to_the_service(self, client, service):
        response = await client.post("/skills/upload", files=UPLOAD, data={"grant": json.dumps(GRANT)})

        assert response.status_code == 201
        assert service.create_skill_from_file.call_args.kwargs["grant_items"] == [(7, "edit"), (8, "view")]

    @pytest.mark.parametrize("grant", [None, "", json.dumps({"scope": "groups", "items": []})])
    async def test_an_upload_without_a_grant_states_none_or_an_empty_one(self, client, service, grant):
        data = {} if grant is None else {"grant": grant}

        response = await client.post("/skills/upload", files=UPLOAD, data=data)

        assert response.status_code == 201
        expected = None if not grant else []
        assert service.create_skill_from_file.call_args.kwargs["grant_items"] == expected

    @pytest.mark.parametrize(
        "grant",
        [
            "{not json",
            json.dumps({"scope": "all"}),
            json.dumps({"scope": "groups", "items": [{"group_id": "seven", "action": "edit"}]}),
            json.dumps({"scope": "groups", "items": [{"group_id": 7, "action": "view"}, {"group_id": 7, "action": "edit"}]}),
        ],
    )
    async def test_an_invalid_form_grant_answers_422_before_the_service_runs(self, client, service, grant):
        response = await client.post("/skills/upload", files=UPLOAD, data={"grant": grant})

        assert response.status_code == 422
        module.SkillService.assert_not_called()
        assert isinstance(response.json()["message"], list)

    async def test_a_grant_the_grant_service_refuses_is_no_server_error(self, client, service):
        """An upload whose grant is refused answers with the validation answer of the grant service, not a 500."""
        service.create_skill_from_file.side_effect = ValidationError(
            "Grant groups must be active and belong to the resource tenant"
        )

        response = await client.post("/skills/upload", files=UPLOAD, data={"grant": json.dumps(GRANT)})

        assert (response.status_code, response.json()) == (400, {"message": {"code": "VALIDATION_ERROR"}})


class TestUpdateRoutes:
    async def test_update_by_name_hands_the_grant_to_the_service(self, client, service):
        response = await client.put("/skills/shared", json={"description": "New", "grant": GRANT})

        assert response.status_code == 200
        # The parsed grant model is handed on as it came in; the service converts it.
        service.update_skill.assert_called_once_with(
            "shared",
            {"description": "New", "grant": ResourceGrantRequest.model_validate(GRANT)},
            tenant_id=TENANT,
            user_id="reader",
        )

    async def test_update_by_id_hands_the_grant_and_the_legacy_fields_to_the_service(self, client, service):
        body = {"description": "New", "grant": GRANT, "group_ids": [9], "ingroup_permission": "EDIT"}

        response = await client.put("/skills/7", json=body)

        assert response.status_code == 200
        service.update_skill_by_id.assert_called_once_with(
            7,
            {
                "description": "New",
                "grant": ResourceGrantRequest.model_validate(GRANT),
                "group_ids": [9],
                "ingroup_permission": "EDIT",
            },
            tenant_id=TENANT,
            user_id="reader",
        )

    @pytest.mark.parametrize("path", ["/skills/shared", "/skills/7"])
    async def test_an_update_of_the_grants_alone_is_a_request_with_fields(self, client, service, path):
        response = await client.put(path, json={"grant": {"scope": "groups", "items": []}})

        assert response.status_code == 200

    @pytest.mark.parametrize("path", ["/skills/shared", "/skills/7"])
    async def test_an_update_without_grant_fields_states_no_grant(self, client, service, path):
        """Nothing in the request speaks about grants, so the stored ones stay as they are."""
        response = await client.put(path, json={"description": "New"})

        assert response.status_code == 200
        update = service.update_skill if path.endswith("shared") else service.update_skill_by_id
        assert update.call_args.args[1] == {"description": "New"}

    @pytest.mark.parametrize("path", ["/skills/shared", "/skills/7"])
    @pytest.mark.parametrize(
        "error,status,message",
        [
            (SkillException("Skill not found: shared"), 404, "Skill not found: shared"),
            (ForbiddenError("Not authorized to update this skill"), 403, "Not authorized to update this skill"),
            (ForbiddenError("Not authorized to update skill access"), 403, "Not authorized to update skill access"),
            (SkillException("Invalid skill data"), 400, "Invalid skill data"),
        ],
    )
    async def test_the_services_refusals_keep_their_status(self, client, service, path, error, status, message):
        service.update_skill.side_effect = error
        service.update_skill_by_id.side_effect = error

        response = await client.put(path, json={"description": "New"})

        assert response.status_code == status
        assert response.json() == {"message": message}

    @pytest.mark.parametrize("path", ["/skills/shared", "/skills/7"])
    async def test_a_grant_the_grant_service_refuses_keeps_its_validation_answer(self, client, service, path):
        """A refused grant is not reported as a failed update; its answer is the one every resource type gives."""
        error = ValidationError("Grant groups must be active and belong to the resource tenant")
        service.update_skill.side_effect = error
        service.update_skill_by_id.side_effect = error

        response = await client.put(path, json={"description": "New", "grant": GRANT})

        assert (response.status_code, response.json()) == (400, {"message": {"code": "VALIDATION_ERROR"}})
