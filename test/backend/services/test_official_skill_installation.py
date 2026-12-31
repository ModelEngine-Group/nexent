# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Regression coverage for trusted single-tool official ZIP installation."""

import ast
from contextlib import contextmanager, nullcontext
import json
import re
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest
import yaml

from infrastructure.knowledge_tool_parameters import project_knowledge_tool
from infrastructure.official_skill_packages import OFFICIAL_SINGLE_TOOL_PACKAGES, read_official_declaration

PACKAGE = "search-web-tavily"
TENANT = "tenant-1"


def _extract_fixture(content, name, root, *, tenant_id, file_overrides=None, local_skills_dir):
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



@pytest.mark.parametrize("custom_conflict", [False, True])
def test_official_zip_records_the_unique_local_dependency(official_install, skill_modules, mocker, custom_conflict):
    service, transfer = skill_modules
    write, find, create, update, manager, extract, delete = official_install
    write("allowed-tools: [tavily_search]")
    resolve = mocker.patch.object(service.skill_db, "find_available_local_tool_ids", create=True, return_value=[7])
    if custom_conflict:
        find.side_effect = lambda name, tenant: {"source": "custom"} if name == PACKAGE else None
        with pytest.raises(service.AppException, match="custom Skill"):
            transfer.install_skills_from_zip_for_tenant([PACKAGE], TENANT)
        create.assert_not_called()
        update.assert_not_called()
        extract.assert_not_called()
        return
    install_name = PACKAGE

    assert transfer.install_skills_from_zip_for_tenant([PACKAGE], TENANT) == [install_name]

    resolve.assert_called_once_with("tavily_search", TENANT)
    assert create.call_args.args[0]["name"] == install_name
    assert create.call_args.args[0]["tool_ids"] == [7]
    assert create.call_args.kwargs["from_bundle"] is True
    manager.save_skill.assert_not_called()
    extract.assert_called_once()
    update.assert_not_called()
    delete.assert_not_called()


def test_official_zip_refresh_rejects_ambiguous_dependency(official_install, skill_modules, mocker):
    service, transfer = skill_modules
    write, find, create, update, manager, extract, delete = official_install
    find.return_value = {"source": "official", "tool_ids": [7]}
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


@pytest.mark.parametrize("commit_fails", [False, True])
def test_official_refresh_restores_existing_files_if_commit_fails(
    official_install, skill_modules, mocker, tmp_path, commit_fails,
):
    service, transfer = skill_modules
    write, find, create, update, *_ = official_install
    target = tmp_path / "installed" / PACKAGE
    target.mkdir(parents=True)
    previous = target / "SKILL.md"
    previous.write_text("old guide", encoding="utf-8")
    write("allowed-tools: [tavily_search]")
    find.return_value = {"name": PACKAGE, "source": "official"}
    mocker.patch.object(service.skill_db, "find_available_local_tool_ids", return_value=[7])

    @contextmanager
    def transaction():
        yield object()
        if commit_fails:
            raise RuntimeError("commit failed")

    service.get_db_session.side_effect = transaction
    if commit_fails:
        with pytest.raises(RuntimeError, match="commit failed"):
            transfer.install_skills_from_zip_for_tenant([PACKAGE], TENANT)
        assert previous.read_text(encoding="utf-8") == "old guide"
    else:
        assert transfer.install_skills_from_zip_for_tenant([PACKAGE], TENANT) == [PACKAGE]
        assert f"name: {PACKAGE}" in previous.read_text(encoding="utf-8")
    assert update.call_args.args[0] == PACKAGE
    assert update.call_args.kwargs["from_bundle"] is True
    create.assert_not_called()


@pytest.mark.parametrize("trusted_bundle", [True, False], ids=["bundled", "legacy-replacement"])
def test_refreshing_knowledge_skill_preserves_saved_scope_and_credentials(
    official_install, skill_modules, mocker, tmp_path, trusted_bundle,
):
    service, transfer = skill_modules
    _, find, create, update, _, extract, _ = official_install
    name = "search-dify"
    archive_path = tmp_path / f"{name}.zip"
    config_member = f"{name}/config/config.yaml"
    with ZipFile(archive_path, "w") as archive:
        archive.writestr(
            f"{name}/SKILL.md",
            f"---\nname: {name}\ndescription: Search Dify\nallowed-tools: [dify_search]\n---\nNew guide.\n",
        )
        archive.writestr(f"{name}/config/schema.yaml", yaml.safe_dump({
            "index_names": {"type": "array", "required": False},
            "api_key": {"type": "string", "required": True},
            "top_k": {"type": "integer", "required": False},
        }))
        archive.writestr(config_member, yaml.safe_dump({"index_names": [], "api_key": "", "top_k": 3}))
    find.return_value = {
        "name": name, "source": "official", "config_values": {
            "dataset_ids": '["saved"]', "api_key": "saved-key", "obsolete_option": True,
        },
    }
    mocker.patch.object(service.skill_db, "find_available_local_tool_ids", return_value=[7])

    if trusted_bundle:
        assert transfer.install_skills_from_zip_for_tenant([name], TENANT) == [name]
        assert update.call_args.kwargs["from_bundle"] is True
        assert (tmp_path / "installed" / name / "SKILL.md").is_file()
    else:
        extract.side_effect = None
        service.SkillService(tenant_id=TENANT).update_skill_from_file(
            name, archive_path.read_bytes(), "zip", tenant_id=TENANT,
        )
        assert yaml.safe_load(extract.call_args.kwargs["file_overrides"][config_member]) == {
            "index_names": ["saved"], "api_key": "saved-key", "top_k": 3,
        }

    refreshed = update.call_args.args[1]
    assert refreshed["config_values"] == {"index_names": ["saved"], "api_key": "saved-key", "top_k": 3}
    assert {item["name"] for item in refreshed["config_schemas"]} == {"index_names", "api_key", "top_k"}
    create.assert_not_called()


