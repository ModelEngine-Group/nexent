# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""D1: current KB deletion guard and status contract over the persisted phase."""

import pytest
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from management.services.knowledge_base.base_deletion.public import (
    project_base_deletion,
    project_base_deletion_status,
)
from nexent.storage.errors import Conflict, NotFound

CASE_ID = 'UT-BE-AUTO-BDBC2EA00EAF645E'
INDEX_NAME = 'kb-delete-guard-test-index'
KNOWLEDGE_ID = 7
ACTIVE_PHASES = ['files', 'collection_submitting', 'metadata_pending']
BLOCK_REASONS = ['authorization', 'file_cleanup', 'reconciliation']

pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage('D1')]


def _row(*, delete_flag='N', phase='files', block_reason=None,
         files_deleted=3, sources_deleted=2, **changes):
    row = {
        'knowledge_id': KNOWLEDGE_ID,
        'tenant_id': 'tenant-a',
        'index_name': INDEX_NAME,
        'delete_flag': delete_flag,
        # The status projection reads phase/block_reason from the flattened status row.
        'phase': phase,
        'block_reason': block_reason,
        'deletion_request': {
            'knowledge_id': KNOWLEDGE_ID,
            'index_name': INDEX_NAME,
            'user_id': 'editor',
            'phase': phase,
            'block_reason': block_reason,
        },
        'metadata_cleanup': {
            'files_deleted': files_deleted,
            'source_objects_deleted': sources_deleted,
        },
    }
    row.update(changes)
    return row


@pytest.mark.parametrize('phase', ACTIVE_PHASES)
def test_unfinished_cleanup_keeps_blocked_error_without_stale_file_details(phase):
    row = _row(phase=phase)
    with pytest.raises(AppException) as caught:
        project_base_deletion(INDEX_NAME, row)
    assert caught.value.error_code == ErrorCode.KNOWLEDGE_DELETE_BLOCKED
    assert caught.value.details == {'index_name': INDEX_NAME, 'blocking_files': []}
    assert project_base_deletion(INDEX_NAME, row, allow_pending=True) == {
        'status': 'pending', 'knowledge_id': KNOWLEDGE_ID, 'phase': phase,
    }


@pytest.mark.parametrize('phase', ACTIVE_PHASES)
@pytest.mark.parametrize('reason', BLOCK_REASONS)
def test_status_exposes_the_reason_that_holds_cleanup(phase, reason):
    assert project_base_deletion_status(INDEX_NAME, _row(phase=phase, block_reason=reason)) == {
        'status': 'blocked', 'phase': phase, 'reason': reason,
    }


@pytest.mark.parametrize('phase', ACTIVE_PHASES)
def test_status_is_pending_when_no_block_reason_is_recorded(phase):
    assert project_base_deletion_status(INDEX_NAME, _row(phase=phase)) == {
        'status': 'pending', 'phase': phase,
    }


def test_terminal_projection_preserves_success_shape_and_confirmed_counts():
    result = project_base_deletion(
        INDEX_NAME,
        _row(delete_flag='Y', phase='deleted', files_deleted=5, sources_deleted=3),
    )
    assert result['status'] == 'success'
    assert set(result) == {
        'status', 'message', 'es_delete_result', 'minio_cleanup', 'redis_cleanup',
        'lifecycle_cleanup', 'lifecycle_fence_cleanup', 'redis_warnings',
    }
    assert result['lifecycle_cleanup'] == {'deleted_count': 5}
    assert result['minio_cleanup'] == {
        'total_files_found': 3, 'deleted_count': 3, 'failed_count': 0,
    }
    assert result['redis_cleanup']['total_deleted'] == 0
    assert result['lifecycle_fence_cleanup'] == {'cleared_count': 0, 'failed_count': 0}
    assert result['redis_warnings'] == []
    assert project_base_deletion_status(INDEX_NAME, _row(delete_flag='Y', phase='deleted')) == {
        'status': 'success',
    }


@pytest.mark.parametrize('changes', [
    {'index_name': 'another-index'},
    {'knowledge_id': KNOWLEDGE_ID + 1},
    {'delete_flag': 'Y'},
])
def test_inconsistent_intent_does_not_project_a_deletable_state(changes):
    with pytest.raises(Conflict):
        project_base_deletion(INDEX_NAME, _row(**changes))
    with pytest.raises(Conflict):
        project_base_deletion(INDEX_NAME, _row(**changes), allow_pending=True)


@pytest.mark.parametrize('metadata_cleanup', [
    {'files_deleted': -1, 'source_objects_deleted': 1},
    {'files_deleted': True, 'source_objects_deleted': 1},
    {'files_deleted': 0, 'source_objects_deleted': 1},
    {},
])
def test_unconfirmed_counts_do_not_project_success(metadata_cleanup):
    row = _row(delete_flag='Y', phase='deleted')
    row['metadata_cleanup'] = metadata_cleanup
    with pytest.raises(Conflict):
        project_base_deletion(INDEX_NAME, row)


def test_status_rejects_missing_foreign_and_inconsistent_rows():
    with pytest.raises(NotFound):
        project_base_deletion_status(INDEX_NAME, None)
    with pytest.raises(NotFound):
        project_base_deletion_status(INDEX_NAME, _row(index_name='another-index'))
    with pytest.raises(Conflict):
        project_base_deletion_status(INDEX_NAME, _row(delete_flag='Y', phase='files'))
    with pytest.raises(Conflict):
        project_base_deletion_status(INDEX_NAME, _row(delete_flag='N', phase='deleted'))
