# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Catalog snapshot content and save failure boundaries."""

import json
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from contracts.errors.exceptions import ForbiddenError, SkillException
from management.services.skill import versions as sv
from test.common.skill_grants import SkillGrants


def test_catalog_excludes_credentials_and_retains_attachments(mocker):
    session = mocker.Mock()
    session.scalar.return_value = None
    session.scalars.return_value = []
    writer = mocker.patch.object(sv, "new_version")
    files = {"SKILL.md": b"---\nname: freight\ndescription: Fee\n---\nFee",
             "scripts/f.py": b"return 5", "references/note": b"note", ".env": b"private",
             "config/config.yaml": b"token", "auth.key": b"private"}
    skill = dict(skill_id=8, tenant_id="t", name="freight")
    result = sv.record_catalog(session, skill, files, "user")
    assert set(writer.call_args.args[4]) == {"SKILL.md", "scripts/f.py", "references/note"}
    assert result.catalog and writer.call_args.args[1]["agent_id"] is None
    assert writer.call_args.args[3]["verified"] == {}


def test_stale_editor_cannot_change_directory(mocker):
    mocker.patch.object(sv, "repository_unit_of_work", return_value=nullcontext(mocker.Mock()))
    mocker.patch.object(sv, "lock_catalog", return_value=SimpleNamespace(id=18))
    mocker.patch.object(sv, "latest_release", return_value=SimpleNamespace(id=19))
    operation = mocker.Mock()
    with pytest.raises(SkillException, match="Skill changed"):
        sv.save_catalog(None, "t", "u", operation, existing={"skill_id": 7}, patch={"expected_catalog_id": 18})
    operation.assert_not_called()


def test_package_error_restores_original_files(tmp_path, mocker):
    mocker.patch.object(sv, "repository_unit_of_work", return_value=nullcontext(mocker.Mock()))
    mocker.patch.object(sv, "lock_catalog", return_value=None)
    mocker.patch.object(sv, "latest_release", return_value=None)
    skill = {"name": "s", "skill_id": 7}
    mocker.patch.object(sv, "get_skill_by_id", return_value=skill)
    mocker.patch.object(sv, "record_catalog", side_effect=ValueError("invalid package"))
    service = mocker.Mock()
    service.skill_manager.resolve_skill_dir.return_value = str(tmp_path)
    (tmp_path / "SKILL.md").write_bytes(b"old")

    def operation():
        (tmp_path / "SKILL.md").write_bytes(b"new")
        (tmp_path / "added").write_bytes(b"extra")
        return skill

    with pytest.raises(ValueError, match="invalid package"):
        sv.save_catalog(service, "t", "u", operation, existing=skill)
    assert (tmp_path / "SKILL.md").read_bytes() == b"old"
    assert not (tmp_path / "added").exists()


def test_history_hides_inaccessible_versions(mocker):
    mocker.patch.object(sv, "get_skill_by_id", return_value=dict(tenant_id="t"))
    mocker.patch.object(sv, "_can_edit_skill", return_value=False)
    with pytest.raises(ForbiddenError):
        sv.history("t", "reader", 17, 22)
    mocker.patch.object(sv, "checked_version", return_value=SimpleNamespace(shared=False))
    with pytest.raises(ForbiddenError):
        sv.editable_version(mocker.Mock(), "t", 17, 22)


def test_skill_history_requires_session_at_gateway():
    snapshot = Path(__file__).resolve().parents[3] / "backend/gateway/exposure/registry.json"
    rows = json.loads(snapshot.read_text(encoding="utf-8"))["routes"]
    entries = [row for row in rows if row["path"] == "/api/skills/{skill_id:int}/versions"]
    assert [(r["method"], r["target"], r["credential_kinds"]) for r in entries] == [
        ("GET", "management", ["session"])
    ]


def test_history_marks_database_time_as_utc(mocker):
    mocker.patch.object(sv, "get_skill_by_id", return_value=dict(tenant_id="t"))
    mocker.patch.object(sv, "_can_edit_skill", return_value=True)
    session = mocker.Mock()
    mocker.patch.object(sv, "get_db_session", return_value=nullcontext(session))
    session.scalars.return_value.all.return_value = [
        SimpleNamespace(id=8, version_no=3, parent_id=None, catalog=True, agent_id=None,
                        candidate_id=None, manifest={"files": {}}, create_time=datetime(2026, 12, 22, 20, 1))
    ]
    assert sv.history("t", "editor", 17)[0]["created"] == "2026-12-22T20:01:00+00:00"


def test_latest_snapshot_requires_skill_visibility(mocker):
    skill = dict(tenant_id="t", skill_id=17, created_by="owner", content="old")
    SkillGrants(mocker)
    mocker.patch("management.services.skill.permission.get_user_role_by_tenant", return_value="USER")
    mocker.patch.object(sv, "get_db_session", return_value=nullcontext(mocker.Mock()))
    package = mocker.patch.object(sv, "latest_package", return_value=dict(
        number=6, description="current", content="new", files=[]))
    with pytest.raises(ForbiddenError):
        sv.include_latest(skill, "t", "outsider")
    package.assert_not_called()
    sv.include_latest(skill, "t", "owner")
    assert skill["content"] == "new" and skill["description"] == "current"
    assert skill["latest_release"]["number"] == 6


def test_editor_does_not_reversion_evolved_body_separator(mocker, tmp_path):
    mocker.patch.object(sv, "repository_unit_of_work", return_value=nullcontext(mocker.Mock()))
    mocker.patch.object(sv, "lock_catalog", return_value=None)
    version = SimpleNamespace(id=8, version_no=6, manifest={})
    mocker.patch.object(sv, "latest_release", return_value=version)
    mocker.patch.object(sv, "compatible", return_value=None)
    skill = {"name": "freight", "skill_id": 7}
    mocker.patch.object(sv, "get_skill_by_id", return_value=skill)
    writer = mocker.patch.object(sv, "record_catalog", return_value=version)
    service = mocker.Mock()
    service.skill_manager.resolve_skill_dir.return_value = str(tmp_path)
    file = tmp_path / "SKILL.md"
    header = b"---\nname: freight\ndescription: Fee\n---\n"
    file.write_bytes(header + b"old")
    mocker.patch.object(sv, "unpack", return_value={"SKILL.md": header + b"new"})

    def operation():
        file.write_bytes(header + b"\nnew")
        return skill.copy()

    sv.save_catalog(service, "t", "u", operation, existing=skill)
    assert writer.call_args.args[2]["SKILL.md"] == file.read_bytes() == header + b"new"
