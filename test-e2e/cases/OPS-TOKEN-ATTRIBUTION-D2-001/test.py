# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Single-tenant HTTP contract for source totals with no named data."""

from contextlib import contextmanager
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ops.api.monitoring.routes import authenticate, ops_router
from ops.services.monitoring.token_usage import collect_token_usage
from permission.authorization import rbac
from permission.authorization.models import CurrentUser


pytestmark = [pytest.mark.case_id("OPS-TOKEN-ATTRIBUTION-D2-001"), pytest.mark.stage("D2")]
URL = "/api/ops/v1/monitoring/token-usage/summary"
DAY = date(2026, 12, 15)
DATES = {"start_date": DAY.isoformat(), "end_date": DAY.isoformat()}


def test_authorized_tenant_totals_hide_owner_references_and_enforce_scope(monkeypatch):
    monkeypatch.setattr(rbac, "_INITIALIZED", True)
    monkeypatch.setattr(rbac, "_ROLE_PERMISSIONS", {"OPS": {"ops.dashboard:read"}})
    row = {"tenant_id": "tenant-a", "statistic_date": DAY.isoformat(), "ended_at": "present"}
    usage = {}
    collect_token_usage(usage, {**row, "initiator_source": "interactive", "initiator_user_id": "private-owner",
                                "total_tokens": 15, "input_tokens": 12, "output_tokens": 3})
    collect_token_usage(usage, {**row, "initiator_source": "api_key", "input_tokens": 10, "output_tokens": 4})
    point = Mock()
    point.documents.return_value = usage.values()
    status = {"tenant_id": "tenant-a", "statistic_date": DAY, "publish_id": "pub", "source_revision": 1,
              "published_source_revision": 1, "source_snapshot_at": None}

    @contextmanager
    def snapshot(tenant, kind, start, end):
        assert (tenant, kind) == ("tenant-a", "model")
        yield ([status], point) if start == end == DAY else ([], None)

    app = FastAPI()
    app.include_router(ops_router, prefix="/api")
    app.dependency_overrides[authenticate] = lambda: CurrentUser("operator", "tenant-a", "OPS")
    store = Mock()
    store.has_failed_batches.return_value = False
    store.coverage_starts.return_value = {}
    app.state.monitoring = SimpleNamespace(store=store, publication_snapshot=snapshot, zone=None)

    with TestClient(app) as client:
        first = client.get(URL, params={**DATES, "tenant_id": "tenant-a"})
        assert first.status_code == 200
        assert "private-owner" not in first.text
        body = first.json()["data"]
        assert body["total"]["input_tokens"] == "22"
        assert body["total"]["output_tokens"] == "7"
        assert body["total"]["total_tokens"] == "15"
        assert body["total"]["reporting_coverage"] == 0.5
        assert body["sources"]["api_key"]["input_tokens"] == "10"
        assert body["sources"]["api_key"]["output_tokens"] == "4"
        assert body["sources"]["api_key"]["total_tokens"] is None
        assert body["sources"]["api_key"]["request_count"] == 1
        filters = point.documents.call_args.args[0]["bool"]["filter"]
        assert {"term": {"fact_kind": "model_usage"}} in filters
        assert "tenant-a" in str(filters)
        no_data = client.get(URL, params={"start_date": "2026-12-14", "end_date": "2026-12-14", "tenant_id": "tenant-a"})
        assert no_data.json()["data"]["total"]["request_count"] is None
        assert client.get(URL, params={**DATES, "tenant_id": "tenant-b"}).status_code == 403
        assert client.get(URL, params=DATES).status_code == 422
        assert point.documents.call_count == 1
