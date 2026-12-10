# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import shutil

import pytest

from nexent.core.model_service.profiles._models_dev.reader import ROOT
from nexent.core.model_service.profiles.resolver import load_profile_catalog
from nexent.core.model_service.profiles.supplements import SupplementReadError


def test_packaged_catalog_resolves_nexent_rules_and_removed_provider_entries():
    catalog = load_profile_catalog()
    archived = catalog.provider_models["volcengine-coding-plan/minimax-m3"]
    assert archived.source.reference_metadata["source_origin"]["kind"] == "nexent"
    qwen = catalog.provider_models["alibaba-cn/qwen4-max"]
    assert qwen.capabilities["reasoning"]["controls"][0]["values"] == ("none", "low", "high", "xhigh")
    glm = catalog.provider_models["zhipuai-coding-plan/glm-5.4"]
    assert glm.capabilities["reasoning"]["controls"][0]["values"] == ("low", "high", "max")


def test_changed_supplement_is_rejected(tmp_path):
    root = tmp_path / "profiles"
    shutil.copytree(ROOT, root)
    path = root / "rules/providers/alibaba-cn/models/qwen4-max.toml"
    path.write_text(path.read_text() + "\n# Local modification")
    with pytest.raises(SupplementReadError, match="SUPPLEMENT_HASH_MISMATCH"):
        load_profile_catalog(root)
