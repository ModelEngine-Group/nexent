# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise resource publication and adoption with real SQLAlchemy queries and an isolated database."""

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from contracts.errors.exceptions import AppException
from infrastructure.rdb.orm import as_dict
from infrastructure.rdb.resource_versions import ResourceEvent, ResourceVersion, checked_version, unpack
from management.services.agent import resource_versions as rv


pytestmark = [pytest.mark.case_id("AGENT-EVOLUTION-D3-008"), pytest.mark.stage("D3")]


def _schema(session, model):
    # SQLite storage for the mapped rows, using JSON for PostgreSQL JSONB columns.
    cols = []
    for c in model.__table__.columns:
        kind = "INTEGER" if c.name == "id" else "TEXT"
        if c.name in {"enabled", "shared", "disabled", "agent_id", "binding_id", "tool_id", "resource_id",
                      "skill_id", "version_no", "parent_id", "skill_version_id", "tool_config_version_id",
                      "skill_instance_id", "tool_instance_id", "uses_shared_tool_config", "is_skill_dependency_only"}:
            kind = "INTEGER"
        if c.name in {"create_time", "update_time"}:
            kind = "TIMESTAMP DEFAULT CURRENT_TIMESTAMP"
        cols.append(c.name + " " + kind + (" PRIMARY KEY" if c.name == "id" else ""))
    session.connection().exec_driver_sql("CREATE TABLE nexent." + model.__tablename__ + "(" + ",".join(cols) + ")")


