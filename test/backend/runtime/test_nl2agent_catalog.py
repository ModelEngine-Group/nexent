# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import pytest

from runtime.agentos.nl2agent import catalog as nl2agent_catalog


@pytest.mark.parametrize("local_skill, expected_fields", [
    ("missing", {"exa_api_key": True, "max_results": False}),
    ("schema removed", {}),
    ("schema present", {"local_field": True}),
])
def test_creator_catalog_reads_skill_schema_from_its_available_source(
    monkeypatch, tmp_path, local_skill, expected_fields,
):
    tenant_id = "tenant-a"
    skill_dir = tmp_path / tenant_id / "search-web-exa"
    if local_skill != "missing":
        (skill_dir / "config").mkdir(parents=True)
    if local_skill == "schema present":
        (skill_dir / "config" / "schema.yaml").write_text(
            "local_field:\n  type: string\n  required: true\n", encoding="utf-8",
        )
    monkeypatch.setattr(nl2agent_catalog.environment, "CONTAINER_SKILLS_PATH", str(tmp_path))
    monkeypatch.setattr(nl2agent_catalog.SkillManager, "_instance", None)
    records = {
        "tool_catalog": [], "mcp_names": set(), "policy": None,
        "skill_catalog": [{
            "skill_id": 89, "name": "search-web-exa", "config_values": {"max_results": 5},
            "config_schemas": [
                {"name": "exa_api_key", "type": "string", "required": True},
                {"name": "max_results", "type": "number", "required": False},
            ],
        }],
    }

    candidate, = nl2agent_catalog.project_creator_catalog(records, tenant_id)

    assert candidate["candidate_ref"] == "skill:89"
    assert candidate["form_kind"] == "SKILL_CONFIG"
    assert {field["name"]: field["required"] for field in candidate["config"]} == expected_fields
    if local_skill == "missing":
        assert [field.get("value") for field in candidate["config"]] == [None, 5]
