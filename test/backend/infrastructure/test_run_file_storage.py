# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from botocore.exceptions import ReadTimeoutError

from agentos.identity import ServicePrincipal
from infrastructure.object_storage import run_files
from nexent.core.tools.upload_to_s3_tool import UploadToS3Tool
from nexent.storage.errors import InvalidInput, ScopeDenied


@pytest.fixture
def storage(monkeypatch):
    provider = Mock()
    factory = Mock(return_value=provider)
    monkeypatch.setattr(run_files, "_configured_environment", lambda: SimpleNamespace(MINIO_DEFAULT_BUCKET="files"))
    monkeypatch.setattr(run_files, "_configured_client", factory)
    return run_files.RunFileStorage(ServicePrincipal("reader", "tenant-a"), "run-a"), provider, factory


def test_workspace_file_download_and_upload_use_exact_keys(storage, tmp_path):
    files, provider, _ = storage
    original = b"owned document"
    source = "attachments/reader/input.txt"
    target = "workspace/reader/run-a/outputs/subdirectory/output.txt"
    body = BytesIO(original)
    provider.head_object.return_value = {"ContentLength": len(original), "ETag": '"source"'}
    provider.get_object.return_value = {"Body": body}
    provider.put_object.side_effect = lambda **kwargs: {"ETag": '"target"'} if kwargs["Body"].read() == original else {}

    path = tmp_path / "input.txt"
    assert files.get_file_size(source) == len(original)
    assert files.download_file(source, str(path), "files")[0]
    assert path.read_bytes() == original
    assert files.upload_file(str(path), target) == (True, f"/files/{target}")

    provider.head_object.assert_called_once_with(Bucket="files", Key=source)
    provider.get_object.assert_called_once_with(Bucket="files", Key=source)
    assert provider.put_object.call_args.kwargs["Key"] == target
    assert provider.put_object.call_args.kwargs["ContentLength"] == len(original)
    assert body.closed
    assert provider.close.call_count == 3


def test_upload_to_s3_uses_runtime_storage_adapter(storage, tmp_path):
    files, provider, _ = storage
    payload = b"generated report\n"
    outputs = tmp_path / "outputs"
    outputs.mkdir()
    (outputs / "report.txt").write_bytes(payload)
    key = "workspace/reader/run-a/outputs/reports/result.txt"
    url = f"s3://files/{key}"

    def put_object(**kwargs):
        assert kwargs["Bucket"] == "files"
        assert kwargs["Key"] == key
        assert kwargs["ContentLength"] == len(payload)
        assert kwargs["Body"].read() == payload
        return {"ETag": '"report"'}

    provider.put_object.side_effect = put_object
    tool = UploadToS3Tool(
        workspace_path=str(tmp_path), minio_client=files, user_id="reader", run_id="run-a",
    )

    result = json.loads(tool.forward(file_path="report.txt", target_filename="reports/result.txt"))

    assert result["status"] == "success"
    assert result["object_name"] == key
    assert result["s3_url"] == result["url"] == url
    assert result["file_size_bytes"] == len(payload)
    provider.put_object.assert_called_once()


def test_upload_fileobj_reads_from_current_position_at_size_limit(storage, monkeypatch):
    files, provider, _ = storage
    stream = BytesIO(b"skip content")
    stream.seek(5)
    monkeypatch.setattr(run_files, "_MAX_FILE_BYTES", 7)
    key = "workspace/reader/run-a/outputs/result.txt"

    def put_object(**kwargs):
        assert kwargs["ContentLength"] == 7
        assert kwargs["Body"].read() == b"content"
        return {"ETag": '"result"'}

    provider.put_object.side_effect = put_object

    assert files.upload_fileobj(stream, key, "files") == (True, f"/files/{key}")
    assert not stream.closed
    provider.put_object.assert_called_once()


@pytest.mark.parametrize(
    ("key", "bucket"),
    [
        pytest.param("workspace/other/run-a/outputs/out", None, id="other-user"),
        pytest.param("workspace/reader/run-b/outputs/out", None, id="other-run"),
        pytest.param("workspace/reader/run-a/outputs/../out", None, id="outside-outputs"),
        pytest.param("workspace/reader/run-a/outputs/out", "foreign", id="other-bucket"),
    ],
)
def test_upload_fileobj_rejects_keys_outside_the_run_grant(storage, key, bucket):
    files, _, factory = storage
    stream = BytesIO(b"content")

    assert files.upload_fileobj(stream, key, bucket) == (False, str(ScopeDenied()))
    assert stream.tell() == 0
    factory.assert_not_called()


def test_upload_fileobj_rejects_oversized_stream_before_writing(storage, monkeypatch):
    files, _, factory = storage
    monkeypatch.setattr(run_files, "_MAX_FILE_BYTES", 6)
    stream = BytesIO(b"content")
    key = "workspace/reader/run-a/outputs/result.txt"

    success, message = files.upload_fileobj(stream, key)

    assert not success
    assert message == str(InvalidInput())
    assert stream.tell() == 0
    factory.assert_not_called()


def test_tool_rejects_out_of_scope_bucket_user_and_output_run(storage, tmp_path):
    files, _, factory = storage
    for key, bucket in [("attachments/other/private.txt", None), ("attachments/reader/input.txt", "foreign"),
                        ("knowledge_base/document.txt", None)]:
        with pytest.raises(ScopeDenied):
            files.get_file_size(key, bucket)
    for key in ("workspace/reader/run-b/outputs/out", "workspace/reader/run-a/outputs/../out"):
        assert not files.upload_file(str(tmp_path / "unused"), key)[0]
    factory.assert_not_called()


def test_failed_transfer_preserves_local_file_and_does_not_retry(storage, tmp_path, monkeypatch):
    files, provider, _ = storage
    path = tmp_path / "input.txt"
    path.write_bytes(b"previous")
    body = BytesIO(b"object grew")
    provider.get_object.return_value = {"Body": body}
    monkeypatch.setattr(run_files, "_MAX_FILE_BYTES", 9)
    assert not files.download_file("attachments/reader/input.txt", str(path))[0]
    assert path.read_bytes() == b"previous"
    assert list(tmp_path.iterdir()) == [path]
    assert body.closed

    provider.put_object.side_effect = ReadTimeoutError(endpoint_url="http://provider.invalid")
    success, message = files.upload_file(str(path), "workspace/reader/run-a/outputs/input.txt")
    assert not success
    assert "outcome is unknown" in message
    assert "provider.invalid" not in message
    assert provider.put_object.call_count == 1
