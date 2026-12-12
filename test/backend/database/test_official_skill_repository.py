# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from contracts.errors.exceptions import AppException
from management.db.models import SkillInfo, SkillToolRelation
from management.db.skill import repository


PACKAGE = "search-web-tavily"
NAME = f"{PACKAGE}_1"
IDENTITY = {"name": PACKAGE, "sha256": "a" * 64}


@pytest.fixture
def db(mocker):
    session = mocker.Mock()
    mocker.patch.object(repository, "get_db_session", side_effect=lambda *_: nullcontext(session))
    mocker.patch.object(repository, "get_config_snapshot", return_value={"MAX_SKILLS_PER_TENANT": 20})
    session.query.return_value.filter.return_value.count.return_value = 3
    session.scalars.return_value = []
    return session


@pytest.mark.parametrize("claimed", [False, True])
def test_official_create_locks_canonical_package_and_flushes_relations(db, claimed):
    if claimed:
        db.scalars.return_value = [15]
    data = {"name": NAME, "source": "official", "tool_ids": [7], "created_by": "installer"}
    if claimed:
        with pytest.raises(AppException, match="already installed"):
            repository.create_skill(data, "tenant", official_package=IDENTITY, db_session=db)
        db.add.assert_not_called()
    else:
        recorded = []

        def add(row):
            if isinstance(row, SkillInfo):
                row.skill_id = 71
            recorded.append(row)

        db.add.side_effect = add
        result = repository.create_skill(data, "tenant", official_package=IDENTITY, db_session=db)
        skill, relation = recorded
        assert skill.official_package == IDENTITY
        assert (relation.skill_id, relation.tool_id, relation.created_by) == (71, 7, "installer")
        assert db.flush.call_count == 2
        assert result["official_package_name"] == PACKAGE
        assert result["tool_ids"] == [7]
        assert "official_package" not in result
    sql, bindings = db.execute.call_args.args
    assert "pg_advisory_xact_lock" in str(sql)
    assert json.loads(bindings["key"]) == ["official-skill-package", "tenant", PACKAGE]


@pytest.mark.parametrize("scenario", ["same_tool", "new_tool", "different_package", "in_use", "manual_edit"])
def test_official_refresh_preserves_identity_and_live_dependencies(db, scenario):
    skill = SkillInfo(skill_id=71, skill_name=NAME, tenant_id="tenant", official_package=IDENTITY)
    replacements = [7] if scenario == "same_tool" else [8]
    fresh_package = "search-web-exa" if scenario == "different_package" else PACKAGE
    next_identity = {"name": fresh_package, "sha256": "b" * 64}
    db.query.return_value.filter.return_value.first.return_value = skill
    db.query.return_value.filter.return_value.all.return_value = [SimpleNamespace(tool_id=7)]
    db.scalar.side_effect = [skill, 71 if scenario == "in_use" else None]
    if scenario == "manual_edit":
        with pytest.raises(AppException, match="Copy the official Skill"):
            repository.update_skill_by_id(71, {"description": "manual edit"}, "tenant")
        db.execute.assert_not_called()
        return
    errors = {"different_package": "installation identity changed", "in_use": "Agent version still uses"}
    data = {"tool_ids": replacements, "content": "new guide"}
    if scenario in errors:
        with pytest.raises(AppException, match=errors[scenario]):
            repository.update_skill(NAME, data, "tenant", official_package=next_identity, db_session=db)
        db.execute.assert_not_called()
    else:
        result = repository.update_skill(NAME, data, "tenant", "editor", official_package=next_identity, db_session=db)
        assert result["tool_ids"] == replacements
        statement, = db.execute.call_args.args
        assert statement.compile(dialect=postgresql.dialect()).params["official_package"] == next_identity
        relation, = db.add.call_args.args
        assert isinstance(relation, SkillToolRelation) and relation.tool_id == replacements[0]
        assert relation.updated_by == "editor"
        db.flush.assert_called_once()


@pytest.mark.parametrize("available_only", [True, False])
def test_official_local_lookup_is_tenant_scoped_and_bounded(db, available_only):
    db.scalars.return_value = [7, 9]
    assert repository.find_available_local_tool_ids(
        "tavily_search", "tenant", db_session=db if available_only else None,
        lock=available_only, available_only=available_only,
    ) == [7, 9]
    statement = db.scalars.call_args.args[0].compile(dialect=postgresql.dialect())
    assert {"tenant", "tavily_search", "local", "N", 2} <= set(statement.params.values())
    assert ("FOR SHARE" in str(statement)) is available_only
    assert ("is_available IS true" in str(statement)) is available_only


def test_official_catalog_uses_canonical_package_and_resolves_an_alias(db):
    db.scalar.return_value = NAME
    assert repository.find_official_install("tenant", PACKAGE) == NAME
    statement = db.scalar.call_args.args[0].compile(dialect=postgresql.dialect())
    assert {"tenant", PACKAGE, "name", 1} <= set(statement.params.values())
    db.execute.return_value = [(71, PACKAGE)]
    assert repository.get_official_package_names("tenant", [71, 72]) == {71: PACKAGE}
    statement = db.execute.call_args.args[0].compile(dialect=postgresql.dialect())
    assert "tenant" in statement.params.values()
    assert [71, 72] in statement.params.values()
