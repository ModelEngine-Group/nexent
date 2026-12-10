# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Verify the inherited records published in the official, flattened catalog."""

from nexent.core.model_service.profiles._models_dev.reader import load_catalog_json
from nexent.core.model_service.profiles.resolver import load_source_catalog


def test_hosted_record_retains_the_published_base_identity_and_effective_limits():
    raw = load_catalog_json()
    hosted = raw["providers"]["alibaba-cn"]["models"]["qwen4-max"]
    assert hosted["canonical_model_id"] == "alibaba/qwen4-max"

    catalog = load_source_catalog()
    entry = catalog.provider_models["alibaba-cn/qwen4-max"]
    assert entry.reference_metadata["canonical_model_id"] == "alibaba/qwen4-max"
    assert entry.capabilities["context"]["combined_window"] == hosted["limit"]["context"]
    assert catalog.models["alibaba/qwen4-max"].identity["name"] == raw["models"]["alibaba/qwen4-max"]["name"]


def test_explicit_compatibility_exception_preserves_prior_base_identity():
    catalog = load_source_catalog()
    entry = catalog.provider_models["volcengine-coding-plan/deepseek-v4-flash"]
    assert entry.reference_metadata["canonical_model_id"] == "deepseek/deepseek-v4-flash"
    assert entry.field_origins["/reference_metadata/canonical_model_id"].mapping.source.file_path == "compatibility.toml"
