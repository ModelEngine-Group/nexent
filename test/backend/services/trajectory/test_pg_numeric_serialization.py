# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""PG token aggregates keep integer JSON types across fresh record pages."""

import json
from contextlib import nullcontext
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from ops.db.trajectory.queries import ExecutionCatalog
from ops.services.trajectory.access import Actor
from ops.services.trajectory.pg_collection import records


@pytest.mark.parametrize("view", ["conversation", "execution"])
@pytest.mark.parametrize("builtin", [False, True])
@pytest.mark.parametrize(
    "tokens",
    [(3179, 1446, 4625), (None, 0, None), (9007199254740993, 0, 9007199254740993)],
)
def test_pg_token_numbers_survive_json_responses_and_fresh_paging(
    mocker, view, tokens, builtin
):
    run = "00000000-0000-0000-0000-000000000001"
    row = {
        "status": "success",
        "tenant_id": "t",
        "user_id": "owner",
        "user_name": "Owner",
        "conversation_id": 123,
        "conversation_title": "Trace",
        "trajectory_id": run,
        "agent_id": 7,
        "agent_version_no": 0,
        "models": ["model"],
        "started_at": datetime(2026, 11, 13, tzinfo=UTC),
        "finished_at": None,
        "duration_ms": 100.5,
        "runs": [{"id": run, "status": "success", "turn": 1, "matches": True}],
        "execution_count": 1,
        "matching_execution_count": 1,
    }
    for key, value in zip(("input", "output", "total"), tokens):
        row[key + "_tokens"] = value
        # PostgreSQL sum(bigint) returns numeric, decoded by psycopg2 as Decimal.
        row["cumulative_" + key + "_tokens"] = (
            Decimal(value) if value is not None else None
        )
    session = Mock()
    session.execute.return_value.mappings.return_value.all.side_effect = [
        [{**row, "total": 1}],
        [{"trajectory_id": None, "total": 1}],
    ]
    mocker.patch(
        "ops.db.trajectory.queries._session",
        side_effect=lambda: nullcontext(session),
    )
    catalog = ExecutionCatalog()
    mocker.patch.object(catalog, "validate")
    mocker.patch.object(catalog, "statistics", return_value={"complete": False})
    authority = Mock()
    authority.actor_active.return_value = True
    authority.tenants.return_value = ["t"]
    authority.names.return_value = {}
    authority.agent_names.return_value = {}
    authority.builtin_agent_ids.return_value = {("t", "7")} if builtin else set()
    service = SimpleNamespace(
        execution_catalog=catalog,
        catalog=authority,
        max_candidates=100,
    )
    actor = Actor("admin", "t", "OPS")
    first = records(service, actor, {}, view=view, sort_by="total_tokens", page_size=1)
    assert first["items"][0]["root_agent_version_no"] == (1 if builtin else 0)
    assert row["agent_version_no"] == 0
    parsed = json.loads(json.dumps(first))
    usage = parsed["items"][0]["usage"]
    for key, expected in zip(("input", "output", "total"), tokens):
        assert usage[key] == expected
        assert usage[key] is None or type(usage[key]) is int
    assert usage["complete"] is all(value is not None for value in tokens)
    assert parsed["items"][0]["duration_ms"] == 100.5
    second = records(
        service,
        actor,
        {},
        view=view,
        sort_by="total_tokens",
        page=2,
        page_size=1,
    )
    assert second["items"] == [] and second["total"] == 1
    settings = session.execute.call_args_list[::2]
    queries = session.execute.call_args_list[1::2]
    assert [str(call.args[0]) for call in settings] == ["SET LOCAL jit = off"] * 2
    assert [call.args[1]["offset"] for call in queries] == [0, 1]
