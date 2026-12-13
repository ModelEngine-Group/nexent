# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event
from uuid import uuid4

import pytest
from sqlalchemy import Column, Integer, MetaData, String, Table, create_engine, text
from sqlalchemy.orm import Session, registry

from contracts.errors.exceptions import AgentRelationConflict, AgentRelationValidationError
from infrastructure.rdb import agent_snapshot_records
from management.db.agent import repository, version


@pytest.fixture
def bindings(monkeypatch):
    metadata = MetaData()
    suffix = uuid4().hex[:12]
    agents = Table(
        f"collaborator_test_agents_{suffix}", metadata,
        Column("agent_id", Integer, primary_key=True),
        Column("version_no", Integer, primary_key=True),
        Column("tenant_id", String),
        Column("created_by", String),
        Column("display_name", String),
        Column("current_version_no", Integer),
        Column("delete_flag", String, default="N"),
    )
    relations = Table(
        f"collaborator_test_relations_{suffix}", metadata,
        Column("relation_id", Integer, primary_key=True),
        Column("parent_agent_id", Integer),
        Column("selected_agent_id", Integer),
        Column("selected_agent_version_no", Integer),
        Column("version_no", Integer),
        Column("tenant_id", String),
        Column("created_by", String),
        Column("updated_by", String),
        Column("delete_flag", String, default="N"),
    )
    mapper = registry()

    class Agent:
        pass

    class Relation:
        pass

    mapper.map_imperatively(Agent, agents)
    mapper.map_imperatively(Relation, relations)
    engine = create_engine(os.environ.get("NEXENT_COLLABORATOR_TEST_DATABASE", "sqlite:///:memory:"))
    metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(agents.insert(), [
            {"agent_id": agent, "version_no": version_no, "tenant_id": "tenant",
             "created_by": "owner", "display_name": f"Agent {agent}", "current_version_no": 3}
            for agent, version_no in ((1, 0), (1, 1), (2, 0), (2, 2), (2, 3), (3, 0), (3, 2), (3, 3))
        ])
        conn.execute(relations.insert(), [
            {"parent_agent_id": 1, "selected_agent_id": child, "selected_agent_version_no": 2,
             "version_no": version_no, "tenant_id": "tenant"}
            for child, version_no in ((2, 0), (2, 1), (3, 0))
        ])

    @contextmanager
    def transaction():
        with Session(engine) as session, session.begin():
            yield session

    for module in (repository, version, agent_snapshot_records):
        monkeypatch.setattr(module, "AgentInfo", Agent)
        monkeypatch.setattr(module, "AgentRelation", Relation)
    monkeypatch.setattr(repository, "get_db_session", transaction)
    monkeypatch.setattr(repository, "_ensure_system_relation_mutation_allowed", lambda *_: None)
    try:
        yield transaction, Agent, Relation
    finally:
        mapper.dispose()
        metadata.drop_all(engine)
        engine.dispose()


def test_stale_batch_changes_no_pins_and_success_preserves_published_snapshot(bindings):
    transaction, _, relation = bindings
    expected = {2: 2, 3: 2}

    def update(first, second):
        return repository.update_related_agents(
            1, "tenant", "owner",
            related_agents=[{"agent_id": 2, "version_no": first}, {"agent_id": 3, "version_no": second}],
            expected_relations=expected,
            require_current_targets=True,
        )

    with pytest.raises(AgentRelationConflict, match="collaborator_version_changed"):
        update(3, 4)
    with transaction() as session:
        assert [row.selected_agent_version_no for row in session.query(relation).all()] == [2, 2, 2]

    assert update(3, 2)
    assert update(3, 2)
    with transaction() as session:
        assert {(row.version_no, row.selected_agent_id): row.selected_agent_version_no
                for row in session.query(relation).all()} == {(0, 2): 3, (1, 2): 2, (0, 3): 2}


def test_conditional_update_rejects_missing_parent_or_stale_bindings(bindings):
    transaction, _, relation = bindings
    for parent in (42, 1):
        assert repository.update_related_agents(
            parent, "tenant", "owner", related_agents=[{"agent_id": 2, "version_no": 3}],
            expected_relations={2: 1}, require_current_targets=True,
        ) is False
    with transaction() as session:
        assert {(row.selected_agent_id, row.selected_agent_version_no)
                for row in session.query(relation).filter_by(version_no=0)} == {(2, 2), (3, 2)}


def test_legacy_update_cannot_add_collaborators_to_missing_parent(bindings):
    transaction, _, relation = bindings
    with pytest.raises(AgentRelationValidationError, match="Parent Agent version is unavailable"):
        repository.update_related_agents(42, "tenant", "owner", related_agents=[{"agent_id": 2, "version_no": 3}])
    with transaction() as session:
        assert session.query(relation).filter_by(parent_agent_id=42).count() == 0


