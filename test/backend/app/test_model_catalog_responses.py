# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Public model catalog responses must distinguish absence from lookup failure."""

import json
from types import SimpleNamespace

import pytest

from management.api.model import management as models


@pytest.mark.asyncio
@pytest.mark.parametrize("route,source,args", [
    (models.get_model_catalog_all, "dump_full_catalog", ()),
    (models.list_model_catalog_providers, "list_catalog_providers", ()),
    (models.list_model_catalog_models, "list_models_by_provider", ("provider", "llm")),
    (models.get_model_catalog_profile, "_catalog_get_model_profile", ("provider", "model")),
])
async def test_public_catalog_distinguishes_lookup_failure(mocker, route, source, args):
    auth = mocker.patch.object(models, "get_current_user_id", return_value="user")
    item = mocker.Mock()
    item.model_dump.return_value = {"name": "model"}
    values = {"dump_full_catalog": {"providers": []}, "list_catalog_providers": [item],
              "list_models_by_provider": ["model"], "_catalog_get_model_profile": item}
    read = mocker.patch.object(models, source, return_value=values[source])
    response = await route(*args)
    assert response.status_code == 200 and json.loads(response.body)["catalog_available"]
    auth.side_effect = ValueError("anonymous")
    read.side_effect = RuntimeError("private details")
    failed = await route(*args)
    assert failed.status_code == (500 if source == "_catalog_get_model_profile" else 200)
    assert json.loads(failed.body)["catalog_available"] is False
    assert b"private details" not in failed.body


@pytest.mark.asyncio
async def test_missing_profile_and_field_spec_failure(mocker):
    auth = mocker.patch.object(models, "get_current_user_id", return_value="user")
    mocker.patch.object(models, "_catalog_get_model_profile", return_value=None)
    response = await models.get_model_catalog_profile("provider", "absent")
    assert response.status_code == 404 and json.loads(response.body)["catalog_available"]
    assert (await models.get_inference_field_specs()).status_code == 200
    auth.side_effect = ValueError("anonymous")
    mocker.patch.object(models, "FIXED_INFERENCE_FIELDS_BY_TYPE", {"llm": [None]})
    failed = await models.get_inference_field_specs()
    assert failed.status_code == 500 and json.loads(failed.body)["data"] == {}


def test_capacity_lookup_is_optional_for_connectivity(mocker):
    request = SimpleNamespace(model_name="model", base_url="https://example.invalid", model_factory="openai",
                              api_key="key", model_type="llm")
    suggest = mocker.patch.object(models, "_suggest_capacity_for_request")
    mocker.patch.object(models, "CAPACITY_SUGGESTION_ENABLED", False)
    assert models._capacity_suggestion_for_model_request(request) is None
    suggest.assert_not_called()
    models.CAPACITY_SUGGESTION_ENABLED = True
    suggest.return_value.model_dump.return_value = {"available": True}
    assert models._capacity_suggestion_for_model_request(request) == {"available": True}
    for error in (ValueError, RuntimeError):
        suggest.side_effect = error("unavailable")
        assert models._capacity_suggestion_for_model_request(request) is None
