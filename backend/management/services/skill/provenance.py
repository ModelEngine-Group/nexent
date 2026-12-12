# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Verify a reviewed legacy installation against bundled archive evidence."""

import re
from pathlib import Path
from stat import S_ISLNK
from zipfile import BadZipFile, ZipFile

from sqlalchemy import or_, select
from sqlalchemy.exc import SQLAlchemyError

from contracts.constants import environment
from contracts.constants.constants import SYSTEM_MANAGED_TOOL_NAMES
from contracts.errors.exceptions import ResourceBindingError, SkillException
from infrastructure.official_skill_packages import OFFICIAL_EMAIL_PACKAGE, OFFICIAL_TOOL_PACKAGES, declared_official_tools
from infrastructure.rdb.client import get_db_session
from infrastructure.skill_execution import (
    MAX_SKILL_BYTES, MAX_SKILL_FILES, capture_skill_files, skill_bundle_digest, skill_path_segment,
)
from management.db.models import SkillInfo, SkillInstance, SkillToolRelation
from management.db.skill import repository
from management.services.configuration.resource_denylist import require_skill_allowed, require_tool_allowed
from management.services.skill.files import _replace_skill_frontmatter_name
from nexent.skills.skill_loader import SkillLoader
from nexent.skills.text_codec import decode_skill_text


def _matches_package(name, package):
    return name == package or bool(re.fullmatch(re.escape(package) + r"_(?:[1-9][0-9]{0,2}|1000)", name))


def build_expected_skill_files(directory, package, skill_name):
    """Read the bounded bundled ZIP without extracting files into tenant storage."""
    archive = Path(directory) / f"{package}.zip"
    files, names = {}, set()
    remaining = MAX_SKILL_BYTES
    try:
        if package not in OFFICIAL_TOOL_PACKAGES or archive.is_symlink() or not _matches_package(
            skill_name, package,
        ):
            raise ValueError
        with ZipFile(archive) as bundle:
            for entry in bundle.infolist():
                # The legacy installer normalized Windows ZIP paths before saving the files.
                member = entry.orig_filename.replace("\\", "/")
                directory_entry = member.endswith("/")
                parts = member.rstrip("/").split("/")
                if parts == [package] and directory_entry:
                    continue
                if len(parts) < 2 or parts[0] != package or S_ISLNK(entry.external_attr >> 16):
                    raise ValueError
                relative = "/".join(skill_path_segment(part) for part in parts[1:])
                if directory_entry:
                    continue
                if relative.casefold() in names or len(files) >= MAX_SKILL_FILES or entry.file_size > remaining:
                    raise ValueError
                with bundle.open(entry) as stream:
                    files[relative] = stream.read(remaining + 1)
                remaining -= len(files[relative])
                if remaining < 0:
                    raise ValueError
                names.add(relative.casefold())
        text = str(decode_skill_text(files["SKILL.md"]))
        tools = declared_official_tools(SkillLoader.parse(text), package)
        if not tools or any(tool in SYSTEM_MANAGED_TOOL_NAMES for tool in tools):
            raise ValueError
        if skill_name != package:
            files["SKILL.md"] = _replace_skill_frontmatter_name(text, skill_name).encode("utf-8")
        return files, tools if package == OFFICIAL_EMAIL_PACKAGE else tools[0]
    except (BadZipFile, KeyError, OSError, RuntimeError, SkillException, ValueError) as error:
        raise ResourceBindingError("invalid_official_archive") from error


def _candidate_packages(session, tenant_id, packages, skill_id):
    scope = or_(SkillInfo.skill_name.in_(packages),
                *(SkillInfo.skill_name.startswith(package + "_", autoescape=True) for package in packages))
    statement = select(SkillInfo.skill_id, SkillInfo.skill_name).where(
        SkillInfo.tenant_id == tenant_id, SkillInfo.delete_flag == "N", scope,
    ).order_by(SkillInfo.skill_id)
    if skill_id is not None:
        statement = statement.where(SkillInfo.skill_id == skill_id)
    return [
        (key, package)
        for key, name in session.execute(statement)
        for package in packages
        if _matches_package(name, package)
    ]


