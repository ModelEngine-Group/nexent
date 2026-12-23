# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Integrity-checked, tenant-scoped resource releases shared by preparation and execution."""

from base64 import b64decode, b64encode
from hashlib import sha256
import json

from sqlalchemy import Boolean, Column, Integer, String, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import deferred

from infrastructure.rdb.base import SCHEMA, TableBase
from infrastructure.skill_execution import MAX_SKILL_BYTES, MAX_SKILL_FILES, skill_path_segment


class ResourceVersion(TableBase):
    __tablename__ = "ag_resource_version_t"
    __table_args__ = {"schema": SCHEMA}

    id = Column(Integer, primary_key=True)
    tenant_id = Column(String(100), nullable=False)
    kind = Column(String(10), nullable=False)
    resource_id = Column(Integer, nullable=False)
    version_no = Column(Integer, nullable=False)
    parent_id = Column(Integer)
    agent_id = Column(Integer)
    binding_id = Column(Integer)
    catalog = Column(Boolean, default=False, nullable=False)
    candidate_id = Column(Integer)
    digest = Column(String(64), nullable=False)
    manifest = Column(JSONB, nullable=False)
    files = deferred(Column(JSONB))
    shared = Column(Boolean, default=False)
    disabled = Column(Boolean, default=False)


class ResourceEvent(TableBase):
    __tablename__ = "ag_resource_event_t"
    __table_args__ = {"schema": SCHEMA}

    id = Column(Integer, primary_key=True)
    tenant_id = Column(String(100), nullable=False)
    agent_id = Column(Integer)
    version_id = Column(Integer, nullable=False)
    previous_id = Column(Integer)
    action = Column(String(20), nullable=False)


def fingerprint(value):
    return sha256(json.dumps(value, sort_keys=True, default=str, separators=(",", ":")).encode()).hexdigest()


def file_manifest(files):
    if ("SKILL.md" not in files or len(files) > MAX_SKILL_FILES
            or sum(map(len, files.values())) > MAX_SKILL_BYTES):
        raise ValueError("invalid_skill_package")
    for path in files:
        for part in path.split("/"):
            skill_path_segment(part)
    return {path: sha256(data).hexdigest() for path, data in files.items()}


def encode_files(files):
    return {path: b64encode(data).decode("ascii") for path, data in files.items()}


def unpack(version):
    files = {path: b64decode(value, validate=True) for path, value in version.files.items()}
    if file_manifest(files) != version.manifest["files"]:
        raise ValueError("skill_package_changed")
    return files


def checked_version(session, tenant, kind, resource_id, version_id, *, lock=False):
    query = select(ResourceVersion).filter_by(
        id=version_id, tenant_id=tenant, resource_id=resource_id, kind=kind, delete_flag="N",
    )
    version = session.scalar(query.with_for_update() if lock else query)
    if not version or version.disabled or fingerprint(version.manifest) != version.digest:
        raise ValueError("resource_version_unavailable")
    return version


def latest_skill_id(session, tenant, rid):
    """Resolve a new draft binding without reusing private historical content."""
    versions = select(ResourceVersion.id).filter_by(tenant_id=tenant, resource_id=rid, kind="skill")
    available = versions.filter_by(delete_flag="N", shared=True, disabled=False)
    key = session.scalar(available.order_by(ResourceVersion.version_no.desc()).limit(1))
    # Only unversioned skills can fall back to files on disk.
    if key is None and session.scalar(versions.limit(1)) is not None:
        raise ValueError("resource_version_unavailable")
    return key


def pinned_files(tenant, row):
    from infrastructure.rdb.client import get_db_session

    with get_db_session() as session:
        return unpack(checked_version(session, tenant, "skill", row["skill_id"], row["skill_version_id"]))


def tool_signature(tool):
    """The external implementation is not part of this contract."""
    def contract(value):
        if isinstance(value, dict):
            return {k: contract(v) for k, v in value.items() if k not in {"description", "description_zh"}}
        if isinstance(value, list):
            return [contract(v) for v in value]
        return value

    inputs = tool.get("inputs")
    if isinstance(inputs, str):
        try:
            inputs = json.loads(inputs)
        except ValueError:
            pass
    return fingerprint([tool.get(key) for key in ("source", "name", "class_name", "output_type")] + [contract(inputs)])


def check_tools(session, tenant, rows, source):
    result = []
    for record in rows:
        row = dict(record)
        pin = row.pop("tool_config_version_id", None)
        if pin:
            version = checked_version(session, tenant, "tool", row["tool_id"], pin)
            if tool_signature(dict(row, source=source)) != version.manifest["contract"]:
                raise ValueError("tool_interface_changed")
            row["description_override"] = version.manifest["description"] or None
            row["parameter_description_overrides"] = version.manifest["parameters"]
        result.append(row)
    return result
