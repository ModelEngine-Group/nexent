# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Skill archives and parameter round trips keep config values separate from UI hints."""

import ast
from io import BytesIO
from zipfile import ZipFile

import pytest

from management.services.skill import params
from tools.skill import configuration as config


def test_schema_tips_never_change_runtime_values():
    text = """options:
  count: 2  # retries
  enabled: true
  items:
    - name: first  # label
    - 2
    - [one, two]
"""
    plain = config._parse_skill_params_from_config_bytes(text.encode())
    assert plain == {"options": {"count": 2, "enabled": True, "items": [{"name": "first"}, 2, ["one", "two"]]}}
    hints = config._parse_yaml_with_ruamel_merge_eol_comments(text)
    assert "retries" in hints["options"]["count"]
    assert "label" in hints["options"]["items"][0]["name"]
    assert hints["options"]["items"][1] == 2


@pytest.mark.parametrize("raw", [b"bad: [", b"- a\n- b"])
def test_invalid_config_rejected(raw):
    with pytest.raises(config.SkillException):
        config._parse_skill_params_from_config_bytes(raw)


def test_yaml_display_roundtrip():
    original = {"_comment": "internal", "service": {"count": "2 # retries", "enabled": "True",
                "paths": ["name", ["01", "01.5"], {"key": "value"}], "empty": "", "timeout": 10}}
    encoded = params.params_dict_to_roundtrip_yaml_text(original)
    assert "retries" in encoded and "_comment" not in encoded
    result = config._parse_skill_params_from_config_bytes(encoded.encode())
    assert result["service"] == {"count": 2, "enabled": True, "paths": ["name", [1, 1.5], {"key": "value"}],
                                 "empty": "", "timeout": 10}


@pytest.mark.parametrize("loader", ["_parse_yaml_ruamel_plain", "_parse_yaml_with_ruamel_merge_eol_comments"])
@pytest.mark.parametrize("failure", [ImportError, RuntimeError])
def test_yaml_fallback_keeps_schema_and_values(mocker, loader, failure):
    mocker.patch.object(config, loader, side_effect=failure("unavailable"))
    raw = b"label:\n  type: string\n  required: true\n  description: Label\nignored: 1"
    if loader == "_parse_yaml_ruamel_plain":
        assert config._parse_skill_params_from_config_bytes(raw)["label"]["required"] is True
    else:
        entry, = config._parse_skill_schema_from_yaml_bytes(raw)
        assert entry["description_en"] == "Label" and entry["name"] == "label"


def test_archived_scripts_are_parsed_without_executing_code():
    literal = ast.parse('{"a": 1, "nested": {"b": -2}}', mode="eval").body
    assert params._ast_literal_eval(literal) == {"a": 1, "nested": {"b": -2}}
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        archive.writestr("other/scripts/run.py", "parser.add_argument('--foreign')")
        archive.writestr("demo/scripts/_helper.py", "parser.add_argument('--hidden')")
        archive.writestr("demo/scripts/broken.py", "invalid (")
        archive.writestr("demo/scripts/run.py", """
raise RuntimeError("must not run")
parser.add_argument("--count", type=int, help="Quantity", required=True)
parser.add_argument("--count")
parser.add_argument("--help")
parser.add_argument("--items", default=[1, 2])
parser.add_argument("--config", default={"a": 1})
parser.add_argument("--value", default=get_default())
""")
    items = params._get_skill_inputs_from_zip(stream.getvalue(), "demo")
    assert [item["name"] for item in items] == ["count", "items", "config", "value"]
    assert items[0]["required"] and items[0]["description_en"] == "Quantity"
    assert params._get_skill_inputs_from_zip(b"invalid") == []
