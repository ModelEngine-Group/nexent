# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import io
import json
from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
from zipfile import ZipFile

import httpx
import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from management.api.tool import tool_config
from management.services.skill import service as skills, transfer
from management.services.tool import configuration
from nexent.core.tools import idata_search_tool


CASE_ID = "KB-SEARCH-CONTRACT-D2-001"


@pytest.mark.case_id(CASE_ID)
@pytest.mark.stage("D2")
def test_catalog_and_validation_accept_both_contracts(mocker):
    definition = {
        "tool_id": 29, "name": "idata_search", "source": "local", "class_name": "IdataSearchTool",
        "params": [{"name": "dataset_ids", "type": "string", "default": '["alpha","beta"]'}],
        "inputs": '{"question":{"type":"string"}}',
    }
    stored = deepcopy(definition)
    mocker.patch.object(tool_config, "get_current_user_id", return_value=("fixture-user", "fixture-tenant"))
    mocker.patch.object(configuration, "query_all_tools", return_value=[definition])
    mocker.patch.object(configuration, "get_user_email_map", return_value={})
    mocker.patch("management.services.configuration.resource_denylist.load_tool_denylist", return_value=None)
    mocker.patch("management.services.permission.identity.display.enrich_cas_usernames", side_effect=lambda records, _: records)
    requests = []

    def retrieve(request):
        assert request.url.path == "/apiaccess/modelmate/north/machine/v1/retrievals"
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={
            "code": "1",
            "data": {"retrievalData": [{"chunks": [{"content": "beta-result", "datasetId": "beta"}]}]},
        })

    app = FastAPI()
    app.include_router(tool_config.router)
    with httpx.Client(transport=httpx.MockTransport(retrieve)) as provider, TestClient(app) as client:
        mocker.patch.object(idata_search_tool.http_client_manager, "get_sync_client", return_value=provider)
        old = client.get("/tool/list")
        new = client.get("/tool/list", params={"schema_version": 2})
        assert old.status_code == new.status_code == 200
        [old_tool], [new_tool] = old.json(), new.json()
        assert old_tool["tool_id"] == new_tool["tool_id"] == 29
        assert old_tool["params"][0]["default"] == '["alpha","beta"]'
        assert json.loads(old_tool["inputs"]).keys() == {"question"}
        assert new_tool["params"][0]["default"] == ["alpha", "beta"]
        assert new_tool["params"][0]["name"] == "index_names"
        assert json.loads(new_tool["inputs"]).keys() == {"query", "index_names"}

        config = {
            "server_url": "http://fixture.invalid", "api_key": "fixture",
            "user_id": "fixture", "knowledge_space_id": "fixture", "rerank_model_id": "fixture",
        }
        base = {"name": "idata_search", "source": "local"}
        for params, inputs in [
            ({"index_names": ["alpha", "beta"]}, {"query": "policy", "index_names": ["beta"]}),
            ({"dataset_ids": '["alpha","beta"]'}, {"question": "policy", "dataset_ids": '["beta"]'}),
        ]:
            response = client.post("/tool/validate", json={**base, "params": {**config, **params}, "inputs": inputs})
            assert response.status_code == 200, response.text
            assert json.loads(response.json())[0]["text"] == "beta-result"
        assert len(requests) == 2
        assert all(request["question"] == "policy" and request["knowledgeBaseFilter"] == [
            {"knowledgeBaseId": "beta", "metas": []},
        ] for request in requests)

        bad = client.post("/tool/validate", json={
            **base, "params": {**config, "index_names": ["alpha"], "dataset_ids": '["beta"]'},
            "inputs": {"query": "policy"},
        })
        assert bad.status_code == 400
        assert "index_names conflicts with dataset_ids" in bad.json()["detail"]
    assert len(requests) == 2
    assert definition == stored


@pytest.mark.case_id(CASE_ID)
@pytest.mark.stage("D2")
@pytest.mark.parametrize(("package", "old_scope_field"), [
    ("search-knowledge-base", "index_names"), ("search-datamate", "index_names"),
    ("search-dify", "dataset_ids"), ("search-idata", "dataset_ids"),
])
def test_official_refresh_preserves_bound_scope(package, old_scope_field, mocker, tmp_path):
    path = Path.cwd() / "deploy/docker/assets/official-skills-zip" / f"{package}.zip"
    bundle = tmp_path / path.name
    schema_member = f"{package}/config/schema.yaml"
    config_member = f"{package}/config/config.yaml"
    historical = io.BytesIO()
    with ZipFile(path) as current, ZipFile(historical, "w") as old:
        for member in current.namelist():
            raw = current.read(member)
            if member == schema_member:
                schema = yaml.safe_load(raw)
                schema[old_scope_field] = {**schema.pop("index_names"), "type": "string"}
                raw = yaml.safe_dump(schema).encode()
            elif member == config_member:
                config = yaml.safe_load(raw)
                config.pop("index_names")
                config[old_scope_field] = '["saved-default"]'
                raw = yaml.safe_dump(config).encode()
            old.writestr(member, raw)

    record = {}
    manager = mocker.Mock()
    manager.resolve_tenant_dir.return_value = str(tmp_path / "installed")
    from management.services.skill import files

    mocker.patch.object(files, "CONTAINER_SKILLS_PATH", str(tmp_path))
    mocker.patch.object(skills, "get_db_session", return_value=nullcontext(object()))
    mocker.patch.object(skills, "get_skill_manager", return_value=manager)
    mocker.patch.object(skills, "get_config_snapshot", return_value={"MAX_SKILL_UPLOAD_SIZE_MB": 1})
    mocker.patch.object(transfer, "OFFICIAL_SKILLS_ZIP_PATH", str(tmp_path))
    mocker.patch.object(skills.skill_db, "get_skill_by_name", side_effect=lambda *_: record or None)
    mocker.patch.object(skills.skill_db, "get_skill_by_id", return_value=record)
    mocker.patch.object(skills.skill_db, "find_available_local_tool_ids", return_value=[29])

    def persist(data):
        record.update(data, skill_id=17)
        return record

    mocker.patch.object(skills.skill_db, "create_skill", side_effect=lambda data, *args, **kwargs: persist(data))
    mocker.patch.object(skills.skill_db, "update_skill", side_effect=lambda _, data, *args, **kwargs: persist(data))
    mocker.patch.object(skills.SkillService, "_resolve_local_skills_dir_for_overlay", return_value=None)
    mocker.patch.object(skills.SkillService, "_delete_local_skill_files")

    bundle.write_bytes(historical.getvalue())
    assert transfer.install_skills_from_zip_for_tenant([package], "tenant") == [package]
    assert record["config_values"][old_scope_field] == '["saved-default"]'
    binding = {"skill_id": 17, "config_values": {old_scope_field: '["saved-agent"]'}}
    mocker.patch.object(skills.skill_db, "search_skills_for_agent", return_value=[binding])

    bundle.write_bytes(path.read_bytes())
    assert transfer.install_skills_from_zip_for_tenant([package], "tenant") == [package]
    assert record["tool_ids"] == [29]
    assert record["config_values"]["index_names"] == ["saved-default"]
    assert next(field for field in record["config_schemas"] if field["name"] == "index_names")["type"] == "array"
    installed = tmp_path / "installed" / config_member
    assert yaml.safe_load(installed.read_bytes())["index_names"] == []
    [mounted] = skills.SkillService(tenant_id="tenant").get_enabled_skills_for_agent(42, "tenant")
    assert mounted["config_values"]["index_names"] == ["saved-agent"]
    assert binding["config_values"] == {old_scope_field: '["saved-agent"]'}
