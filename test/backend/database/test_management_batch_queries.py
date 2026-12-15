# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Execute repository predicates against an isolated relational database."""

from contextlib import contextmanager
from datetime import datetime, timedelta

import pytest
from sqlalchemy import Column, JSON, Table, create_engine, event
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import registry, sessionmaker

from management.db.agent import version
from management.db.identity import group, invitation
from infrastructure.rdb import model_records as model
from management.db.tool import repository as tool
from management.services.agent import read


@pytest.fixture
def database(monkeypatch):
    engine = create_engine("sqlite://")
    mappings = registry()
    classes = {}
    modules = [group, invitation, model, tool, version]
    for module in modules:
        for name in ["TenantGroupInfo", "TenantGroupUser", "UserTenant", "TenantInvitationCode", "TenantInvitationRecord",
                     "ModelRecord", "AgentVersion", "AgentInfo", "ToolInstance", "ToolInfo", "AgentRelation"]:
            original = getattr(module, name, None)
            if original is None:
                continue
            if name not in classes:
                columns = [Column(c.name, JSON() if isinstance(c.type, (ARRAY, JSONB)) else c.type.copy(),
                                  primary_key=c.primary_key, nullable=True) for c in original.__table__.columns]
                table = Table(original.__tablename__, mappings.metadata, *columns)
                classes[name] = type(name, (), {})
                mappings.map_imperatively(classes[name], table)
            monkeypatch.setattr(module, name, classes[name])
    mappings.metadata.create_all(engine)
    factory = sessionmaker(engine)

    @contextmanager
    def get_session(*args, **kwargs):
        with factory() as session:
            yield session

    for module in modules:
        monkeypatch.setattr(module, "get_db_session", get_session)
    statements = []
    event.listen(engine, "before_cursor_execute", lambda conn, cursor, sql, params, context, many: (
        statements.append(sql) if sql.lstrip().upper().startswith("SELECT") else None
    ))

    def insert(table_name, **values):
        values.setdefault("delete_flag", "N")
        with factory.begin() as session:
            session.add(classes[table_name](**values))

    yield insert, statements
    mappings.dispose()
    engine.dispose()


def test_group_batch_counts_preserve_membership_rows_and_soft_delete(database):
    insert, statements = database
    for row_id, group_id, deleted in [(1, 1, "N"), (2, 1, "N"), (3, 1, "Y"), (4, 2, "N")]:
        insert("TenantGroupUser", group_user_id=row_id, group_id=group_id, user_id=str(row_id), delete_flag=deleted)
    # The per-group member list is the reference the batch count is checked against.
    expected = {gid: len(group.query_group_users(gid)) for gid in [1, 2, 3]}
    statements.clear()
    result = group.count_users_by_group_ids([1, 2, 3])
    assert {gid: result.get(gid, 0) for gid in expected} == expected == {1: 2, 2: 1, 3: 0}
    assert len(statements) == 1
    statements.clear()
    assert group.count_users_by_group_ids([]) == {}
    assert statements == []


def test_group_subtree_counts_deduplicate_and_roll_up_to_ancestors(database):
    insert, statements = database
    # Tree: root 1 -> {2 -> 4, 3}, plus unrelated root 5 and empty root 6.
    for gid, parent, path in [(1, None, "/1/"), (2, 1, "/1/2/"), (3, 1, "/1/3/"),
                              (4, 2, "/1/2/4/"), (5, None, "/5/"), (6, None, "/6/")]:
        insert("TenantGroupInfo", group_id=gid, tenant_id="a", group_name=f"g{gid}",
               parent_group_id=parent, group_path=path)
    memberships = [
        (1, 1, "u1"),  # u1 sits in the parent and its child: one member of the root
        (2, 2, "u1"),
        (3, 2, "u2"),  # u2 sits in two sibling child groups: counted once per ancestor
        (4, 3, "u2"),
        (5, 4, "u3"),  # a grandchild member rolls up to 2 and 1
        (6, 5, "u4"),
        (7, 2, "u2"),  # duplicate membership row in one group still counts once
    ]
    for row_id, gid, uid in memberships:
        insert("TenantGroupUser", group_user_id=row_id, group_id=gid, user_id=uid)
    # Every counted member holds an active relationship with the groups' tenant.
    for n, uid in enumerate(["u1", "u2", "u3", "u4"], start=1):
        insert("UserTenant", user_tenant_id=n, user_id=uid, tenant_id="a")
    statements.clear()
    result = group.count_subtree_users_by_tenant("a")
    # One SELECT for the whole tree, no per-group query.
    assert len(statements) == 1
    assert result == {1: 3, 2: 3, 3: 1, 4: 1, 5: 1}
    # An empty group is absent from the roll-up; the caller defaults it to 0.
    assert result.get(6, 0) == 0
    # A leaf subtree is the group itself, so its count equals the direct count.
    direct = group.count_users_by_group_ids([4, 5, 6])
    assert {gid: result.get(gid, 0) for gid in [4, 5, 6]} == {gid: direct.get(gid, 0) for gid in [4, 5, 6]}


