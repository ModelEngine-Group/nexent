# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Default naming remains available after standalone prompt generation retires."""

import pytest

from contracts.agent import requests as model
from management.db.models import AgentInfo, TableBase
from management.services.agent import naming


@pytest.mark.parametrize("language", ["zh", "en"])
def test_default_generation_resources_remain_complete(language):
    resource = naming.load_default_generation_prompt(language)

    assert set(resource) == {
        "agent_name_regenerate_system_prompt", "agent_name_regenerate_user_prompt",
        "agent_display_name_regenerate_system_prompt", "agent_display_name_regenerate_user_prompt",
    }
    assert all(isinstance(value, str) and value.strip() for value in resource.values())
    assert resource != naming.load_default_generation_prompt("en" if language == "zh" else "zh")


@pytest.mark.parametrize("language", [None, "", "unknown", "en-US"])
def test_unknown_language_uses_chinese_defaults(language):
    assert naming.load_default_generation_prompt(language) == naming.load_default_generation_prompt("zh")


def test_default_generation_keeps_string_fields_without_mutating_resource(mocker):
    raw = {"AGENT_NAME_REGENERATE_SYSTEM_PROMPT": "Name", "AGENT_NAME_REGENERATE_USER_PROMPT": "Task",
           "metadata": {"version": 1}}
    load = mocker.patch.object(naming, "load_generation_template", return_value=raw)

    assert naming.load_default_generation_prompt("en") == {
        "agent_name_regenerate_system_prompt": "Name", "agent_name_regenerate_user_prompt": "Task",
    }
    load.assert_called_once_with("en")
    assert raw["AGENT_NAME_REGENERATE_SYSTEM_PROMPT"] == "Name"
    assert "agent_name_regenerate_system_prompt" not in raw


def test_missing_default_resource_is_reported(mocker):
    mocker.patch.object(naming, "load_generation_template", side_effect=FileNotFoundError("missing default resource"))

    with pytest.raises(FileNotFoundError, match="missing default resource"):
        naming.load_default_generation_prompt("zh")


@pytest.mark.parametrize("language", ["zh", "en"])
@pytest.mark.parametrize("field", ["name", "display_name"])
@pytest.mark.asyncio
async def test_naming_renders_default_resources_without_private_lookup(mocker, language, field):
    llm = mocker.patch.object(naming, "invoke_chat_prompt", return_value="fresh_name")

    assert await naming.regenerate_agent_value(
        field, "old_name", ["old_name"], "Find deployment documentation", 1, "tenant",
        language=language, agents_cache=[], user_id="actor",
    ) == "fresh_name"
    request = llm.call_args.kwargs
    assert request["user_id"] == "actor"
    assert request["tenant_id"] == "tenant"
    prefix = f"agent_{field}_regenerate"
    templates = naming.load_default_generation_prompt(language)
    assert request["system_prompt"] == templates[f"{prefix}_system_prompt"]
    assert "old_name" in request["user_prompt"]
    assert "Find deployment documentation" in request["user_prompt"]


@pytest.mark.parametrize("request_type", [model.AgentRequest, model.AgentInfoRequest, model.ExportAndImportAgentInfo])
def test_agent_contracts_no_longer_expose_private_template_fields(request_type):
    assert {"prompt_template_id", "prompt_template_name"}.isdisjoint(request_type.model_fields)
    assert {"prompt_template_id", "prompt_template_name"}.isdisjoint(request_type.model_json_schema()["properties"])


def test_legacy_agent_payload_drops_retired_fields():
    request = model.AgentInfoRequest.model_validate({
        "agent_id": 1,
        "name": "Existing_Agent",
        "prompt": "Preserve the saved prompt",
        "prompt_template_id": 42,
        "prompt_template_name": "Private template",
    })

    saved = request.model_dump()
    assert saved["prompt"] == "Preserve the saved prompt"
    assert {"prompt_template_id", "prompt_template_name"}.isdisjoint(saved)


def test_agent_orm_does_not_require_private_template_storage():
    assert {"prompt_template_id", "prompt_template_name"}.isdisjoint(AgentInfo.__table__.columns.keys())
    assert "nexent.ag_prompt_template_t" not in TableBase.metadata.tables
