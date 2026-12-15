# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""
Unit tests for the file management service.
These tests verify the behavior of file upload, download, and management operations
without actual file system or MinIO connections.
All external services and dependencies are mocked to isolate the tests.
"""

from test.backend.management.import_patching import patch_import_context, patch_import_object_context, patch_imports, set_import_attribute
import importlib
import os
import sys
import types
from contextlib import contextmanager
from types import SimpleNamespace
import pytest
from unittest.mock import patch, MagicMock, AsyncMock, Mock
from pathlib import Path
from io import BytesIO

# Dynamically determine the backend path
current_dir = os.path.dirname(os.path.abspath(__file__))
backend_dir = os.path.abspath(os.path.join(current_dir, "../../../backend"))
sys.path.append(backend_dir)

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException, QuotaExceededError

# Patch environment variables before any imports that might use them
# Environment variables are now configured in conftest.py

# Apply critical patches before importing any modules
# This prevents real AWS/MinIO/Elasticsearch calls during import
patch('botocore.client.BaseClient._make_api_call', return_value={}).start()

# Patch storage factory and MinIO config validation to avoid errors during initialization
# These patches must be started before any imports that use MinioClient
storage_client_mock = MagicMock()
minio_mock = MagicMock()
minio_mock._ensure_bucket_exists = MagicMock()
minio_mock.client = MagicMock()
patch('nexent.storage.storage_client_factory.create_storage_client_from_config', return_value=storage_client_mock).start()
patch('nexent.storage.minio_config.MinIOStorageConfig.validate', lambda self: None).start()
patch('infrastructure.object_storage.client.MinioClient', return_value=minio_mock).start()
patch('infrastructure.object_storage.client.minio_client', minio_mock).start()

# Stub Elasticsearch service module to avoid initializing real client during import
services_stub = types.ModuleType('services')
services_stub.__path__ = []  # Mark as package
sys.modules.setdefault('services', services_stub)

vdb_stub = types.ModuleType('management.services.knowledge_base.service')


class _StubElasticSearchService:
    @staticmethod
    async def list_files(index_name, include_chunks=False, vdb_core=None):
        return {"files": []}

    @staticmethod
    def resolve_knowledge_base_permission(index_name, user_id, tenant_id):
        return "EDIT"


def _stub_get_vector_db_core():
    return None


vdb_stub.ElasticSearchService = _StubElasticSearchService
vdb_stub.get_vector_db_core = _stub_get_vector_db_core
sys.modules['management.services.knowledge_base.service'] = vdb_stub
setattr(services_stub, 'vectordatabase_service', vdb_stub)

knowledge_storage_stub = types.ModuleType('management.services.knowledge_base.storage')
knowledge_storage_stub.resolve_storage_context = MagicMock(return_value=None)
knowledge_storage_stub.resolve_storage_object_access = MagicMock(return_value=False)
knowledge_storage_stub.commit_uploaded_object = MagicMock(return_value={"storage_object_id": 1})
knowledge_storage_stub.compensate_uploaded_objects = MagicMock()
knowledge_storage_stub.get_committed_bytes_by_kb = MagicMock(return_value=0)
knowledge_storage_stub.get_committed_source_bytes_by_paths = MagicMock(return_value=0)
knowledge_storage_stub.get_tenant_committed_source_bytes = MagicMock(return_value=0)
sys.modules['management.services.knowledge_base.storage'] = knowledge_storage_stub
setattr(services_stub, 'knowledge_storage_service', knowledge_storage_stub)


def _stub_create_file_records(specs):
    """Return deterministic lifecycle rows for service tests outside the repository layer."""
    return [
        {
            **spec,
            "file_id": f"test-file-{index}",
            "status": spec.get("status", "UPLOADING"),
        }
        for index, spec in enumerate(specs)
    ]


def _stub_transition_file_record(file_id, **fields):
    """Return an updated lifecycle row without requiring PostgreSQL in service tests."""
    return {
        "file_id": file_id,
        "status": fields.get("status", "UPLOADING"),
        **fields,
    }

# Import the service module after mocking external dependencies
file_management_service = importlib.import_module(
    'management.services.file.service')

upload_files_impl = file_management_service.upload_files_impl
upload_to_minio = file_management_service.upload_to_minio
get_file_url_impl = file_management_service.get_file_url_impl
get_file_stream_impl = file_management_service.get_file_stream_impl
delete_file_impl = file_management_service.delete_file_impl
list_files_impl = file_management_service.list_files_impl

@pytest.fixture(scope="module", autouse=True)
def setup_patches():
    """Setup global patches for the test module"""
    patches = [
        patch('infrastructure.rdb.client.db_client', MagicMock()),
        patch('management.db.file.attachment.minio_client', minio_mock),
        patch('management.db.file.attachment.upload_fileobj', MagicMock()),
        patch('management.db.file.attachment.get_file_url', MagicMock()),
        patch('management.db.file.attachment.get_content_type', MagicMock()),
        patch('management.db.file.attachment.get_file_stream', MagicMock()),
        patch('management.db.file.attachment.delete_file', MagicMock()),
        patch('management.db.file.attachment.list_files', MagicMock()),
        patch_import_context('management.services.file.service.create_file_records',
              side_effect=_stub_create_file_records),
        patch_import_context('management.services.file.service.transition_file_record',
              side_effect=_stub_transition_file_record),
        patch_import_context('management.services.file.service.get_file_size_from_minio', MagicMock(return_value=0)),
        patch_import_context('management.services.file.service.save_upload_file', AsyncMock()),
        patch_import_context('management.services.file.service.upload_semaphore', MagicMock()),
        patch_import_context('management.services.file.service.upload_dir',
              Path("/test/uploads")),
        patch_import_context('management.services.file.service.logger', MagicMock())
    ]

    # Start all patches
    for p in patches:
        p.start()

    yield

    # Stop all patches
    for p in patches:
        p.stop()


@pytest.fixture(autouse=True)
def reset_knowledge_storage_stub():
    """Keep generic MinIO tests outside KB accounting unless they opt in."""
    knowledge_storage_stub.resolve_storage_context.reset_mock(
        return_value=True,
        side_effect=True,
    )
    knowledge_storage_stub.resolve_storage_context.return_value = None


@pytest.fixture(autouse=True)
def _default_system_configuration(monkeypatch):
    from test.backend.configuration.helpers import system_config_snapshot

    monkeypatch.setattr(
        file_management_service,
        "get_config_snapshot",
        lambda: system_config_snapshot(),
    )
    knowledge_storage_stub.resolve_storage_context.return_value = None
    knowledge_storage_stub.commit_uploaded_object.reset_mock(
        return_value=True,
        side_effect=True,
    )
    knowledge_storage_stub.commit_uploaded_object.return_value = {"storage_object_id": 1}
    knowledge_storage_stub.compensate_uploaded_objects.reset_mock(
        return_value=True,
        side_effect=True,
    )
    knowledge_storage_stub.resolve_storage_object_access.reset_mock(
        return_value=True,
        side_effect=True,
    )
    knowledge_storage_stub.resolve_storage_object_access.return_value = False


class TestUploadFilesImpl:
    """Test cases for upload_files_impl function"""

    @pytest.mark.asyncio
    async def test_knowledge_file_size_validation_handles_fallback_and_oversize(self, monkeypatch):
        """Knowledge uploads measure fallback streams and reject files over the configured limit."""
        from management.services.file.service import (
            _get_upload_size,
            _validate_knowledge_file_sizes,
        )

        file_object = MagicMock()
        file_object.tell.return_value = 0
        file_object.seek.side_effect = [OSError("seek failed"), OSError("restore failed")]
        fallback_upload = MagicMock(size=None, file=file_object)
        fallback_upload.seek = AsyncMock()
        fallback_upload.read = AsyncMock(return_value=b"abc")

        assert await _get_upload_size(fallback_upload) == 3

        from test.backend.configuration.helpers import system_config_snapshot

        monkeypatch.setattr(
            file_management_service,
            "get_config_snapshot",
            lambda: system_config_snapshot(MAX_KNOWLEDGE_FILE_SIZE_MB=2),
        )
        oversized_upload = MagicMock(size=2 * 1024 * 1024 + 1, filename="large.pdf")
        with pytest.raises(AppException) as exc_info:
            await _validate_knowledge_file_sizes([None, oversized_upload])

        assert exc_info.value.error_code == ErrorCode.FILE_TOO_LARGE
        assert exc_info.value.details["limit_bytes"] == 2 * 1024 * 1024

    @pytest.mark.asyncio
    async def test_local_knowledge_upload_validates_size_before_writing(self, monkeypatch):
        """Local knowledge-base uploads reject oversized files before save_upload_file."""
        from test.backend.configuration.helpers import system_config_snapshot

        monkeypatch.setattr(
            file_management_service,
            "get_config_snapshot",
            lambda: system_config_snapshot(MAX_KNOWLEDGE_FILE_SIZE_MB=1),
        )
        oversized_upload = MagicMock(size=1024 * 1024 + 1, filename="large.pdf")
        save_upload = AsyncMock(return_value=True)

        with patch_import_object_context(file_management_service, "save_upload_file", save_upload):
            with pytest.raises(AppException) as exc_info:
                await upload_files_impl(
                    destination="local",
                    file=[oversized_upload],
                    folder="knowledge_base",
                )

        assert exc_info.value.error_code == ErrorCode.FILE_TOO_LARGE
        save_upload.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_upload_files_impl_local_failure(self):
        """Test local file upload failure"""
        # Create mock UploadFile
        mock_file = MagicMock()
        mock_file.filename = "test.txt"

        with patch_import_context('management.services.file.service.save_upload_file', AsyncMock(return_value=False)) as mock_save:
            # Execute
            errors, uploaded_paths, uploaded_names = await upload_files_impl(
                destination="local", file=[mock_file])

            # Assertions
            assert len(errors) == 1
            assert "Failed to save file: test.txt" in errors[0]
            assert uploaded_paths == []
            assert uploaded_names == []

    @pytest.mark.asyncio
    async def test_upload_files_impl_invalid_destination(self):
        """Test upload with invalid destination"""
        mock_file = MagicMock()
        mock_file.filename = "test.txt"

        # Execute and assert exception
        with pytest.raises(Exception) as exc_info:
            await upload_files_impl(destination="invalid", file=[mock_file])

        # Assertions
        assert "Invalid destination. Must be 'local' or 'minio'." in str(
            exc_info.value)

    @pytest.mark.asyncio
    async def test_upload_files_impl_multiple_files_mixed_results(self):
        """Test upload with multiple files having mixed success/failure results"""
        # Create mock UploadFiles
        mock_file1 = MagicMock()
        mock_file1.filename = "test1.txt"
        mock_file1.read = AsyncMock(return_value=b"test content 1")
        mock_file1.seek = AsyncMock()

        mock_file2 = MagicMock()
        mock_file2.filename = "test2.txt"
        mock_file2.read = AsyncMock(return_value=b"test content 2")
        mock_file2.seek = AsyncMock()

        with patch_import_context('management.services.file.service.upload_to_minio', AsyncMock(return_value=[
            {"success": True, "file_name": "test1.txt",
                "object_name": "folder/test1.txt"},
            {"success": False, "file_name": "test2.txt", "error": "Upload failed"}
        ])) as mock_upload:
            # Execute
            errors, uploaded_paths, uploaded_names = await upload_files_impl(
                destination="minio", file=[mock_file1, mock_file2], folder="folder")

            # Assertions
            assert len(errors) == 1
            assert "Failed to upload test2.txt: Upload failed" in errors[0]
            assert len(uploaded_paths) == 1
            assert len(uploaded_names) == 1
            assert uploaded_names[0] == "test1.txt"
            assert uploaded_paths[0] == "folder/test1.txt"

    @pytest.mark.asyncio
    async def test_upload_files_impl_minio_conflict_resolution(self):
        """When index_name is provided, filenames should be made unique against existing ES docs."""
        # Create mock UploadFiles
        mock_file1 = MagicMock()
        mock_file1.filename = "test.txt"
        mock_file2 = MagicMock()
        mock_file2.filename = "doc.pdf"

        # uploaded results echo original names
        minio_return = [
            {"success": True, "file_name": "test.txt",
                "object_name": "folder/test.txt"},
            {"success": True, "file_name": "doc.pdf",
                "object_name": "folder/doc.pdf"},
        ]

        existing = {
            "files": [
                {"file": "test.txt"},
                {"filename": "doc.pdf"},
            ]
        }

        with patch_import_context('management.services.file.service.upload_to_minio', AsyncMock(return_value=minio_return)) as mock_upload, \
                patch_import_context('management.services.file.service.get_vector_db_core', MagicMock()) as mock_vdb_core, \
                patch_import_context('management.services.file.service.ElasticSearchService.list_files', AsyncMock(return_value=existing)) as mock_list:

            errors, uploaded_paths, uploaded_names = await upload_files_impl(
                destination="minio", file=[mock_file1, mock_file2], folder="folder", index_name="kb1")

            assert errors == []
            assert uploaded_paths == ["folder/test.txt", "folder/doc.pdf"]
            # Both collide; expect suffixed names
            assert uploaded_names == ["test_1.txt", "doc_1.pdf"]
            mock_upload.assert_called_once()
            mock_list.assert_called_once()

    @pytest.mark.asyncio
    @contextmanager
    def _minio_kb_upload_patches(self, *, records, minio_results, list_files_payload, transitions, context):
        """Shared mock harness for knowledge-base uploads through upload_files_impl."""
        quota_service = MagicMock()
        quota_service.check_hard_limit.return_value = {"quota_status": "ok"}
        quota_service.check_hard_limit_post_write.return_value = {"quota_status": "ok"}
        quota_module = types.ModuleType("management.services.knowledge_base.quota")
        quota_module.QuotaService = MagicMock(return_value=quota_service)

        def transition(file_id, **kwargs):
            transitions.append((file_id, kwargs))
            current = next(item for item in records if item["file_id"] == file_id)
            current.update(kwargs)
            current["status"] = kwargs.get("status", current.get("status"))
            return dict(current)

        with patch_import_object_context(knowledge_storage_stub, "resolve_storage_context", return_value=context), \
                patch_import_context("management.services.file.service.create_file_records", return_value=records), \
                patch_import_context("management.services.file.service.transition_file_record", side_effect=transition), \
                patch_import_context("management.services.file.service.upload_to_minio", AsyncMock(return_value=minio_results)), \
                patch_import_context("management.services.file.service.get_vector_db_core", MagicMock()), \
                patch_import_context("management.services.file.service.ElasticSearchService.list_files", AsyncMock(return_value=list_files_payload)), \
                patch.dict(sys.modules, {"management.services.knowledge_base.quota": quota_module}):
            yield

    async def test_upload_files_impl_syncs_effective_name_to_successful_lifecycle_record(self):
        """Conflict renaming updates only successful lifecycle rows in a partial batch."""
        records = [
            {"file_id": "fid-a", "object_name": "folder/a.txt", "original_filename": "a.txt", "status": "UPLOADING"},
            {"file_id": "fid-b", "object_name": "folder/b.txt", "original_filename": "b.txt", "status": "UPLOADING"},
        ]
        transitions = []
        context = SimpleNamespace(
            tenant_id="tenant-1",
            knowledge_id=7,
            index_name="kb-1",
            bucket_name="bucket-1",
            ingroup_permission="SHARED",
        )

        with self._minio_kb_upload_patches(
            records=records,
            minio_results=[
                {"success": True, "file_id": "fid-a", "file_name": "a.txt", "object_name": "folder/a.txt", "file_size": 3},
                {"success": False, "file_id": "fid-b", "file_name": "b.txt", "error": "read failed"},
            ],
            list_files_payload={"files": [{"file": "a.txt"}]},
            transitions=transitions,
            context=context,
        ):
            result = await upload_files_impl(
                destination="minio",
                file=[MagicMock(filename="a.txt", size=3), MagicMock(filename="b.txt", size=4)],
                folder="folder",
                index_name="kb-1",
                user_id="user-1",
            )

        assert result[2] == ["a_1.txt"]
        assert records[0]["original_filename"] == "a_1.txt"
        assert records[1]["original_filename"] == "b.txt"
        assert any(
            file_id == "fid-a" and kwargs.get("original_filename") == "a_1.txt"
            for file_id, kwargs in transitions
        )
        assert not any(
            file_id == "fid-b" and "original_filename" in kwargs
            for file_id, kwargs in transitions
        )

    @pytest.mark.asyncio
    async def test_upload_files_impl_conflict_scan_ignores_own_batch_rows(self):
        """The conflict scan must not treat the current batch's lifecycle rows as existing documents.

        list_files merges durable lifecycle rows into the file list, so right after
        create_file_records the upload's own row is visible there. Without the
        batch exclusion every first upload of a name renamed itself to <name>_1.
        """
        records = [
            {"file_id": "fid-a", "object_name": "folder/a.txt", "original_filename": "a.txt", "status": "UPLOADING"},
        ]
        transitions = []
        context = SimpleNamespace(
            tenant_id="tenant-1",
            knowledge_id=7,
            index_name="kb-1",
            bucket_name="bucket-1",
            ingroup_permission="SHARED",
        )

        with self._minio_kb_upload_patches(
            records=records,
            minio_results=[
                {"success": True, "file_id": "fid-a", "file_name": "a.txt", "object_name": "folder/a.txt", "file_size": 3},
            ],
            list_files_payload={"files": [{"file": "a.txt", "file_id": "fid-a"}]},
            transitions=transitions,
            context=context,
        ):
            result = await upload_files_impl(
                destination="minio",
                file=[MagicMock(filename="a.txt", size=3)],
                folder="folder",
                index_name="kb-1",
                user_id="user-1",
            )

        assert result[2] == ["a.txt"]
        assert records[0]["original_filename"] == "a.txt"
        assert not any("original_filename" in kwargs for _, kwargs in transitions)

    @pytest.mark.asyncio
    async def test_upload_files_impl_minio_conflict_resolution_es_exception(self):
        """If ES lookup fails, service should warn and leave names unchanged."""
        mock_file = MagicMock()
        mock_file.filename = "a.txt"

        minio_return = [
            {"success": True, "file_name": "a.txt", "object_name": "folder/a.txt"},
        ]

        with patch_import_context('management.services.file.service.upload_to_minio', AsyncMock(return_value=minio_return)), \
                patch_import_context('management.services.file.service.get_vector_db_core', MagicMock()), \
                patch_import_context('management.services.file.service.ElasticSearchService.list_files', AsyncMock(side_effect=Exception("boom"))), \
                patch_import_context('management.services.file.service.logger') as mock_logger:

            errors, uploaded_paths, uploaded_names = await upload_files_impl(
                destination="minio", file=[mock_file], folder="folder", index_name="kb1")

            assert errors == []
            assert uploaded_paths == ["folder/a.txt"]
            assert uploaded_names == ["a.txt"]
            mock_logger.warning.assert_called()

    @pytest.mark.asyncio
    async def test_upload_files_impl_minio_conflict_resolution_empty_filename(self):
        """Empty uploaded filename should be preserved during conflict resolution."""
        mock_file = MagicMock()
        mock_file.filename = ""

        minio_return = [
            {"success": True, "file_name": "", "object_name": "folder/"},
        ]

        with patch_import_context('management.services.file.service.upload_to_minio', AsyncMock(return_value=minio_return)), \
                patch_import_context('management.services.file.service.get_vector_db_core', MagicMock()), \
                patch_import_context('management.services.file.service.ElasticSearchService.list_files', AsyncMock(return_value={"files": []})):

            errors, uploaded_paths, uploaded_names = await upload_files_impl(
                destination="minio", file=[mock_file], folder="folder", index_name="kb1")

            assert errors == []
            assert uploaded_paths == ["folder/"]
            assert uploaded_names == [""]

    @pytest.mark.asyncio
    async def test_upload_files_impl_does_not_upload_when_lifecycle_batch_creation_fails(self):
        """Lifecycle persistence is a required precondition for KB object upload."""
        mock_file = MagicMock(filename="a.txt", size=3)
        context = SimpleNamespace(
            tenant_id="tenant-1",
            knowledge_id=7,
            index_name="kb-1",
            bucket_name="bucket-1",
            ingroup_permission="SHARED",
        )
        with patch_import_object_context(knowledge_storage_stub, "resolve_storage_context", return_value=context), \
                patch_import_context("management.services.file.service.create_file_records",
                      side_effect=RuntimeError("lifecycle table unavailable")), \
                patch_import_context("management.services.file.service.upload_to_minio", AsyncMock()) as upload_mock:
            with pytest.raises(RuntimeError, match="lifecycle table unavailable"):
                await upload_files_impl(
                    destination="minio",
                    file=[mock_file],
                    folder="folder",
                    index_name="kb-1",
                    user_id="user-1",
                )

        upload_mock.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_upload_files_impl_skips_empty_entry_when_creating_lifecycle_batch(self, monkeypatch):
        """A sparse multipart list must not create a lifecycle row for an empty slot."""
        uploads = [MagicMock(filename="a.txt", size=3), None]
        context = SimpleNamespace(
            tenant_id="tenant-1",
            knowledge_id=7,
            index_name="kb-1",
            bucket_name="bucket-1",
            ingroup_permission="SHARED",
        )
        quota_service = MagicMock()
        quota_service.check_hard_limit.return_value = {"quota_status": "ok"}
        quota_module = types.ModuleType("management.services.knowledge_base.quota")
        quota_module.QuotaService = MagicMock(return_value=quota_service)
        record = {"file_id": "fid-a", "object_name": "folder/a.txt", "status": "UPLOADING"}

        monkeypatch.setitem(sys.modules, "management.services.knowledge_base.quota", quota_module)
        with patch_import_object_context(knowledge_storage_stub, "resolve_storage_context", return_value=context), \
                patch_import_context("management.services.file.service.create_file_records", return_value=[record]) as create_records, \
                patch_import_context("management.services.file.service.transition_file_record", return_value={"file_id": "fid-a", "status": "UPLOADED"}), \
                patch_import_context("management.services.file.service.upload_to_minio", AsyncMock(return_value=[
                    {"success": True, "file_id": "fid-a", "file_name": "a.txt", "object_name": "folder/a.txt"}
                ])):
            result = await upload_files_impl(destination="minio", file=uploads, folder="folder")

        assert result[1] == ["folder/a.txt"]
        specs = create_records.call_args.args[0]
        assert len(specs) == 1
        assert specs[0]["original_filename"] == "a.txt"

    @pytest.mark.asyncio
    async def test_upload_files_impl_rejects_incomplete_lifecycle_batch(self):
        """MinIO must not be called when the repository returns fewer rows than files."""
        upload = MagicMock(filename="a.txt", size=3)
        context = SimpleNamespace(
            tenant_id="tenant-1", knowledge_id=7, index_name="kb-1", bucket_name="bucket-1"
        )
        with patch_import_object_context(knowledge_storage_stub, "resolve_storage_context", return_value=context), \
                patch_import_context("management.services.file.service.create_file_records", return_value=[]), \
                patch_import_context("management.services.file.service.upload_to_minio", AsyncMock()) as upload_mock:
            with pytest.raises(RuntimeError, match="incomplete result"):
                await upload_files_impl(destination="minio", file=[upload], folder="folder")

        upload_mock.assert_not_awaited()

class TestUploadToMinio:
    """Test cases for upload_to_minio function"""

    @pytest.mark.asyncio
    async def test_upload_to_minio_uses_lifecycle_object_and_id(self):
        """Lifecycle identity must be passed through to the storage upload."""
        mock_file = MagicMock()
        mock_file.filename = "test.txt"
        mock_file.read = AsyncMock(return_value=b"test content")
        mock_file.seek = AsyncMock()

        with patch_import_context("management.services.file.service.upload_fileobj", MagicMock(return_value={
            "success": True, "file_name": "test.txt", "object_name": "folder/planned.txt"
        })) as mock_upload:
            results = await upload_to_minio(
                files=[mock_file],
                folder="folder",
                file_records={0: {"file_id": "fid-1", "object_name": "folder/planned.txt"}},
            )

        assert results[0]["file_id"] == "fid-1"
        assert mock_upload.call_args.kwargs["object_name"] == "folder/planned.txt"

    @pytest.mark.asyncio
    async def test_upload_to_minio_upload_exception(self):
        """Test MinIO upload with upload_fileobj exception"""
        # Create mock UploadFile
        mock_file = MagicMock()
        mock_file.filename = "test.txt"
        mock_file.read = AsyncMock(return_value=b"test content")
        mock_file.seek = AsyncMock()

        with patch_import_context('management.services.file.service.upload_fileobj', MagicMock(side_effect=Exception("Upload error"))) as mock_upload, \
                patch_import_context('management.services.file.service.logger', MagicMock()) as mock_logger:
            # Execute
            results = await upload_to_minio(files=[mock_file], folder="folder")

            # Assertions
            assert len(results) == 1
            assert results[0]["success"] is False
            assert results[0]["file_name"] == "test.txt"
            assert results[0]["error"] == "Upload error"
            mock_file.read.assert_called_once()
            # seek is not called when upload_fileobj throws exception
            mock_file.seek.assert_not_called()
            mock_logger.error.assert_called_once()

    @pytest.mark.asyncio
    async def test_upload_to_minio_multiple_files_mixed_results(self):
        """Test MinIO upload with multiple files having mixed success/failure results"""
        # Create mock UploadFiles
        mock_file1 = MagicMock()
        mock_file1.filename = "test1.txt"
        mock_file1.read = AsyncMock(return_value=b"test content 1")
        mock_file1.seek = AsyncMock()

        mock_file2 = MagicMock()
        mock_file2.filename = "test2.txt"
        mock_file2.read = AsyncMock(side_effect=Exception("Read error"))

        with patch_import_context('management.services.file.service.upload_fileobj', MagicMock(return_value={
            "success": True, "file_name": "test1.txt", "object_name": "folder/test1.txt"
        })) as mock_upload, \
                patch_import_context('management.services.file.service.logger', MagicMock()) as mock_logger:
            # Execute
            results = await upload_to_minio(files=[mock_file1, mock_file2], folder="folder")

            # Assertions
            assert len(results) == 2

            # First file success
            assert results[0]["success"] is True
            assert results[0]["file_name"] == "test1.txt"

            # Second file failure
            assert results[1]["success"] is False
            assert results[1]["file_name"] == "test2.txt"
            assert results[1]["error"] == "Read error"

            mock_upload.assert_called_once()  # Only called for successful file
            mock_logger.error.assert_called_once()  # Called for failed file

    @pytest.mark.asyncio
    async def test_upload_to_minio_seek_exception(self):
        """Test MinIO upload with seek exception after successful upload"""
        # Create mock UploadFile
        mock_file = MagicMock()
        mock_file.filename = "test.txt"
        mock_file.read = AsyncMock(return_value=b"test content")
        mock_file.seek = AsyncMock(side_effect=Exception("Seek error"))

        with patch_import_context('management.services.file.service.upload_fileobj', MagicMock(return_value={
            "success": True, "file_name": "test.txt", "object_name": "folder/test.txt"
        })) as mock_upload, \
                patch_import_context('management.services.file.service.logger', MagicMock()) as mock_logger:
            # Execute
            results = await upload_to_minio(files=[mock_file], folder="folder")

            # Assertions
            assert len(results) == 1
            assert results[0]["success"] is False
            assert results[0]["file_name"] == "test.txt"
            assert results[0]["error"] == "Seek error"
            mock_file.read.assert_called_once()
            mock_file.seek.assert_called_once_with(0)
            mock_logger.error.assert_called_once()

class TestGetFileUrlImpl:
    """Test cases for get_file_url_impl function"""

    @pytest.mark.asyncio
    async def test_get_file_url_impl_success(self):
        """Test successful file URL retrieval"""
        # Mock successful result
        mock_result = {
            "success": True,
            "url": "https://example.com/file.txt",
            "expires": 3600
        }

        with patch_import_context('management.services.file.service.get_file_url', MagicMock(return_value=mock_result)) as mock_get_url:
            # Execute
            result = await get_file_url_impl(object_name="test/file.txt", expires=3600)

            # Assertions
            assert result == mock_result
            assert result["success"] is True
            assert result["url"] == "https://example.com/file.txt"
            mock_get_url.assert_called_once_with(
                object_name="test/file.txt", expires=3600, external=False)

    @pytest.mark.asyncio
    async def test_get_file_url_impl_failure(self):
        """Test file URL retrieval failure"""
        # Mock failed result
        mock_result = {
            "success": False,
            "error": "File not found"
        }

        with patch_import_context('management.services.file.service.get_file_url', MagicMock(return_value=mock_result)) as mock_get_url:
            # Execute and assert exception
            with pytest.raises(Exception) as exc_info:
                await get_file_url_impl(object_name="nonexistent/file.txt", expires=3600)

            # Assertions
            assert "File does not exist or cannot be accessed: File not found" in str(
                exc_info.value)
            mock_get_url.assert_called_once_with(
                object_name="nonexistent/file.txt", expires=3600, external=False)

class TestGetFileStreamImpl:
    """Test cases for get_file_stream_impl function"""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("size", [None, 0, 7])
    async def test_failed_stream_distinguishes_missing_from_existing_object(self, mocker, size):
        mocker.patch.object(file_management_service, "get_file_stream", return_value=None)
        probe = mocker.patch.object(file_management_service, "get_file_size_from_minio_strict",
                                    return_value=size)
        with pytest.raises(Exception) as caught:
            await get_file_stream_impl("workspace/owner/report.txt")
        assert isinstance(caught.value, file_management_service.NotFoundException) == (size is None)
        probe.assert_called_once_with("workspace/owner/report.txt")

    @pytest.mark.asyncio
    async def test_failed_stream_preserves_storage_probe_errors(self, mocker):
        mocker.patch.object(file_management_service, "get_file_stream", return_value=None)
        error = PermissionError("storage permission denied")
        mocker.patch.object(file_management_service, "get_file_size_from_minio_strict",
                            side_effect=error)
        with pytest.raises(PermissionError) as caught:
            await get_file_stream_impl("workspace/owner/report.txt")
        assert caught.value is error

    @pytest.mark.asyncio
    async def test_get_file_stream_impl_success(self):
        """Test successful file stream retrieval"""
        # Mock successful result
        mock_file_stream = BytesIO(b"test file content")
        mock_content_type = "text/plain"

        with patch_import_context('management.services.file.service.get_file_stream', MagicMock(return_value=mock_file_stream)) as mock_get_stream, \
                patch_import_context('management.services.file.service.get_content_type', MagicMock(return_value=mock_content_type)) as mock_get_type:
            # Execute
            file_stream, content_type = await get_file_stream_impl(object_name="test/file.txt")

            # Assertions
            assert file_stream == mock_file_stream
            assert content_type == mock_content_type
            mock_get_stream.assert_called_once_with(
                object_name="test/file.txt")
            mock_get_type.assert_called_once_with("test/file.txt")

    @pytest.mark.asyncio
    async def test_get_file_stream_impl_failure(self):
        """Test file stream retrieval failure"""
        # Mock failed result (None file stream)
        with patch_import_context('management.services.file.service.get_file_stream', MagicMock(return_value=None)) as mock_get_stream:
            # Execute and assert exception
            with pytest.raises(Exception) as exc_info:
                await get_file_stream_impl(object_name="nonexistent/file.txt")

            # Assertions
            assert "File not found or failed to read from storage" in str(
                exc_info.value)
            mock_get_stream.assert_called_once_with(
                object_name="nonexistent/file.txt")


class TestGetFileStreamRawImpl:
    """True-streaming open: managed lane, unbuffered body, typed absence."""

    @staticmethod
    def _recording_run_blocking(mocker, calls):
        async def fake_run_blocking(task_name, fn, *args, lane=None, owner=None, **kwargs):
            calls.append({"task_name": task_name, "lane": lane, "owner": owner, "kwargs": kwargs})
            return fn(*args, **kwargs)

        return mocker.patch.object(file_management_service, "run_blocking", side_effect=fake_run_blocking)

    @pytest.mark.asyncio
    async def test_raw_stream_opens_through_managed_control_io_lane(self, mocker):
        calls = []
        self._recording_run_blocking(mocker, calls)
        body = object()
        mocker.patch.object(file_management_service, "get_file_stream_raw", return_value=body)
        mocker.patch.object(file_management_service, "get_content_type", return_value="text/plain")

        stream, content_type = await file_management_service.get_file_stream_raw_impl("test/file.txt")

        assert stream is body  # unbuffered: the raw body itself, not a BytesIO copy
        assert content_type == "text/plain"
        assert calls == [{
            "task_name": "open-storage-file-stream",
            "lane": "control-io",
            "owner": "config",
            "kwargs": {"object_name": "test/file.txt"},
        }]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("size", [None, 0, 7])
    async def test_raw_stream_absence_probe_distinguishes_missing_from_existing(self, mocker, size):
        calls = []
        self._recording_run_blocking(mocker, calls)
        mocker.patch.object(file_management_service, "get_file_stream_raw", return_value=None)
        mocker.patch.object(file_management_service, "get_file_size_from_minio_strict", return_value=size)

        with pytest.raises(Exception) as caught:
            await file_management_service.get_file_stream_raw_impl("workspace/owner/report.txt")

        assert isinstance(caught.value, file_management_service.NotFoundException) == (size is None)
        assert calls[-1]["task_name"] == "probe-storage-file-size"
        assert calls[-1]["lane"] == "control-io"

    @pytest.mark.asyncio
    async def test_raw_stream_preserves_storage_probe_errors(self, mocker):
        calls = []
        self._recording_run_blocking(mocker, calls)
        mocker.patch.object(file_management_service, "get_file_stream_raw", return_value=None)
        error = PermissionError("storage permission denied")
        mocker.patch.object(file_management_service, "get_file_size_from_minio_strict", side_effect=error)

        with pytest.raises(PermissionError) as caught:
            await file_management_service.get_file_stream_raw_impl("workspace/owner/report.txt")
        assert caught.value is error


class TestDeleteFileImpl:
    """Test cases for delete_file_impl function"""

    @pytest.mark.asyncio
    async def test_delete_file_impl_success(self):
        """Test successful file deletion"""
        # Mock successful result
        mock_result = {
            "success": True,
            "message": "File deleted successfully"
        }

        with patch_import_context('management.services.file.service.delete_file', MagicMock(return_value=mock_result)) as mock_delete:
            # Execute
            result = await delete_file_impl(object_name="test/file.txt")

            # Assertions
            assert result == mock_result
            assert result["success"] is True
            assert result["message"] == "File deleted successfully"
            mock_delete.assert_called_once_with(object_name="test/file.txt")

    @pytest.mark.asyncio
    async def test_delete_file_impl_failure(self):
        """Test file deletion failure"""
        # Mock failed result
        mock_result = {
            "success": False,
            "error": "File not found"
        }

        with patch_import_context('management.services.file.service.delete_file', MagicMock(return_value=mock_result)) as mock_delete:
            # Execute and assert exception
            with pytest.raises(Exception) as exc_info:
                await delete_file_impl(object_name="nonexistent/file.txt")

            # Assertions
            assert "File does not exist or deletion failed: File not found" in str(
                exc_info.value)
            mock_delete.assert_called_once_with(
                object_name="nonexistent/file.txt")

    @pytest.mark.asyncio
    async def test_delete_kb_source_requires_same_tenant_ledger_and_releases_charge(self):
        ledger_module = types.ModuleType("management.db.knowledge_base.storage_object")
        ledger_module.get_storage_object = MagicMock(return_value={"storage_object_id": 1})
        storage_module = types.ModuleType("management.services.knowledge_base.storage")
        storage_module.resolve_storage_reference = MagicMock(
            return_value=SimpleNamespace(
                bucket_name="kb-bucket",
                object_name="knowledge_base/doc.pdf",
            )
        )
        storage_module.release_storage_charge = MagicMock(return_value=True)

        with patch.dict(sys.modules, {
            "management.db.knowledge_base.storage_object": ledger_module,
            "management.services.knowledge_base.storage": storage_module,
        }), patch_import_context(
            "management.services.file.service.delete_file",
            return_value={"success": True},
        ) as delete:
            result = await delete_file_impl(
                object_name="knowledge_base/doc.pdf",
                tenant_id="tenant-a",
                updated_by="user-a",
            )

        assert result["success"] is True
        delete.assert_called_once_with(
            object_name="knowledge_base/doc.pdf",
            bucket="kb-bucket",
        )
        storage_module.release_storage_charge.assert_called_once_with(
            tenant_id="tenant-a",
            bucket_name="kb-bucket",
            object_name="knowledge_base/doc.pdf",
            updated_by="user-a",
        )

    @pytest.mark.asyncio
    async def test_delete_kb_source_denies_missing_or_cross_tenant_ledger(self):
        ledger_module = types.ModuleType("management.db.knowledge_base.storage_object")
        ledger_module.get_storage_object = MagicMock(return_value=None)
        storage_module = types.ModuleType("management.services.knowledge_base.storage")
        storage_module.resolve_storage_reference = MagicMock(
            return_value=SimpleNamespace(
                bucket_name="kb-bucket",
                object_name="knowledge_base/doc.pdf",
            )
        )
        storage_module.release_storage_charge = MagicMock()

        with patch.dict(sys.modules, {
            "management.db.knowledge_base.storage_object": ledger_module,
            "management.services.knowledge_base.storage": storage_module,
        }), patch_import_context(
            "management.services.file.service.delete_file",
        ) as delete:
            with pytest.raises(PermissionError, match="not owned"):
                await delete_file_impl(
                    object_name="knowledge_base/doc.pdf",
                    tenant_id="tenant-b",
                )

        delete.assert_not_called()
        storage_module.release_storage_charge.assert_not_called()


class TestListFilesImpl:
    """Test cases for list_files_impl function"""

    @pytest.mark.asyncio
    async def test_list_files_impl_without_limit(self):
        """Test file listing without limit"""
        # Mock file list
        mock_files = [
            {"name": "folder/file1.txt", "size": 1024},
            {"name": "folder/file2.txt", "size": 2048},
            {"name": "folder/file3.txt", "size": 1536}
        ]

        with patch_import_context('management.services.file.service.list_files', MagicMock(return_value=mock_files)) as mock_list:
            # Execute
            result = await list_files_impl(prefix="folder/")

            # Assertions
            assert result == mock_files
            assert len(result) == 3
            mock_list.assert_called_once_with(prefix="folder/")

    @pytest.mark.asyncio
    async def test_list_files_impl_with_limit(self):
        """Test file listing with limit"""
        # Mock file list
        mock_files = [
            {"name": "folder/file1.txt", "size": 1024},
            {"name": "folder/file2.txt", "size": 2048},
            {"name": "folder/file3.txt", "size": 1536},
            {"name": "folder/file4.txt", "size": 512}
        ]

        with patch_import_context('management.services.file.service.list_files', MagicMock(return_value=mock_files)) as mock_list:
            # Execute
            result = await list_files_impl(prefix="folder/", limit=2)

            # Assertions
            assert len(result) == 2
            assert result == mock_files[:2]
            assert result[0]["name"] == "folder/file1.txt"
            assert result[1]["name"] == "folder/file2.txt"
            mock_list.assert_called_once_with(prefix="folder/")


class TestCheckFileAccess:
    """Test cases for check_file_access function"""

    def test_check_file_access_no_user_id_returns_false(self):
        """Access denied when user_id is None or empty"""
        from management.services.file.service import check_file_access

        assert check_file_access("knowledge_base/file.txt", None) is False
        assert check_file_access("attachments/user123/file.txt", "") is False
        assert check_file_access("any/path.txt", None) is False

    def test_check_file_access_knowledge_base_write_uses_storage_resolver(self):
        from management.services.file.service import check_file_access

        assert check_file_access(
            "knowledge_base/file.txt",
            "user123",
            "tenant-a",
            required_permission="DELETE",
        ) is False
        knowledge_storage_stub.resolve_storage_object_access.assert_called_once_with(
            object_name="knowledge_base/file.txt",
            user_id="user123",
            tenant_id="tenant-a",
            required_permission="DELETE",
        )

    def test_check_file_access_denies_asset_owner_write_for_wrong_tenant(self):
        from management.services.file.service import check_file_access
        from contracts.constants.constants import ASSET_OWNER_TENANT_ID

        assert check_file_access(
            "attachments/asset_owner/user1/doc.pdf",
            "user1",
            "regular-tenant",
            required_permission="DELETE",
        ) is False
        knowledge_storage_stub.resolve_storage_object_access.assert_called_once_with(
            object_name="attachments/asset_owner/user1/doc.pdf",
            user_id="user1",
            tenant_id="regular-tenant",
            required_permission="DELETE",
        )

    def test_check_file_access_image_and_skill_file_rules(self):
        from management.services.file.service import check_file_access

        assert check_file_access("images_in_attachments/page.png", "user123") is True
        assert check_file_access(
            "images_in_attachments/page.png", "user123", required_permission="DELETE"
        ) is False
        assert check_file_access("skill-files/user123/result.docx", "user123") is True
        assert check_file_access("skill-files/user123/result.docx", "user456") is False

    def test_check_file_access_batch_forwards_required_permission(self, mocker):
        from management.services.file.service import check_file_access_batch

        check = patch_imports(mocker,
            "management.services.file.service.check_file_access",
            side_effect=[True, False],
        )

        result = check_file_access_batch(
            ["knowledge_base/a.txt", "knowledge_base/b.txt"],
            "user123",
            "tenant-a",
            required_permission="DELETE",
        )

        assert result == {
            "knowledge_base/a.txt": True,
            "knowledge_base/b.txt": False,
        }
        assert check.call_args_list[0].kwargs["required_permission"] == "DELETE"

class TestResolveMinioUploadFolder:
    """Test cases for resolve_minio_upload_folder asset-owner branch."""

    def test_asset_owner_tenant_uses_dedicated_prefix(self):
        from management.services.file.service import resolve_minio_upload_folder
        from contracts.constants.constants import ASSET_OWNER_TENANT_ID

        result = resolve_minio_upload_folder(
            folder="attachments",
            user_id="user123",
            uploader_tenant_id=ASSET_OWNER_TENANT_ID,
        )
        assert result == "attachments/asset_owner/user123"

class TestUploadQuotaEnforcement:
    """Test KB-only accounting, batch enforcement, and compensation."""

    @pytest.fixture(autouse=True)
    def _install_knowledge_storage_stub(self, monkeypatch):
        monkeypatch.setitem(
            sys.modules,
            "management.services.knowledge_base.storage",
            knowledge_storage_stub,
        )

    @staticmethod
    def _quota_module(quota_service):
        module = types.ModuleType("management.services.knowledge_base.quota")
        module.QuotaService = MagicMock(return_value=quota_service)
        return module

    @pytest.mark.asyncio
    async def test_private_kb_upload_checks_user_quota_before_minio_write(
        self, monkeypatch
    ):
        upload = MagicMock(filename="quota.txt", size=128)
        context = SimpleNamespace(
            tenant_id="tenant-id",
            knowledge_id=1,
            index_name="kb-index",
            bucket_name="bucket",
            ingroup_permission="PRIVATE",
        )
        knowledge_storage_stub.resolve_storage_context.return_value = context
        quota_service = MagicMock()
        quota_error = AppException(
            ErrorCode.TENANT_PERSONAL_KB_QUOTA_EXCEEDED,
            "personal quota exceeded",
        )
        quota_service.check_personal_user_quota.side_effect = quota_error

        monkeypatch.setitem(
            sys.modules, "management.services.knowledge_base.quota", self._quota_module(quota_service)
        )
        with patch_import_context(
            "management.services.file.service.upload_to_minio",
            new_callable=AsyncMock,
        ) as upload_to_minio_mock:
            with pytest.raises(AppException) as raised:
                await upload_files_impl(
                    destination="minio",
                    file=[upload],
                    folder="knowledge_base",
                    index_name="kb-index",
                    user_id="user-id",
                    uploader_tenant_id="tenant-id",
                )

        assert raised.value is quota_error
        quota_service.check_personal_user_quota.assert_called_once_with(
            "user-id", 128
        )
        upload_to_minio_mock.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_missing_size_uses_spooled_file_without_reading_body(self, monkeypatch):
        spooled_file = BytesIO(b"spooled-content")
        spooled_file.seek(3)
        upload = MagicMock(filename="spooled.txt", size=None, file=spooled_file)
        upload.read = AsyncMock()
        context = SimpleNamespace(
            tenant_id="tenant-id", knowledge_id=1, index_name="kb-index", bucket_name="bucket"
        )
        knowledge_storage_stub.resolve_storage_context.return_value = context
        quota_service = MagicMock()

        monkeypatch.setitem(
            sys.modules, "management.services.knowledge_base.quota", self._quota_module(quota_service)
        )
        with patch_import_context(
            "management.services.file.service.upload_to_minio",
            AsyncMock(return_value=[]),
        ):
            await upload_files_impl(
                destination="minio",
                file=[upload],
                index_name="kb-index",
                uploader_tenant_id="tenant-id",
            )

        quota_service.check_hard_limit.assert_called_once_with(
            len(b"spooled-content"),
            index_name="kb-index",
        )
        upload.read.assert_not_awaited()
        assert spooled_file.tell() == 3

    @pytest.mark.asyncio
    async def test_zero_declared_size_reads_actual_nonempty_stream(self, monkeypatch):
        upload = MagicMock(filename="zero.txt", size=0)
        upload.read = AsyncMock(return_value=b"actual-content")
        upload.seek = AsyncMock()
        context = SimpleNamespace(
            tenant_id="tenant-id", knowledge_id=1, index_name="kb-index", bucket_name="bucket"
        )
        knowledge_storage_stub.resolve_storage_context.return_value = context
        quota_service = MagicMock()

        monkeypatch.setitem(
            sys.modules, "management.services.knowledge_base.quota", self._quota_module(quota_service)
        )
        with patch_import_context(
            "management.services.file.service.upload_to_minio",
            AsyncMock(return_value=[]),
        ):
            await upload_files_impl(
                destination="minio",
                file=[upload],
                index_name="kb-index",
                uploader_tenant_id="tenant-id",
            )

        quota_service.check_hard_limit.assert_called_once_with(
            len(b"actual-content"),
            index_name="kb-index",
        )
        assert upload.seek.await_args_list[0].args == (0,)
        assert upload.seek.await_args_list[-1].args == (0,)

    @pytest.mark.asyncio
    async def test_complete_batch_quota_error_prevents_minio_write(self, monkeypatch):
        uploads = [
            MagicMock(filename="a.txt", size=300),
            MagicMock(filename="b.txt", size=200),
        ]
        context = SimpleNamespace(
            tenant_id="tenant-id", knowledge_id=1, index_name="kb-index", bucket_name="bucket"
        )
        knowledge_storage_stub.resolve_storage_context.return_value = context
        quota_service = MagicMock()
        quota_error = QuotaExceededError("quota exceeded")
        quota_service.check_hard_limit.side_effect = quota_error

        quota_module = self._quota_module(quota_service)
        monkeypatch.setitem(sys.modules, "management.services.knowledge_base.quota", quota_module)
        with patch_import_context(
            "management.services.file.service.upload_to_minio",
            new_callable=AsyncMock,
        ) as upload_to_minio_mock:
            with pytest.raises(QuotaExceededError) as raised:
                await upload_files_impl(
                    destination="minio",
                    file=uploads,
                    index_name="kb-index",
                    uploader_tenant_id="tenant-id",
                )

        assert raised.value is quota_error
        quota_service.check_hard_limit.assert_called_once_with(
            500,
            index_name="kb-index",
        )
        upload_to_minio_mock.assert_not_awaited()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("failure_stage", ["ledger", "post-check"])
    async def test_failure_compensates_only_new_batch(self, failure_stage, monkeypatch):
        upload = MagicMock(filename="quota.txt", size=128)
        context = SimpleNamespace(
            tenant_id="tenant-id", knowledge_id=1, index_name="kb-index", bucket_name="bucket"
        )
        knowledge_storage_stub.resolve_storage_context.return_value = context
        quota_service = MagicMock()
        failure = RuntimeError(f"{failure_stage} failed")
        if failure_stage == "ledger":
            knowledge_storage_stub.commit_uploaded_object.side_effect = failure
        else:
            quota_service.check_hard_limit_post_write.side_effect = failure
        upload_results = [
            {
                "success": True,
                "file_name": "quota.txt",
                "object_name": "knowledge_base/quota.txt",
            },
            {
                "success": True,
                "file_name": "quota-2.txt",
                "object_name": "knowledge_base/quota-2.txt",
            },
        ]

        monkeypatch.setitem(
            sys.modules, "management.services.knowledge_base.quota", self._quota_module(quota_service)
        )
        with patch_import_context(
            "management.services.file.service.upload_to_minio",
            AsyncMock(return_value=upload_results),
        ):
            with pytest.raises(RuntimeError) as raised:
                await upload_files_impl(
                    destination="minio",
                    file=[upload],
                    index_name="kb-index",
                    uploader_tenant_id="tenant-id",
                )

        assert raised.value is failure
        knowledge_storage_stub.compensate_uploaded_objects.assert_called_once_with(
            context=context,
            object_names=[
                "knowledge_base/quota.txt",
                "knowledge_base/quota-2.txt",
            ],
            updated_by=None,
        )
        expected_invalidations = 1 if failure_stage == "ledger" else 2
        assert quota_service.invalidate_usage_cache.call_count == expected_invalidations
        quota_service.invalidate_usage_cache.assert_called_with("tenant-id")

class TestCheckFileAccessBatch:
    """Test cases for check_file_access_batch function"""

    def test_check_file_access_batch_mixed_permissions(self):
        """Batch returns dict with correct permissions for each object"""
        from management.services.file.service import check_file_access_batch

        object_names = [
            "knowledge_base/file.txt",
            "attachments/user123/doc.pdf",
            "attachments/other/doc.pdf",
            "private/file.txt"
        ]
        result = check_file_access_batch(object_names, "user123")

        assert result["knowledge_base/file.txt"] is True
        assert result["attachments/user123/doc.pdf"] is True
        assert result["attachments/other/doc.pdf"] is False
        assert result["private/file.txt"] is False


class TestValidateS3UrlAccess:
    """Test cases for validate_s3_url_access function"""

    def test_validate_s3_url_access_no_user_id_raises_permission_error(self):
        """PermissionError raised when user_id is None or empty"""
        from management.services.file.service import validate_s3_url_access

        with pytest.raises(PermissionError) as exc_info:
            validate_s3_url_access("knowledge_base/file.txt", None)
        assert "User authentication required" in str(exc_info.value)

        with pytest.raises(PermissionError) as exc_info:
            validate_s3_url_access("knowledge_base/file.txt", "")
        assert "User authentication required" in str(exc_info.value)

    def test_validate_s3_url_access_valid_access_no_exception(self):
        """No exception raised when user has valid access"""
        from management.services.file.service import validate_s3_url_access

        # Should not raise
        validate_s3_url_access("knowledge_base/file.txt", "user123")
        validate_s3_url_access("attachments/user123/file.txt", "user123")

    def test_validate_s3_url_access_invalid_access_raises_permission_error(self):
        """PermissionError raised when user doesn't have access"""
        from management.services.file.service import validate_s3_url_access

        with pytest.raises(PermissionError) as exc_info:
            validate_s3_url_access("attachments/other/file.txt", "user123")
        assert "Access denied" in str(exc_info.value)
        assert "you don't have permission" in str(exc_info.value).lower()