def test_group_subtree_counts_exclude_soft_deleted_rows_and_other_tenants(database):
    insert, _ = database
    for gid, parent, path, tenant, deleted in [
        (1, None, "/1/", "a", "N"),
        (2, 1, "/1/2/", "a", "N"),
        (3, 1, "/1/3/", "a", "Y"),   # soft-deleted child group
        (4, None, "/4/", "b", "N"),  # another tenant's root
    ]:
        insert("TenantGroupInfo", group_id=gid, tenant_id=tenant, group_name=f"g{gid}",
               parent_group_id=parent, group_path=path, delete_flag=deleted)
    for row_id, gid, uid, deleted in [
        (1, 1, "u1", "N"),
        (2, 2, "u2", "N"),
        (3, 2, "u3", "Y"),  # soft-deleted membership
        (4, 3, "u4", "N"),  # active membership of a soft-deleted group
        (5, 4, "u5", "N"),  # another tenant's member
    ]:
        insert("TenantGroupUser", group_user_id=row_id, group_id=gid, user_id=uid, delete_flag=deleted)
    # Active tenant relationships for the members that should count; u5 belongs to b.
    insert("UserTenant", user_tenant_id=1, user_id="u1", tenant_id="a")
    insert("UserTenant", user_tenant_id=2, user_id="u2", tenant_id="a")
    insert("UserTenant", user_tenant_id=5, user_id="u5", tenant_id="b")
    assert group.count_subtree_users_by_tenant("a") == {1: 2, 2: 1}
    assert group.count_subtree_users_by_tenant("b") == {4: 1}
    assert group.count_subtree_users_by_tenant("missing") == {}


def test_group_subtree_counts_skip_bindings_without_an_active_tenant_relationship(database):
    """A binding left behind after the user's tenant relationship ended is not a member.

    The user-delete flow soft-deletes user_tenant first and clears group bindings
    second; if the second step fails the binding survives. The member table
    (get_group_users) already hides such a person, so the tree's subtree count
    must agree and not show a phantom member.
    """
    insert, _ = database
    insert("TenantGroupInfo", group_id=1, tenant_id="a", group_name="g1", group_path="/1/")
    insert("TenantGroupInfo", group_id=2, tenant_id="a", group_name="g2",
           parent_group_id=1, group_path="/1/2/")
    # u_residual: active binding but its tenant relationship was soft-deleted.
    insert("TenantGroupUser", group_user_id=1, group_id=2, user_id="u_residual")
    insert("UserTenant", user_tenant_id=1, user_id="u_residual", tenant_id="a", delete_flag="Y")
    # u_orphan: active binding but no tenant relationship row at all.
    insert("TenantGroupUser", group_user_id=2, group_id=2, user_id="u_orphan")
    # u_foreign: active binding but its relationship is with another tenant.
    insert("TenantGroupUser", group_user_id=3, group_id=2, user_id="u_foreign")
    insert("UserTenant", user_tenant_id=3, user_id="u_foreign", tenant_id="b")
    # u_valid: a normal member of the child group.
    insert("TenantGroupUser", group_user_id=4, group_id=2, user_id="u_valid")
    insert("UserTenant", user_tenant_id=4, user_id="u_valid", tenant_id="a")

    # Only u_valid counts, rolled up to the child and the root.
    assert group.count_subtree_users_by_tenant("a") == {1: 1, 2: 1}


