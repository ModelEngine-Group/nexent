# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Deletion-impact preview reads against an isolated relational database."""

from contextlib import contextmanager

import pytest
from sqlalchemy import Column, JSON, Table, create_engine, event
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import registry, sessionmaker

from contracts.errors.exceptions import NotFoundException
from management.db.identity import group


@pytest.fixture
def database(monkeypatch):
    engine = create_engine("sqlite://")
    mappings = registry()
    classes = {}
    for name in ["TenantGroupInfo", "TenantGroupUser", "UserAccount", "UserTenant"]:
        original = getattr(group, name)
        columns = [Column(c.name, JSON() if isinstance(c.type, (ARRAY, JSONB)) else c.type.copy(),
                          primary_key=c.primary_key, nullable=True) for c in original.__table__.columns]
        table = Table(original.__tablename__, mappings.metadata, *columns)
        classes[name] = type(name, (), {})
        mappings.map_imperatively(classes[name], table)
        monkeypatch.setattr(group, name, classes[name])
    mappings.metadata.create_all(engine)
    factory = sessionmaker(engine)

    @contextmanager
    def get_session(*args, **kwargs):
        with factory() as session:
            yield session

    monkeypatch.setattr(group, "get_db_session", get_session)
    statements = []
    event.listen(engine, "before_cursor_execute", lambda conn, cursor, sql, params, context, many:
                 statements.append(sql))

    def insert(table_name, **values):
        values.setdefault("delete_flag", "N")
        with factory.begin() as session:
            session.add(classes[table_name](**values))

    yield insert, statements
    mappings.dispose()
    engine.dispose()


def _tree(insert):
    """Root 1 -> {2 -> 4, 3}, unrelated root 5 and empty root 6, all tenant a."""
    for gid, parent, path in [(1, None, "/1/"), (2, 1, "/1/2/"), (3, 1, "/1/3/"),
                              (4, 2, "/1/2/4/"), (5, None, "/5/"), (6, None, "/6/")]:
        insert("TenantGroupInfo", group_id=gid, tenant_id="a", group_name=f"g{gid}",
               parent_group_id=parent, group_path=path)


def _memberships(insert):
    """Six active bindings in root 1's subtree, one in root 5, none in root 6.

    u1 sits in the parent and a child, u2 in two children plus a duplicate
    row: bindings count per membership row, not per distinct person. Every
    sampled user holds an active relationship with tenant a, the groups' tenant.
    """
    for row_id, gid, uid in [(1, 1, "u1"), (2, 2, "u1"), (3, 2, "u2"), (4, 3, "u2"),
                             (5, 4, "u3"), (6, 5, "u4"), (7, 2, "u2")]:
        insert("TenantGroupUser", group_user_id=row_id, group_id=gid, user_id=uid)
    for uid in ["u1", "u2", "u3", "u4"]:
        insert("UserAccount", user_id=uid, user_email=f"{uid}@example.com")
        insert("UserTenant", user_tenant_id=int(uid[1:]), user_id=uid, tenant_id="a")


def test_preview_counts_the_whole_subtree_per_binding(database):
    insert, _ = database
    _tree(insert)
    _memberships(insert)

    result = group.preview_group_subtree_deletion([1])

    assert result["selected_count"] == 1
    assert result["descendant_count"] == 3
    # 1 + 3 + 1 + 1 active rows; the duplicate u2 row counts as its own binding.
    assert result["member_binding_count"] == 6
    assert result["group_names"] == ["g1"]
    # Shallowest first, ties by group ID.
    assert result["descendant_names"] == ["g2", "g3", "g4"]
    # The sample is bounded and names come from the account emails.
    assert result["member_sample"] == [
        {"user_id": "u1", "username": "u1@example.com"},
        {"user_id": "u1", "username": "u1@example.com"},
        {"user_id": "u2", "username": "u2@example.com"},
        {"user_id": "u2", "username": "u2@example.com"},
        {"user_id": "u3", "username": "u3@example.com"},
    ]


def test_preview_nested_selection_counts_the_union_once(database):
    insert, _ = database
    _tree(insert)
    _memberships(insert)

    result = group.preview_group_subtree_deletion([1, 2])

    # Group 2 is both a requested root and a descendant of root 1: it is
    # selected, not counted again as a descendant, and its bindings count once.
    assert result["selected_count"] == 2
    assert result["descendant_count"] == 2
    assert result["member_binding_count"] == 6
    assert result["group_names"] == ["g1", "g2"]
    assert result["descendant_names"] == ["g3", "g4"]


def test_preview_disjoint_roots_sum_their_subtrees(database):
    insert, _ = database
    _tree(insert)
    _memberships(insert)

    result = group.preview_group_subtree_deletion([1, 5])

    assert result["selected_count"] == 2
    assert result["descendant_count"] == 3
    assert result["member_binding_count"] == 7
    assert result["group_names"] == ["g1", "g5"]


def test_preview_empty_group_reports_zeros(database):
    insert, _ = database
    _tree(insert)
    _memberships(insert)

    result = group.preview_group_subtree_deletion([6])

    assert result == {
        "selected_count": 1,
        "descendant_count": 0,
        "member_binding_count": 0,
        "group_ids": [6],
        "group_names": ["g6"],
        "descendant_names": [],
        "member_sample": [],
    }


