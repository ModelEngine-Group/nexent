# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Verify user-directory scoping and merging published Token usage into directory results."""

from contextlib import nullcontext
from datetime import date, datetime, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import Column, Integer, MetaData, String, Table, create_engine
from sqlalchemy.orm import Session, registry

from ops.services.monitoring import named_token_usage
from ops.services.monitoring import query
from ops.services.monitoring.token_usage import collect_token_usage


START = date(2026, 12, 14)
END = date(2026, 12, 15)


@pytest.fixture
def directory_db(mocker):
    metadata = MetaData()
    columns = {
        "UserTenant": {"user_id": String, "tenant_id": String},
        "UserAccount": {"user_id": String, "user_email": String},
        "TenantGroupUser": {"user_id": String, "group_id": Integer},
        "TenantGroupInfo": {"tenant_id": String, "group_id": Integer},
    }
    data = {
        "UserTenant": [
            ("ada", "tenant", "N"), ("bob", "tenant", "N"), ("cai", "tenant", "N"),
            ("foreign", "other", "N"), ("deleted", "tenant", "Y"), ("disabled", "tenant", "N"),
        ],
        "UserAccount": [
            ("ada", "ada@test", "N"), ("bob", None, "N"), ("cai", None, "N"),
            ("foreign", "foreign@test", "N"), ("deleted", "deleted@test", "N"),
            ("disabled", "disabled@test", "Y"),
        ],
        "TenantGroupUser": [("ada", 3, "N"), ("bob", 3, "Y"), ("bob", 4, "N"), ("cai", 9, "N")],
        "TenantGroupInfo": [("tenant", 3, "N"), ("other", 4, "N"), ("tenant", 9, "Y")],
    }
    tables = {
        name: Table(name.lower(), metadata, *(Column(key, kind) for key, kind in fields.items()),
                    Column("delete_flag", String))
        for name, fields in columns.items()
    }
    engine = create_engine("sqlite://")
    mapper = registry()
    metadata.create_all(engine)
    with engine.begin() as transaction:
        for name, table in tables.items():
            transaction.execute(table.insert(), [
                dict(zip([*columns[name], "delete_flag"], values)) for values in data[name]
            ])
            model = type(name, (), {})
            mapper.map_imperatively(model, table, primary_key=list(table.c))
            mocker.patch.object(named_token_usage, name, model)
    cas = {"ada": {"cas_username": "Ada CAS"}, "bob": {"cas_username": "Bob CAS"}}
    lookup = mocker.patch.object(named_token_usage, "get_cas_identities",
                                side_effect=lambda users: {uid: cas[uid] for uid in users if uid in cas})
    with Session(engine) as session:
        mocker.patch.object(named_token_usage, "get_db_session", side_effect=lambda: nullcontext(session))
        yield lookup
    engine.dispose()


@pytest.mark.parametrize(("group", "user_id", "cas_viewer", "expected"), [
    (None, None, False, {"ada": "ada@test", "bob": "Bob CAS", "cai": "cai"}),
    (3, None, True, {"ada": "Ada CAS"}),
    ("ungrouped", None, False, {"bob": "Bob CAS", "cai": "cai"}),
    (3, "bob", False, {}),
    (None, "foreign", True, {}),
])
def test_directory_uses_current_tenant_memberships(directory_db, group, user_id, cas_viewer, expected):
    assert named_token_usage.token_user_directory(
        "tenant", group=group, user_id=user_id, cas_viewer=cas_viewer,
    ) == expected
    directory_db.assert_called_once()


@pytest.fixture
def published_usage(mocker):
    rows = {}
    for day, source, user, tokens in [
        (START, "interactive", "ada", 20), (END, "interactive", "bob", 10),
        (END, "interactive", "outside-directory", 300), (END, "scheduled_task", "ada", 500),
    ]:
        collect_token_usage(rows, {
            "tenant_id": "tenant", "statistic_date": day.isoformat(), "initiator_source": source,
            "initiator_user_id": user, "total_tokens": tokens, "input_tokens": tokens - 2,
            "output_tokens": 2, "initiator_source_id": "automation" if source == "scheduled_task" else None,
        })
    point = mocker.Mock()
    point.documents.return_value = list(rows.values())
    states = [
        {"tenant_id": "tenant", "statistic_date": day, "publish_id": f"pub-{day}", "source_revision": 1,
         "published_source_revision": 1, "source_snapshot_at": datetime(2026, 12, 16, tzinfo=timezone.utc)}
        for day in (START, END)
    ]
    service = mocker.Mock(zone=ZoneInfo("UTC"))
    service.publication_snapshot.return_value = nullcontext((states, point))
    service.store.has_failed_batches.return_value = False
    service.store.coverage_starts.return_value = {"tenant": datetime(2026, 12, 14, tzinfo=timezone.utc)}
    return SimpleNamespace(service=service, point=point, states=states)


