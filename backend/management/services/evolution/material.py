# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Private object storage for frozen inputs, reports and candidate artifacts."""

import json
from uuid import uuid4

from management.db.file.attachment import get_file_stream, upload_file_bytes


def put(tenant, category, value):
    key = f"evolution/{tenant}/{category}/{uuid4().hex}.json"
    content = json.dumps(value, ensure_ascii=False, default=str, allow_nan=False).encode()
    ok, _ = upload_file_bytes(content, key)
    if not ok:
        raise OSError("evolution_write_failed")
    return key


def read(tenant, key):
    if not key.startswith(f"evolution/{tenant}/"):
        raise ValueError("invalid_material_reference")
    stream = get_file_stream(key)
    if stream is None:
        raise ValueError("missing_material")
    with stream:
        return json.load(stream)


def persist_snapshot(tenant, snapshot):
    result = snapshot.copy()
    if snapshot.get("origin") == "trace" and not snapshot.get("case_ids"):
        fields = ("prepared", "targets", "diagnosis_fields", "attachments", "evidence", "issues", "validation_input")
        result["asset_ref"] = put(tenant, "asset_ref", {key: result.pop(key) for key in fields})
        return result
    if snapshot.get("origin") == "trace":
        result["issue_bundle_ref"] = put(tenant, "trace", {k: result.pop(k) for k in ("issues", "evidence")})
    if snapshot.get("diagnosis") and snapshot.get("origin") == "evaluation":
        result["issue_bundle_ref"] = put(tenant, "diagnosis", {"issues": result.pop("issues")})
    for key, fields in (
        ("dataset_ref", ("cases",)),
        ("evaluator_bundle_ref", ("evaluators",)),
        ("asset_ref", ("prepared", "targets", "diagnosis_fields", "attachments")),
    ):
        result[key] = put(tenant, key, {field: result.pop(field) for field in fields})
    return result


def restore_snapshot(tenant, record):
    snapshot = record.copy()
    if record.get("origin") == "trace" and not record.get("case_ids"):
        snapshot.update(read(tenant, record["asset_ref"]))
        return snapshot
    if record.get("issue_bundle_ref"):
        snapshot.update(read(tenant, record["issue_bundle_ref"]))
    for key in ("dataset_ref", "evaluator_bundle_ref", "asset_ref"):
        snapshot.update(read(tenant, record[key]))
    return snapshot