def test_group_subtree_count_matches_the_member_table_for_a_residual_binding(database):
    """The subtree count and the member table agree on who is a member.

    get_group_users keeps a binding only when its user holds an active tenant
    relationship; the subtree count must apply the same rule so the tree never
    shows a member the table hides.
    """
    insert, _ = database
    insert("TenantGroupInfo", group_id=1, tenant_id="a", group_name="g1", group_path="/1/")
    insert("TenantGroupUser", group_user_id=1, group_id=1, user_id="u_residual")
    insert("UserTenant", user_tenant_id=1, user_id="u_residual", tenant_id="a", delete_flag="Y")
    insert("TenantGroupUser", group_user_id=2, group_id=1, user_id="u_valid")
    insert("UserTenant", user_tenant_id=2, user_id="u_valid", tenant_id="a")

    # The member table's per-person filter, evaluated on the same isolated DB:
    # a binding survives only with an active relationship in the group's tenant.
    with group.get_db_session() as session:
        active = {
            row.user_id
            for row in session.query(group.UserTenant).filter(
                group.UserTenant.tenant_id == "a", group.UserTenant.delete_flag == "N"
            ).all()
        }
    member_table = {row["user_id"] for row in group.query_group_users(1) if row["user_id"] in active}
    assert member_table == {"u_valid"}
    assert group.count_subtree_users_by_tenant("a") == {1: len(member_table)}


def test_group_subtree_counts_fall_back_to_own_group_without_path(database):
    insert, _ = database
    # A legacy row without a path still counts for its own group.
    insert("TenantGroupInfo", group_id=1, tenant_id="a", group_name="g1", group_path=None)
    insert("TenantGroupUser", group_user_id=1, group_id=1, user_id="u1")
    insert("UserTenant", user_tenant_id=1, user_id="u1", tenant_id="a")
    assert group.count_subtree_users_by_tenant("a") == {1: 1}


@pytest.mark.parametrize("tenant", [None, "a", "b", "missing"])
@pytest.mark.parametrize("page", [1, 2, 20])
@pytest.mark.parametrize("sort_order", ["asc", "desc"])
def test_invitation_page_totals_and_counts(database, tenant, page, sort_order):
    insert, statements = database
    for number in range(1, 7):
        insert("TenantInvitationCode", invitation_id=number, tenant_id="a" if number < 5 else "b",
               create_time=datetime(2026, 1, 1) + timedelta(days=number), delete_flag="Y" if number == 4 else "N")
    for row_id, invite_id, deleted in [(1, 1, "N"), (2, 1, "N"), (3, 1, "Y"), (4, 5, "N")]:
        insert("TenantInvitationRecord", invitation_record_id=row_id, invitation_id=invite_id, delete_flag=deleted)
    ids = [i for i in range(1, 7) if i != 4 and (tenant is None or ("a" if i < 5 else "b") == tenant)]
    ids.sort(reverse=sort_order == "desc")
    expected_page = ids[(page - 1) * 2:page * 2]
    statements.clear()
    result = invitation.query_invitations_with_pagination(tenant, page, 2, "create_time", sort_order)
    assert result["total"] == len(ids)
    assert result["total_pages"] == (len(ids) + 1) // 2
    assert [item["invitation_id"] for item in result["items"]] == expected_page
    assert [item["used_times"] for item in result["items"]] == [{1: 2, 5: 1}.get(i, 0) for i in expected_page]
    assert len(statements) == (3 if expected_page else 2)
    assert "JOIN" not in statements[0].upper()


