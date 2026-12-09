# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Regression coverage for trusted single-tool official ZIP installation."""

import ast
from contextlib import nullcontext
import json
import re
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest
import yaml

from infrastructure.official_skill_packages import OFFICIAL_SINGLE_TOOL_PACKAGES, read_official_declaration

PACKAGE = "search-web-tavily"
TENANT = "tenant-1"


def _extract_fixture(content, name, root, *, tenant_id, file_overrides, local_skills_dir):
    staged = Path(local_skills_dir) / name
    staged.mkdir()
    member = f"{root}/SKILL.md"
    with ZipFile(BytesIO(content)) as archive:
        (staged / "SKILL.md").write_bytes((file_overrides or {}).get(member) or archive.read(member))


@pytest.fixture
def skill_modules():
    from management.services.skill import service, transfer

    return service, transfer


@pytest.fixture
def official_install(mocker, tmp_path, skill_modules):
    service, transfer = skill_modules
    from management.services.skill import files

    mocker.patch.object(files, "CONTAINER_SKILLS_PATH", str(tmp_path))
    archive = tmp_path / f"{PACKAGE}.zip"
    mocker.patch.object(transfer, "OFFICIAL_SKILLS_ZIP_PATH", str(tmp_path))
    repository = service.skill_db
    find_skill = mocker.patch.object(repository, "get_skill_by_name", return_value=None)
    create_skill = mocker.patch.object(repository, "create_skill", side_effect=lambda data, tenant, **kwargs: data.copy())
    update_skill = mocker.patch.object(repository, "update_skill", side_effect=lambda name, data, *args, **kw: data)
    manager = mocker.patch.object(service, "get_skill_manager").return_value
    mocker.patch.object(repository, "find_official_install", create=True, return_value=None)
    mocker.patch.object(service, "get_db_session", return_value=nullcontext(object()))
    mocker.patch.object(service.SkillService, "_local_skills_dir", return_value=str(tmp_path / "installed"))
    mocker.patch.object(service.SkillService, "_resolve_local_skills_dir_for_overlay", return_value=None)
    mocker.patch.object(service.SkillService, "_enrich_configs_from_yaml", side_effect=lambda data: data)
    extract = mocker.patch.object(service.SkillService, "_upload_zip_files", side_effect=lambda *args, **kwargs: _extract_fixture(*args, **kwargs))
    delete = mocker.patch.object(service.SkillService, "_delete_local_skill_files")
    mocker.patch.object(repository, "get_tool_ids_by_names", return_value=[])
    mocker.patch.object(service, "get_config_snapshot", return_value={"MAX_SKILL_UPLOAD_SIZE_MB": 1})

    def parse_manifest(text):
        metadata = yaml.safe_load(text.split("---", 2)[1])
        return {
            "name": metadata["name"],
            "description": metadata["description"],
            "allowed_tools": metadata.get("allowed-tools", []),
        }

    mocker.patch.object(service.SkillLoader, "parse", side_effect=parse_manifest)

    def write_manifest(allowed_tools, *, package=PACKAGE):
        with ZipFile(archive, "w") as skill_zip:
            skill_zip.writestr(
                f"{PACKAGE}/SKILL.md",
                f"---\nname: {package}\ndescription: Test search\n{allowed_tools}\n---\nTest fixture.\n",
            )

    return write_manifest, find_skill, create_skill, update_skill, manager, extract, delete


@pytest.mark.parametrize(
    "allowed_tools,package",
    [
        ("", PACKAGE),
        ("allowed-tools: [tavily_search, exa_search]", PACKAGE),
        ("allowed-tools: tavily_search", PACKAGE),
        ("allowed-tools: [tavily_search]", "unexpected-name"),
    ],
)
def test_official_zip_rejects_invalid_manifest_before_writing(official_install, skill_modules, allowed_tools, package):
    service, transfer = skill_modules
    write, _, create, update, manager, extract, delete = official_install
    write(allowed_tools, package=package)

    with pytest.raises(service.AppException) as caught:
        transfer.install_skills_from_zip_for_tenant([PACKAGE], TENANT)

    assert caught.value.details["reason"] == "invalid_official_skill_manifest"
    create.assert_not_called()
    update.assert_not_called()
    manager.save_skill.assert_not_called()
    extract.assert_not_called()
    delete.assert_not_called()



