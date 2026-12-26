# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from __future__ import annotations

import pytest

from shared.http import assert_status, client


@pytest.mark.asyncio
@pytest.mark.stage('D2')
@pytest.mark.case_id('API-AUTO-3B93C0FC608E9BAE')
async def test_skill_repository_filters_and_mine_counts_contract(
    tenant_a_admin,
    tenant_a_dev,
    tenant_a_user,
):
    async with client('config', token=tenant_a_dev.access_token) as api:
        retired = await api.get('/repository/skill/tags')
        assert retired.status_code in (404, 422)
        assert 'items' not in retired.json()
        listing = await api.get('/repository/skill', params={'tag_predicates': '[]'})
        assert_status(listing, 200)
        assert isinstance(listing.json()['items'], list)

    async with client('config', token=tenant_a_admin.access_token) as api:
        counts_resp = await api.get('/repository/skill/mine/counts')
        assert_status(counts_resp, 200)
        counts_body = counts_resp.json()
        assert isinstance(counts_body, dict)
        assert 'counts' in counts_body
        counts = counts_body['counts']
        assert isinstance(counts, dict)
        assert set(counts.keys()) == {'all', 'created', 'others'}
        for key in ('all', 'created', 'others'):
            assert isinstance(counts[key], int) and counts[key] >= 0
        assert counts['all'] == counts['created'] + counts['others']

    async with client('config', token=tenant_a_user.access_token) as api:
        forbidden = await api.get('/repository/skill')
        assert_status(forbidden, 403)

    async with client('config') as api:
        missing_listing = await api.get('/repository/skill')
        assert_status(missing_listing, 401)
        missing_counts = await api.get('/repository/skill/mine/counts')
        assert_status(missing_counts, 401)

    async with client('config', token='invalid-token-value') as api:
        invalid_listing = await api.get('/repository/skill')
        assert_status(invalid_listing, 401)
        assert 'invalid-token-value' not in invalid_listing.text
        invalid_counts = await api.get('/repository/skill/mine/counts')
        assert_status(invalid_counts, 401)
        assert 'invalid-token-value' not in invalid_counts.text