def test_preview_excludes_soft_deleted_groups_and_memberships(database):
    insert, _ = database
    _tree(insert)
    _memberships(insert)
    # A soft-deleted child with an active membership, and a soft-deleted
    # membership of an active group: neither belongs to the impact.
    insert("TenantGroupInfo", group_id=7, tenant_id="a", group_name="g7",
           parent_group_id=1, group_path="/1/7/", delete_flag="Y")
    insert("TenantGroupUser", group_user_id=8, group_id=7, user_id="u7")
    insert("TenantGroupUser", group_user_id=9, group_id=1, user_id="u8", delete_flag="Y")

    result = group.preview_group_subtree_deletion([1])

    assert result["descendant_count"] == 3
    assert result["member_binding_count"] == 6
    assert "g7" not in result["descendant_names"]
    # A soft-deleted root is not selectable at all.
    with pytest.raises(NotFoundException, match="None of the requested groups were found"):
        group.preview_group_subtree_deletion([7])


def test_preview_missing_roots_are_not_found_or_skipped(database):
    insert, _ = database
    _tree(insert)
    _memberships(insert)

    with pytest.raises(NotFoundException, match="None of the requested groups were found"):
        group.preview_group_subtree_deletion([999])
    # A mixed selection previews the roots that exist, like the cascade delete.
    result = group.preview_group_subtree_deletion([1, 999])
    assert result["selected_count"] == 1
    assert result["descendant_count"] == 3


def test_preview_empty_selection_reads_nothing(database):
    _, statements = database
    statements.clear()

    result = group.preview_group_subtree_deletion([])

    assert result["selected_count"] == 0
    assert result["member_binding_count"] == 0
    assert statements == []


def test_preview_caps_descendant_names_and_member_sample(database):
    insert, _ = database
    insert("TenantGroupInfo", group_id=1, tenant_id="a", group_name="g1", group_path="/1/")
    for index in range(10):
        gid = 10 + index
        insert("TenantGroupInfo", group_id=gid, tenant_id="a", group_name=f"g{gid}",
               parent_group_id=1, group_path=f"/1/{gid}/")
        insert("TenantGroupUser", group_user_id=gid, group_id=gid, user_id=f"u{gid}")
        insert("UserTenant", user_tenant_id=gid, user_id=f"u{gid}", tenant_id="a")

    result = group.preview_group_subtree_deletion([1])

    assert result["descendant_count"] == 10
    assert result["descendant_names"] == [f"g{10 + i}" for i in range(8)]
    assert result["member_binding_count"] == 10
    assert len(result["member_sample"]) == 5


@pytest.mark.parametrize("selection", [[1], [1, 5], [1, 2, 3, 4, 5, 6]])
def test_preview_uses_a_constant_number_of_queries(database, selection):
    insert, statements = database
    _tree(insert)
    _memberships(insert)
    statements.clear()

    group.preview_group_subtree_deletion(selection)

    selects = [sql for sql in statements if sql.lstrip().upper().startswith("SELECT")]
    # Roots, subtree rows, binding count, bounded member sample: no per-group
    # or per-member query whatever the selection size.
    assert len(selects) == 4