@pytest.mark.parametrize("require_current_targets", [True, False])
def test_update_rejects_a_current_version_with_missing_snapshot(bindings, require_current_targets):
    transaction, agent, relation = bindings
    with transaction() as session:
        session.query(agent).filter_by(agent_id=2, version_no=3).update({"delete_flag": "Y"})

    error = AgentRelationConflict if require_current_targets else AgentRelationValidationError
    message = "collaborator_version_changed" if require_current_targets else "version 3 is unavailable"
    with pytest.raises(error, match=message):
        repository.update_related_agents(
            1, "tenant", "owner", related_agents=[{"agent_id": 2, "version_no": 3}],
            expected_relations={2: 2, 3: 2} if require_current_targets else None,
            require_current_targets=require_current_targets,
        )

    with transaction() as session:
        assert {(row.selected_agent_id, row.selected_agent_version_no)
                for row in session.query(relation).filter_by(version_no=0)} == {(2, 2), (3, 2)}


@pytest.mark.parametrize("parent, requested, stored", [
    (1, None, 3),
    (1, 2, 2),
    (42, None, None),
    (1, 99, None),
])
def test_insert_relation_pins_only_an_available_snapshot(bindings, parent, requested, stored):
    transaction, _, relation = bindings
    inserted = repository.insert_related_agent(
        parent, 3, "tenant", "owner", version_no=1, selected_agent_version_no=requested,
    )
    assert inserted is (stored is not None)
    with transaction() as session:
        pins = session.query(relation).filter_by(version_no=1, selected_agent_id=3).all()
        assert [row.selected_agent_version_no for row in pins] == ([] if stored is None else [stored])


def test_protected_agent_delete_leaves_a_referenced_agent_intact(bindings):
    transaction, agent, _ = bindings
    with pytest.raises(AgentRelationConflict, match="agent_version_in_use"):
        repository.delete_agent_by_id(2, "tenant", "owner", protect_published_references=True)

    with transaction() as session:
        snapshots = session.query(agent).filter_by(agent_id=2).all()
        assert {row.version_no: row.delete_flag for row in snapshots} == {0: "N", 2: "N", 3: "N"}


def test_draft_and_published_references_block_deletion_and_limit_details(bindings):
    transaction, agent, relation = bindings
    with transaction() as session:
        with pytest.raises(AgentRelationConflict) as owner:
            version.reject_collaborator_references(session, 2, "tenant", "owner", 2)
        assert owner.value.references == [
            {"agent_id": 1, "version_no": 0, "display_name": "Agent 1"},
            {"agent_id": 1, "version_no": 1, "display_name": "Agent 1"},
        ]
        with pytest.raises(AgentRelationConflict) as another_user:
            version.reject_collaborator_references(session, 2, "tenant", "another", 2)
        assert another_user.value.references == []
        version.reject_collaborator_references(session, 2, "other-tenant", "owner", 2)
        session.query(agent).filter_by(agent_id=1, version_no=1).update({"delete_flag": "Y"})
        with pytest.raises(AgentRelationConflict) as draft_only:
            version.reject_collaborator_references(session, 2, "tenant", "owner", 2)
        assert draft_only.value.references == [{"agent_id": 1, "version_no": 0, "display_name": "Agent 1"}]
        session.query(relation).filter_by(parent_agent_id=1, selected_agent_id=2, version_no=0).update({
            "selected_agent_version_no": 3,
        })
        version.reject_collaborator_references(session, 2, "tenant", "owner", 2)


def test_id_only_save_fills_an_empty_pin_and_preserves_an_explicit_pin(bindings):
    transaction, _, relation = bindings
    with transaction() as session:
        session.query(relation).filter_by(selected_agent_id=3, version_no=0).update({"selected_agent_version_no": None})

    repository.update_related_agents(1, "tenant", "owner", related_agents=[{"agent_id": 2}, {"agent_id": 3}])

    with transaction() as session:
        assert {row.selected_agent_id: row.selected_agent_version_no
                for row in session.query(relation).filter_by(version_no=0)} == {2: 2, 3: 3}


def test_id_only_save_binds_a_new_child_and_rejects_an_unpublished_child(bindings):
    transaction, agent, relation = bindings
    with transaction() as session:
        session.query(relation).filter_by(selected_agent_id=3, version_no=0).delete()
        session.add(agent(agent_id=4, version_no=0, tenant_id="tenant", created_by="owner"))

    with pytest.raises(AgentRelationValidationError, match="Sub-agent 4 has no published version"):
        repository.update_related_agents(1, "tenant", "owner", related_agents=[{"agent_id": 3}, {"agent_id": 4}])
    with transaction() as session:
        assert session.query(relation).filter_by(version_no=0).one().selected_agent_id == 2

    repository.update_related_agents(1, "tenant", "owner", related_agents=[{"agent_id": 2}, {"agent_id": 3}])
    with transaction() as session:
        assert session.query(relation).filter_by(selected_agent_id=3, version_no=0).one().selected_agent_version_no == 3


