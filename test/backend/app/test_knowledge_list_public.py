# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""UT-BE-DPR-LIST-03 keep public list selection and JSON on the async facade."""

from types import SimpleNamespace

import pytest
from contracts.errors.exceptions import TokenExpiredError
from fastapi import FastAPI
from fastapi.testclient import TestClient
from management.api.knowledge_base import vectordatabase as module
from nexent.core.concurrency import ThreadCapacityExceeded, ThreadQueueTimedOut
from nexent.storage.errors import Conflict, DeadlineExceeded, ScopeDenied

from web.server.exception_handlers import register_exception_handlers


@pytest.fixture
def public(mocker):
    app=FastAPI();app.include_router(module.router);register_exception_handlers(app)
    def forbidden():raise AssertionError('Native VDB dependency used')
    app.dependency_overrides[module.get_vector_db_core]=forbidden
    mocker.patch.object(module,'get_current_user_id',return_value=('reader','tenant-a'))
    view=mocker.patch.object(module,'resolve_listing_view',return_value='resources')
    query=mocker.patch.object(module,'list_knowledge_indices',return_value={'indices':['kb'],'count':1,'index_permissions':{'kb':'EDIT'}})
    with TestClient(app) as client:yield SimpleNamespace(**locals())


def test_explicit_tenant_keeps_original_result_and_actual_identity(public):
    s=public;response=s.client.get('/indices',params={'tenant_id':'tenant-b','include_stats':True,'pattern':'kb*'})
    assert response.status_code==200 and response.json()==s.query.return_value
    call=s.query.await_args
    assert (call.args[0].user_id,call.args[0].tenant_id)==('reader','tenant-a') and call.args[1]=='tenant-b'
    assert call.kwargs['include_stats'] and call.kwargs['pattern']=='kb*'
    assert call.kwargs['context'].cancelled.is_set()


def test_default_tenant_merges_shared_with_one_budget(public):
    s=public;s.query.side_effect=[{'indices':['own'],'count':1},{'indices':['shared'],'count':1}]
    response=s.client.get('/indices')
    assert response.status_code==200 and response.json()=={'indices':['own','shared'],'count':2}
    calls=s.query.await_args_list
    assert calls[0].args[1]=='tenant-a' and calls[1].args[1]==module.ASSET_OWNER_TENANT_ID
    assert calls[0].kwargs['context'] is calls[1].kwargs['context']


def test_pagination_and_filters_keep_prefix_merge_contract(public):
    s=public;s.query.side_effect=[{'indices':['own'],'count':1,'total':1,'indices_info':[{'name':'own','knowledge_id':2,'update_time':'b'}]},
        {'indices':['shared'],'count':1,'total':1,'indices_info':[{'name':'shared','knowledge_id':1,'update_time':'a','permission':'EDIT'}]}]
    response=s.client.get('/indices',params={'offset':1,'limit':1,'keyword':'value','sources':'elasticsearch','models':'embed'})
    assert response.status_code==200 and response.json()['indices']==['shared']
    assert response.json()['indices_info'][0]['permission']=='READ_ONLY'
    assert all(c.kwargs['limit']==2 and c.kwargs['offset']==0 and c.kwargs['keyword']=='value'
               for c in s.query.await_args_list)


def test_inventory_uses_own_tenant_and_read_only_view(public):
    s=public;s.view.return_value='inventory'
    assert s.client.get('/indices').status_code==200
    assert s.query.await_args.args[1]=='tenant-a' and s.query.await_args.kwargs['inventory_read']


@pytest.mark.parametrize("error", [
    ThreadCapacityExceeded("data-process", 20, 16),
    ThreadQueueTimedOut("data-process", 5),
])
def test_list_returns_retryable_503_when_data_process_lane_is_busy(public, error):
    public.view.side_effect = error
    response = public.client.get("/indices")
    assert response.status_code == 503
    assert response.json() == {"code": "KNOWLEDGE_BUSY", "retryable": True}
    assert response.headers["Retry-After"] == "1"
    public.query.assert_not_awaited()


def test_paginated_statistics_send_one_global_page_request(public):
    response = public.client.get('/indices', params={'include_stats': 'true', 'offset': 1, 'limit': 12})
    assert response.status_code == 200
    public.query.assert_awaited_once()
    call = public.query.await_args
    assert call.kwargs['include_assets'] and call.kwargs['include_stats']
    assert call.kwargs['offset'] == 1 and call.kwargs['limit'] == 12


