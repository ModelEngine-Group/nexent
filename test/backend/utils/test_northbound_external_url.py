# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Public URL configuration for Agent Cards and attachment proxy links."""

import runpy

import pytest


@pytest.mark.parametrize(
    "value,card_override,file_base",
    [
        (None, "", "http://localhost:5013/api"),
        ("", "", ""),
        ("http://localhost:5013/api", "http://localhost:5013/api", "http://localhost:5013/api"),
        ("https://public.example/team/web/", "https://public.example/team/web", "https://public.example/team/web"),
    ],
)
def test_public_url_override_and_file_fallback(monkeypatch, value, card_override, file_base):
    monkeypatch.setattr("dotenv.load_dotenv", lambda **kwargs: False)
    if value is None:
        monkeypatch.delenv("NORTHBOUND_EXTERNAL_URL", raising=False)
    else:
        monkeypatch.setenv("NORTHBOUND_EXTERNAL_URL", value)

    config = runpy.run_module("contracts.constants.environment", run_name="northbound_configuration_test")
    assert config["CONFIGURED_NORTHBOUND_EXTERNAL_URL"] == card_override
    assert config["NORTHBOUND_EXTERNAL_URL"] == file_base
