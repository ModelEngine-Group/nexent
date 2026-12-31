# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from contextlib import nullcontext
from unittest.mock import AsyncMock, Mock, call

import pytest
from pydantic import ValidationError
from sqlalchemy.dialects import postgresql

from contracts.model.administration import ModelProbe, ModelUpdate
from agentos.identity import ServicePrincipal
from infrastructure.rdb import model_records
from management.services.model import commands as model_administration


@pytest.mark.parametrize("field", ["tenant_id", "delete_flag", "created_by", "update_time"])
def test_model_patch_rejects_ownership_fields(field):
    with pytest.raises(ValidationError):
        ModelUpdate(display_name="model", patch={field: "forged"})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("url", "model_type", "expected_key"),
    [
        ("https://provider.example/v1", "llm", "stored-key"),
        ("https://different.example/v1", "llm", ""),
        ("https://provider.example/v1", "embedding", ""),
    ],
)
async def test_probe_keeps_stored_key_on_the_tenant_model_endpoint(monkeypatch, url, model_type, expected_key):
    lookup = Mock(return_value={
        "api_key": "stored-key",
        "base_url": "https://provider.example/v1/",
        "model_type": "llm",
        "model_factory": "openai",
    })
    probe = AsyncMock(return_value={"connectivity": True})
    monkeypatch.setattr(model_administration, "get_model_by_model_id", lookup)
    monkeypatch.setattr(model_administration.health, "verify_model_config_connectivity", probe)

    payload = ModelProbe(model_name="model", model_type=model_type, base_url=url, probe_model_id=17)
    assert await model_administration._probe(payload, ServicePrincipal("actor", "tenant")) == {"connectivity": True}
    lookup.assert_called_once_with(17, tenant_id="tenant")
    assert probe.await_args.args[0]["api_key"] == expected_key
    assert "probe_model_id" not in probe.await_args.args[0]


@pytest.mark.parametrize("operation", ["update", "delete"])
def test_model_mutations_scope_sql_to_active_tenant(monkeypatch, operation):
    session = Mock()
    session.execute.return_value.rowcount = 0
    monkeypatch.setattr(model_records, "get_db_session", lambda db_session=None: nullcontext(session))
    monkeypatch.setattr(model_records.db_client, "clean_string_values", lambda data: data.copy())

    if operation == "update":
        changed = model_records.update_model_record(17, {"display_name": "renamed"}, "actor", "tenant")
    else:
        changed = model_records.delete_model_record(17, "actor", "tenant")
    assert changed is False
    statement = session.execute.call_args.args[0].compile(dialect=postgresql.dialect())
    update, where = str(statement).split(" WHERE ", maxsplit=1)
    assert "tenant_id" not in update
    assert "tenant_id" in where and "delete_flag" in where and "model_id" in where
    assert statement.params["tenant_id_1"] == "tenant"


def test_tenant_model_cleanup_uses_one_scoped_update(monkeypatch):
    session = Mock()
    session.scalars.return_value.all.return_value = [10, 20]
    revoke = Mock()
    monkeypatch.setattr(model_records.grant_storage, "delete", revoke)
    monkeypatch.setattr(model_records, "get_db_session", lambda db_session=None: nullcontext(session))

    assert model_records.deactivate_tenant_models("actor", "tenant") == 2
    session.scalars.assert_called_once()
    assert revoke.call_args_list == [
        call(
            session, tenant_id="tenant", resource_type=model_records.ResourceType.MODEL,
            resource_id=str(model_id), actor_id="actor",
        )
        for model_id in (10, 20)
    ]
    statement = session.scalars.call_args.args[0].compile(dialect=postgresql.dialect())
    values, where = str(statement).split(" WHERE ", maxsplit=1)
    assert "tenant_id" not in values
    assert "tenant_id" in where and "delete_flag" in where
    assert statement.params["tenant_id_1"] == "tenant"
    assert statement.params["updated_by"] == "actor"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url,model_type,factory,token,expected",
    [
        ("https://voice.example/v1", "stt", "volcengine", "", "stored-token"),
        ("https://voice.example/v1", "tts", "volcengine", "", "stored-token"),
        ("https://other.example/v1", "stt", "volcengine", "", ""),
        ("https://voice.example/v1", "stt", "other", "", ""),
        ("https://voice.example/v1", "llm", "volcengine", "", ""),
        ("https://voice.example/v1", "stt", "volcengine", "replacement", "replacement"),
    ],
)
async def test_probe_reuses_voice_token_only_for_the_saved_endpoint(
    monkeypatch, url, model_type, factory, token, expected
):
    lookup = Mock(return_value={
        "access_token": "stored-token", "base_url": "https://voice.example/v1/",
        "model_type": "tts" if model_type == "tts" else "stt", "model_factory": "volcengine",
    })
    probe = AsyncMock(return_value={"connectivity": True})
    monkeypatch.setattr(model_administration, "get_model_by_model_id", lookup)
    monkeypatch.setattr(model_administration.health, "verify_model_config_connectivity", probe)
    await model_administration._probe(
        ModelProbe(model_name="voice", model_type=model_type, base_url=url,
                   model_factory=factory, access_token=token, probe_model_id=17),
        ServicePrincipal("actor", "tenant"),
    )
    lookup.assert_called_once_with(17, tenant_id="tenant")
    assert probe.await_args.args[0]["access_token"] == expected
