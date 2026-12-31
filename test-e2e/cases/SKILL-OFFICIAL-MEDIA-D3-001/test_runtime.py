# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Exercise registered official analysis Tools with real storage and model adapters."""

import base64
import json
import os
from contextlib import contextmanager
from io import BytesIO
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from PIL import Image
from sqlalchemy import select

from runtime.agentos.prepared import analysis
from contracts.errors.exceptions import ValidationError
from contracts.constants import environment
from infrastructure.object_storage import analysis_files
from infrastructure.rdb.mcp_execution_records import ToolInstance
from infrastructure.rdb.model_record import ModelRecord
from infrastructure.rdb.skill_execution_records import SkillInstance
from model_controls.api import CAPABILITY
from model_controls.official_skill import (
    install_official_skill, official_skill_runtime, publish_official_agent, run_official_tool, save_official_skill,
)
from model_controls.profiles import frozen_fixture_profile
from model_controls.provider import Provider
from nexent.core.model_service.profiles.outlet_storage import encode_resolved_model_profile
from nexent.core.model_service.registry import model_service_references
from nexent.storage.minio import MinIOStorageClient
from shared.asset_registry import AssetDependencyError

CASE_ID = "SKILL-OFFICIAL-MEDIA-D3-001"
QUERY = "Analyze the synthetic fixture content."
TEXT = "OWNED_FILE_ANALYSIS_TEXT"
PRIVATE_TEXT = "OTHER_USER_ANALYSIS_TEXT"
MODEL_RESULT = "OWNED_ANALYSIS_RESULT"
MODEL_KEY = "media-model-fixture-only"
DENIAL = "Object is outside the run's read scope"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D3")]


def jpeg(color):
    with BytesIO() as stream:
        Image.new("RGB", (4, 4), color).save(stream, format="JPEG")
        return stream.getvalue()


@contextmanager
def media_storage(monkeypatch):
    endpoint = os.environ.get("NEXENT_TEST_MEDIA_MINIO_URL", "")
    user = os.environ.get("NEXENT_TEST_MEDIA_MINIO_USER")
    password = os.environ.get("NEXENT_TEST_MEDIA_MINIO_PASSWORD")
    if urlsplit(endpoint).hostname not in {"127.0.0.1", "localhost", "::1"} or not user or not password:
        raise AssetDependencyError(
            "services", "official-media-minio", detail="Supply a disposable loopback MinIO endpoint and credentials.",
        )
    bucket = f"official-media-{uuid4().hex}"
    storage = MinIOStorageClient(endpoint, user, password, default_bucket=bucket, secure=endpoint.startswith("https:"))
    reads = []
    monkeypatch.setattr(environment, "MINIO_DEFAULT_BUCKET", bucket)
    monkeypatch.setattr(environment, "MINIO_ENDPOINT", endpoint)
    monkeypatch.setattr(environment, "MINIO_ACCESS_KEY", user)
    monkeypatch.setattr(environment, "MINIO_SECRET_KEY", password)
    configured_client = analysis_files._configured_client

    def observe_client(remaining):
        client = configured_client(remaining)
        fetch = client.get_object

        def observe(**params):
            reads.append((params["Key"], params["Bucket"]))
            return fetch(**params)

        client.get_object = observe
        return client

    monkeypatch.setattr(analysis_files, "_configured_client", observe_client)
    try:
        yield storage.client, bucket, reads
    finally:
        for item in storage.client.list_objects_v2(Bucket=bucket).get("Contents", []):
            storage.client.delete_object(Bucket=bucket, Key=item["Key"])
        storage.client.delete_bucket(Bucket=bucket)
        storage.client.close()


@contextmanager
def analysis_services(monkeypatch):
    extractions = []
    provider = Provider()
    provider.answer = MODEL_RESULT

    def extract(_cleanser, filename, content, *, cancellation_scope=None):
        assert filename.endswith(".txt")
        extractions.append(content)
        return content.decode("utf-8")

    try:
        # The prepared tool now calls a run-bound cleanser, not a DataProcess URL.
        monkeypatch.setattr(analysis.RunTextCleanser, "__call__", extract)
        yield provider, extractions
    finally:
        provider.close()


def analysis_models(runtime, provider, modality):
    tenant, owner = runtime.storage["tenant"], runtime.storage["owner"]
    models = {}
    with runtime.storage["sessions"]() as db:
        for label, kind in (("published", modality), ("draft", modality), ("workbench", modality),
                            ("wrong-type", "vlm" if modality == "llm" else "llm")):
            model = ModelRecord(
                model_repo="", model_name=f"fixture-analysis-{label}", display_name=f"Analysis {label}",
                tenant_id=tenant, model_type=kind, model_factory="OpenAI", base_url=f"{provider.url}/{label}",
                api_key=MODEL_KEY, connect_status="available", max_tokens=16384,
                context_window_tokens=16384, max_input_tokens=15360, max_output_tokens=1024,
                created_by=owner, updated_by=owner,
            )
            db.add(model)
            db.flush()
            if kind == "llm":
                row = {column.name: getattr(model, column.name) for column in model.__table__.columns}
                profile = frozen_fixture_profile(row, CAPABILITY)
                for name, value in encode_resolved_model_profile(
                    profile, registered_references=model_service_references(),
                ).items():
                    setattr(model, name, value)
            models[label] = model.model_id
    return models