class TestValidateUrlsAccess:
    """Test cases for validate_urls_access function"""

    def test_validate_urls_access_empty_list_no_exception(self):
        """Empty list returns without exception"""
        from management.services.file.service import validate_urls_access

        # Should not raise
        validate_urls_access([], "user123")

    def test_validate_urls_access_none_urls_skipped(self):
        """None or empty strings in list are skipped"""
        from management.services.file.service import validate_urls_access

        # Should not raise
        validate_urls_access([None, "", "knowledge_base/file.txt"], "user123")

    def test_validate_urls_access_http_https_urls_not_validated(self):
        """HTTP/HTTPS URLs are external resources and not subject to MinIO access control"""
        from management.services.file.service import validate_urls_access

        # Should not raise even for inaccessible-looking URLs
        validate_urls_access([
            "https://example.com/file.pdf",
            "http://other.com/doc.docx"
        ], "user123")

    def test_validate_urls_access_s3_url_valid_access_no_exception(self):
        """S3 URL with valid access doesn't raise"""
        from management.services.file.service import validate_urls_access

        # Should not raise
        validate_urls_access(["s3://bucket/knowledge_base/file.txt"], "user123")

    def test_validate_urls_access_invalid_s3_url_format_raises(self):
        """Invalid S3 URL format raises PermissionError"""
        from management.services.file.service import validate_urls_access

        # Missing bucket/key format
        with pytest.raises(PermissionError) as exc_info:
            validate_urls_access(["s3://only-bucket"], "user123")
        assert "Invalid S3 URL format" in str(exc_info.value)

    def test_validate_urls_access_bucket_key_format_valid(self):
        """Path-style URL /bucket/key format with valid access doesn't raise"""
        from management.services.file.service import validate_urls_access

        # Should not raise
        validate_urls_access(["/bucket/knowledge_base/file.txt"], "user123")

    def test_validate_urls_access_bucket_key_format_invalid_access(self):
        """Path-style URL /bucket/key format with invalid access raises"""
        from management.services.file.service import validate_urls_access

        with pytest.raises(PermissionError) as exc_info:
            validate_urls_access(["/bucket/attachments/other/file.txt"], "user123")
        assert "Access denied" in str(exc_info.value)

    def test_validate_urls_access_bucket_key_format_trailing_slash(self):
        """Path-style URL with only bucket (no key) is skipped or handled gracefully"""
        from management.services.file.service import validate_urls_access

        # Single slash bucket - no key
        validate_urls_access(["//bucket"], "user123")  # Starts with //

