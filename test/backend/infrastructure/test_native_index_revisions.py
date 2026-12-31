# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Distinguish unavailable index statistics from unauthorized index expansion."""

from time import monotonic
from types import SimpleNamespace

import pytest

from nexent.storage.errors import NotFound, ScopeDenied, Unavailable
from nexent.storage.models import OperationContext

from infrastructure.vdb import native_knowledge as module
from web.server.knowledge_errors import knowledge_error


def resource(name):
    return SimpleNamespace(collection=name, revision='a' * 64)


def stats(*names):
    return {'_shards': {'total': 1, 'successful': 1 if names else 0, 'failed': 0}, 'indices': {
        name: {'uuid': name, 'shards': {'0': [{'routing': {'primary': True, 'node': 'node'},
            'seq_no': {'max_seq_no': 1}, 'docs': {'count': 2, 'deleted': 0}}]}} for name in names
    }}


@pytest.fixture
def context():
    return OperationContext('revision-test', monotonic() + 10)


@pytest.mark.parametrize('batch', [False, True])
def test_unassigned_primary_is_storage_unavailable_not_forbidden(mocker, context, batch):
    mocker.patch.object(module.ElasticsearchVectorStore, '_call', return_value=stats())
    with pytest.raises(Unavailable) as caught:
        if batch:
            module._index_revisions(object(), [resource('kb')], context=context)
        else:
            module._index_revision(object(), resource('kb'), context)
    assert caught.value.operation_id == context.operation_id
    assert knowledge_error(caught.value).status_code == 503


@pytest.mark.parametrize('batch', [False, True])
def test_unexpected_index_stays_forbidden_even_when_requested_index_is_absent(mocker, context, batch):
    mocker.patch.object(module.ElasticsearchVectorStore, '_call', return_value=stats('foreign'))
    with pytest.raises(ScopeDenied) as caught:
        if batch:
            module._index_revisions(object(), [resource('kb')], context=context)
        else:
            module._index_revision(object(), resource('kb'), context)
    assert knowledge_error(caught.value).status_code == 403


def test_batch_does_not_hide_unassigned_index_next_to_a_healthy_index(mocker, context):
    mocker.patch.object(module.ElasticsearchVectorStore, '_call', return_value=stats('healthy'))
    with pytest.raises(Unavailable):
        module._index_revisions(object(), [resource('healthy'), resource('unassigned')], context=context)


def test_real_missing_index_retains_absence_result(mocker, context):
    mocker.patch.object(module.ElasticsearchVectorStore, '_call', side_effect=NotFound())
    assert module._index_revision(object(), resource('missing'), context) is None


def test_batch_confirms_missing_indices_before_returning_absence(mocker, context):
    call = mocker.patch.object(module.ElasticsearchVectorStore, '_call', side_effect=[
        NotFound(), {'healthy': {}}, stats('healthy'),
    ])
    result = module._index_revisions(object(), [resource('healthy'), resource('missing')], context=context)
    assert result['missing'] is None and len(result['healthy']) == 64
    assert call.call_args.kwargs['index'] == ['healthy']


def test_batch_still_rejects_unavailable_index_after_missing_index_probe(mocker, context):
    mocker.patch.object(module.ElasticsearchVectorStore, '_call', side_effect=[
        NotFound(), {'unassigned': {}}, stats(),
    ])
    with pytest.raises(Unavailable):
        module._index_revisions(object(), [resource('missing'), resource('unassigned')], context=context)


def test_healthy_single_and_batch_keep_the_same_revision(mocker, context):
    mocker.patch.object(module.ElasticsearchVectorStore, '_call', return_value=stats('kb'))
    single = module._index_revision(object(), resource('kb'), context)
    assert len(single) == 64
    assert module._index_revisions(object(), [resource('kb')], context=context) == {'kb': single}
