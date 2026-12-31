# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Check both committed recovery revisions when physical cleanup fails."""

from datetime import datetime, timedelta
from uuid import uuid4

import pytest

from management.db.knowledge_base.file_lifecycle import get_file_record
from management.services.system import recovery
from shared.factories.knowledge_lifecycle import remove_lifecycle, seed_lifecycle


@pytest.mark.case_id("REL-AUTO-4045B602F3B5254D")
@pytest.mark.stage("D5")
def test_interrupted_upload_delete_failure_degrades_to_recovery(monkeypatch):
    owner = uuid4().hex
    cutoff = datetime.utcnow() - timedelta(minutes=30)
    file_id = seed_lifecycle(
        tenant_id="tenant-" + owner, knowledge_id=-1, index_name="recovery-" + owner,
        original_filename="partial.bin", bucket_name="fixture", object_name=owner + "/partial.bin",
        upload_owner_service=owner, status="UPLOADING", stage="UPLOAD",
        create_time=cutoff - timedelta(hours=1),
    )
    transitions = []
    original = recovery._record_interrupted_upload

    def observe(*args, **kwargs):
        result = original(*args, **kwargs)
        transitions.append(get_file_record(file_id=file_id))
        return result

    def fail_delete(record):
        assert record["file_id"] == file_id
        raise RuntimeError("partial object delete failed")

    monkeypatch.setattr(recovery, "_record_interrupted_upload", observe)
    monkeypatch.setattr(recovery, "_delete_interrupted_object", fail_delete)
    try:
        assert [r["file_id"] for r in recovery._interrupted_uploads(cutoff, owner)] == [file_id]
        assert recovery.fail_interrupted_uploads(cutoff, owner) == 1
        first, final = transitions
        assert first["status"] == "FAILED" and first["version"] == 1
        assert first["stage"] == first["error_stage"] == "UPLOAD"
        assert first["error_code"] == "CONTAINER_RESTARTED"
        assert final["status"] == "FAILED" and final["version"] == 2
        assert final["stage"] == final["error_stage"] == "UPLOAD_RECOVERY"
        assert final["error_code"] == "UPLOAD_RECOVERY_FAILED"
        assert "partial object delete failed" in final["error_message"]
        assert not list(recovery._interrupted_uploads(cutoff, owner))
        assert recovery.fail_interrupted_uploads(cutoff, owner) == 0
    finally:
        remove_lifecycle(file_id)
