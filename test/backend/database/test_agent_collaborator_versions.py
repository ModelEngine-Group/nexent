# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event
from uuid import uuid4

import pytest
from sqlalchemy import Column, Integer, MetaData, String, Table, create_engine, text
from sqlalchemy.orm import Session, registry

from contracts.errors.exceptions import AgentRelationConflict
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

    for module in (repository, version):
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


def test_historical_published_reference_blocks_deletion_and_limits_details(bindings):
    transaction, agent, _ = bindings
    with transaction() as session:
        with pytest.raises(AgentRelationConflict) as owner:
            version.reject_published_collaborator_references(session, 2, "tenant", "owner", 2)
        assert owner.value.references == [{"agent_id": 1, "version_no": 1, "display_name": "Agent 1"}]
        with pytest.raises(AgentRelationConflict) as another_user:
            version.reject_published_collaborator_references(session, 2, "tenant", "another", 2)
        assert another_user.value.references == []
        version.reject_published_collaborator_references(session, 2, "other-tenant", "owner", 2)
        session.query(agent).filter_by(agent_id=1, version_no=1).update({"delete_flag": "Y"})
        version.reject_published_collaborator_references(session, 2, "tenant", "owner", 2)


@pytest.mark.parametrize("target", [None, 0, 7])
def test_publication_requires_a_present_positive_pin(bindings, target):
    transaction, _, _ = bindings
    with transaction() as session:
        with pytest.raises(ValueError, match="Sub-agent 2"):
            version.require_collaborator_snapshots(session, "tenant", [
                {"selected_agent_id": 2, "selected_agent_version_no": target},
            ])


@pytest.mark.skipif(not os.environ.get("NEXENT_COLLABORATOR_TEST_DATABASE"), reason="Requires isolated PostgreSQL")
@pytest.mark.parametrize("publication_first", [True, False])
def test_publication_and_deletion_serialize_on_target_snapshot(bindings, publication_first):
    transaction, agent, relation = bindings
    with transaction() as session:
        assert session.bind.dialect.name == "postgresql"
        session.query(agent).filter_by(agent_id=1, version_no=1).update({"delete_flag": "Y"})
        session.add(agent(agent_id=1, version_no=2, tenant_id="tenant", created_by="owner"))

    first_locked = Event()
    second_started = Event()
    release_first = Event()
    pins = [{"selected_agent_id": 2, "selected_agent_version_no": 2}]

    def publish(first):
        with transaction() as session:
            session.execute(text("SET LOCAL lock_timeout = '5s'"))
            if not first:
                second_started.set()
            version.require_collaborator_snapshots(session, "tenant", pins)
            session.add(relation(parent_agent_id=1, selected_agent_id=2, selected_agent_version_no=2,
                                 version_no=2, tenant_id="tenant"))
            if first:
                first_locked.set()
                assert release_first.wait(timeout=5)

    def delete(first):
        with transaction() as session:
            session.execute(text("SET LOCAL lock_timeout = '5s'"))
            if not first:
                second_started.set()
            snapshots = version.lock_agent_versions(session, 2, "tenant", 2)
            version.reject_published_collaborator_references(session, 2, "tenant", "owner", 2)
            snapshots[0].delete_flag = "Y"
            if first:
                first_locked.set()
                assert release_first.wait(timeout=5)

    first, second = (publish, delete) if publication_first else (delete, publish)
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
        error = AgentRelationConflict if publication_first else ValueError
        with pytest.raises(error):
            competing.result(timeout=5)

    with transaction() as session:
        snapshot = session.query(agent).filter_by(agent_id=2, version_no=2).one()
        assert (snapshot.delete_flag == "N") is publication_first
        assert bool(session.query(relation).filter_by(parent_agent_id=1, version_no=2).count()) is publication_first