class TestUploadFilesImplMinioFolderLogic:
    """Test cases for MinIO folder logic in upload_files_impl (lines 199-212)"""

    @pytest.mark.asyncio
    async def test_upload_files_impl_minio_user_isolation_with_user_id(self):
        """When folder is not knowledge_base and user_id provided, uses attachments/{user_id}"""
        from management.services.file.service import upload_files_impl

        mock_file = MagicMock()
        mock_file.filename = "test.txt"
        mock_file.read = AsyncMock(return_value=b"test content")
        mock_file.seek = AsyncMock()

        with patch_import_context('management.services.file.service.upload_to_minio', AsyncMock(return_value=[
            {"success": True, "file_name": "test.txt", "object_name": "attachments/user123/test.txt"}
        ])) as mock_upload:
            errors, uploaded_paths, uploaded_names = await upload_files_impl(
                destination="minio", file=[mock_file], folder="documents", user_id="user123")

            assert errors == []
            # Verify user_id was used to construct attachments/{user_id}
            mock_upload.assert_called_once()
            call_kwargs = mock_upload.call_args[1]
            assert call_kwargs["folder"] == "attachments/user123"

class TestUploadToMinioFolderLogic:
    """Test cases for MinIO folder logic in upload_to_minio (lines 265-296)"""

    @pytest.mark.asyncio
    async def test_upload_to_minio_user_isolation_with_user_id(self):
        """When folder is not knowledge_base and user_id provided, uses attachments/{user_id}"""
        from management.services.file.service import upload_to_minio

        mock_file = MagicMock()
        mock_file.filename = "test.txt"
        mock_file.read = AsyncMock(return_value=b"test content")
        mock_file.seek = AsyncMock()

        with patch_import_context('management.services.file.service.upload_fileobj', MagicMock(return_value={
            "success": True, "file_name": "test.txt", "object_name": "attachments/user456/test.txt"
        })) as mock_upload:
            results = await upload_to_minio(files=[mock_file], folder="documents", user_id="user456")

            assert len(results) == 1
            assert results[0]["success"] is True
            # Verify user_id was used to construct attachments/{user_id}
            mock_upload.assert_called_once()
            call_kwargs = mock_upload.call_args[1]
            assert call_kwargs["prefix"] == "attachments/user456"