@pytest.mark.parametrize("alias", [False, True])
def test_official_zip_records_the_unique_local_dependency(official_install, skill_modules, mocker, alias):
    service, transfer = skill_modules
    write, find, create, update, manager, extract, delete = official_install
    write("allowed-tools: [tavily_search]")
    resolve = mocker.patch.object(service.skill_db, "find_available_local_tool_ids", create=True, return_value=[7])
    if alias:
        find.side_effect = lambda name, tenant: {"source": "custom"} if name == PACKAGE else None
    install_name = f"{PACKAGE}_1" if alias else PACKAGE

    assert transfer.install_skills_from_zip_for_tenant([PACKAGE], TENANT) == [install_name]

    resolve.assert_called_once_with("tavily_search", TENANT)
    assert create.call_args.args[0]["name"] == install_name
    assert create.call_args.args[0]["tool_ids"] == [7]
    assert create.call_args.kwargs["official_package"]["name"] == PACKAGE
    manager.save_skill.assert_not_called()
    extract.assert_called_once()
    update.assert_not_called()
    delete.assert_not_called()


def test_official_zip_refresh_rejects_ambiguous_dependency(official_install, skill_modules, mocker):
    service, transfer = skill_modules
    write, find, create, update, manager, extract, delete = official_install
    find.return_value = {"source": "official", "tool_ids": [7]}
    service.skill_db.find_official_install.return_value = PACKAGE
    write("allowed-tools: [tavily_search]")
    mocker.patch.object(service.skill_db, "find_available_local_tool_ids", create=True, return_value=[7, 8])

    with pytest.raises(service.AppException) as caught:
        transfer.install_skills_from_zip_for_tenant([PACKAGE], TENANT)

    assert caught.value.details["reason"] == "ambiguous_local_tool"
    create.assert_not_called()
    update.assert_not_called()
    manager.save_skill.assert_not_called()
    extract.assert_not_called()
    delete.assert_not_called()


@pytest.fixture(scope="module")
def bundled_tool_catalog():
    from management.services.tool.discovery import get_local_tools

    return {tool.name: tool for tool in get_local_tools()}


@pytest.mark.parametrize("name", sorted(OFFICIAL_SINGLE_TOOL_PACKAGES))
def test_official_bundle_matches_registered_tool_contract(name, bundled_tool_catalog):
    directory = Path(__file__).resolve().parents[3] / "deploy/docker/assets/official-skills-zip"
    declaration = read_official_declaration(directory, name)
    assert declaration is not None
    tool = bundled_tool_catalog[declaration["declared_tool_name"]]
    inputs = json.loads(tool.inputs)
    specs = {field["name"]: field for field in tool.params}
    with ZipFile(directory / f"{name}.zip") as archive:
        schema = yaml.safe_load(archive.read(f"{name}/config/schema.yaml"))
        config = yaml.safe_load(archive.read(f"{name}/config/config.yaml"))
        assert set(schema) == set(config) == set(specs)
        for field, metadata in schema.items():
            registered = specs[field]
            assert metadata["type"] == registered["type"]
            assert metadata["required"] is not registered["optional"]
            if "default" in registered:
                assert config[field] == registered["default"]
            else:
                assert config[field] in (None, "", [])
            if "constraints" in registered:
                assert metadata["constraints"] == registered["constraints"]

        for page in ("SKILL.md", "examples.md"):
            guide = archive.read(f"{name}/{page}").decode("utf-8")
            assert "绑定配置" in guide
            source = re.findall(r"<code>(.*?)</code>", guide, re.DOTALL)
            calls = [
                call for block in source for call in ast.walk(ast.parse(block.strip()))
                if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == tool.name
            ]
            assert calls
            for call in calls:
                assert not call.args
                assert {keyword.arg for keyword in call.keywords} <= set(inputs)
                assert {field for field, spec in inputs.items() if not spec.get("nullable")} <= {
                    keyword.arg for keyword in call.keywords
                }
