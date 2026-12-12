# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from contextlib import nullcontext
from types import SimpleNamespace
from zipfile import ZipFile, ZipInfo

import pytest
from sqlalchemy.exc import SQLAlchemyError

from contracts.errors.exceptions import ResourceBindingError
from management.services.skill import provenance
from nexent.skills.skill_loader import SkillLoader


PACKAGE = "search-web-tavily"
MANIFEST = b"---\nname: search-web-tavily\ndescription: Example\nallowed-tools: [tavily_search]\n---\nGuide.\n"


@pytest.mark.parametrize("separator", ["/", "\\"])
def test_legacy_evidence_rewrites_only_the_alias_name(tmp_path, separator):
    from management.services.skill.provenance import build_expected_skill_files

    archive = tmp_path / f"{PACKAGE}.zip"
    with ZipFile(archive, "w") as bundle:
        for path, contents in ((f"{PACKAGE}/SKILL.md", MANIFEST), (f"{PACKAGE}/references/config.md", b"fixture")):
            member = ZipInfo(path)
            member.filename = path.replace("/", separator)
            bundle.writestr(member, contents)
    canonical, tool = build_expected_skill_files(tmp_path, PACKAGE, PACKAGE)
    alias, alias_tool = build_expected_skill_files(tmp_path, PACKAGE, f"{PACKAGE}_10")
    assert canonical == {"SKILL.md": MANIFEST, "references/config.md": b"fixture"}
    assert alias == {
        **canonical, "SKILL.md": MANIFEST.replace(b"name: search-web-tavily", b'name: "search-web-tavily_10"'),
    }
    assert tool == alias_tool == "tavily_search"


@pytest.mark.parametrize("member", [
    "README.md", f"{PACKAGE}/../escape", f"{PACKAGE}/skill.md",
    f"{PACKAGE}\\..\\escape", f"{PACKAGE}\\SKILL.md",
])
def test_archive_evidence_rejects_unrelated_or_ambiguous_members(tmp_path, member):
    from contracts.errors.exceptions import ResourceBindingError
    from management.services.skill.provenance import build_expected_skill_files

    with ZipFile(tmp_path / f"{PACKAGE}.zip", "w") as bundle:
        bundle.writestr(f"{PACKAGE}/SKILL.md", MANIFEST)
        entry = ZipInfo(member)
        entry.filename = member
        bundle.writestr(entry, b"unexpected")
    with pytest.raises(ResourceBindingError, match="invalid_official_archive"):
        build_expected_skill_files(tmp_path, PACKAGE, PACKAGE)


@pytest.fixture
def installation(tmp_path, mocker):
    expected_files = {"SKILL.md": MANIFEST, "references/config.md": b"fixture"}
    with ZipFile(tmp_path / f"{PACKAGE}.zip", "w") as bundle:
        bundle.writestr(f"{PACKAGE}/", "")
        bundle.writestr(f"{PACKAGE}/references/", "")
        for name, content in expected_files.items():
            bundle.writestr(f"{PACKAGE}/{name}", content)
    parsed = SkillLoader.parse(MANIFEST.decode())
    skill = SimpleNamespace(
        skill_id=71, skill_name=PACKAGE, skill_content=parsed["content"], skill_description=parsed["description"],
        skill_tags=[], source="official", official_package=None,
    )
    session = mocker.Mock()
    session.execute.return_value = [(71, PACKAGE), (72, f"{PACKAGE}_invalid")]
    session.scalar.side_effect = [skill, None]
    session.scalars.return_value = []
    mocker.patch.object(provenance, "get_db_session", side_effect=lambda: nullcontext(session))
    mocker.patch.object(provenance, "capture_skill_files", return_value=expected_files.copy())
    mocker.patch.object(provenance, "require_skill_allowed")
    mocker.patch.object(provenance, "require_tool_allowed")
    mocker.patch.object(provenance.repository, "find_available_local_tool_ids", return_value=[7])
    mocker.patch.object(provenance.repository, "official_install_ids", return_value=[])
    mocker.patch.object(provenance.repository, "lock_official_package")
    mocker.patch.object(provenance.repository, "_replace_skill_tool_relations")
    return session, skill, expected_files


def repair(directory, *, apply=False, package=PACKAGE):
    return provenance.run_provenance_repair(
        "tenant", skill_id=71, package=package, archive_dir=directory, apply=apply,
        actor="auditor" if apply else None,
    )


@pytest.mark.parametrize("apply,relations", [(False, []), (True, []), (True, [7])])
def test_provenance_requires_exact_installed_files_and_reviews_relation_repair(tmp_path, installation, apply, relations):
    session, skill, expected_files = installation
    session.scalars.return_value = relations
    digest = provenance.skill_bundle_digest(expected_files)
    result = repair(tmp_path, apply=apply)
    assert result == {
        "tenant_id": "tenant", "mode": "repair_provenance", "dry_run": not apply,
        "rows": [{"skill_id": 71, "package": PACKAGE, "sha256": digest, "tool_id": 7,
                  "repair_relation": not relations, "status": "verified" if apply else "would_verify"}],
    }
    assert skill.official_package == ({"name": PACKAGE, "sha256": digest} if apply else None)
    if apply:
        provenance.repository.lock_official_package.assert_called_once_with(session, "tenant", PACKAGE)
        assert skill.updated_by == "auditor"
    else:
        provenance.repository.lock_official_package.assert_not_called()
    if apply and not relations:
        provenance.repository._replace_skill_tool_relations.assert_called_once_with(session, 71, [7], updated_by="auditor")
    else:
        provenance.repository._replace_skill_tool_relations.assert_not_called()
    provenance.repository.find_available_local_tool_ids.assert_called_once_with(
        "tavily_search", "tenant", db_session=session, lock=apply,
    )


