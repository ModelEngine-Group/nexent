# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Check the agent repository after removing legacy tag aggregation."""

import pytest

from shared.http import assert_status, client, response_message


@pytest.mark.asyncio
@pytest.mark.case_id("API-AUTO-13ACE833D2DCAA16")
@pytest.mark.stage("D2")
async def test_agent_repository_structured_tags(tenant_a_admin, tenant_b_admin):
    for identity in (tenant_a_admin, tenant_b_admin):
        async with client("config", token=identity.access_token) as api:
            retired = await api.get("/repository/agent/tags")
            # A generic numeric detail route may reject "tags" during validation.
            assert retired.status_code in (404, 422)
            assert "items" not in retired.json()
            listing = await api.get("/repository/agent", params={"tag_predicates": "[]"})
            assert_status(listing, 200)
            assert isinstance(listing.json()["items"], list)
            invalid = await api.get("/repository/agent", params={"tag_predicates": "{}"})
            assert_status(invalid, 400)
            assert response_message(invalid) == "tag_predicates must be a list"
            for response in (retired, listing, invalid):
                assert identity.access_token not in response.text

    for token in (None, "invalid-token-value"):
        async with client("config", token=token) as api:
            response = await api.get("/repository/agent")
            assert_status(response, 401)
            assert "invalid-token-value" not in response.text
