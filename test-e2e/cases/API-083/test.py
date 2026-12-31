# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""D2 skill and skill-marketplace API contracts."""

from __future__ import annotations

import pytest

from shared.http import assert_status, client, response_message


STAGE = pytest.mark.stage("D2")


@STAGE
@pytest.mark.case_id("API-083")
@pytest.mark.asyncio
async def test_skill_repository_list_search_mine_counts_and_detail_contract(tenant_a_dev) -> None:
    async with client("config", token=tenant_a_dev.access_token) as api:
        listing = await api.get("/repository/skill", params={"page": 1, "page_size": 10, "search": ""})
        mine = await api.get("/repository/skill/mine")
        counts = await api.get("/repository/skill/mine/counts")
        empty = await api.get("/repository/skill", params={"tag_predicates": "[]"})
        for raw, message in (("not-json", "must be valid JSON"), ("{}", "must be a list")):
            invalid = await api.get("/repository/skill", params={"tag_predicates": raw})
            assert_status(invalid, 400)
            assert response_message(invalid) == f"tag_predicates {message}"
    for response in (listing, mine, counts, empty):
        assert_status(response, 200)
    assert isinstance(listing.json()["items"], list)
    assert isinstance(empty.json()["items"], list)
