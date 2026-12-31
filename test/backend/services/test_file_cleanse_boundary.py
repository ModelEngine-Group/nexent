# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""DPR-001/007: preserve text and conversion behavior at the new boundary."""

import hashlib
from io import BytesIO
from time import monotonic
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from agentos.knowledge.protocol import CleanseArtifact, ObjectReference
from contracts.knowledge.cleanse import KnowledgeCleanseRequest
from management.services.file.cleanse.projection import prepare_artifact
from management.services.file.cleanse.executor import CleanseExecutor
from nexent.storage.models import ObjectRef, OperationContext, Revision

from management.services.file.processing.conversion import convert_office_to_pdf


@pytest.fixture(autouse=True)
def _configuration(monkeypatch):
    from management.services.file.cleanse import projection
    from test.backend.configuration.helpers import system_config_snapshot

    monkeypatch.setattr(
        projection, "get_config_snapshot", lambda: system_config_snapshot()
    )


def test_cleansing_uses_structure_only_and_checks_source(mocker):
    source = ObjectReference(
        space="knowledge",
        key="file.txt",
        version="1",
        sha256=hashlib.sha256(b"source").hexdigest(),
    )
    parser = SimpleNamespace(
        file_structure=Mock(
            return_value=([
                {"content": "one", "metadata": {"page_number": 1}},
                {"content": "table", "metadata": {"element_type": "Table", "languages": ["eng"]}},
            ], [])
        )
    )
    value = prepare_artifact(
        b"source", "file.txt", source, "parser-1", parser=parser
    )
    assert value.blocks[0].content == "one"
    assert value.blocks[0].location == {"page_number": 1, "filename": "file.txt"}
    assert value.blocks[1].kind == "table"
    assert value.blocks[1].location["languages"] == ["eng"]
    parser.file_structure.assert_called_once_with(file_data=b"source", filename="file.txt")
    parser.file_structure.reset_mock()
    with pytest.raises(ValueError, match="checksum"):
        prepare_artifact(b"changed", "file.txt", source, "parser-1", parser=parser)
    parser.file_structure.assert_not_called()


def test_multimodal_cleanse_executor_passes_model_type_and_publishes_image_reference():
    content = b"document"
    image = b"image bytes"
    source = ObjectReference(space="files", key="report.docx", version="1", sha256=hashlib.sha256(content).hexdigest())
    request = KnowledgeCleanseRequest(knowledge_id=1, file_id="b" * 32, file_version=0,
        source=source, filename="report.docx", idempotency_key="request", extract_images=True)
    row = {**request.model_dump(include={"knowledge_id", "file_id", "file_version"}),
           "job_id": "c" * 32, "scope_kind": "knowledge", "parser_version": "v1",
           "request_payload": request.model_dump(mode="json")}
    parser = Mock()
    parser.file_structure.return_value = [], [{"image_bytes": image, "position": {"page_number": 2}}]
    objects = Mock()
    objects.stat.return_value = SimpleNamespace(ref=ObjectRef("files", source.key, Revision("1")), size=len(content))
    objects.open_read.return_value = BytesIO(content)
    written = {}

    def put(ref, stream, **_):
        body = stream.read()
        written[ref.key] = body
        return SimpleNamespace(ref=ObjectRef(ref.space, ref.key, Revision("pinned")), sha256=hashlib.sha256(body).hexdigest())

    objects.put.side_effect = put
    result = CleanseExecutor(runtime=parser, objects=objects, parser_version="v1")(
        row, request, context=OperationContext("test-image-cleanse", monotonic() + 10)
    )
    parser.file_structure.assert_called_once_with(file_data=content, filename="report.docx", model_type="multi_embedding")
    block, = CleanseArtifact.model_validate_json(written[result.key]).blocks
    assert block.kind == "image" and written[block.object_ref.key] == image
    assert block.location == {"page_number": 2}


@pytest.mark.parametrize("points", [
    ((1.25, 2.5), (3.75, 4.0)),
    [(1.25, 2.5), (3.75, 4.0)],
    [[1.25, 2.5], [3.75, 4.0]],
])
def test_cleansing_preserves_pdf_coordinates_as_json_arrays(points):
    content = b"pdf"
    source = ObjectReference(
        space="files", key="report.pdf", version="1",
        sha256=hashlib.sha256(content).hexdigest(),
    )
    coordinates = {"points": points, "system": "PixelSpace", "layout_width": 612}
    parser = SimpleNamespace(
        file_structure=Mock(return_value=([
            {"content": "paragraph", "metadata": {"page_number": 2, "coordinates": coordinates}},
        ], [])),
    )

    artifact = prepare_artifact(content, "report.pdf", source, "parser-1", parser=parser)
    restored = CleanseArtifact.model_validate_json(artifact.model_dump_json())

    assert restored.blocks[0].location == {
        "filename": "report.pdf", "page_number": 2,
        "coordinates": {"points": [[1.25, 2.5], [3.75, 4.0]], "system": "PixelSpace", "layout_width": 612},
    }
    assert coordinates["points"] is points

@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["success", "timeout", "failed", "missing_pdf"])
async def test_conversion_keeps_failure_semantics(tmp_path, mocker, outcome):
    import subprocess

    from management.services.file.processing import conversion

    source = tmp_path / "input.docx"
    source.write_bytes(b"fixture")
    if outcome == "success":
        (tmp_path / "input.pdf").write_bytes(b"%PDF")
    process = mocker.patch.object(
        conversion,
        "run_conversion_process",
        return_value=SimpleNamespace(
            returncode=1 if outcome == "failed" else 0, stdout="", stderr="failure"
        ),
    )
    if outcome == "timeout":
        process.side_effect = subprocess.TimeoutExpired("soffice", 1)

    async def blocking(_name, function, *args, **kwargs):
        kwargs.pop("lane", None)
        kwargs.pop("owner", None)
        return function(*args, **kwargs)

    mocker.patch.object(conversion, "run_blocking", side_effect=blocking)
    if outcome == "success":
        assert await convert_office_to_pdf(
            str(source), str(tmp_path), profile_dir=str(tmp_path / "profile")
        ) == str(tmp_path / "input.pdf")
    else:
        with pytest.raises(TimeoutError if outcome == "timeout" else RuntimeError):
            await convert_office_to_pdf(
                str(source), str(tmp_path), profile_dir=str(tmp_path / "profile")
            )
