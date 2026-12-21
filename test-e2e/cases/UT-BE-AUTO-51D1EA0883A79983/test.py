# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import logging

import pytest

from management.services.model import resolver as resolver
from contracts.model.requests import ModelConnectStatusEnum


@pytest.mark.case_id('UT-BE-AUTO-51D1EA0883A79983')
@pytest.mark.stage('D1')
def test_tenant_model_catalog(monkeypatch, caplog):
    caplog.set_level(logging.WARNING)
    api_key_sentinel = 'sk-test-APIKEY-SECRET-987654'

    # resolve_model_record: tenant-scoped parameter passing and caching
    calls = []
    monkeypatch.setattr(
        resolver,
        'get_model_by_model_id',
        lambda *args: calls.append(args) or {'model_id': args[0]},
    )
    assert resolver.resolve_model_record(1, 'tenant-a') == {'model_id': 1}
    assert calls == [(1, 'tenant-a')]
    calls.clear()
    assert resolver.resolve_model_record(2, None) == {'model_id': 2}
    assert calls == [(2,)]

    calls.clear()
    cache = {}
    assert resolver.resolve_model_record(3, 'tenant-a', cache) == {'model_id': 3}
    assert calls == [(3, 'tenant-a')]
    calls.clear()
    assert resolver.resolve_model_record(3, 'tenant-a', cache) == {'model_id': 3}
    assert calls == []
    assert cache == {3: {'model_id': 3}}

    calls.clear()
    resolver.resolve_model_record(9, 'tenant-b')
    assert calls == [(9, 'tenant-b')]

    # is_model_available
    assert resolver.is_model_available({'connect_status': ModelConnectStatusEnum.AVAILABLE.value}) is True
    assert resolver.is_model_available(None) is False
    assert resolver.is_model_available({}) is False
    for status in ('detecting', 'unavailable', 'not_detected', '', None):
        assert resolver.is_model_available({'connect_status': status}) is False

    # get_model_descriptor
    descriptor_store = {
        (10, 't'): {'display_name': 'Multi', 'model_type': 'multi_embedding'},
        (11, 't'): {'display_name': 'LLM', 'model_type': 'llm'},
        (12, 't'): {'display_name': 'Emb', 'model_type': 'embedding'},
    }

    def fake_by_id(model_id, tenant_id=None):
        return descriptor_store.get((model_id, tenant_id))

    monkeypatch.setattr(resolver, 'get_model_by_model_id', fake_by_id)

    d_multi = resolver.get_model_descriptor(10, 't')
    assert (d_multi.display_name, d_multi.is_multimodal) == ('Multi', True)
    d_llm = resolver.get_model_descriptor(11, 't')
    assert (d_llm.display_name, d_llm.is_multimodal) == ('LLM', False)
    d_emb = resolver.get_model_descriptor(12, 't')
    assert (d_emb.display_name, d_emb.is_multimodal) == ('Emb', False)

    d_missing = resolver.get_model_descriptor(999, 't')
    assert (d_missing.display_name, d_missing.is_multimodal) == ('', False)
    d_none = resolver.get_model_descriptor(None, 't')
    assert (d_none.display_name, d_none.is_multimodal) == ('', False)

    def raising_by_id(model_id, tenant_id=None):
        raise RuntimeError('db down')

    monkeypatch.setattr(resolver, 'get_model_by_model_id', raising_by_id)
    d_err = resolver.get_model_descriptor(13, 't')
    assert (d_err.display_name, d_err.is_multimodal) == ('', False)
    assert api_key_sentinel not in caplog.text
