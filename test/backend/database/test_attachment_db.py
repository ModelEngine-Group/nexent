# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Unit tests for backend/management/db/file/attachment.py
Tests attachment database utility functions
"""

from test.common.contract_stubs import install_business_constant_stubs
import os
import sys
import pytest
from unittest.mock import MagicMock, patch, mock_open, call
from io import BytesIO
from datetime import datetime

# Add project root to Python path
sys.path.insert(0, os.path.abspath(os.path.join(
    os.path.dirname(__file__), '..', '..', '..')))

# Mock consts module
consts_mock = MagicMock()
consts_mock.const = MagicMock()
# Ensure constants are real strings to avoid startswith TypeError
consts_mock.const.S3_URL_PREFIX = "s3://"
# Environment variables are now configured in conftest.py

sys.modules['consts'] = consts_mock
sys.modules['contracts.constants.environment'] = consts_mock.const
install_business_constant_stubs(consts_mock.const)

# Mock boto3
boto3_mock = MagicMock()
sys.modules['boto3'] = boto3_mock

# Mock minio module
minio_mock = MagicMock()
minio_commonconfig_mock = MagicMock()
minio_commonconfig_mock.CopySource = MagicMock()
minio_mock.commonconfig = minio_commonconfig_mock
sys.modules['minio'] = minio_mock
sys.modules['minio.commonconfig'] = minio_commonconfig_mock

# Mock nexent.storage modules
nexent_mock = MagicMock()
nexent_storage_mock = MagicMock()
nexent_storage_factory_mock = MagicMock()
storage_client_mock = MagicMock()
nexent_storage_factory_mock.create_storage_client_from_config = MagicMock(return_value=storage_client_mock)
nexent_storage_factory_mock.MinIOStorageConfig = MagicMock()
nexent_storage_mock.storage_client_factory = nexent_storage_factory_mock
nexent_mock.storage = nexent_storage_mock
sys.modules['nexent'] = nexent_mock
sys.modules['nexent.storage'] = nexent_storage_mock
sys.modules['nexent.storage.storage_client_factory'] = nexent_storage_factory_mock

# Mock infrastructure.rdb.client
minio_client_mock = MagicMock()
minio_client_mock.storage_config = MagicMock()
minio_client_mock.storage_config.default_bucket = 'test-bucket'
# Current attachment_db uses minio_client.default_bucket directly.
minio_client_mock.default_bucket = 'test-bucket'
client_mock = MagicMock()
client_mock.minio_client = minio_client_mock
sys.modules['database'] = MagicMock()
sys.modules['infrastructure.rdb.client'] = client_mock
sys.modules["infrastructure.object_storage.client"] = sys.modules["infrastructure.rdb.client"]
from test.common.database_stubs import install_serialization_stub
install_serialization_stub(sys.modules["infrastructure.rdb.client"])
from test.common.database_stubs import install_serialization_stub
install_serialization_stub(sys.modules["infrastructure.rdb.client"])
sys.modules['infrastructure.rdb.client'] = client_mock
sys.modules["infrastructure.object_storage.client"] = sys.modules["infrastructure.rdb.client"]
from test.common.database_stubs import install_serialization_stub
install_serialization_stub(sys.modules["infrastructure.rdb.client"])

# Patch minio_client before importing
with patch('management.db.file.attachment.minio_client', minio_client_mock):
    from management.db.file.attachment import generate_object_name, upload_file, upload_fileobj, download_file, get_file_url, get_file_size_from_minio, get_file_size_from_minio_strict, file_exists, copy_file, list_files, delete_file, get_file_stream, get_file_stream_raw, get_file_range, get_content_type, build_s3_url, _normalize_object_and_bucket


class TestGenerateObjectName:
    """Test cases for generate_object_name function"""

    def test_generate_object_name_without_extension(self):
        """Test generate_object_name with file without extension"""
        result = generate_object_name('testfile')

        assert result.startswith('attachments/')
        assert not result.endswith('.')

class TestUploadFile:
    """Test cases for upload_file function"""

    @patch('management.db.file.attachment.os.path.exists')
    @patch('management.db.file.attachment.os.path.getsize')
    @patch('management.db.file.attachment.os.path.basename')
    @patch('management.db.file.attachment.generate_object_name')
    @patch('management.db.file.attachment.get_file_url')
    def test_upload_file_auto_generate_object_name(self, mock_get_file_url, mock_generate, mock_basename, mock_getsize, mock_exists):
        """Test upload_file auto-generates object name when not provided"""
        mock_basename.return_value = 'test.txt'
        mock_exists.return_value = True
        mock_getsize.return_value = 1024
        mock_generate.return_value = 'attachments/20240101120000_abc123.txt'
        minio_client_mock.upload_file.return_value = (True, '/bucket/attachments/20240101120000_abc123.txt')
        mock_get_file_url.return_value = {'success': True, 'url': 'http://minio:9000/presigned-url'}

        result = upload_file('/path/to/test.txt', None, 'bucket')

        assert result['success'] is True
        assert result['object_name'] == 'attachments/20240101120000_abc123.txt'
        last_call = minio_client_mock.upload_file.call_args
        assert last_call == call('/path/to/test.txt', 'attachments/20240101120000_abc123.txt', 'bucket')

    @patch('management.db.file.attachment.os.path.exists')
    @patch('management.db.file.attachment.os.path.getsize')
    @patch('management.db.file.attachment.os.path.basename')
    def test_upload_file_failure(self, mock_basename, mock_getsize, mock_exists):
        """Test upload_file handles upload failure"""
        mock_basename.return_value = 'test.txt'
        mock_exists.return_value = True
        mock_getsize.return_value = 1024
        minio_client_mock.upload_file.return_value = (False, 'Upload failed')

        result = upload_file('/path/to/test.txt', 'attachments/test.txt', 'bucket')

        assert result['success'] is False
        assert result['error'] == 'Upload failed'
        assert 'url' not in result
        assert 'presigned_url' not in result

    @patch('management.db.file.attachment.os.path.exists')
    @patch('management.db.file.attachment.os.path.getsize')
    @patch('management.db.file.attachment.os.path.basename')
    @patch('management.db.file.attachment.get_file_url')
    def test_upload_file_without_presigned_url(self, mock_get_file_url, mock_basename, mock_getsize, mock_exists):
        """Test upload_file when generate_presigned_url is False"""
        mock_basename.return_value = 'test.txt'
        mock_exists.return_value = True
        mock_getsize.return_value = 1024
        minio_client_mock.upload_file.return_value = (True, '/bucket/attachments/test.txt')

        result = upload_file('/path/to/test.txt', 'attachments/test.txt', 'bucket', generate_presigned_url=False)

        assert result['success'] is True
        assert 'url' in result
        assert 'presigned_url' not in result
        mock_get_file_url.assert_not_called()

class TestUploadFileobj:
    """Test cases for upload_fileobj function"""

    @patch('management.db.file.attachment.generate_object_name')
    def test_upload_fileobj_failure(self, mock_generate):
        """Test upload_fileobj handles upload failure"""
        mock_generate.return_value = 'attachments/20240101120000_abc123.txt'
        minio_client_mock.upload_fileobj.return_value = (False, 'Upload failed')

        file_obj = BytesIO(b'test data')
        result = upload_fileobj(file_obj, 'test.txt', 'bucket')

        assert result['success'] is False
        assert result['error'] == 'Upload failed'
        assert 'url' not in result
        assert 'presigned_url' not in result

    @patch('management.db.file.attachment.generate_object_name')
    @patch('management.db.file.attachment.get_file_url')
    def test_upload_fileobj_without_presigned_url(self, mock_get_file_url, mock_generate):
        """Test upload_fileobj when generate_presigned_url is False"""
        mock_generate.return_value = 'attachments/test.txt'
        minio_client_mock.upload_fileobj.return_value = (True, '/bucket/attachments/test.txt')

        file_obj = BytesIO(b'test data')
        result = upload_fileobj(file_obj, 'test.txt', 'bucket', generate_presigned_url=False)

        assert result['success'] is True
        assert 'url' in result
        assert 'presigned_url' not in result
        mock_get_file_url.assert_not_called()

    @patch('management.db.file.attachment.generate_object_name')
    @patch('management.db.file.attachment.get_file_url')
    @patch('management.db.file.attachment.minio_client')
    def test_upload_fileobj_file_size_calculation_valueerror_sets_zero(self, mock_client, mock_get_file_url, mock_generate):
        """Test upload_fileobj handles ValueError during file size calculation by setting file_size=0"""
        mock_generate.return_value = 'attachments/test.txt'
        mock_get_file_url.return_value = {'success': True, 'url': 'http://minio:9000/presigned-url'}
        mock_client.upload_fileobj.return_value = (True, '/bucket/attachments/test.txt')

        file_obj = MagicMock()
        file_obj.tell.side_effect = ValueError("Not a valid file")
        # First seek (in try block) succeeds, second seek (in except block) fails
        file_obj.seek.side_effect = [None, ValueError("Seek not supported")]

        result = upload_fileobj(file_obj, 'test.txt', 'bucket')

        assert result['success'] is True
        assert result['file_size'] == 0

class TestDownloadFile:
    """Test cases for download_file function"""

    def test_download_file_success(self):
        """Test successful file download"""
        minio_client_mock.download_file.return_value = (True, 'Downloaded successfully')

        result = download_file('attachments/test.txt', '/path/to/download.txt', 'bucket')

        assert result['success'] is True
        assert result['object_name'] == 'attachments/test.txt'
        assert result['file_path'] == '/path/to/download.txt'
        assert 'error' not in result
        minio_client_mock.download_file.assert_called_once_with(
            'attachments/test.txt', '/path/to/download.txt', 'bucket'
        )

    def test_download_file_failure(self):
        """Test download_file handles download failure"""
        minio_client_mock.download_file.return_value = (False, 'Download failed')

        result = download_file('attachments/test.txt', '/path/to/download.txt', 'bucket')

        assert result['success'] is False
        assert result['error'] == 'Download failed'


class TestGetFileUrl:
    """Test cases for get_file_url function"""

    def test_get_file_url_success(self):
        """Test successful presigned URL generation"""
        minio_client_mock.get_file_url.return_value = (True, 'http://example.com/presigned-url')

        result = get_file_url('attachments/test.txt', 'bucket', 7200)

        assert result['success'] is True
        assert result['url'] == 'http://example.com/presigned-url'
        assert result['object_name'] == 'attachments/test.txt'
        assert result['expires_in'] == 7200
        assert 'error' not in result
        # Default callers keep the internal signing authority (external=False).
        minio_client_mock.get_file_url.assert_called_once_with(
            'attachments/test.txt', 'bucket', 7200, external=False
        )

    def test_get_file_url_failure(self):
        """Test get_file_url handles URL generation failure"""
        minio_client_mock.get_file_url.return_value = (False, 'URL generation failed')

        result = get_file_url('attachments/test.txt', 'bucket', 7200)

        assert result['success'] is False
        assert result['error'] == 'URL generation failed'


class TestGetFileSizeFromMinio:
    """Test cases for get_file_size_from_minio function"""

    @patch('management.db.file.attachment.minio_client')
    def test_get_file_size_from_minio_with_explicit_bucket(self, mock_client):
        """Test get_file_size_from_minio uses explicit bucket when provided."""
        mock_client._ensure_initialized = MagicMock()
        mock_client.get_file_size.return_value = 2048

        size = get_file_size_from_minio('attachments/test.txt', bucket='explicit-bucket')

        mock_client._ensure_initialized.assert_called_once()
        mock_client.get_file_size.assert_called_once_with('attachments/test.txt', 'explicit-bucket')

    @patch('management.db.file.attachment.minio_client')
    def test_get_file_size_from_minio_strict_normalizes_and_preserves_missing(self, mock_client):
        mock_client.get_file_size_strict.return_value = None

        size = get_file_size_from_minio_strict(
            's3://source-bucket/knowledge_base/test.txt'
        )

        assert size is None
        mock_client.get_file_size_strict.assert_called_once_with(
            'knowledge_base/test.txt', 'source-bucket'
        )


class TestListFiles:
    """Test cases for list_files function"""

    def test_list_files_success(self):
        """Test successful file listing"""
        from datetime import datetime
        mock_files = [
            {
                'key': 'attachments/file1.txt',
                'size': 100,
                'last_modified': datetime(2024, 1, 1)
            },
            {
                'key': 'attachments/file2.txt',
                'size': 200,
                'last_modified': datetime(2024, 1, 2)
            }
        ]
        minio_client_mock.list_files.return_value = mock_files
        minio_client_mock.get_file_url.return_value = (True, 'http://example.com/file1.txt')

        files = list_files('attachments/', 'bucket')

        assert len(files) == 2
        assert files[0]['key'] == 'attachments/file1.txt'
        assert files[0]['size'] == 100
        assert 'content_type' in files[0]
        assert 'url' in files[0]
        minio_client_mock.list_files.assert_called_once_with('attachments/', 'bucket')

    def test_list_files_url_generation_failure(self):
        """Test list_files handles URL generation failure"""
        from datetime import datetime
        mock_files = [
            {
                'key': 'attachments/file1.txt',
                'size': 100,
                'last_modified': datetime(2024, 1, 1)
            }
        ]
        minio_client_mock.list_files.return_value = mock_files
        minio_client_mock.get_file_url.return_value = (False, 'URL generation failed')

        files = list_files('attachments/', 'bucket')

        assert len(files) == 1
        assert 'url' not in files[0]


class TestDeleteFile:
    """Test cases for delete_file function"""

    def test_delete_file_uses_default_bucket(self):
        """Test delete_file uses default bucket when not specified"""
        minio_client_mock.delete_file.return_value = (True, 'Deleted successfully')

        result = delete_file('attachments/test.txt')

        assert result['success'] is True
        assert minio_client_mock.delete_file.call_args_list[-1] == call(
            'attachments/test.txt', 'test-bucket'
        )

    def test_delete_file_failure(self):
        """Test delete_file handles deletion failure"""
        minio_client_mock.delete_file.return_value = (False, 'Delete failed')

        result = delete_file('attachments/test.txt', 'bucket')

        assert result['success'] is False
        assert result['error'] == 'Delete failed'

class TestGetFileStream:
    """Test cases for get_file_stream function"""

    def test_get_file_stream_failure(self):
        """Test get_file_stream returns None on failure"""
        minio_client_mock.get_file_stream.return_value = (False, 'Stream failed')

        result = get_file_stream('attachments/test.txt', 'bucket')

        assert result is None

    def test_get_file_stream_read_error(self):
        """Test get_file_stream handles read errors"""
        mock_stream = MagicMock()
        mock_stream.read.side_effect = Exception("Read error")
        minio_client_mock.get_file_stream.return_value = (True, mock_stream)

        result = get_file_stream('attachments/test.txt', 'bucket')

        assert result is None



class TestFileExists:
    """Test cases for file_exists function"""

    def test_file_exists_with_custom_bucket(self):
        """Test file_exists with custom bucket parameter"""
        with patch('management.db.file.attachment.minio_client') as mock_client:
            mock_client.file_exists.return_value = True

            result = file_exists('test/file.txt', bucket='custom-bucket')

            assert result is True
            mock_client.file_exists.assert_called_once_with('test/file.txt', 'custom-bucket')

    def test_file_exists_handles_any_exception(self):
        """Test file_exists handles any exception and returns False"""
        with patch('management.db.file.attachment.minio_client') as mock_client:
            mock_client.file_exists.side_effect = RuntimeError('Connection failed')

            result = file_exists('test/file.txt')

            assert result is False
            mock_client.file_exists.assert_called_once_with('test/file.txt', None)


class TestCopyFile:
    """Test cases for copy_file function"""

    def test_copy_file_with_custom_bucket(self):
        """Test copy_file with custom bucket"""
        with patch('management.db.file.attachment.minio_client') as mock_client:
            mock_client.copy_file.return_value = (True, 'dest/file.pdf')

            result = copy_file('source/file.pdf', 'dest/file.pdf', bucket='custom-bucket')

            assert result['success'] is True
            mock_client.copy_file.assert_called_once_with('source/file.pdf', 'dest/file.pdf', 'custom-bucket')

    def test_copy_file_failure(self):
        """Test copy_file handles errors"""
        with patch('management.db.file.attachment.minio_client') as mock_client:
            mock_client.copy_file.return_value = (False, 'Copy failed')

            result = copy_file('source/file.pdf', 'dest/file.pdf')

            assert result['success'] is False
            assert 'Copy failed' in result['error']


class TestGetFileRange:
    """Unit tests for get_file_range function."""

    def test_range_with_custom_bucket(self):
        """Passes bucket parameter through to the underlying client call."""
        with patch('management.db.file.attachment.minio_client') as mock_client:
            mock_body = MagicMock()
            mock_client.get_file_range.return_value = (True, mock_body)

            result = get_file_range('attachments/doc.pdf', start=512, end=1023, bucket='my-bucket')

            assert result is mock_body
            mock_client.get_file_range.assert_called_once_with('attachments/doc.pdf', 512, 1023, 'my-bucket')

class TestGetFileStreamRaw:
    """Unit tests for get_file_stream_raw function."""

    def test_returns_raw_stream_on_success(self):
        """Returns the underlying raw stream object on success."""
        with patch('management.db.file.attachment.minio_client') as mock_client:
            mock_body = MagicMock()
            mock_client.get_file_stream.return_value = (True, mock_body)

            result = get_file_stream_raw('attachments/doc.pdf')

            assert result is mock_body
            mock_client.get_file_stream.assert_called_once_with('attachments/doc.pdf', None)

class TestS3UrlHelpers:
    """Test cases for S3 URL helpers and normalization."""

    def test_normalize_object_and_bucket_slash_path(self):
        object_name, bucket = _normalize_object_and_bucket("/my-bucket/path/to/file.txt")
        assert object_name == "path/to/file.txt"
        assert bucket == "my-bucket"

    def test_build_s3_url_passthrough(self):
        assert build_s3_url("s3://bucket/key") == "s3://bucket/key"

    def test_build_s3_url_from_path(self):
        assert build_s3_url("/bucket/key") == "s3://bucket/key"

    def test_build_s3_url_from_object(self):
        assert build_s3_url("attachments/file.txt") == "s3://test-bucket/attachments/file.txt"


def test_get_file_stream_normalizes_s3_url():
    minio_client_mock.get_file_stream.reset_mock()
    mock_stream = BytesIO(b"test data")
    minio_client_mock.get_file_stream.return_value = (True, mock_stream)

    result = get_file_stream("s3://test-bucket/attachments/test.txt")

    assert isinstance(result, BytesIO)
    minio_client_mock.get_file_stream.assert_called_once_with("attachments/test.txt", "test-bucket")