def test_resource_versions(monkeypatch):
    engine = create_engine("sqlite://")
    base = {"SKILL.md": b"---\nname: shipping\ndescription: Fee\n---\nFixed fee", "config/config.yaml": b"secret"}
    skill = dict(name="shipping", skill_id=9, created_by="owner")
    tool = dict(name="search", tool_id=7, description="Find records", source="local")
    monkeypatch.setattr(rv, "definition", lambda kind, *_: skill if kind == "skill" else tool)
    monkeypatch.setattr(rv, "capture_skill_files", lambda *_: base)
    monkeypatch.setattr(rv, "_can_edit_skill", lambda *_: True)
    monkeypatch.setattr(rv, "search_agent_info_by_agent_id", lambda *_: dict(tenant_id="t", created_by="owner"))
    monkeypatch.setattr(rv, "get_user_role_by_tenant", lambda **_: "ADMIN")
    with Session(engine) as db:
        db.connection().exec_driver_sql("ATTACH ':memory:' AS nexent")
        for model in [ResourceVersion, ResourceEvent, rv.SkillInstance, rv.ToolInstance]:
            _schema(db, model)
        for model, rid in [(rv.ToolInfo, "tool"), (rv.SkillInfo, "skill")]:
            db.connection().exec_driver_sql(f"CREATE TABLE nexent.{model.__tablename__} ({rid}_id INTEGER)")
            db.connection().exec_driver_sql(f"INSERT INTO nexent.{model.__tablename__} VALUES ({7 if rid == 'tool' else 9})")

        def initial(agent):
            common = dict(tenant_id="t", agent_id=agent, version_no=0, enabled=True)
            s = rv.SkillInstance(skill_instance_id=agent, skill_id=9, **common)
            t = rv.ToolInstance(tool_instance_id=agent, tool_id=7, params=dict(top_k=agent, api_key="secret"), **common)
            db.add_all([s, t])
            db.flush()
            rv.publish_bindings(db, [as_dict(t)], [as_dict(s)], "owner")
            db.flush()
            return s, t

        a, at = initial(1)
        b, bt = initial(2)
        old = b.skill_version_id
        first_tool = db.get(ResourceVersion, at.tool_config_version_id)
        assert "presets" not in first_tool.manifest and "secret" not in str(first_tool.manifest)
        assert first_tool.shared
        db.add(rv.ToolInstance(**dict(as_dict(at), version_no=1, create_time=None, update_time=None)))
        at.params = dict(top_k=8, threshold=0.5, api_key="secret")
        assert not rv.publish_bindings(db, [as_dict(at)], [], "owner", candidate=9, edits={("tool", 1): True})
        assert at.tool_config_version_id == first_tool.id
        assert db.get(rv.ToolInstance, (1, 1)).params["top_k"] == 1
        assert at.params["top_k"] == 8
        assert set(unpack(db.get(ResourceVersion, old))) == {"SKILL.md"}
        db.add(rv.SkillInstance(**dict(as_dict(b), version_no=1, create_time=None, update_time=None)))
        edit = dict(files={"SKILL.md": base["SKILL.md"].replace(b"Fixed fee", b"Free shipping")}, validated=[])
        rv.publish_bindings(db, [], [as_dict(a)], "owner", candidate=11, edits={("skill", 1): edit})
        db.flush()
        target = db.get(ResourceVersion, a.skill_version_id)

        def request(binding, action, version, token="", adopt=()):
            kind = "skill" if isinstance(binding, rv.SkillInstance) else "tool"
            ctx = (db, binding.agent_id, "t", "owner", kind, binding, 1)
            args = ("ADMIN", set())
            summary = rv._review(*ctx, None, *args)
            p = SimpleNamespace(action=action, version_id=version, revision=summary["revision"], token=token, adopt=adopt)
            result = rv._review(*ctx, p, *args)
            db.flush()
            return result

        assert target.shared
        private = db.get(ResourceVersion, target.parent_id)
        private.shared = False
        with pytest.raises(AppException):
            request(b, "preview", private.id)
        with pytest.raises(AppException):
            request(a, "share", private.id)
        assert not private.shared
        preview = request(b, "preview", target.id)
        assert preview["before"]["body"] == "Fixed fee" and preview["after"]["body"] == "Free shipping"
        assert b.skill_version_id == old
        request(b, "apply", target.id, preview["token"])
        assert b.skill_version_id == target.id
        assert db.get(rv.SkillInstance, (2, 1)).skill_version_id == old
        with pytest.raises(AppException):
            request(b, "apply", target.id, preview["token"])
        target.shared = False
        with pytest.raises(AppException) as denied:
            rv.publish_bindings(db, [], [as_dict(b)], "owner")
        assert denied.value.details["reason"] == "resource_version_unavailable"
        request(b, "apply", old, request(b, "preview", old)["token"])
        assert b.skill_version_id == old and bt.params == dict(top_k=2, api_key="secret")
        assert a.skill_version_id == target.id

        at.description_override = "Find current and archived records"
        rv.publish_bindings(db, [as_dict(at)], [], "owner", candidate=12, edits={("tool", 1): True})
        db.flush()
        shared = at.tool_config_version_id
        assert shared != first_tool.id and db.get(ResourceVersion, shared).shared
        with monkeypatch.context() as denied_source:
            denied_source.setattr(rv, "_can_read_source", lambda *_: False)
            with pytest.raises(AppException):
                request(bt, "preview", shared)
        assert bt.tool_config_version_id != shared
        diff = request(bt, "preview", shared)
        assert diff["after"]["description"] == at.description_override
        assert "top_k" not in str(diff) and "secret" not in str(diff)
        request(bt, "apply", shared, diff["token"])
        assert bt.params == dict(top_k=2, api_key="secret")
        with monkeypatch.context() as revoked:
            revoked.setattr(rv, "_can_read_source", lambda *_: False)
            with pytest.raises(AppException) as error:
                rv.publish_bindings(db, [as_dict(bt)], [], "owner")
            assert error.value.details["reason"] == "resource_version_unavailable"
        # A legacy snapshot may contain both a conflicting preset and one absent locally.
        first_tool.manifest = dict(first_tool.manifest, presets={"top_k": 1, "threshold": 0.6})
        first_tool.digest = rv.fingerprint(first_tool.manifest)
        db.flush()
        legacy = request(bt, "preview", first_tool.id)
        assert "presets" not in legacy["after"] and not legacy["overrides"]
        request(bt, "apply", first_tool.id, legacy["token"], adopt=["top_k"])
        assert bt.params == dict(top_k=2, api_key="secret")
        assert not rv.publish_bindings(db, [as_dict(bt)], [], "owner", edits={("tool", 2): True})
        assert bt.tool_config_version_id == first_tool.id
        tool["inputs"] = {"query": {"type": "string"}}
        assert request(bt, "preview", shared)["issue"] == "resource_interface_changed"
        with pytest.raises(AppException):
            rv.validate_restore(db, [as_dict(bt)], [])
        tool.pop("inputs")
        with pytest.raises(ValueError):
            checked_version(db, "foreign", "skill", 9, target.id)
        # One history for catalog edits and evolution. Editing an earlier release preserves its lineage.
        from infrastructure.rdb.resource_versions import latest_skill_id
        from management.services.skill.versions import record_catalog

        original = dict(base)
        manual = dict(base, **{"SKILL.md": base["SKILL.md"].replace(b"Fixed fee", b"Manual")})
        skill["tenant_id"] = "t"
        v = record_catalog(db, skill, manual, "owner", parent=target)
        assert v.version_no == target.version_no + 1 and v.parent_id == target.id
        assert v.agent_id is None and "config/config.yaml" not in unpack(v)
        assert record_catalog(db, skill, manual, "owner", parent=v).id == v.id
        assert latest_skill_id(db, "t", 9) == v.id
        restored = record_catalog(db, skill, original, "owner", parent=target)
        assert restored.parent_id == target.id and restored.version_no == v.version_no + 1
        assert db.get(rv.SkillInstance, (2, 1)).skill_version_id == old
        assert a.skill_version_id == target.id and b.skill_version_id == old
        assert unpack(v)["SKILL.md"].endswith(b"Manual")
        from management.services.skill.versions import latest_package

        newer = rv.new_version(db, dict(as_dict(a), skill_version_id=restored.id), "skill",
                               rv.skill_manifest(skill, edit["files"]), edit["files"], "owner", 13)
        db.flush()
        assert latest_package(db, "t", 9)["content"] == "Free shipping"
        assert latest_skill_id(db, "t", 9) == newer.id
        assert record_catalog(db, skill, edit["files"], "owner").id == newer.id
        assert a.skill_version_id == target.id and b.skill_version_id == old
        newer.disabled = True
        db.flush()
        assert latest_package(db, "t", 9)["id"] == restored.id
        assert latest_skill_id(db, "t", 9) == restored.id

        # A versioned skill with no accessible release must not fall back to stale files.
        from contracts.errors.exceptions import ForbiddenError
        hidden = db.query(ResourceVersion).filter_by(tenant_id="t", kind="skill", resource_id=9,
                                                     shared=True, disabled=False).all()
        for row in hidden:
            row.disabled = True
        db.flush()
        with pytest.raises(ValueError, match="resource_version_unavailable"):
            latest_skill_id(db, "t", 9)
        with pytest.raises(ForbiddenError):
            latest_package(db, "t", 9)
        assert latest_skill_id(db, "t", 999) is None
        for row in hidden:
            row.disabled = False
        db.flush()
        request(a, "disable", target.id)
        with pytest.raises(ValueError):
            checked_version(db, "t", "skill", 9, target.id)
        changed = dict(target.manifest, files={**target.manifest["files"], "scripts/f.py": "new"})
        assert rv.compatible("skill", changed, target.manifest) == "script_verification_required"
        assert not rv.compatible("skill", dict(changed, verified={"scripts/f.py": "new"}), target.manifest)
        target.files = {"SKILL.md": "ZQ=="}
        with pytest.raises(ValueError, match="skill_package_changed"):
            unpack(target)
        assert len(db.scalars(select(ResourceEvent)).all()) >= 8
    engine.dispose()
