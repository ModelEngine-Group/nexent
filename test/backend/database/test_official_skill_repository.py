# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from contracts.errors.exceptions import AppException
from management.db.models import SkillInfo, SkillToolRelation
from management.db.skill import repository


PACKAGE = "search-web-tavily"
NAME = PACKAGE


@pytest.fixture
def db(mocker):
    session = mocker.Mock()
    mocker.patch.object(repository, "get_db_session", side_effect=lambda *_: nullcontext(session))
    mocker.patch.object(repository, "get_config_snapshot", return_value={"MAX_SKILLS_PER_TENANT": 20})
    session.query.return_value.filter.return_value.count.return_value = 3
    session.scalars.return_value = []
    return session


def test_official_create_flushes_relations(db):
    data = {"name": NAME, "source": "official", "tool_ids": [7], "created_by": "installer"}
    recorded = []

    def add(row):
        if isinstance(row, SkillInfo):
            row.skill_id = 71
        recorded.append(row)

    db.add.side_effect = add
    result = repository.create_skill(data, "tenant", from_bundle=True, db_session=db)
    skill, relation = recorded
    assert skill.source == "official"
    assert (relation.skill_id, relation.tool_id, relation.created_by) == (71, 7, "installer")
    assert db.flush.call_count == 2
    assert result["config_source"] == "tool"
    assert result["tool_ids"] == [7]


@pytest.mark.parametrize("scenario", ["same_tool", "new_tool", "custom", "in_use", "manual_edit"])
def test_official_refresh_preserves_identity_and_live_dependencies(db, scenario):
    skill = SkillInfo(skill_id=71, skill_name=NAME, tenant_id="tenant",
                      source="custom" if scenario == "custom" else "official")
    replacements = [7] if scenario == "same_tool" else [8]
    db.query.return_value.filter.return_value.first.return_value = skill
    db.query.return_value.filter.return_value.all.return_value = [SimpleNamespace(tool_id=7)]
    db.scalar.side_effect = [skill, 71 if scenario == "in_use" else None]
    if scenario == "manual_edit":
        with pytest.raises(AppException, match="Copy the official Skill"):
            repository.update_skill_by_id(71, {"description": "manual edit"}, "tenant")
        db.execute.assert_not_called()
        return
    errors = {"custom": "Cannot replace a custom Skill", "in_use": "Agent version still uses"}
    data = {"tool_ids": replacements, "content": "new guide"}
    if scenario in errors:
        with pytest.raises(AppException, match=errors[scenario]):
            repository.update_skill(NAME, data, "tenant", from_bundle=True, db_session=db)
        db.execute.assert_not_called()
    else:
        result = repository.update_skill(NAME, data, "tenant", "editor", from_bundle=True, db_session=db)
        assert result["tool_ids"] == replacements
        assert result["config_source"] == "tool"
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


def test_custom_skill_cannot_claim_official_source(db):
    with pytest.raises(AppException, match="official Skill installation"):
        repository.create_skill({"name": NAME, "source": "official"}, "tenant")
    db.add.assert_not_called()
    db.query.return_value.filter.return_value.first.return_value = SkillInfo(
        skill_id=71, skill_name="copy", source="custom",
    )
    with pytest.raises(AppException, match="official Skill installation"):
        repository.update_skill_by_id(71, {"source": "official", "name": NAME}, "tenant")
    db.execute.assert_not_called()


@pytest.mark.parametrize("provider", ["idata", "dify", "datamate"])
def test_legacy_knowledge_form_uses_only_verified_local_tool(db, provider):
    skill = {"name": f"search-{provider}_1", "source": "official", "tool_ids": [7]}
    custom = {**skill, "source": "custom"}
    db.execute.return_value.all.return_value = [(7, f"{provider}_search")]
    repository._add_knowledge_tool_names(db, "tenant", [skill, custom])
    assert skill["tool_name"] == f"{provider}_search"
    assert "config_source" not in skill and "tool_name" not in custom
    statement = db.execute.call_args.args[0].compile(dialect=postgresql.dialect())
    assert "tenant" in statement.params.values() and "local" in statement.params.values()