def check_model_input(calls, label, modality, content):
    call, = [call for call in calls if call["path"] == f"/v1/{label}/chat/completions"]
    assert call["model"] == f"fixture-analysis-{label}"
    assert QUERY in json.dumps(call["messages"])
    if modality == "vlm":
        encoded, = [
            item["image_url"]["url"] for message in call["messages"] if isinstance(message["content"], list)
            for item in message["content"] if item["type"] == "image_url"
        ]
        assert base64.b64decode(encoded.split(",", 1)[1]) == content
    else:
        assert content.decode("utf-8") in json.dumps(call["messages"])


def verify_media_tool(monkeypatch, tmp_path, core, package, modality, record_property):
    tool = package.replace("-", "_")
    parameter = "image_urls_list" if modality == "vlm" else "file_url_list"
    extension = "jpg" if modality == "vlm" else "txt"
    content = jpeg("green") if modality == "vlm" else TEXT.encode()
    private = jpeg("blue") if modality == "vlm" else PRIVATE_TEXT.encode()
    with (
        media_storage(monkeypatch) as (storage, bucket, reads),
        analysis_services(monkeypatch) as (provider, extractions),
        official_skill_runtime(monkeypatch, tmp_path, core) as runtime,
    ):
        owner = runtime.storage["owner"]
        owned_key = f"attachments/{owner}/fixture.{extension}"
        other_key = f"attachments/{owner}-other/fixture.{extension}"
        storage.put_object(Bucket=bucket, Key=owned_key, Body=content)
        storage.put_object(Bucket=bucket, Key=other_key, Body=private)
        models = analysis_models(runtime, provider, modality)
        skill_id, tool_id = install_official_skill(runtime, package, tool)

        with pytest.raises(ValidationError, match="Selected model is unavailable"):
            save_official_skill(runtime, skill_id, {"selected_model_id": models["wrong-type"]})
        with runtime.storage["sessions"]() as db:
            assert db.scalars(select(ToolInstance).where(ToolInstance.tool_id == tool_id)).all() == []
            assert db.scalars(select(SkillInstance).where(SkillInstance.skill_id == skill_id)).all() == []

        save_official_skill(runtime, skill_id, {"selected_model_id": models["published"]})
        version = publish_official_agent(runtime)
        save_official_skill(runtime, skill_id, {"selected_model_id": models["draft"]})
        mount = {"skill_id": skill_id, "config_values": {"selected_model_id": models["workbench"]}}
        requests = [
            ("published", f"s3://{bucket}/{owned_key}", {"version_no": version}),
            ("workbench", f"/{bucket}/{owned_key}", {"entrypoint": "workbench",
                                                     "workbench": {"mode": "generic_chat", "skill_mounts": [mount]}}),
        ]
        for label, url, request in requests:
            response, executed, wire = run_official_tool(
                runtime, tool, {parameter: [url], "query": QUERY}, MODEL_RESULT, **request,
            )
            assert executed.agent_core == core
            registered, = [item for item in executed.tools if item.name == tool]
            assert registered.params["selected_model_id"] == models[label]
            assert MODEL_RESULT in json.dumps(wire) and MODEL_KEY not in json.dumps(wire)
            assert MODEL_KEY not in response.text
            if label == "workbench":
                assert executed.origin == "SYSTEM" and '"type": "workbench_config_resolved"' in response.text

        denied_urls = [f"s3://{bucket}/{owned_key}", f"/{bucket}/{other_key}"]
        denied, executed, wire = run_official_tool(
            runtime, tool, {parameter: denied_urls, "query": QUERY}, None, version_no=version,
        )
        assert executed.agent_core == core
        assert DENIAL in denied.text or DENIAL in json.dumps(wire)
        private_marker = base64.b64encode(private).decode() if modality == "vlm" else PRIVATE_TEXT
        assert MODEL_RESULT not in denied.text
        assert private_marker not in denied.text and private_marker not in json.dumps(wire)
        assert reads == [(owned_key, bucket), (owned_key, bucket)]
        assert extractions == ([content, content] if modality == "llm" else [])
        model_calls = provider.wire + provider.auxiliary_wire
        assert len(model_calls) == 2
        check_model_input(model_calls, "published", modality, content)
        check_model_input(model_calls, "workbench", modality, content)

        with runtime.storage["sessions"]() as db:
            tools = db.scalars(select(ToolInstance).where(ToolInstance.tool_id == tool_id)).all()
            assert len(tools) == 2 and all(row.enabled and row.agent_id == runtime.agent_id for row in tools)
            assert {row.version_no: row.params["selected_model_id"] for row in tools} == {
                0: models["draft"], version: models["published"],
            }
            skills = db.scalars(select(SkillInstance).where(SkillInstance.skill_id == skill_id)).all()
            assert {row.version_no for row in skills} == {0, version} and len(skills) == 2
            assert all(row.enabled and row.agent_id == runtime.agent_id and row.uses_shared_tool_config
                       and row.config_values is None for row in skills)

        record_property("analysis_boundary", json.dumps({
            "package": package, "core": core, "models": [models["published"], models["workbench"]],
            "file_reads": len(reads), "extractions": len(extractions), "model_calls": len(model_calls),
            "denied_file_reads": 0,
        }))


@pytest.mark.parametrize("core", ["smolagents", "jiuwen"])
def test_official_image_analysis_uses_pinned_vlm(monkeypatch, tmp_path, core, record_property):
    verify_media_tool(monkeypatch, tmp_path, core, "analyze-image", "vlm", record_property)


@pytest.mark.parametrize("core", ["smolagents", "jiuwen"])
def test_official_text_analysis_uses_pinned_llm(monkeypatch, tmp_path, core, record_property):
    verify_media_tool(monkeypatch, tmp_path, core, "analyze-text-file", "llm", record_property)