def test_named_usage_sorts_pages_and_searches_only_personal_rows(directory_db, published_usage):
    service = published_usage.service
    params = {"tenant": "tenant", "start": START, "end": END, "group": None, "cas_viewer": False}
    first = named_token_usage.read_named_token_usage(service, **params, page_size=1)
    assert first["coverage_state"] == "covered"
    assert first["data"]["total"] == 3
    assert [(row["user_id"], row["total_tokens"]) for row in first["data"]["items"]] == [("ada", "20")]
    second = named_token_usage.read_named_token_usage(service, **params, page=2, page_size=1)
    assert [(row["user_id"], row["total_tokens"]) for row in second["data"]["items"]] == [("bob", "10")]
    result = named_token_usage.read_named_token_usage(service, **params, search="  CAI ")
    assert [(row["user_id"], row["total_tokens"]) for row in result["data"]["items"]] == [("cai", "0")]
    constraints = published_usage.point.documents.call_args.args[0]["bool"]["filter"]
    assert {"term": {"fact_kind": "model_usage"}} in constraints
    assert {match["bool"]["filter"][0]["term"]["tenant_id"] for match in
            constraints[-1]["bool"]["should"]} == {"tenant"}


def test_named_usage_detail_preserves_covered_zero_and_missing_day(directory_db, published_usage):
    service = published_usage.service
    params = {"tenant": "tenant", "start": START, "end": END, "group": None, "cas_viewer": True}
    covered = named_token_usage.read_named_token_usage(service, **params, user_id="ada")
    assert covered["data"]["username"] == "Ada CAS"
    assert covered["data"]["total"]["total_tokens"] == "20"
    assert [row["total_tokens"] for row in covered["data"]["daily"]] == ["20", "0"]

    service.store.coverage_starts.return_value = {"tenant": datetime(2026, 12, 16, tzinfo=timezone.utc)}
    partial = named_token_usage.read_named_token_usage(service, **params, user_id="ada")
    assert partial["coverage_state"] == "partial"
    assert [row["total_tokens"] for row in partial["data"]["daily"]] == ["20", None]
    service.publication_snapshot.reset_mock()
    assert named_token_usage.read_named_token_usage(service, **params, user_id="foreign") is None
    service.publication_snapshot.assert_not_called()


def test_legacy_model_publication_does_not_claim_token_usage_coverage(published_usage):
    published_usage.point.documents.return_value = []
    service = published_usage.service
    result = query.read_token_usage(service, tenant="tenant", start=START, end=END)
    assert result["coverage_state"] == "uncovered"
    assert result["data"]["sample_dates"] == []
    assert result["data"]["total"]["total_tokens"] is None
    service.store.coverage_starts.assert_not_called()


def test_usage_summary_counts_unattributed_attempts_without_claiming_a_user(published_usage):
    service = published_usage.service
    rows = {str(index): row for index, row in enumerate(published_usage.point.documents.return_value)}
    collect_token_usage(rows, {
        "tenant_id": "tenant", "statistic_date": START.isoformat(), "initiator_source": "interactive",
        "ended_at": "2026-12-14T14:00:00Z",
    })
    published_usage.point.documents.return_value = list(rows.values())
    result = query.read_token_usage(service, tenant="tenant", start=START, end=END)
    assert result["data"]["total"]["total_tokens"] == "830"
    assert result["data"]["total"]["reporting_coverage"] == pytest.approx(4 / 5)
    assert result["data"]["sources"]["scheduled_task"]["total_tokens"] == "500"
    assert result["data"]["sources"]["unknown"]["request_count"] == 1
