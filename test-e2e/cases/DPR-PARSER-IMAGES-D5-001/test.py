# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Probe actual offline service images without mounting product or application data."""

import hashlib
import json
import subprocess
from pathlib import Path
from uuid import uuid4

import pytest


@pytest.mark.stage("D5")
@pytest.mark.case_id("DPR-PARSER-IMAGES-D5-001")
def test_role_parser_images(record_property):
    root = Path(__file__).resolve().parents[3]
    script = Path(__file__).with_name("probe.py").read_text(encoding="utf-8")
    run_id = uuid4().hex
    evidence = {}
    containers = []
    sources = {
        "contracts.constants.environment": "backend/contracts/constants/environment.py",
        "contracts.knowledge.cleanse": "backend/contracts/knowledge/cleanse.py",
        "contracts.knowledge.ingestion": "backend/contracts/knowledge/ingestion.py",
        "management.services.file.local_source_staging": "backend/management/services/file/local_source_staging.py",
        "infrastructure.storage.files.local_source_staging": "infrastructure/storage/files/local_source_staging.py",
        "infrastructure.rdb.local_source_staging": "infrastructure/rdb/local_source_staging.py",
        "management.services.file.cleanse.jobs": "backend/management/services/file/cleanse/jobs.py",
        "management.services.knowledge_base.ingestion.journal": "backend/management/services/knowledge_base/ingestion/journal.py",
        "management.services.knowledge_base.ingestion.coordinator": "backend/management/services/knowledge_base/ingestion/coordinator.py",
        "management.services.knowledge_base.ingestion.dispatch": "backend/management/services/knowledge_base/ingestion/dispatch.py",
        "management.services.knowledge_base.ingestion.admission": "backend/management/services/knowledge_base/ingestion/admission.py",
        "management.services.knowledge_base.ingestion.selection": "backend/management/services/knowledge_base/ingestion/selection.py",
        "tools.knowledge.file_selection": "backend/tools/knowledge/file_selection.py",
        "management.services.file.local_knowledge_source": "backend/management/services/file/local_knowledge_source.py",
        "management.services.file.processing.local_source": "backend/management/services/file/processing/local_source.py",
        "infrastructure.rdb.knowledge_ingestion_dispatch": "infrastructure/rdb/knowledge_ingestion_dispatch.py",
        "runtime.knowledge_base.jobs": "backend/runtime/knowledge_base/jobs.py",
        "infrastructure.rdb.knowledge_file_record": "infrastructure/rdb/knowledge_file_record.py",
        "infrastructure.rdb.knowledge_ingestion": "infrastructure/rdb/knowledge_ingestion.py",
        "infrastructure.storage.knowledge.ingestion": "infrastructure/storage/knowledge/ingestion.py",
        "agentos.protocol": "backend/agentos/protocol.py",
        "contracts.knowledge.tool": "backend/contracts/knowledge/tool.py",
        "infrastructure.storage.knowledge.content": "infrastructure/storage/knowledge/content.py",
        "management.services.knowledge_base.content_authorization": "backend/management/services/knowledge_base/content_authorization.py",
        "management.services.knowledge_base.content": "backend/management/services/knowledge_base/content.py",
        "management.api.file.knowledge_content": "backend/management/api/file/knowledge_content.py",
        "runtime.knowledge_base.content": "backend/runtime/knowledge_base/content.py",
        "management.services.tool.knowledge_validation": "backend/management/services/tool/knowledge_validation.py",
        "management.services.tool.discovery": "backend/management/services/tool/discovery.py",
        "management.services.agent.preparation.knowledge_search": "backend/management/services/agent/preparation/knowledge_search.py",
        "runtime.knowledge_base.tools.sdk": "backend/runtime/knowledge_base/tools/sdk.py",
        "runtime.agentos.prepared.knowledge": "backend/runtime/agentos/prepared/knowledge.py",
        "infrastructure.rdb.model_metadata": "infrastructure/rdb/model_metadata.py",
        "agentos.knowledge.protocol": "backend/agentos/knowledge/protocol.py",
        "management.services.file.processing.parser": "backend/management/services/file/processing/parser.py",
        "management.services.file.cleanse.projection": "backend/management/services/file/cleanse/projection.py",
        "management.services.knowledge_base.tool_files": "backend/management/services/knowledge_base/tool_files.py",
        "infrastructure.storage.knowledge.cleanse": "infrastructure/storage/knowledge/cleanse.py",
        "infrastructure.rdb.cleanse_resources": "infrastructure/rdb/cleanse_resources.py",
        "management.services.file.cleanse.lifespan": "backend/management/services/file/cleanse/lifespan.py",
        "nexent.data_process.core": "sdk/nexent/data_process/core.py",
        "runtime.knowledge_base.ingestion.chunking": "backend/runtime/knowledge_base/ingestion/chunking.py",
        "runtime.adapters.nexent.text_cleanse": "backend/runtime/adapters/nexent/text_cleanse.py",
        "runtime.media.knowledge": "backend/runtime/media/knowledge.py",
        "runtime.knowledge_base.ingestion.image": "backend/runtime/knowledge_base/ingestion/image.py",
        "runtime.knowledge_base.ingestion.text": "backend/runtime/knowledge_base/ingestion/text.py",
        "runtime.knowledge_base.tools.retrieval": "backend/runtime/knowledge_base/tools/retrieval.py",
        "runtime.knowledge_base.search": "backend/runtime/knowledge_base/search.py",
        "runtime.model.inference": "backend/runtime/model/inference.py",
        "infrastructure.object_storage.knowledge": "infrastructure/object_storage/knowledge.py",
        "runtime.knowledge_base.tools.search_tool": "backend/runtime/knowledge_base/tools/search_tool.py",
        "runtime.agentos.routers.tools": "backend/runtime/agentos/routers/tools.py",
        "nexent.core.tools.analyze_text_file_tool": "sdk/nexent/core/tools/analyze_text_file_tool.py",
        "management.services.tool.analysis_validation": "backend/management/services/tool/analysis_validation.py",
        "management.services.file.image_content": "backend/management/services/file/image_content.py",
        "web.server.image_sources": "web/server/image_sources.py",
        "nexent.multi_modal.image_codec": "sdk/nexent/multi_modal/image_codec.py",
        "nexent.multi_modal.image_filter": "sdk/nexent/multi_modal/image_filter.py",
    }
    try:
        for role in ("management", "runtime"):
            tag = f"nexent/nexent-{role}:latest"
            image = subprocess.check_output(
                ["docker", "image", "inspect", "--format", "{{.Id}}", tag],
                text=True,
                timeout=15,
            ).strip()
            name = "nexent-parser-image-" + role + "-" + run_id
            containers.append(name)
            result = subprocess.run(
                [
                    "docker",
                    "run",
                    "-i",
                    "--name",
                    name,
                    "--label",
                    "nexent.test_run=" + run_id,
                    "--network",
                    "none",
                    "-e",
                    "HF_HUB_OFFLINE=1",
                    "--entrypoint",
                    "/opt/backend/.venv/bin/python",
                    image,
                    "-",
                    role,
                ],
                input=script,
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
            )
            assert result.returncode == 0, result.stdout + result.stderr
            record = json.loads(result.stdout.splitlines()[-1])
            assert (
                record["role"] == role
                and record["peer_absent"]
                and record["cpu"]
                and record["nltk_safe"]
            )
            for module, actual_hash in record["source_hashes"].items():
                assert (
                    actual_hash
                    == hashlib.sha256((root / sources[module]).read_bytes()).hexdigest()
                ), module
            if role == "management":
                assert record["models_loaded"] == 2 and record["parsed_files"] == [
                    "input.txt",
                    "input.json",
                    "input.xlsx",
                ]
                assert record["extraction_only"]
                assert record["backbone_tensors_equal"] > 0
                assert record["migrations"] == {
                    path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                    for path in (root / "deploy/sql/migrations").glob("*.sql")
                }
            else:
                assert (
                    record["clip_loaded"]
                    and record["clip_inference"]
                    and record["extraction_absent"]
                )
                assert record["chunks"] > 1
                assert record["json_chunks"] >= 1
            evidence[role] = {"image_id": image, **record}
    finally:
        for name in reversed(containers):
            subprocess.run(
                ["docker", "rm", "-f", "-v", name],
                capture_output=True,
                timeout=15,
                check=True,
            )
    remaining = subprocess.check_output(
        ["docker", "ps", "-aq", "--filter", "label=nexent.test_run=" + run_id],
        text=True,
        timeout=15,
    )
    assert not remaining.strip()
    record_property("parser_service_images", json.dumps(evidence, sort_keys=True))