@pytest.mark.parametrize("page", [1, 2, 8])
def test_model_sql_page_matches_full_list_defaults_and_total(database, page):
    insert, statements = database
    for i in range(1, 7):
        insert("ModelRecord", model_id=i, tenant_id="a" if i < 5 else "b", model_type="embedding",
               create_time=datetime(2026, 1, i), delete_flag="Y" if i == 3 else "N")
    expected = model.get_model_records({"model_type": "embedding"}, "a")
    statements.clear()
    rows, total = model.get_model_records_page({"model_type": "embedding"}, "a", page, 2)
    assert rows == expected[(page - 1) * 2:page * 2]
    assert total == 3
    assert len(statements) == 2
    assert "LIMIT" in statements[-1].upper()
    assert all(row["expected_chunk_size"] is not None for row in rows)


def test_version_and_snapshot_batches_match_individual_queries(database):
    insert, statements = database
    for agent_id in [1, 2]:
        for no in [1, 2, 3]:
            insert("AgentVersion", id=agent_id * 10 + no, agent_id=agent_id, tenant_id="a",
                   version_no=no, version_name=f"release {no}", delete_flag="Y" if no == 2 else "N")
            insert("AgentInfo", agent_id=agent_id, version_no=no, tenant_id="a", name=f"a{agent_id}")
            insert("ToolInstance", tool_instance_id=agent_id * 10 + no, agent_id=agent_id,
                   tenant_id="a", version_no=no, tool_id=10)
            insert("AgentRelation", relation_id=agent_id * 10 + no, parent_agent_id=agent_id,
                   selected_agent_id=9, tenant_id="a", version_no=no)
    expected_versions = {aid: version.query_version_list(aid, "a") for aid in [1, 2]}
    expected_snapshots = {aid: version.query_agent_snapshot(aid, "a", no) for aid, no in {1: 3, 2: 1}.items()}
    statements.clear()
    assert version.query_version_lists([1, 2], "a") == expected_versions
    assert len(statements) == 1
    statements.clear()
    assert version.query_agent_snapshots({1: 3, 2: 1}, "a") == expected_snapshots
    assert len(statements) == 3
    assert version.query_version_labels({1: 3, 2: 2}, "a") == {1: "release 3"}
    assert version.query_version_lists([1], "b") == {}
    assert version.query_agent_snapshots({}, "a") == {}


def test_tool_and_model_batches_preserve_scope_draft_and_parameter_rules(database):
    insert, statements = database
    insert("ModelRecord", model_id=1, tenant_id="a", model_type="llm", display_name="LLM", api_key="private")
    insert("ModelRecord", model_id=2, tenant_id="a", model_type="llm", delete_flag="Y")
    insert("ModelRecord", model_id=3, tenant_id="b", model_type="llm")
    insert("ToolInfo", tool_id=10, source="mcp", params=[{"name": "selected_model_id", "default": 1}],
           is_available=True)
    rows = [
        (1, "a", 0, True, "N", 2),
        (2, tool.ASSET_OWNER_TENANT_ID, 0, True, "N", None),
        (3, "b", 0, True, "N", 1),
        (4, "a", 1, True, "N", 1),
        (5, "a", 0, False, "N", 1),
        (6, "a", 0, True, "Y", 1),
    ]
    for row_id, tenant_id, no, enabled, deleted, selected in rows:
        insert("ToolInstance", tool_instance_id=row_id, agent_id=8, tenant_id=tenant_id, version_no=no,
               enabled=enabled, delete_flag=deleted, tool_id=10, params={"selected_model_id": selected})
    agent_info = {"agent_id": 8, "model_ids": [1, 2, 3, 999]}
    legacy_tools = tool.search_tools_for_sub_agent(8, "a")
    legacy_projection = read.project_agent_models(agent_info, "a", {})
    legacy_availability = read.check_agent_availability(8, "a", agent_info, {})
    statements.clear()
    context = read.load_agent_list_context([agent_info], "a")
    assert len(statements) == 3
    assert context.tools[8] == [{"tool_id": row["tool_id"], "params": row["params"]} for row in legacy_tools]
    assert len(context.tools[8]) == 2
    statements.clear()
    assert read.project_agent_models(agent_info, "a", context.model_cache(), read_context=context) == legacy_projection
    assert read.check_agent_availability(8, "a", agent_info, context.model_cache(), read_context=context) == legacy_availability
    assert statements == []
    assert all("api_key" not in row for row in context.models.values())