class TestEdgeCasesAndErrorHandling:
    """Test cases for edge cases and error handling scenarios"""

    @pytest.mark.asyncio
    async def test_upload_files_impl_with_none_file(self):
        """Test upload_files_impl with None file in list"""
        # Create mock UploadFile
        mock_file = MagicMock()
        mock_file.filename = "test.txt"
        mock_file.read = AsyncMock(return_value=b"test content")
        mock_file.seek = AsyncMock()

        with patch_import_context('management.services.file.service.save_upload_file', AsyncMock(return_value=True)) as mock_save:
            # Execute with None file in the list
            errors, uploaded_paths, uploaded_names = await upload_files_impl(
                destination="local", file=[mock_file, None])

            # Assertions
            assert errors == []
            assert len(uploaded_paths) == 1  # Only one file processed
            assert len(uploaded_names) == 1
            assert uploaded_names[0] == "test.txt"
            mock_save.assert_called_once()


class TestGetLlmModel:
    """Test cases for get_llm_model function"""

    @patch_import_context('management.services.file.service.MODEL_CONFIG_MAPPING', {"llm": "llm_config_key"})
    @patch_import_context('management.services.file.service.MessageObserver')
    @patch_import_context('management.services.file.service.OpenAILongContextModel')
    @patch_import_context('management.services.file.service.get_model_name_from_config')
    @patch_import_context('management.services.file.service.tenant_config_manager')
    def test_get_llm_model_with_missing_config_values(self, mock_tenant_config, mock_get_model_name, mock_openai_model, mock_message_observer):
        """Test get_llm_model with missing config values"""
        from management.services.file.service import get_llm_model

        # Mock tenant config manager with missing values
        mock_config = {
            "base_url": "http://api.example.com"
            # Missing api_key and max_tokens
        }
        mock_tenant_config.get_model_config.return_value = mock_config

        # Mock model name
        mock_get_model_name.return_value = "gpt-4"

        # Mock MessageObserver
        mock_observer_instance = Mock()
        mock_message_observer.return_value = mock_observer_instance

        # Mock OpenAILongContextModel
        mock_model_instance = Mock()
        mock_openai_model.return_value = mock_model_instance

        # Execute
        result = get_llm_model("tenant123")

        # Assertions
        assert result == mock_model_instance
        # Verify that get() is used for missing values (returns None)
        mock_openai_model.assert_called_once()
        call_kwargs = mock_openai_model.call_args[1]
        assert call_kwargs["api_key"] is None
        assert call_kwargs["max_context_tokens"] is None

