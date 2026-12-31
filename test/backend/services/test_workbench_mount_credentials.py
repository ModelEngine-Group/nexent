# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json

import pytest


@pytest.fixture
def storage(monkeypatch):
    from contracts.constants import environment
    from infrastructure import workbench_credentials

    monkeypatch.setattr(environment, "JWT_SECRET", "synthetic-workbench-credential-test-key")
    return workbench_credentials


def config(**values):
    return {"mode": "generic_chat", "skill_mounts": [{"skill_id": 7, "config_values": values}]}


def test_storage_and_projection_preserve_public_fields_while_masking_credentials(storage):
    scope = storage.conversation_mount_scope("owner", 13)
    raw = config(tavily_api_key="synthetic-provider-value", max_results=0, image_filter=False,
                 endpoint="https://test.invalid/?token=fixture-sensitive-value")
    sealed = storage.protect_workbench_config(raw, scope)
    wire = json.dumps(sealed)
    assert "synthetic-provider-value" not in wire
    assert "fixture-sensitive-value" not in wire
    public = config(tavily_api_key="********", max_results=0, image_filter=False, endpoint="********")
    assert storage.public_workbench_config(sealed) == storage.public_workbench_config(raw) == public
    assert storage.open_workbench_config(sealed, scope) == raw
    assert storage.prepare_workbench_config_input(public, sealed, scope) == raw
    assert storage.protect_workbench_config(raw, scope, previous=sealed) == sealed


def test_only_an_existing_mask_is_retained_and_null_clears(storage):
    scope = storage.conversation_mount_scope("owner", 13)
    assert storage.prepare_workbench_config_input(config(tavily_api_key="********"), None, scope) == config()
    old = storage.protect_workbench_config(config(password="old-value", top_k=3), scope)
    edited = storage.prepare_workbench_config_input(config(password=None, top_k=0), old, scope)
    assert storage.open_workbench_config(storage.protect_workbench_config(edited, scope), scope) == edited
    assert storage.public_workbench_config(edited) == config(password=None, top_k=0)


def test_envelope_rejects_other_owners_conversations_or_skills(storage):
    scope = storage.conversation_mount_scope("owner", 13)
    sealed = storage.protect_workbench_config(config(password="value"), scope)
    for alternate in (storage.conversation_mount_scope("other", 13), storage.conversation_mount_scope("owner", 14)):
        with pytest.raises(ValueError, match="scope"):
            storage.open_workbench_config(sealed, alternate)
    sealed["skill_mounts"][0]["skill_id"] = 8
    with pytest.raises(ValueError, match="scope"):
        storage.open_workbench_config(sealed, scope)