def test_preview_takes_no_lock_and_writes_nothing(database):
    insert, statements = database
    _tree(insert)
    _memberships(insert)
    statements.clear()

    group.preview_group_subtree_deletion([1])

    # The preview is read-only: no write, and no tenant advisory lock (which
    # SQLite could not even execute). The execution path locks on its own.
    assert not any(sql.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE")) for sql in statements)
    assert not any("pg_advisory" in sql for sql in statements)
    remaining = group.query_groups([1, 2, 3, 4, 5, 6])
    assert len(remaining) == 6
    assert all(row["delete_flag"] == "N" for row in remaining)
    assert len(group.query_group_users(2)) == 3


def test_preview_legacy_root_without_path_uses_the_fallback_prefix(database):
    """A root without a stored path collects by its fallback prefix.

    Parity with remove_group_subtrees: rows under "/1/" are collected, while
    the NULL path itself matches no LIKE, so the root's own bindings are not
    part of the cascade's targets either.
    """
    insert, _ = database
    insert("TenantGroupInfo", group_id=1, tenant_id="a", group_name="g1", group_path=None)
    insert("TenantGroupInfo", group_id=2, tenant_id="a", group_name="g2",
           parent_group_id=1, group_path="/1/2/")
    insert("TenantGroupUser", group_user_id=1, group_id=1, user_id="u1")
    insert("TenantGroupUser", group_user_id=2, group_id=2, user_id="u2")

    result = group.preview_group_subtree_deletion([1])

    assert result["selected_count"] == 1
    assert result["descendant_count"] == 1
    assert result["member_binding_count"] == 1
    assert result["descendant_names"] == ["g2"]


def test_preview_cross_tenant_selection_collects_both_subtrees(database):
    insert, _ = database
    # The DB layer collects by canonical path; tenant scoping is the service's
    # job, so an SU selection spanning tenants previews both subtrees.
    insert("TenantGroupInfo", group_id=1, tenant_id="a", group_name="g1", group_path="/1/")
    insert("TenantGroupInfo", group_id=2, tenant_id="b", group_name="g2", group_path="/2/")
    insert("TenantGroupInfo", group_id=3, tenant_id="b", group_name="g3",
           parent_group_id=2, group_path="/2/3/")
    insert("TenantGroupUser", group_user_id=1, group_id=1, user_id="u1")
    insert("TenantGroupUser", group_user_id=2, group_id=3, user_id="u2")

    result = group.preview_group_subtree_deletion([1, 2])

    assert result["selected_count"] == 2
    assert result["descendant_count"] == 1
    assert result["member_binding_count"] == 2


def test_preview_sample_keeps_a_binding_whose_account_is_gone(database):
    insert, _ = database
    insert("TenantGroupInfo", group_id=1, tenant_id="a", group_name="g1", group_path="/1/")
    insert("TenantGroupUser", group_user_id=1, group_id=1, user_id="u1")
    insert("UserAccount", user_id="u1", user_email="u1@example.com", delete_flag="Y")
    insert("TenantGroupUser", group_user_id=2, group_id=1, user_id="u2")
    # Both users still hold an active tenant relationship, so both are sampled
    # even though their account email is gone.
    insert("UserTenant", user_tenant_id=1, user_id="u1", tenant_id="a")
    insert("UserTenant", user_tenant_id=2, user_id="u2", tenant_id="a")

    result = group.preview_group_subtree_deletion([1])

    # Both bindings count; the nameless one keeps its user ID for the service
    # to fall back to instead of disappearing from the sample.
    assert result["member_binding_count"] == 2
    assert result["member_sample"] == [
        {"user_id": "u1", "username": ""},
        {"user_id": "u2", "username": ""},
    ]


def test_preview_sample_skips_a_cross_tenant_historical_binding(database):
    """A binding whose user belongs to another tenant is counted but never named.

    Before the tenant-scope check existed, a user could be bound to a group of a
    tenant they no longer belong to. The preview must not leak that foreign
    identity into this tenant's confirmation dialog: the binding still counts
    (the cascade unbinds it) but its email/CAS name is withheld from the sample.
    """
    insert, _ = database
    insert("TenantGroupInfo", group_id=1, tenant_id="a", group_name="g1", group_path="/1/")
    # u_foreign is bound to tenant a's group but only holds a relationship with b.
    insert("TenantGroupUser", group_user_id=1, group_id=1, user_id="u_foreign")
    insert("UserAccount", user_id="u_foreign", user_email="foreign@b.example.com")
    insert("UserTenant", user_tenant_id=1, user_id="u_foreign", tenant_id="b")
    # u_own is a normal member of tenant a.
    insert("TenantGroupUser", group_user_id=2, group_id=1, user_id="u_own")
    insert("UserAccount", user_id="u_own", user_email="own@a.example.com")
    insert("UserTenant", user_tenant_id=2, user_id="u_own", tenant_id="a")

    result = group.preview_group_subtree_deletion([1])

    # Both bindings are unbound by the cascade, so both count.
    assert result["member_binding_count"] == 2
    # Only the in-tenant user is named; the foreign email never appears.
    assert result["member_sample"] == [{"user_id": "u_own", "username": "own@a.example.com"}]


def test_preview_sample_skips_a_binding_whose_tenant_relationship_is_soft_deleted(database):
    insert, _ = database
    insert("TenantGroupInfo", group_id=1, tenant_id="a", group_name="g1", group_path="/1/")
    insert("TenantGroupUser", group_user_id=1, group_id=1, user_id="u_gone")
    insert("UserAccount", user_id="u_gone", user_email="gone@a.example.com")
    insert("UserTenant", user_tenant_id=1, user_id="u_gone", tenant_id="a", delete_flag="Y")
    insert("TenantGroupUser", group_user_id=2, group_id=1, user_id="u_here")
    insert("UserAccount", user_id="u_here", user_email="here@a.example.com")
    insert("UserTenant", user_tenant_id=2, user_id="u_here", tenant_id="a")

    result = group.preview_group_subtree_deletion([1])

    assert result["member_binding_count"] == 2
    assert result["member_sample"] == [{"user_id": "u_here", "username": "here@a.example.com"}]


def test_preview_reports_the_whole_subtree_group_ids(database):
    """group_ids names every group the cascade removes, roots included, stable order."""
    insert, _ = database
    _tree(insert)
    _memberships(insert)

    result = group.preview_group_subtree_deletion([1])

    # Root 1 plus its descendants 2, 3, 4; shallowest first, ties by group ID.
    assert result["group_ids"] == [1, 2, 3, 4]
    # A nested selection still names the de-duplicated union once.
    assert group.preview_group_subtree_deletion([1, 2])["group_ids"] == [1, 2, 3, 4]
    # Disjoint roots name both subtrees: roots first (both depth 1), then descendants.
    assert group.preview_group_subtree_deletion([1, 5])["group_ids"] == [1, 5, 2, 3, 4]