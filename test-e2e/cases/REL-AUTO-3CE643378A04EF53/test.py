# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Legacy task recovery must skip queued, uploaded and journal-managed work."""

from contextlib import contextmanager
import uuid

import pytest
from sqlalchemy import event
from sqlalchemy.orm import with_loader_criteria

from infrastructure.rdb.client import get_db_session
from management.db.models import KnowledgeFileLifecycle
from management.db.knowledge_base import file_lifecycle
from management.db.knowledge_base.file_lifecycle import get_file_record
from shared.factories.knowledge_lifecycle import remove_lifecycle, seed_lifecycle

CASE_ID = 'REL-AUTO-3CE643378A04EF53'
CONTAINER_RESTARTED_MESSAGE = 'Data-process service restarted before the task completed'


@pytest.mark.case_id(CASE_ID)
@pytest.mark.stage('D5')
def test_legacy_recovery_fails_interrupted_and_preserves_queued(monkeypatch):
    run = uuid.uuid4().hex
    tenant_id = 'rel-auto-' + run[:12]
    knowledge_id = int(run[:12], 16)
    index_name = 'rel-auto-idx-' + run[:12]

    file_a = uuid.uuid4().hex
    file_b = uuid.uuid4().hex
    file_c = uuid.uuid4().hex
    file_d = uuid.uuid4().hex

    proc_task = 'proc-' + run
    fwd_task = 'fwd-' + run
    parent_task = 'parent-' + run
    file_e = uuid.uuid4().hex
    created_file_ids = [file_a, file_b, file_c, file_d, file_e]

    @contextmanager
    def isolated_session():
        # The production scan is global. Confine it to these fixtures in shared test databases.
        with get_db_session() as session:
            @event.listens_for(session, "do_orm_execute")
            def fixture_scope(statement):
                if statement.is_select:
                    statement.statement = statement.statement.options(with_loader_criteria(
                        KnowledgeFileLifecycle, KnowledgeFileLifecycle.file_id.in_(created_file_ids)
                    ))

            yield session

    def insert(key, status, stage, **fields):
        seed_lifecycle(
            file_id=key, tenant_id=tenant_id, knowledge_id=knowledge_id, index_name=index_name,
            original_filename=key + ".txt", status=status, stage=stage, **fields,
        )

    try:
        insert(file_a, "PROCESSING", "PROCESS", process_task_id=proc_task, parent_task_id=parent_task)
        insert(file_b, "FORWARDING", "FORWARD", forward_task_id=fwd_task, parent_task_id=parent_task)
        insert(file_c, "FORWARDING", "FORWARD")
        insert(file_d, "UPLOADED", "UPLOAD")
        insert(file_e, "PROCESSING", "PROCESS", ingestion_request={"id": run})

        before = {file_id: get_file_record(file_id=file_id) for file_id in created_file_ids}
        for file_id in created_file_ids:
            assert before[file_id] is not None, 'fixture record missing: ' + file_id

        with monkeypatch.context() as patch:
            patch.setattr(file_lifecycle, "get_db_session", isolated_session)
            result = file_lifecycle.fail_interrupted_file_tasks()
        assert {row["file_id"] for row in result} == {file_a, file_b}
        assert {row["parent_task_id"] for row in result} == {parent_task}

        a = get_file_record(file_id=file_a)
        b = get_file_record(file_id=file_b)
        c = get_file_record(file_id=file_c)
        d = get_file_record(file_id=file_d)

        assert a['status'] == 'FAILED'
        assert a['error_code'] == 'CONTAINER_RESTARTED'
        assert a['error_message'] == CONTAINER_RESTARTED_MESSAGE
        assert a['error_stage'] == 'PROCESS'
        assert a['failed_at']
        assert a['version'] == int(before[file_a]['version'] or 0) + 1

        assert b['status'] == 'FAILED'
        assert b['error_code'] == 'CONTAINER_RESTARTED'
        assert b['error_message'] == CONTAINER_RESTARTED_MESSAGE
        assert b['error_stage'] == 'FORWARD'
        assert b['failed_at']
        assert b['version'] == int(before[file_b]['version'] or 0) + 1

        assert c['status'] == 'FORWARDING'
        assert c['forward_task_id'] is None
        assert c['error_code'] is None
        assert c['version'] == int(before[file_c]['version'] or 0)

        assert d['status'] == 'UPLOADED'
        assert d['error_code'] is None
        assert d['version'] == int(before[file_d]['version'] or 0)

        assert get_file_record(file_id=file_e) == before[file_e]
    finally:
        remove_lifecycle(*created_file_ids)
