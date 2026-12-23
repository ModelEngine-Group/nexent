# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from zipfile import ZipFile

import pytest

from runtime.agentos.nl2agent import catalog as nl2agent_catalog
from permission.authorization.tool_access import ToolDenylist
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


@pytest.mark.parametrize("installed", [False, True])
def test_verified_skill_requires_its_installed_manifest(mocker, tmp_path, installed):
    root = tmp_path / "tenant-a" / "search-web-tavily"
    if installed:
        root.mkdir(parents=True)
        (root / "SKILL.md").write_text("guide", encoding="utf-8")
    mocker.patch.object(nl2agent_catalog.environment, "CONTAINER_SKILLS_PATH", str(tmp_path))
    mocker.patch.object(nl2agent_catalog, "get_local_tools_description_zh", return_value={})
    records = {
        "tool_catalog": [{"tool_id": 7, "name": "tavily_search", "source": "local", "is_available": True,
                          "params": []}],
        "skill_catalog": [{"skill_id": 71, "name": "search-web-tavily", "tool_ids": [7],
                           "source": "official"}],
        "mcp_names": set(), "policy": None,
    }
    references = {row["candidate_ref"] for row in nl2agent_catalog.project_creator_catalog(records, "tenant-a")}
    assert ("skill:71" in references) is installed
    assert "tool:7" in references


@pytest.mark.parametrize("exists", [False, True])
def test_installable_catalog_uses_declaration_from_available_archives(mocker, tmp_path, exists):
    archive_dir = tmp_path / "archives"
    mocker.patch.object(nl2agent_catalog.environment, "OFFICIAL_SKILLS_ZIP_PATH", str(archive_dir))
    records = mocker.patch.object(
        nl2agent_catalog, "read_creator_installable_records",
        return_value=([
            {"name": "search-web-tavily", "status": "installable"},
            {"name": "search-web-exa", "status": "installable"},
            {"name": "custom", "status": "installable"},
        ], [], [], ToolDenylist(frozenset(), frozenset())),
    )
    if exists:
        archive_dir.mkdir()
        prefix = "search-web-tavily"
        with ZipFile(archive_dir / f"{prefix}.zip", "w") as bundle:
            bundle.writestr(f"{prefix}/SKILL.md", (
                "---\nname: search-web-tavily\ndescription: Web results\nallowed-tools: [tavily_search]\n---\nGuide"
            ))
        (archive_dir / "ignore.txt").touch()
    result = nl2agent_catalog.load_installable_catalog(42, "tenant-a", "editor")
    records.assert_called_once_with(42, "tenant-a", "editor", ["search-web-tavily"] if exists else [])
    by_name = {row["name"]: row for row in result}
    assert set(by_name) == ({"search-web-tavily", "custom"} if exists else {"custom"})
    if exists:
        assert by_name["search-web-tavily"]["declared_tool_name"] == "tavily_search"
