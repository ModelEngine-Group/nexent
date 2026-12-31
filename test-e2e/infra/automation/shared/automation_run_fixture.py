# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Disposable PostgreSQL collaboration fixture shared by automation D3/D5."""

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import event, select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from shared.postgres import apply_product_postgres_env

apply_product_postgres_env()
from infrastructure.rdb import automation_execution

from management.db.automation import repository as runs
from infrastructure.rdb import agent_execution
from infrastructure.rdb.agent_admission import ConversationRunAdmission
from infrastructure.rdb.client import db_client, get_db_session
from infrastructure.rdb.model_record import ModelRecord
from infrastructure.rdb.resource_grants import ResourceGrant
from infrastructure.rdb.conversation_projection_receipt import ConversationProjectionReceipt
from management.db.models import (
    AgentAutomationRun, AgentAutomationTask, AgentInfo, ConversationMessage, ConversationMessageUnit,
    ConversationRecord, ConversationSourceImage, ConversationSourceSearch, TrajectoryExecution, UserAccount, UserTenant,
)


@pytest.fixture
def run_store(monkeypatch, request):
    schema = "auto_outcome_" + uuid4().hex
    base_engine = db_client.engine
    engine = base_engine.execution_options(schema_translate_map={"nexent": schema})
    with engine.begin() as connection:
        connection.execute(CreateSchema(schema))
        for model in (AgentInfo, ConversationRunAdmission, ConversationRecord, ConversationMessage, ConversationMessageUnit,
                      ConversationSourceSearch, ConversationSourceImage, AgentAutomationTask, AgentAutomationRun,
                      ConversationProjectionReceipt, TrajectoryExecution, UserAccount, UserTenant, ModelRecord, ResourceGrant,
                      agent_execution.AgentExecution):
            model.__table__.create(connection)

    def drop_owned_schema():
        with engine.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        with base_engine.connect() as connection:
            assert connection.scalar(text("SELECT to_regnamespace(:schema)"), {"schema": schema}) is None

    request.addfinalizer(drop_owned_schema)

    def scope_scheduler_sql(_connection, _cursor, statement, parameters, _context, _executemany):
        # The scheduler claim uses literal SQL, outside SQLAlchemy schema translation.
        return statement.replace("nexent.agent_automation_", f'"{schema}".agent_automation_'), parameters

    factory = sessionmaker(bind=engine)

    @event.listens_for(factory, "after_begin")
    def set_timeouts(_session, _transaction, connection):
        connection.execute(text("SET LOCAL lock_timeout = '3s'"))
        connection.execute(text("SET LOCAL statement_timeout = '5s'"))

    # All repositories join the same production session context. Only its
    # factory is redirected to this test's translated schema.
    event.listen(engine, "before_cursor_execute", scope_scheduler_sql, retval=True)
    monkeypatch.setattr(db_client, "engine", engine)
    monkeypatch.setattr(db_client, "session_maker", factory)
    now = datetime.now(timezone.utc)
    task_data = dict(
        tenant_id="tenant", user_id="owner", conversation_id=1, agent_id=7,
        title="Controlled automation", instruction="Controlled prompt", status="ACTIVE",
        source="MANUAL", schedule_mode="RECURRING", schedule_rule_type="INTERVAL",
        timezone="UTC", schedule_config={"mode": "RECURRING", "rule_type": "INTERVAL",
                                         "timezone": "UTC", "start_at": now.isoformat(), "interval_seconds": 3600},
        runtime_snapshot={"agent_id": 7}, capability_bindings=[], timeout_seconds=1,
        overlap_policy="SKIP", misfire_policy="FIRE_ONCE", next_fire_at=now,
        fire_count=0, consecutive_failures=0,
    )
    try:
        with get_db_session() as session:
            session.add(UserAccount(user_id="owner", user_roles=["USER"], delete_flag="N"))
            session.add(UserTenant(user_id="owner", tenant_id="tenant", delete_flag="N"))
            session.add(ModelRecord(model_id=102, model_name="Selected model", model_type="llm",
                                    tenant_id="tenant", delete_flag="N"))
            session.add(ConversationRecord(conversation_id=1, conversation_title="Fixture",
                                           selected_model_id=102, created_by="owner", updated_by="owner", delete_flag="N"))
        task = automation_execution.create_task(task_data, "owner")

        def new_run():
            return runs.create_run(dict(task_id=task["task_id"], tenant_id="tenant", user_id="owner",
                conversation_id=1, scheduled_fire_at=now, trigger_type="MANUAL",
                status="RUNNING", started_at=now), "owner")

        def rows(model):
            with get_db_session() as session:
                return [dict(row) for row in session.execute(select(model.__table__)).mappings()]

        yield SimpleNamespace(sessions=get_db_session, task=task, new_run=new_run, rows=rows, schema=schema)
    finally:
        event.remove(engine, "before_cursor_execute", scope_scheduler_sql)
