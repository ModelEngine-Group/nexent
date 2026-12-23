# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Catalog writes and agent publications share one immutable skill history."""

from datetime import timezone
from pathlib import Path

from sqlalchemy import select

from contracts.errors.exceptions import ForbiddenError, SkillException
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.resource_versions import ResourceVersion, checked_version, latest_skill_id, unpack
from infrastructure.rdb.skill_execution_records import SkillInfo, SkillInstance
from tools.skill.execution import capture_skill_files, read_skill_directory, skill_path_segment
from management.db.identity.group import query_group_ids_by_user
from management.db.repository.transactions import repository_unit_of_work
from management.db.skill.repository import get_skill_by_id
from management.services.agent.resource_versions import (
    compatible, new_version, safe_files, skill_manifest,
)
from management.services.skill.permission import _can_edit_skill, _get_user_role
from permission.authorization.workbench_skills import can_view_skill
from nexent.skills.skill_loader import SkillLoader


def releases(tenant, rid):
    return select(ResourceVersion).filter_by(
        tenant_id=tenant, kind="skill", resource_id=rid, delete_flag="N",
    ).order_by(ResourceVersion.version_no.desc())


def lock_catalog(session, tenant, rid):
    if session.scalar(select(SkillInfo.skill_id).filter_by(
        tenant_id=tenant, skill_id=rid, delete_flag="N",
    ).with_for_update()) is None:
        raise SkillException("Skill not found")
    return session.scalar(releases(tenant, rid).filter_by(catalog=True))


def editable_version(session, tenant, rid, version_id):
    try:
        version = checked_version(session, tenant, "skill", rid, version_id, lock=True)
    except ValueError as exc:
        raise SkillException("Skill version unavailable") from exc
    if not version.shared:
        raise ForbiddenError("Skill version unavailable")
    return version


def record_catalog(session, skill, files, user, *, parent=None, current=None, candidate=None):
    """The catalog flag tracks files on disk for migration only, never the editable head."""
    rid, tenant = skill["skill_id"], skill["tenant_id"]
    if current is None:
        current = session.scalar(releases(tenant, rid).filter_by(catalog=True))
    latest = latest_release(session, tenant, rid)
    parent = parent or latest
    files = safe_files(files)
    manifest = skill_manifest(skill, files)
    if parent:
        manifest["verified"] = {k: v for k, v in parent.manifest["verified"].items()
                                if manifest["files"].get(k) == v}
    if latest and same_package(latest.manifest, manifest):
        if unpack(latest) != files:
            raise SkillException("Unavailable skill version")
        if latest != current:
            if current:
                current.catalog = False
                session.flush()
            latest.catalog = True
            session.flush()
        return latest
    # A pre-versioning directory may already have been captured by an agent.
    if current is None:
        for prior in session.scalars(releases(tenant, rid).filter_by(shared=True, disabled=False)):
            if same_package(prior.manifest, manifest) and unpack(prior) == files:
                prior.catalog = True
                session.flush()
                return prior
    else:
        current.catalog = False
        session.flush()
    row = dict(tenant_id=tenant, skill_id=rid, skill_version_id=parent.id if parent else None,
               agent_id=None, skill_instance_id=None)
    version = new_version(session, row, "skill", manifest, files, user, candidate)
    version.catalog = True
    session.flush()
    return version


def same_package(a, b):
    return all(a[k] == b[k] for k in ("name", "description", "files", "contract"))


def origin(version):
    return "evolved" if version.candidate_id else "manual" if version.agent_id is None else "initial"


def latest_release(session, tenant, rid):
    key = latest_skill_id(session, tenant, rid)
    return checked_version(session, tenant, "skill", rid, key) if key else None


def package_data(target):
    files = unpack(target)
    guide = SkillLoader.parse(files.pop("SKILL.md").decode("utf-8-sig"))
    tabs = []
    for path, data in sorted(files.items()):
        try:
            content = data.decode("utf-8")
            if "\0" in content:
                raise ValueError
            tabs.append(dict(path=path, content=content, status="readable"))
        except ValueError:
            tabs.append(dict(path=path, content="", status="unsupported"))
    return dict(id=target.id, number=target.version_no, origin=origin(target),
                description=guide["description"], content=guide["content"], files=tabs)


def latest_package(session, tenant, rid):
    try:
        version = latest_release(session, tenant, rid)
        return package_data(version) if version else None
    except ValueError as exc:
        raise ForbiddenError("Skill unavailable") from exc


def include_latest(skill, tenant, user):
    if skill.get("source") == "official" or skill.get("tenant_id") != tenant:
        return
    if not user or not can_view_skill(skill=skill, user_id=user, user_role=_get_user_role(user),
                                      user_group_ids=set(query_group_ids_by_user(user) or [])):
        raise ForbiddenError("Skill unavailable")
    with get_db_session() as session:
        package = latest_package(session, tenant, skill["skill_id"])
        if package:
            skill.update(description=package["description"], content=package["content"], latest_release=package)


