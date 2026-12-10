# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import hashlib
import json
from pathlib import Path
import shutil
import tomllib

import pytest

from nexent.core.model_service.profiles._models_dev.reader import SourceReadError, load_catalog_json, read_inventory
from nexent.core.model_service.profiles.resolver import load_source_catalog


ROOT = Path(__file__).resolve().parents[4] / "sdk/nexent/core/model_service/profiles"


@pytest.fixture
def catalog_copy(tmp_path):
    root = tmp_path / "profiles"
    shutil.copytree(ROOT, root)
    return root


def _replace_json(root, data):
    target = root / "catalog.json"
    previous = hashlib.sha256(target.read_bytes()).hexdigest()
    target.write_bytes(data)
    manifest = root / "manifest.toml"
    manifest.write_text(manifest.read_text().replace(previous, hashlib.sha256(data).hexdigest()))


def test_nested_model_identity_and_new_models_share_the_locked_snapshot():
    raw = load_catalog_json()
    assert raw is load_catalog_json(ROOT)
    inventory = read_inventory(ROOT)
    by_key = {(source.kind, source.key): source for source in inventory.documents}
    for provider, model in [
        ("alibaba-cn", "qwen4-max"),
        ("volcengine-coding-plan", "glm-5.4"),
        ("zhipuai-coding-plan", "glm-5.4"),
        ("zai-coding-plan", "glm-5.4"),
        ("siliconflow-cn", "deepseek-ai/DeepSeek-V4-Pro"),
    ]:
        doc = by_key["provider_model", f"{provider}/{model}"]
        assert doc.file_path == "catalog.json"
        assert doc.data["name"] == raw["providers"][provider]["models"][model]["name"]
        with pytest.raises(TypeError):
            doc.data["limit"]["context"] = 7


@pytest.mark.parametrize("change,category", [
    ("corrupt_digest", "SOURCE_DIGEST_MISMATCH"),
    ("malformed_json", "SOURCE_JSON_INVALID"),
    ("missing_record", "SOURCE_RECORD_MISSING"),
    ("wrong_identity", "SOURCE_RECORD_INVALID"),
    ("invalid_consumed_value", "SOURCE_VALUE_INVALID"),
])
def test_invalid_catalog_has_sanitized_diagnostic(catalog_copy, change, category):
    root = catalog_copy
    if change == "corrupt_digest":
        (root / "catalog.json").write_text("private content")
    elif change == "malformed_json":
        _replace_json(root, b"{ private content")
    else:
        catalog = load_catalog_json(root)
        if change == "missing_record":
            del catalog["models"]["alibaba/qwen4-max"]
        elif change == "wrong_identity":
            catalog["models"]["alibaba/qwen4-max"]["id"] = "private content"
        else:
            catalog["models"]["alibaba/qwen4-max"]["reasoning"] = "private content"
        _replace_json(root, json.dumps(catalog).encode())
    with pytest.raises(SourceReadError) as error:
        load_source_catalog(root)
    assert error.value.category == category
    assert "private content" not in str(error.value)


def test_missing_catalog_file_fails_closed(catalog_copy):
    (catalog_copy / "catalog.json").unlink()
    with pytest.raises(SourceReadError, match="SOURCE_FILE_UNAVAILABLE"):
        load_catalog_json(catalog_copy)


def test_duplicate_selection_fails_closed(catalog_copy):
    path = catalog_copy / "manifest.toml"
    path.write_text(path.read_text().replace('"alibaba/qwen4-max",', '"alibaba/qwen4-max", "alibaba/qwen4-max",'))
    with pytest.raises(SourceReadError, match="SOURCE_DUPLICATE"):
        read_inventory(catalog_copy)


def test_only_nexent_authored_provider_toml_is_packaged():
    manifest = tomllib.loads((ROOT / "manifest.toml").read_text())
    actual = {str(path.relative_to(ROOT)) for path in (ROOT / "providers").rglob("*.toml")}
    expected = {source["path"] for source in manifest["local_sources"]}
    assert actual == expected == {"providers/tokenpony/provider.toml"}
    assert not list((ROOT / "models").rglob("*.toml"))
