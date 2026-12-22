# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Run real model-attempt observation and publication against isolated storage."""

import os
from dataclasses import replace
from datetime import date, datetime, timezone
from types import SimpleNamespace
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from elasticsearch import Elasticsearch
from sqlalchemy import URL, create_engine

from contracts.monitoring.facts import FACT_MODELS
from web.server.monitoring.producer import Producer
from nexent.monitor import AgentRunMetadata, agent_monitoring_context, model_fact
from nexent.monitor.facts import get_fact_sink, set_fact_sink
from ops.services.monitoring.model import MODEL_MONITORING
from ops.services.monitoring.query import read_token_usage
from ops.db.monitoring.index import DAILY, FACTS, install_templates
from ops.services.monitoring.aggregation import Monitoring
from ops.db.monitoring.control import ControlStore


pytestmark = [pytest.mark.case_id("OPS-TOKEN-ATTRIBUTION-D3-001"), pytest.mark.stage("D3")]
DAY = date(2026, 12, 15)


@pytest.fixture
def storage(monkeypatch):
    prefix = "OPS_MONITORING_TEST_"
    if os.environ.get(prefix + "ISOLATED") != "1":
        pytest.skip("BLOCKED_BY_DEPENDENCY: isolated Ops PostgreSQL and Elasticsearch are required")
    url = URL.create(
        "postgresql+psycopg2", username=os.environ[prefix + "POSTGRES_USER"],
        password=os.environ[prefix + "POSTGRES_PASSWORD"], host=os.environ[prefix + "POSTGRES_HOST"],
        port=int(os.environ[prefix + "POSTGRES_PORT"]), database=os.environ[prefix + "POSTGRES_DB"],
    )
    engine = create_engine(url)

    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 15, 10, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(model_fact, "datetime", FixedClock)
    try:
        with Elasticsearch(os.environ[prefix + "ES_HOST"], request_timeout=10) as es:
            assert not es.indices.get(index="monitoring-*", allow_no_indices=True)
            install_templates(es, 0, [MODEL_MONITORING])
            try:
                zone = ZoneInfo("UTC")
                service = Monitoring(ControlStore(engine), es, zone, {"model": MODEL_MONITORING})
                yield service, Producer(service.store, zone, FACT_MODELS)
            finally:
                for index in es.indices.get(index="monitoring-*", allow_no_indices=True):
                    es.indices.delete(index=index)
                for template in (FACTS, DAILY):
                    es.options(ignore_status=404).indices.delete_index_template(name=template)
    finally:
        engine.dispose()


def _attempt(profile, root, source, request_id, attempt, total, *, source_id=None, child=False):
    scope = replace(root, monitoring_initiator_source=source, monitoring_initiator_source_id=source_id)
    if child:
        scope = replace(scope, monitoring_run_id="child", monitoring_parent_run_id="root", agent_id=22)
    request = SimpleNamespace(purpose="agent", request_id=request_id, run_id=scope.monitoring_run_id)
    with agent_monitoring_context(scope):
        observation = model_fact.AttemptObservation(request, profile, attempt)
        observation.dispatch()
        if total is not None:
            observation.record_provider_counts({"total_tokens": total, "input_tokens": total})
        observation.complete(None)
        observation.finish()
    return observation.payload["fact_id"]


def test_attempt_retries_replay_and_source_publication(storage):
    service, producer = storage
    root = AgentRunMetadata(tenant_id="tenant-a", user_id="owner", monitoring_root_run_id="root",
                            monitoring_run_id="root", agent_id=21)
    profile = SimpleNamespace(outlet_id=7, identity=SimpleNamespace(tenant_id="configured", model_type="llm"))
    old_sink = get_fact_sink()
    try:
        set_fact_sink(producer.emit)
        first = _attempt(profile, root, "interactive", "physical", 1, 11)
        child = _attempt(profile, root, "interactive", "physical", 2, 19, child=True)
        _attempt(profile, root, "interactive", "physical", 3, None)
        task = _attempt(profile, root, "scheduled_task", "task", 1, 30, source_id="27")
        key = _attempt(profile, root, "api_key", "key", 1, 40)
        _attempt(profile, root, "system", "system", 1, 50)
        _attempt(profile, root, None, "unknown", 1, 60)
        _attempt(profile, replace(root, tenant_id="tenant-b"), "interactive", "peer", 1, 900)
    finally:
        set_fact_sink(old_sink)

    batches = producer.drain()
    assert len(batches) == 2
    for batch in batches:
        service.store.enqueue(*batch)
        batch_id, *contents = batch
        service.store.enqueue(uuid4(), *contents)
        tenant = contents[0]
        assert service.apply_batch(tenant, "model")
        assert service.apply_batch(tenant, "model")
        assert not service.apply_batch(tenant, "model")
        service.publish(tenant, "model")

    rows = service.es.search(index="monitoring-facts-*", size=20, query={"term": {"tenant_id": "tenant-a"}})
    facts = {item["_source"]["fact_id"]: item["_source"] for item in rows["hits"]["hits"]}
    assert len(facts) == 7
    assert (facts[first]["initiator_user_id"], facts[child]["initiator_user_id"]) == ("owner", "owner")
    assert (facts[child]["root_run_id"], facts[child]["agent_run_id"]) == ("root", "child")
    assert facts[task]["initiator_source_id"] == "27"
    assert "initiator_user_id" not in facts[task] and "initiator_user_id" not in facts[key]

    summary = read_token_usage(service, tenant="tenant-a", start=DAY, end=DAY)["data"]
    assert summary["total"]["total_tokens"] == "210"
    assert summary["total"]["reported_request_count"] == 6
    assert summary["total"]["eligible_request_count"] == 7
    assert summary["total"]["reporting_coverage"] == 6 / 7
    assert [summary["sources"][key]["total_tokens"]
            for key in ("interactive", "scheduled_task", "api_key", "system", "unknown")] == ["30", "30", "40", "50", "60"]
    assert read_token_usage(service, tenant="tenant-b", start=DAY, end=DAY)["data"]["total"]["total_tokens"] == "900"