def test_basic_page_requests_details_without_statistics(public):
    response = public.client.get('/indices', params={'include_details': 'true', 'limit': 12})
    assert response.status_code == 200
    public.query.assert_awaited_once()
    assert public.query.await_args.kwargs['include_assets']
    assert public.query.await_args.kwargs['include_details']
    assert not public.query.await_args.kwargs['include_stats']


def test_page_statistics_is_authenticated_and_validates_the_exact_batch(public, mocker):
    page = mocker.patch.object(module.KnowledgeInventory, 'page_statistics',
                               return_value={'items': [{'knowledge_id': 7, 'stats': {'error': 'unavailable'}}]})
    url = '/indices/catalog/statistics'
    response = public.client.post(url, json={'knowledge_ids': [7, 2]})
    assert response.status_code == 200 and response.json()['items'][0]['knowledge_id'] == 7
    actor, requested = page.await_args.args
    assert (actor.user_id, actor.tenant_id) == ('reader', 'tenant-a')
    assert requested == [7, 2] and page.await_args.kwargs['view'] == 'resources'
    assert public.client.post(url, json={'knowledge_ids': [7, 7]}).status_code == 422
    page.side_effect = ScopeDenied()
    assert public.client.post(url, json={'knowledge_ids': [9]}).status_code == 403


def test_accepted_base_deletion_returns_202_and_status_is_read_only(public, mocker):
    from nexent.storage.errors import NotFound

    authorize = mocker.patch.object(module, 'require_knowledge_base_delete_permission')
    remove = mocker.patch.object(module.ElasticSearchService, 'delete_knowledge_base',
                                 return_value={'status': 'pending', 'knowledge_id': 7, 'phase': 'files'})
    read = mocker.patch.object(module.ElasticSearchService, 'knowledge_base_deletion_status',
                              side_effect=[{'status': 'pending', 'phase': 'files'}, {'status': 'success'}, NotFound()])
    submitted = public.client.delete('/indices/kb')
    authorize.assert_called_once_with('kb', 'reader', 'tenant-a')
    assert submitted.status_code == 202 and submitted.json()['knowledge_id'] == 7
    remove.assert_awaited_once_with('kb', requested_by='reader', tenant_id='tenant-a', defer=True)
    path = '/indices/kb/deletion?knowledge_id=7'
    assert public.client.get(path).json() == {'status': 'pending', 'phase': 'files'}
    result = public.client.get(path)
    assert result.status_code == 200 and result.json() == {'status': 'success'}
    assert result.headers['cache-control'] == 'no-store'
    read.assert_awaited_with('kb', 7, requested_by='reader', tenant_id='tenant-a')
    assert public.client.get(path).status_code == 404
    remove.assert_awaited_once()


def test_file_snapshot_conflict_surfaces_as_a_read_conflict(public, mocker):
    mocker.patch('management.services.knowledge_base.file.listing.list_knowledge_files', side_effect=Conflict())
    response = public.client.get('/indices/kb/files')
    assert response.status_code == 409
    assert response.json()['message'] == 'Document list changed while loading. Refresh and try again.'

def test_asset_owner_default_does_not_merge_the_same_tenant_twice(public,mocker):
    s=public
    mocker.patch.object(module,'get_current_user_id',return_value=('publisher',module.ASSET_OWNER_TENANT_ID))
    assert s.client.get('/indices').json()==s.query.return_value
    assert s.query.await_count==1 and s.query.await_args.args[1]==module.ASSET_OWNER_TENANT_ID


def test_expired_identity_keeps_401_and_never_queries_resources(public,mocker):
    s=public
    mocker.patch.object(module,'get_current_user_id',side_effect=TokenExpiredError('expired'))
    response=s.client.get('/indices')
    assert response.status_code==401
    s.query.assert_not_awaited();s.view.assert_not_awaited()


@pytest.mark.parametrize('error,status,message', [(DeadlineExceeded(),504,'Knowledge base list timed out'),
    (ScopeDenied(),403,'No permission to list knowledge bases'),(ValueError('broken'),500,'Error get index: broken')])
def test_failures_keep_explicit_http_status_without_empty_success(public,error,status,message):
    s=public;s.query.side_effect=error
    response=s.client.get('/indices',params={'tenant_id':'tenant-a'})
    assert response.status_code==status and response.json()=={'message':message}
    assert s.query.await_count==1