class TestResolvePreviewFile:
    """Test cases for resolve_preview_file function"""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("object_name,content_type", [
        ("test/document.pdf", "application/pdf"),
        ("test/image.png", "image/png"),
        ("test/image.jpeg", "image/jpeg"),
        ("test/readme.txt", "text/plain"),
        ("test/data.csv", "text/csv"),
        ("test/readme.md", "text/markdown"),
        ("test/data.json", "application/json"),
    ])
    async def test_direct_types_returned_as_is(self, object_name, content_type):
        """PDF, images, and text files resolve to themselves without conversion."""
        from management.services.file.service import resolve_preview_file

        with patch_import_context('management.services.file.service.file_exists', return_value=True), \
             patch_import_context('management.services.file.service.get_file_size_from_minio', return_value=1024), \
             patch_import_context('management.services.file.service.get_content_type', return_value=content_type):

            actual_name, actual_ct, total_size = await resolve_preview_file(object_name)

            assert actual_name == object_name
            assert actual_ct == content_type
            assert total_size == 1024

    @pytest.mark.asyncio
    @pytest.mark.parametrize("extension", ["html", "htm"])
    async def test_html_preview_resolves_original_bytes_as_plain_text(self, extension):
        from management.services.file.service import resolve_preview_file

        object_name = f"attachments/user/report.{extension}"
        with patch_import_context("management.services.file.service.file_exists", return_value=True), \
             patch_import_context("management.services.file.service.get_file_size_from_minio", return_value=1024), \
             patch_import_context("management.services.file.service.get_content_type", return_value="text/html"):
            assert await resolve_preview_file(object_name) == (object_name, "text/plain", 1024)

    @pytest.mark.asyncio
    async def test_office_cache_hit_returns_pdf_path(self):
        """When a valid cached PDF exists, returns converted PDF path without re-converting."""
        from management.services.file.service import resolve_preview_file

        docx_type = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'

        with patch_import_context('management.services.file.service.file_exists', return_value=True), \
             patch_import_context('management.services.file.service.get_file_size_from_minio', side_effect=[2048, 5000]), \
             patch_import_context('management.services.file.service.get_content_type', return_value=docx_type), \
             patch_import_context('management.services.file.service._is_pdf_cache_valid', return_value=True):

            actual_name, actual_ct, total_size = await resolve_preview_file("test/document.docx")

            assert actual_ct == 'application/pdf'
            assert actual_name.endswith('.pdf')
            assert total_size == 5000

    @pytest.mark.asyncio
    async def test_office_cache_miss_triggers_conversion(self):
        """When no valid cache exists, triggers conversion and returns resulting PDF path."""
        from management.services.file.service import resolve_preview_file

        docx_type = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'

        with patch_import_context('management.services.file.service.file_exists', return_value=True), \
             patch_import_context('management.services.file.service.get_file_size_from_minio', side_effect=[2048, 6000]), \
             patch_import_context('management.services.file.service.get_content_type', return_value=docx_type), \
             patch_import_context('management.services.file.service._is_pdf_cache_valid', return_value=False), \
             patch_import_context('management.services.file.service._convert_office_to_cached_pdf',
                   new_callable=AsyncMock) as mock_convert:

            actual_name, actual_ct, total_size = await resolve_preview_file("test/document.docx")

            mock_convert.assert_called_once()
            assert actual_ct == 'application/pdf'
            assert actual_name.endswith('.pdf')
            assert total_size == 6000

    @pytest.mark.asyncio
    async def test_file_too_large_raises_exception(self):
        """Files exceeding FILE_PREVIEW_SIZE_LIMIT raise FileTooLargeException."""
        from management.services.file.service import resolve_preview_file, FILE_PREVIEW_SIZE_LIMIT
        from contracts.errors.exceptions import FileTooLargeException

        oversized = FILE_PREVIEW_SIZE_LIMIT + 1
        with patch_import_context('management.services.file.service.file_exists', return_value=True), \
             patch_import_context('management.services.file.service.get_file_size_from_minio', return_value=oversized):
            with pytest.raises(FileTooLargeException) as exc_info:
                await resolve_preview_file("test/large_file.pdf")

        assert str(FILE_PREVIEW_SIZE_LIMIT // (1024 * 1024)) in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_unsupported_file_type_raises_exception(self):
        """Unsupported content types raise UnsupportedFileTypeException."""
        from management.services.file.service import resolve_preview_file
        from contracts.errors.exceptions import UnsupportedFileTypeException

        with patch_import_context('management.services.file.service.file_exists', return_value=True), \
             patch_import_context('management.services.file.service.get_file_size_from_minio', return_value=1024), \
             patch_import_context('management.services.file.service.get_content_type',
                   return_value='application/octet-stream'):

            with pytest.raises(UnsupportedFileTypeException) as exc_info:
                await resolve_preview_file("test/unknown.bin")

            assert "Unsupported file type for preview" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_missing_direct_preview_file_raises_not_found(self):
        """Missing direct-preview file should raise NotFoundException instead of resolving as empty."""
        from management.services.file.service import resolve_preview_file
        from contracts.errors.exceptions import NotFoundException

        with patch_import_context('management.services.file.service.file_exists', return_value=False):
            with pytest.raises(NotFoundException) as exc_info:
                await resolve_preview_file("test/missing.pdf")

        assert "File not found" in str(exc_info.value)


class TestGetPreviewStream:
    """Unit tests for get_preview_stream function."""

    def test_range_stream_returned_when_start_end_given(self):
        """Returns partial stream when start and end are provided."""
        from management.services.file.service import get_preview_stream

        mock_stream = MagicMock()
        with patch_import_context('management.services.file.service.get_file_range',
                   return_value=mock_stream) as mock_get:
            result = get_preview_stream("test/document.pdf", start=0, end=1023)
            assert result is mock_stream
            mock_get.assert_called_once_with("test/document.pdf", 0, 1023)

    def test_raises_not_found_when_stream_is_none(self):
        """Raises NotFoundException when no-range stream source returns None."""
        from management.services.file.service import get_preview_stream
        from contracts.errors.exceptions import NotFoundException

        with patch_import_context('management.services.file.service.get_file_stream_raw', return_value=None):
            with pytest.raises(NotFoundException) as exc_info:
                get_preview_stream("test/missing.pdf")

            assert "File not found" in str(exc_info.value)

    def test_raises_value_error_when_only_one_range_bound_provided(self):
        """Raises ValueError when start and end are not provided together."""
        from management.services.file.service import get_preview_stream

        with pytest.raises(ValueError) as exc_info:
            get_preview_stream("test/document.pdf", start=0)

        assert "provided together" in str(exc_info.value)


class TestIsPdfCacheValid:
    """Unit tests for _is_pdf_cache_valid helper."""

    def test_returns_true_when_cache_exists_and_readable(self):
        """Returns True when file exists and range read succeeds."""
        from management.services.file.service import _is_pdf_cache_valid

        mock_stream = MagicMock()
        with patch_import_context('management.services.file.service.file_exists', return_value=True), \
             patch_import_context('management.services.file.service.get_file_range', return_value=mock_stream):
            assert _is_pdf_cache_valid("preview/converted/doc_abc12345.pdf") is True
            mock_stream.close.assert_called_once()

    def test_still_returns_true_when_close_fails(self):
        """close() failures should be logged and not change validity result."""
        from management.services.file.service import _is_pdf_cache_valid

        mock_stream = MagicMock()
        mock_stream.close.side_effect = RuntimeError("close failed")

        with patch_import_context('management.services.file.service.file_exists', return_value=True), \
             patch_import_context('management.services.file.service.get_file_range', return_value=mock_stream), \
             patch_import_context('management.services.file.service.logger') as mock_logger:
            assert _is_pdf_cache_valid("preview/converted/doc_abc12345.pdf") is True
            mock_stream.close.assert_called_once()
            mock_logger.warning.assert_called()

    def test_returns_true_when_close_attribute_is_not_callable(self):
        """Non-callable close attributes should be ignored and still count as valid cache."""
        from management.services.file.service import _is_pdf_cache_valid

        mock_stream = types.SimpleNamespace(close="not-callable")

        with patch_import_context('management.services.file.service.file_exists', return_value=True), \
             patch_import_context('management.services.file.service.get_file_range', return_value=mock_stream):
            assert _is_pdf_cache_valid("preview/converted/doc_abc12345.pdf") is True

    def test_returns_false_when_file_not_exist(self):
        """Returns False immediately when the cached file does not exist."""
        from management.services.file.service import _is_pdf_cache_valid

        with patch_import_context('management.services.file.service.file_exists', return_value=False):
            assert _is_pdf_cache_valid("preview/converted/doc_abc12345.pdf") is False

    def test_deletes_and_returns_false_when_cache_corrupted(self):
        """Deletes corrupted cache and returns False when range read returns None."""
        from management.services.file.service import _is_pdf_cache_valid

        with patch_import_context('management.services.file.service.file_exists', return_value=True), \
             patch_import_context('management.services.file.service.get_file_range', return_value=None), \
             patch_import_context('management.services.file.service.delete_file') as mock_delete:
            assert _is_pdf_cache_valid("preview/converted/doc_abc12345.pdf") is False
            mock_delete.assert_called_once_with("preview/converted/doc_abc12345.pdf")


class TestConvertOfficeToCachedPdf:
    """Unit tests for _convert_office_to_cached_pdf helper."""

    @pytest.mark.asyncio
    async def test_full_conversion_success(self):
        """Happy path: calls data-process, copies result, deletes temp, returns None."""
        from management.services.file.service import _convert_office_to_cached_pdf

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.text = ""

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)

        mock_http_ctx = MagicMock()
        mock_http_ctx.__aenter__ = AsyncMock(return_value=mock_client)
        mock_http_ctx.__aexit__ = AsyncMock(return_value=False)

        with patch_import_context('management.services.file.service._is_pdf_cache_valid', return_value=False), \
             patch('httpx.AsyncClient', return_value=mock_http_ctx), \
             patch_import_context('management.services.file.service.copy_file',
                   return_value={'success': True}), \
             patch_import_context('management.services.file.service.delete_file') as mock_delete, \
             patch_import_context('management.services.file.service.file_exists', return_value=False):

            result = await _convert_office_to_cached_pdf(
                "docs/report.docx",
                "preview/converted/docs/report_deadbeef.pdf",
                "preview/converting/docs/report_deadbeef.pdf.tmp",
            )

        assert result is None
        mock_client.post.assert_called_once()
        called_url = mock_client.post.call_args[0][0]
        assert "convert_to_pdf" in called_url
        mock_delete.assert_called_with("preview/converting/docs/report_deadbeef.pdf.tmp")

    @pytest.mark.asyncio
    async def test_http_error_re_raises_exception(self):
        """Non-200 HTTP response from data-process raises a sanitized OfficeConversionException."""
        from management.services.file.service import _convert_office_to_cached_pdf
        from contracts.errors.exceptions import OfficeConversionException

        mock_response = MagicMock()
        mock_response.status_code = 503
        mock_response.text = "Service Unavailable"

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)

        mock_http_ctx = MagicMock()
        mock_http_ctx.__aenter__ = AsyncMock(return_value=mock_client)
        mock_http_ctx.__aexit__ = AsyncMock(return_value=False)

        with patch_import_context('management.services.file.service._is_pdf_cache_valid', return_value=False), \
             patch('httpx.AsyncClient', return_value=mock_http_ctx), \
             patch_import_context('management.services.file.service.file_exists', return_value=False), \
             patch_import_context('management.services.file.service.delete_file'):

            with pytest.raises(OfficeConversionException) as exc_info:
                await _convert_office_to_cached_pdf(
                    "docs/report.docx",
                    "preview/converted/docs/report_deadbeef.pdf",
                    "preview/converting/docs/report_deadbeef.pdf.tmp",
                )

        assert "Office file conversion failed" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_copy_failure_re_raises_and_cleans_up_temp(self):
        """copy_file failure raises a sanitized OfficeConversionException and cleans up temp file."""
        from management.services.file.service import _convert_office_to_cached_pdf
        from contracts.errors.exceptions import OfficeConversionException

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.text = ""

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)

        mock_http_ctx = MagicMock()
        mock_http_ctx.__aenter__ = AsyncMock(return_value=mock_client)
        mock_http_ctx.__aexit__ = AsyncMock(return_value=False)

        with patch_import_context('management.services.file.service._is_pdf_cache_valid', return_value=False), \
             patch('httpx.AsyncClient', return_value=mock_http_ctx), \
             patch_import_context('management.services.file.service.copy_file',
                   return_value={'success': False, 'error': 'bucket full'}), \
             patch_import_context('management.services.file.service.file_exists', return_value=True), \
             patch_import_context('management.services.file.service.delete_file') as mock_delete:

            with pytest.raises(OfficeConversionException) as exc_info:
                await _convert_office_to_cached_pdf(
                    "docs/report.docx",
                    "preview/converted/docs/report_deadbeef.pdf",
                    "preview/converting/docs/report_deadbeef.pdf.tmp",
                )

        assert "Office file conversion failed" in str(exc_info.value)
        mock_delete.assert_called_with("preview/converting/docs/report_deadbeef.pdf.tmp")

    @pytest.mark.asyncio
    async def test_office_conversion_exception_passthrough(self):
        """Existing OfficeConversionException should be re-raised without wrapping."""
        from management.services.file.service import _convert_office_to_cached_pdf
        from contracts.errors.exceptions import OfficeConversionException

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(side_effect=OfficeConversionException("upstream conversion failed"))

        mock_http_ctx = MagicMock()
        mock_http_ctx.__aenter__ = AsyncMock(return_value=mock_client)
        mock_http_ctx.__aexit__ = AsyncMock(return_value=False)

        with patch_import_context('management.services.file.service._is_pdf_cache_valid', return_value=False), \
             patch('httpx.AsyncClient', return_value=mock_http_ctx), \
             patch_import_context('management.services.file.service.file_exists', return_value=False), \
             patch_import_context('management.services.file.service.delete_file'):

            with pytest.raises(OfficeConversionException) as exc_info:
                await _convert_office_to_cached_pdf(
                    "docs/report.docx",
                    "preview/converted/docs/report_deadbeef.pdf",
                    "preview/converting/docs/report_deadbeef.pdf.tmp",
                )

        assert "upstream conversion failed" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_reuses_existing_lock_for_same_object(self):
        """If a lock for object_name already exists, it is reused."""
        import asyncio as _asyncio
        from management.services.file import service as _svc
        from management.services.file.service import _convert_office_to_cached_pdf

        existing_lock = _asyncio.Lock()
        _svc._conversion_locks["docs/existing.docx"] = existing_lock

        try:
            with patch_import_context('management.services.file.service._is_pdf_cache_valid', return_value=True):
                result = await _convert_office_to_cached_pdf(
                    "docs/existing.docx",
                    "preview/converted/docs/existing_aabbccdd.pdf",
                    "preview/converting/docs/existing_aabbccdd.pdf.tmp",
                )
        finally:
            _svc._conversion_locks.pop("docs/existing.docx", None)

        assert result is None