@pytest.mark.parametrize("count", [1, 20, 100])
def test_availability_query_count_is_independent_of_agent_count(database, count):
    insert, statements = database
    insert("ModelRecord", model_id=1, tenant_id="a", model_type="llm")
    insert("ToolInfo", tool_id=10, source="mcp", params=[], is_available=True)
    agents = []
    for aid in range(1, count + 1):
        agents.append({"agent_id": aid, "model_ids": [1]})
        insert("ToolInstance", tool_instance_id=aid, agent_id=aid, tenant_id="a", version_no=0,
               enabled=True, tool_id=10, params={})
    statements.clear()
    context = read.load_agent_list_context(agents, "a")
    cache = context.model_cache()
    for entry in agents:
        assert read.check_agent_availability(entry["agent_id"], "a", entry, cache, read_context=context) == (True, [])
    assert len(statements) == 3


def test_capacity_projection_preserves_values_scope_and_order_without_credentials(database):
    insert, statements = database
    for mid, kind, tenant, deleted in [(1, "llm", "a", "N"), (2, "vlm", "a", "N"),
                                       (3, "embedding", "a", "N"), (4, "llm", "b", "N"), (5, "llm", "a", "Y")]:
        insert("ModelRecord", model_id=mid, model_type=kind, tenant_id=tenant, delete_flag=deleted,
               create_time=datetime(2026, 1, mid), api_key="private")
    all_rows = model.get_model_records(None, "a")
    statements.clear()
    rows = model.get_capacity_model_records({"llm", "vlm"}, "a")
    assert [row["model_id"] for row in rows] == [2, 1]
    assert rows == [{key: row[key] for key in rows[0]} for row in all_rows if row["model_type"] in {"llm", "vlm"}]
    assert len(statements) == 1
    assert all("api_key" not in row and "extra_params" not in row for row in rows)


@pytest.mark.parametrize("entry", [{"temperature": 0}, {"parameter_values": {"temperature": 0}}, {}])
def test_model_batch_preserves_saved_profile_for_agent_overrides(database, entry):
    from nexent.core.model_service.profiles.outlet_storage import encode_resolved_model_profile
    from nexent.core.model_service.registry import model_service_references
    from test.backend.services.test_model_outlet_migration_service import build, row

    insert, statements = database
    stored = encode_resolved_model_profile(build(row()), registered_references=model_service_references())
    insert("ModelRecord", **stored, api_key="private", http_headers={"Authorization": "private"},
           model_appid="private", access_token="private")
    agent = {"agent_id": 8, "model_ids": [42], "model_params_override": {"42": entry}}
    expected = read.project_agent_models(agent, "tenant")
    statements.clear()
    batch = model.get_model_records_by_ids([42, 999])
    assert set(batch) == {42}
    assert len(statements) == 1
    selected = statements[0].split("FROM")[0]
    for credential in ("api_key", "http_headers", "model_appid", "access_token"):
        assert credential not in batch[42]
        assert credential not in selected
    statements.clear()
    context = read.AgentListReadContext(batch, {}, {}, "tenant")
    actual = read.project_agent_models(agent, "tenant", batch, read_context=context)
    assert actual == expected
    assert actual.fields["model_params_override"]["42"]["parameter_values"] == (
        {"temperature": 0} if entry else {}
    )
    assert statements == []
    assert agent["model_params_override"] == {"42": entry}
    assert model.get_model_records_by_ids([]) == {}
    assert statements == []


def test_model_batch_does_not_hide_invalid_saved_profiles(database):
    from nexent.core.model_service.profiles.outlet_storage import ProfileStorageError

    insert, _ = database
    insert("ModelRecord", model_id=42, tenant_id="tenant", model_type="llm", profile_schema_version=1)
    agent = {"model_ids": [42], "model_params_override": {"42": {}}}
    with pytest.raises(ProfileStorageError, match="^PROFILE_STORAGE_INVALID$"):
        read.project_agent_models(agent, "tenant", model.get_model_records_by_ids([42]))