def history(tenant, user, rid, version_id=None):
    skill = get_skill_by_id(rid, tenant)
    if not skill or skill["tenant_id"] != tenant or not _can_edit_skill(skill, user):
        raise ForbiddenError("Skill history unavailable")
    with get_db_session() as session:
        if version_id is not None:
            target = editable_version(session, tenant, rid, version_id)
            return package_data(target)
        versions = session.scalars(releases(tenant, rid).filter_by(shared=True, disabled=False)).all()
        numbers = {v.id: v.version_no for v in versions}
        return [dict(id=v.id, number=v.version_no, parent=numbers.get(v.parent_id),
                     created=v.create_time.replace(tzinfo=timezone.utc).isoformat(),
                     origin=origin(v),
                     files=v.manifest["files"]) for v in versions]


def preserve_guide(directory, files, version):
    """Keep snapshot bytes when only blank lines around the Markdown body changed."""
    saved = files["SKILL.md"]
    original = unpack(version)["SKILL.md"]
    if saved == original:
        return
    header, delimiter, body = saved.partition(b"\n---\n")
    previous, marker, text = original.partition(b"\n---\n")
    if delimiter and marker and header == previous and body.strip(b"\r\n") == text.strip(b"\r\n"):
        (directory / "SKILL.md").write_bytes(original)
        files["SKILL.md"] = original


def save_catalog(service, tenant, user, operation, *, existing=None, patch=None):
    """Keep the database write, package capture and history append in the same unit of work."""
    directory = None
    backup = None
    patch = patch if patch is not None else {}
    with repository_unit_of_work() as session:
        current = parent = latest = None
        if existing:
            rid = existing["skill_id"]
            current = lock_catalog(session, tenant, rid)
            latest = latest_release(session, tenant, rid)
            expected = patch.pop("expected_catalog_id", None)
            if expected and (not latest or latest.id != expected):
                raise SkillException("Skill changed. Reopen the editor before saving.")
            base = patch.pop("base_version_id", None)
            parent = editable_version(session, tenant, rid, base) if base else latest
            directory = Path(service.skill_manager.resolve_skill_dir(existing["name"], tenant_id=tenant))
            if directory.is_dir():
                backup = read_skill_directory(directory)
        try:
            if parent and parent != current:
                original = unpack(parent)
                if not backup or compatible("skill", parent.manifest, skill_manifest(existing, safe_files(backup))):
                    raise SkillException("Incompatible skill version")
                guide = SkillLoader.parse(original["SKILL.md"].decode("utf-8-sig"))
                patch.setdefault("content", guide["content"])
                patch.setdefault("description", guide["description"])
                # Preserve binary attachments without sending their bytes through the editor.
                for path in safe_files(backup).keys() - original.keys():
                    (directory / path).unlink()
                for path, data in original.items():
                    if path != "SKILL.md":
                        file = directory.joinpath(*(skill_path_segment(part) for part in path.split("/")))
                        file.parent.mkdir(parents=True, exist_ok=True)
                        file.write_bytes(data)
            result = operation()
            session.flush()
            skill = get_skill_by_id(result["skill_id"], tenant)
            destination = Path(service.skill_manager.resolve_skill_dir(skill["name"], tenant_id=tenant))
            files = read_skill_directory(destination)
            if latest:
                preserve_guide(destination, files, latest)
            v = record_catalog(session, skill, files, user, parent=parent, current=current)
            result.update(catalog_version_id=v.id, catalog_version_no=v.version_no)
            return result
        except Exception:
            if backup is not None:
                for file in directory.rglob("*"):
                    if file.is_file() and file.relative_to(directory).as_posix() not in backup:
                        file.unlink()
                for path, data in backup.items():
                    file = directory / path
                    file.parent.mkdir(parents=True, exist_ok=True)
                    file.write_bytes(data)
            raise


def backfill(tenant, *, apply=False):
    """Idempotent, tenant-scoped upgrade. Never rewrite an existing pin or published snapshot."""
    with get_db_session() as session:
        ids = session.scalars(select(SkillInfo.skill_id).filter_by(
            tenant_id=tenant, delete_flag="N").order_by(SkillInfo.skill_id)).all()
    for rid in ids:
        try:
            with repository_unit_of_work() as session:
                current = lock_catalog(session, tenant, rid)
                skill = get_skill_by_id(rid, tenant)
                if skill.get("source") == "official" or not skill.get("created_by"):
                    continue
                files = capture_skill_files(tenant, skill["name"])
                manifest = skill_manifest(skill, safe_files(files))
                if current and not same_package(current.manifest, manifest):
                    raise SkillException("Directory changed outside the editor")
                if not apply:
                    print("CHECK", rid, current.version_no if current else "unlinked")
                    continue
                version = current or record_catalog(
                    session, skill, files, skill["updated_by"] or skill["created_by"])
                if version.disabled or not version.shared:
                    raise SkillException("Unavailable catalog version")
                drafts = session.scalars(select(SkillInstance).filter_by(
                    tenant_id=tenant, skill_id=rid, version_no=0, delete_flag="N",
                    skill_version_id=None).with_for_update()).all()
                drafts = [d for d in drafts if not getattr(d, "uses_shared_tool_config", False)]
                for draft in drafts:
                    draft.skill_version_id = version.id
                result = rid, version.version_no, len(drafts)
            print("LINK", *result)
        except (OSError, ValueError, SkillException) as exc:
            print("SKIP", rid, str(exc))


if __name__ == "__main__":
    import argparse
    from infrastructure.system_configuration.runtime import load_system_configuration

    parser = argparse.ArgumentParser()
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    load_system_configuration()
    backfill(args.tenant, apply=args.apply)