def test_publication_fills_only_null_draft_pins(bindings):
    transaction, _, relation = bindings
    with transaction() as session:
        session.query(relation).filter_by(selected_agent_id=3, version_no=0).update({"selected_agent_version_no": None})
        draft = [{"selected_agent_id": 2, "selected_agent_version_no": 2},
                 {"selected_agent_id": 3, "selected_agent_version_no": None}]
        version.pin_unversioned_draft_collaborators(session, 1, "tenant", "owner", draft)
        version.require_collaborator_snapshots(session, "tenant", draft)
        assert [row["selected_agent_version_no"] for row in draft] == [2, 3]
    with transaction() as session:
        assert session.query(relation).filter_by(selected_agent_id=3, version_no=0).one().selected_agent_version_no == 3


def test_publication_cannot_pin_a_legacy_binding_without_a_published_version(bindings):
    transaction, agent, relation = bindings
    with transaction() as session:
        session.query(agent).filter_by(agent_id=3, version_no=0).update({"current_version_no": 0})
        session.query(relation).filter_by(selected_agent_id=3, version_no=0).update({"selected_agent_version_no": None})
    draft = [{"selected_agent_id": 3, "selected_agent_version_no": None}]

    with pytest.raises(ValueError, match="Sub-agent 3 has no published version"), transaction() as session:
        version.pin_unversioned_draft_collaborators(session, 1, "tenant", "owner", draft)

    with transaction() as session:
        assert session.query(relation).filter_by(selected_agent_id=3, version_no=0).one().selected_agent_version_no is None


@pytest.mark.parametrize("target", [None, 0, 7])
def test_publication_requires_a_present_positive_pin(bindings, target):
    transaction, _, _ = bindings
    with transaction() as session:
        with pytest.raises(ValueError, match="Sub-agent 2"):
            version.require_collaborator_snapshots(session, "tenant", [
                {"selected_agent_id": 2, "selected_agent_version_no": target},
            ])


@pytest.mark.skipif(not os.environ.get("NEXENT_COLLABORATOR_TEST_DATABASE"), reason="Requires isolated PostgreSQL")
@pytest.mark.parametrize("write_first", [True, False])
@pytest.mark.parametrize("parent_version", [0, 2], ids=["draft", "publication"])
def test_relationship_write_and_deletion_serialize_on_target_snapshot(bindings, monkeypatch, write_first, parent_version):
    transaction, agent, relation = bindings
    with transaction() as session:
        assert session.bind.dialect.name == "postgresql"
        session.query(agent).filter_by(agent_id=1, version_no=1).update({"delete_flag": "Y"})
        session.query(relation).filter_by(parent_agent_id=1, selected_agent_id=2, version_no=0).update({
            "selected_agent_version_no": 3,
        })
        session.add(agent(agent_id=1, version_no=2, tenant_id="tenant", created_by="owner"))

    first_locked = Event()
    second_started = Event()
    release_first = Event()
    pins = [{"selected_agent_id": 2, "selected_agent_version_no": 2}]

    def wait_before_commit():
        first_locked.set()
        assert release_first.wait(timeout=5)

    @contextmanager
    def draft_transaction():
        with transaction() as session:
            session.execute(text("SET LOCAL lock_timeout = '5s'"))
            yield session
            if write_first:
                wait_before_commit()

    monkeypatch.setattr(repository, "get_db_session", draft_transaction)

    def bind(first):
        if not first:
            second_started.set()
        if parent_version == 0:
            repository.update_related_agents(1, "tenant", "owner", related_agents=[
                {"agent_id": 2, "version_no": 2}, {"agent_id": 3, "version_no": 2},
            ])
            return
        with transaction() as session:
            session.execute(text("SET LOCAL lock_timeout = '5s'"))
            version.require_collaborator_snapshots(session, "tenant", pins)
            session.add(relation(parent_agent_id=1, selected_agent_id=2, selected_agent_version_no=2,
                                 version_no=2, tenant_id="tenant"))
            if first:
                wait_before_commit()

    def delete(first):
        with transaction() as session:
            session.execute(text("SET LOCAL lock_timeout = '5s'"))
            if not first:
                second_started.set()
            snapshots = version.lock_agent_versions(session, 2, "tenant", 2)
            version.reject_collaborator_references(session, 2, "tenant", "owner", 2)
            snapshots[0].delete_flag = "Y"
            if first:
                wait_before_commit()

    first, second = (bind, delete) if write_first else (delete, bind)
    with ThreadPoolExecutor(max_workers=2) as pool:
        primary = pool.submit(first, True)
        try:
            assert first_locked.wait(timeout=5)
            competing = pool.submit(second, False)
            assert second_started.wait(timeout=5)
            assert not competing.done()
        finally:
            release_first.set()
        primary.result(timeout=5)
        error = AgentRelationConflict if write_first else ValueError
        with pytest.raises(error):
            competing.result(timeout=5)

    with transaction() as session:
        snapshot = session.query(agent).filter_by(agent_id=2, version_no=2).one()
        assert (snapshot.delete_flag == "N") is write_first
        assert bool(session.query(relation).filter_by(
            parent_agent_id=1, version_no=parent_version, selected_agent_id=2, selected_agent_version_no=2,
        ).count()) is write_first