def _verify_installation(session, tenant_id, skill, package, directory, actor, apply):
    if skill.source != "official":
        raise ResourceBindingError("legacy_skill_not_official")
    expected, declared = build_expected_skill_files(directory, package, skill.skill_name)
    try:
        installed = capture_skill_files(tenant_id, skill.skill_name)
    except (OSError, ValueError) as error:
        raise ResourceBindingError("installed_skill_files_unavailable") from error
    if expected != installed:
        raise ResourceBindingError("installed_skill_content_mismatch")
    manifest = SkillLoader.parse(str(decode_skill_text(installed["SKILL.md"])))
    if (skill.skill_content != manifest.get("content", "")
            or skill.skill_description != repository._normalize_skill_description(manifest.get("description"))
            or (skill.skill_tags or []) != (manifest.get("tags") or [])):
        raise ResourceBindingError("stored_skill_guide_mismatch")

    digest = skill_bundle_digest(installed)
    identity = {"name": package, "sha256": digest}
    if skill.official_package is not None and skill.official_package != identity:
        raise ResourceBindingError("official_installation_identity_mismatch")
    require_skill_allowed(tenant_id, skill.skill_name, skill.skill_id, session=session)
    tool_names = (declared,) if isinstance(declared, str) else declared
    tool_ids = []
    for tool_name in tool_names:
        options = {} if isinstance(declared, str) else {"available_only": False}
        matches = repository.find_available_local_tool_ids(tool_name, tenant_id, db_session=session, lock=apply, **options)
        if len(matches) != 1:
            raise ResourceBindingError("ambiguous_local_tool" if matches else "missing_local_tool")
        require_tool_allowed(tenant_id, tool_name, matches[0], session=session)
        tool_ids.append(matches[0])
    relations = list(session.scalars(select(SkillToolRelation.tool_id).where(
        SkillToolRelation.skill_id == skill.skill_id, SkillToolRelation.delete_flag != "Y",
    ).limit(len(tool_names) + 1)))
    if len(relations) != len(set(relations)) or len(relations) > len(tool_names):
        raise ResourceBindingError("duplicate_skill_relation")
    repair_relation = set(relations) != set(tool_ids)
    if repair_relation and session.scalar(select(SkillInstance.skill_id).where(
        SkillInstance.skill_id == skill.skill_id, SkillInstance.delete_flag != "Y",
        or_(SkillInstance.version_no > 0, SkillInstance.uses_shared_tool_config.is_(True)),
    ).limit(1)) is not None:
        raise ResourceBindingError("existing_agent_version_requires_relation_review")
    owners = repository.official_install_ids(session, tenant_id, package)
    if any(owner != skill.skill_id for owner in owners):
        raise ResourceBindingError("official_package_already_claimed")

    outcome = {"sha256": digest, "repair_relation": repair_relation,
               **({"tool_ids": tool_ids} if len(tool_ids) > 1 else {"tool_id": tool_ids[0]})}
    if skill.official_package == identity and not repair_relation:
        return {**outcome, "status": "already_verified"}
    if not apply:
        return {**outcome, "status": "would_verify"}
    if repair_relation:
        repository._replace_skill_tool_relations(session, skill.skill_id, tool_ids, updated_by=actor)
    skill.official_package = identity
    skill.updated_by = actor
    return {**outcome, "status": "verified"}


def run_provenance_repair(tenant_id, *, package=None, skill_id=None, apply=False, actor=None, archive_dir=None):
    """Preview tenant candidates or commit one explicitly reviewed Skill."""
    if not tenant_id or (package is not None and package not in OFFICIAL_TOOL_PACKAGES):
        raise ValueError("A tenant and a supported official package scope are required")
    if apply and (not actor or not package or not skill_id):
        raise ValueError("Repair requires a reviewed Skill ID, package and audit actor")
    packages = (package,) if package else tuple(sorted(OFFICIAL_TOOL_PACKAGES))
    directory = archive_dir or environment.OFFICIAL_SKILLS_ZIP_PATH
    with get_db_session() as session:
        candidates = _candidate_packages(session, tenant_id, packages, skill_id)
    rows = []
    if skill_id is not None and not candidates:
        rows.append({"skill_id": skill_id, "status": "blocked", "reason": "official_skill_not_found"})
    for key, candidate_package in candidates:
        try:
            with get_db_session() as session:
                if apply:
                    repository.lock_official_package(session, tenant_id, candidate_package)
                statement = select(SkillInfo).where(
                    SkillInfo.skill_id == key, SkillInfo.tenant_id == tenant_id, SkillInfo.delete_flag == "N",
                )
                skill = session.scalar(statement.with_for_update() if apply else statement)
                if skill is None or not _matches_package(skill.skill_name, candidate_package):
                    raise ResourceBindingError("official_skill_not_found")
                result = _verify_installation(session, tenant_id, skill, candidate_package, directory, actor, apply)
        except ResourceBindingError as error:
            result = {"status": "blocked", "reason": error.code}
        except SQLAlchemyError:
            result = {"status": "blocked", "reason": "database_error"}
        rows.append({"skill_id": key, "package": candidate_package, **result})
    return {"tenant_id": tenant_id, "mode": "repair_provenance", "dry_run": not apply, "rows": rows}
