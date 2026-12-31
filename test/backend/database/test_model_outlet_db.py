# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Resolved outlet persistence and immutable update guards."""

from unittest.mock import MagicMock

import pytest
from nexent.core.model_service.profiles.resolved_profile import ResolvedModelProfile
from sqlalchemy.exc import SQLAlchemyError
from test.backend.database.model_outlet_helpers import (
    REGISTRY, database, load, profile, row, statement, update,
)


def test_creation_returns_id_and_keeps_shared_session_owned_by_caller(
    database, profile
):
    db, client, _ = database
    value = profile.model_dump(mode="json")
    value["outlet_id"] = value["connection"]["credential_ref"]["model_id"] = None
    session = MagicMock()
    session.execute.return_value.scalar_one.return_value = 23
    assert (
        db.create_resolved_model_record(
            ResolvedModelProfile.model_validate(value),
            "actor",
            "tenant-one",
            registered_references=REGISTRY,
            api_key="dummy-private",
            db_session=session,
        )
        == 23
    )
    compiled = statement(session)
    assert compiled.params["api_key"] == "dummy-private"
    assert "dummy-private" not in repr(compiled.params["resolved_profile"])
    assert compiled.params["delete_flag"] == "N"
    assert compiled.params["created_by"] == compiled.params["updated_by"] == "actor"
    assert client.sessions == [session]
    session.commit.assert_not_called()
    session.rollback.assert_not_called()
    session.close.assert_not_called()


@pytest.mark.parametrize("enabled", [True, False])
def test_custom_outlet_native_tool_setting_is_written_in_optimistic_update(database, profile, enabled):
    from nexent.core.model_service.profiles.outlet_controls import configure_native_tools

    db, _, _ = database
    session = MagicMock()
    read_result, write_result = MagicMock(), MagicMock()
    read_result.mappings.return_value.first.return_value = row(profile)
    write_result.scalar_one_or_none.return_value = 2
    session.execute.side_effect = [read_result, write_result]
    proposed = configure_native_tools(profile, enabled)
    assert update(db, proposed, session) == 2
    assert statement(session, 1).params["native_tool_call_supported"] is enabled


@pytest.mark.parametrize("api_key", [None, "updated-dummy", ""])
def test_update_is_one_atomic_cas_write_with_optional_credential(
    database, profile, api_key, monkeypatch
):
    db, client, _ = database
    monkeypatch.setattr(db, "_connectivity_request", lambda p: p.parameter_values)
    from nexent.core.model_service.profiles.contracts import VersionedReference
    monkeypatch.setitem(REGISTRY, "auth", [*REGISTRY["auth"],
        VersionedReference(ref="bearer_token_v1", version=1), VersionedReference(ref="no_auth_v1", version=1)])
    session = MagicMock()
    read_result, write_result = MagicMock(), MagicMock()
    read_result.mappings.return_value.first.return_value = row(profile)
    write_result.scalar_one_or_none.return_value = 2
    session.execute.side_effect = [read_result, write_result]
    value = profile.model_dump(mode="json")
    value["parameter_values"]["custom"] = 0
    value["bindings"]["auth"] = {"ref": "bearer_token_v1" if api_key else "no_auth_v1", "version": 1}
    value["connection"]["credential_ref"]["kind"] = "model_record" if api_key else "none"
    value["connection_rules"]["credential_kind"] = "model_record" if api_key else "none"
    proposed = ResolvedModelProfile.model_validate(value)
    assert update(db, proposed, session, api_key=api_key) == 2
    compiled = statement(session, 1)
    assert "model_record_t.config_revision =" in str(compiled)
    assert "model_record_t.tenant_id =" in str(compiled)
    assert "model_record_t.delete_flag =" in str(compiled)
    assert compiled.params["config_revision"] == 2
    assert compiled.params["config_revision_1"] == 1
    assert compiled.params["model_id_1"] == 12
    assert compiled.params["tenant_id_1"] == "tenant-one"
    assert compiled.params["delete_flag_1"] == "N"
    assert compiled.params["api_key"] == api_key
    assert compiled.params["extra_params"]["parameter_values"] == {"custom": 0}
    assert client.sessions == [session]
    session.commit.assert_not_called()
    session.close.assert_not_called()


def test_cas_race_after_read_raises_conflict(database, profile):
    db, _, errors = database
    session = MagicMock()
    read_result, write_result = MagicMock(), MagicMock()
    read_result.mappings.return_value.first.return_value = row(profile)
    write_result.scalar_one_or_none.return_value = None
    session.execute.side_effect = [read_result, write_result]
    with pytest.raises(errors.ModelOutletConflictError):
        update(db, profile, session)


def test_sql_errors_are_sanitized_without_private_parameters(database):
    db, _, errors = database
    session = MagicMock()
    session.execute.side_effect = SQLAlchemyError("dummy-credential-private")
    with pytest.raises(errors.ModelOutletDatabaseError) as captured:
        db.get_resolved_model_record(
            12, "tenant-one", registered_references=REGISTRY, db_session=session
        )
    assert "dummy-credential-private" not in str(captured.value)
    assert captured.value.__suppress_context__ is True


def test_registered_thinking_edits_pass_row_guard_and_arbitrary_binding_edits_do_not(database, profile):
    from copy import deepcopy
    from nexent.core.model_service.profiles.thinking_configuration import configure_thinking, configure_thinking_degree

    db, _, errors = database
    changed = configure_thinking_degree(configure_thinking(profile, "enable_thinking"), "effort")
    db._validate_update(profile, changed)
    budget = configure_thinking_degree(changed, "budget_tokens")
    db._validate_update(changed, budget)
    restored = configure_thinking_degree(budget, "default")
    db._validate_update(budget, restored)
    altered = deepcopy(changed.parameter_rules)
    next(rule for rule in altered if rule["key"] == "reasoning_effort")["api_binding"]["path"] = "/unregistered_effort"
    with pytest.raises(errors.ModelOutletValidationError):
        db._validate_update(profile, changed.model_copy(update={"parameter_rules": altered}))
    metadata = changed.provenance.model_dump()
    metadata["provider_metadata"]["operator_thinking_degree"]["rules"] = []
    metadata["provider_metadata"]["unexpected_rule_source"] = "forged"
    forged = changed.model_copy(update={"provenance": changed.provenance.model_validate(metadata)})
    with pytest.raises(errors.ModelOutletValidationError):
        db._validate_update(profile, forged)


def test_registered_sampling_upgrade_passes_guard_without_accepting_wire_edits(database, profile):
    """UI-SESSION-15: permit only the registered v1 protocol normalization."""
    from copy import deepcopy
    from nexent.core.model_service.profiles.protocol_parameters import (
        ensure_outlet_sampling_rules, openai_chat_parameter_rules,
    )

    db, _, errors = database
    data = profile.model_dump(mode="json")
    data["bindings"]["protocol"] = {"ref": "openai_chat_completions", "version": 1}
    rule = next(item for item in openai_chat_parameter_rules() if item["key"] == "temperature")
    rule.update(source={"ref": "openai_chat_protocol_parameters_v1", "version": 1}, visible=False, allowed_scopes=["outlet"])
    data["parameter_rules"].append(rule)
    old = ResolvedModelProfile.model_validate(data)
    normalized = ensure_outlet_sampling_rules(old)
    db._validate_update(old, normalized)
    forged = deepcopy(normalized.parameter_rules)
    next(item for item in forged if item["key"] == "temperature")["api_binding"]["path"] = "/unregistered"
    with pytest.raises(errors.ModelOutletValidationError):
        db._validate_update(old, normalized.model_copy(update={"parameter_rules": forged}))