def test_official_status_uses_canonical_name_and_validates_installable_declaration(
    official_install, skill_modules, mocker, tmp_path,
):
    service, transfer = skill_modules
    write, find, *_ = official_install
    write("allowed-tools: [tavily_search]")
    (tmp_path / "search-web-exa.zip").write_bytes(b"invalid zip")
    mocker.patch.object(service.skill_db, "get_skill_by_id", return_value=None)
    row, = transfer.get_official_skills_with_status(tenant_id=TENANT, include_dependency=True)
    assert row["name"] == PACKAGE
    assert row["status"] == "installable"
    assert row["description"] == "Test search"
    assert row["declared_tool_name"] == "tavily_search"

    find.side_effect = lambda name, tenant: (
        {"skill_id": 71, "source": "official"} if name == PACKAGE and tenant == TENANT else None
    )
    manager = mocker.patch.object(transfer, "get_skill_manager").return_value
    manager.resolve_tenant_dir.return_value = str(tmp_path)
    (tmp_path / PACKAGE).mkdir()
    row, = transfer.get_official_skills_with_status(tenant_id=TENANT, include_dependency=True)
    assert (row["name"], row["skill_id"], row["status"]) == (PACKAGE, 71, "installed")
    assert "declared_tool_name" not in row
    find.side_effect = lambda name, tenant: {"source": "custom"} if name == PACKAGE and tenant == TENANT else None
    assert transfer.get_official_skills_with_status(tenant_id=TENANT, include_dependency=True) == []


@pytest.mark.parametrize("registered", [[], [8]])
def test_email_archive_resolves_available_unique_operations(skill_modules, mocker, registered):
    service, _ = skill_modules
    mocker.patch.object(service.skill_db, "find_available_local_tool_ids", side_effect=[[7, 9], registered])
    manifest = {"name": "email-utils", "allowed_tools": ["get_email", "send_email"]}
    if not registered:
        with pytest.raises(service.AppException) as caught:
            service.resolve_official_skill_tool("email-utils", manifest, TENANT)
        assert caught.value.details["reason"] == "missing_local_tool"
    else:
        assert service.resolve_official_skill_tool("email-utils", manifest, TENANT) == [8]
    assert all(item.kwargs == {"available_only": False}
               for item in service.skill_db.find_available_local_tool_ids.call_args_list)


@pytest.mark.parametrize("dependency_available", [False, True])
def test_skill_detail_projects_shared_schema_or_hides_stale_values(skill_modules, mocker, dependency_available):
    service, _ = skill_modules
    from management.services.skill import shared_tool

    record = {"skill_id": 71, "name": PACKAGE, "tenant_id": TENANT, "config_source": "tool",
              "config_values": {"obsolete": "fixture"}}
    mocker.patch.object(service.skill_db, "get_skill_by_id", return_value=record)
    projection = mocker.patch.object(shared_tool, "project_skill_config", return_value={
        "config_values": {"max_results": 0}, "config_schemas": [{"name": "max_results"}],
    })
    if not dependency_available:
        projection.side_effect = service.ResourceBindingError("official_skill_dependency_unavailable")
    result = service.SkillService(tenant_id=TENANT).get_skill_by_id(71)
    assert result["config_values"] == ({"max_results": 0} if dependency_available else {})
    assert result["config_schemas"] == ([{"name": "max_results"}] if dependency_available else [])
    assert record["config_values"] == {"obsolete": "fixture"}


@pytest.mark.parametrize("kind,tenant,content", [
    ("zip", TENANT, b"not a ZIP"),
    ("markdown", TENANT, b"---\nname: search-web-tavily\ndescription: Allowed\n---\nGuide"),
    ("zip_wrong_path", TENANT, b"wrong manifest path"),
    ("zip_parse_error", TENANT, b"malformed manifest"),
    ("zip", None, None),
])
def test_trusted_install_rejects_malformed_archive_without_writing(
    official_install, skill_modules, kind, tenant, content,
):
    service, _ = skill_modules
    _, _, create, update, _, extract, _ = official_install
    if content is None:
        buffer = BytesIO()
        with ZipFile(buffer, "w") as archive:
            archive.writestr(f"{PACKAGE}/SKILL.md", "---\nname: search-web-tavily\ndescription: Test\n---\nGuide")
        content = buffer.getvalue()
    if kind.startswith("zip_"):
        buffer = BytesIO()
        with ZipFile(buffer, "w") as archive:
            path = f"{PACKAGE}/skill.md" if kind == "zip_wrong_path" else f"{PACKAGE}/SKILL.md"
            archive.writestr(path, content)
        content = buffer.getvalue()
        if kind == "zip_parse_error":
            service.SkillLoader.parse.side_effect = ValueError("invalid manifest")
        kind = "zip"
    with pytest.raises(service.AppException) as caught:
        service.SkillService()._save_skill_upload(content, PACKAGE, kind, tenant_id=tenant, user_id=None,
                                                  bundle_name=PACKAGE)
    assert caught.value.details["reason"] == "invalid_official_skill_manifest"
    create.assert_not_called()
    update.assert_not_called()
    extract.assert_not_called()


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
    specs = {field["name"]: field for field in project_knowledge_tool(tool.model_dump(), canonical=True)["params"]}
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