def test_repair_email_provenance_keeps_both_local_operations(tmp_path, installation):
    session, skill, _ = installation
    skill.skill_name = "email-utils"
    guide = MANIFEST.replace(PACKAGE.encode(), b"email-utils").replace(b"tavily_search", b"get_email, send_email")
    with ZipFile(tmp_path / "email-utils.zip", "w") as bundle:
        bundle.writestr("email-utils/SKILL.md", guide)
    session.execute.return_value = [(71, "email-utils")]
    provenance.capture_skill_files.return_value = {"SKILL.md": guide}
    provenance.repository.find_available_local_tool_ids.side_effect = [[7], [8]]
    row, = repair(tmp_path, apply=True, package="email-utils")["rows"]
    assert row["status"] == "verified"
    assert row["tool_ids"] == [7, 8]
    assert [call.args[0] for call in provenance.repository.find_available_local_tool_ids.call_args_list] == [
        "get_email", "send_email",
    ]
    assert all(call.kwargs["available_only"] is False
               for call in provenance.repository.find_available_local_tool_ids.call_args_list)
    provenance.repository._replace_skill_tool_relations.assert_called_once_with(session, 71, [7, 8], updated_by="auditor")


@pytest.mark.parametrize("state,reason", [
    ("private", "legacy_skill_not_official"),
    ("read_failure", "installed_skill_files_unavailable"),
    ("different_file", "installed_skill_content_mismatch"),
    ("different_guide", "stored_skill_guide_mismatch"),
    ("different_digest", "official_installation_identity_mismatch"),
    ("no_tool", "missing_local_tool"),
    ("duplicate_tool", "ambiguous_local_tool"),
    ("duplicate_relation", "duplicate_skill_relation"),
    ("published", "existing_agent_version_requires_relation_review"),
    ("claimed", "official_package_already_claimed"),
    ("no_candidate", "official_skill_not_found"),
    ("removed", "official_skill_not_found"),
    ("db_failure", "database_error"),
])
def test_provenance_repair_reports_blocked_rows_without_writing(tmp_path, installation, state, reason):
    session, skill, expected = installation
    if state == "private":
        skill.source = "custom"
    elif state == "read_failure":
        provenance.capture_skill_files.side_effect = OSError
    elif state == "different_file":
        provenance.capture_skill_files.return_value = {**expected, "references/config.md": b"edited"}
    elif state == "different_guide":
        skill.skill_description = "edited"
    elif state == "different_digest":
        skill.official_package = {"name": PACKAGE, "sha256": "b" * 64}
    elif state in {"no_tool", "duplicate_tool"}:
        provenance.repository.find_available_local_tool_ids.return_value = [] if state == "no_tool" else [7, 8]
    elif state == "duplicate_relation":
        session.scalars.return_value = [7, 7]
    elif state == "published":
        session.scalar.side_effect = [skill, 71]
    elif state == "claimed":
        provenance.repository.official_install_ids.return_value = [71, 99]
    elif state == "no_candidate":
        session.execute.return_value = []
    elif state == "removed":
        session.scalar.side_effect = [None]
    else:
        session.scalar.side_effect = SQLAlchemyError("private database details")
    row, = repair(tmp_path, apply=True)["rows"]
    assert row.pop("package", PACKAGE) == PACKAGE
    assert row == {"skill_id": 71, "status": "blocked", "reason": reason}
    assert not hasattr(skill, "updated_by")
    provenance.repository._replace_skill_tool_relations.assert_not_called()


def test_provenance_repair_is_idempotent(tmp_path, installation):
    session, skill, expected = installation
    skill.official_package = {"name": PACKAGE, "sha256": provenance.skill_bundle_digest(expected)}
    session.scalars.return_value = [7]
    row, = repair(tmp_path, apply=True)["rows"]
    assert row["status"] == "already_verified"
    assert not hasattr(skill, "updated_by")
    provenance.repository._replace_skill_tool_relations.assert_not_called()


@pytest.mark.parametrize("tenant,options", [
    ("", {}), ("tenant", {"package": "unknown"}), ("tenant", {"apply": True}),
])
def test_provenance_repair_requires_system_scope_and_review(tenant, options):
    with pytest.raises(ValueError, match="tenant|reviewed"):
        provenance.run_provenance_repair(tenant, **options)


@pytest.mark.parametrize("violation", ["alias", "size", "system_tool"])
def test_official_archive_requires_matching_name_and_bounded_valid_manifest(tmp_path, mocker, violation):
    name = f"{PACKAGE}_01" if violation == "alias" else PACKAGE
    manifest = MANIFEST if violation != "system_tool" else MANIFEST.replace(b"tavily_search", b"store_memory")
    with ZipFile(tmp_path / f"{PACKAGE}.zip", "w") as bundle:
        bundle.writestr(f"{PACKAGE}/SKILL.md", manifest)
    if violation == "size":
        mocker.patch.object(provenance, "MAX_SKILL_BYTES", 1)
    with pytest.raises(ResourceBindingError, match="invalid_official_archive"):
        provenance.build_expected_skill_files(tmp_path, PACKAGE, name)
