# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import io
import sys
import types
import pytest
from pytest_mock import MockFixture
from unittest.mock import Mock, MagicMock, patch


fake_unstructured = types.ModuleType("unstructured_inference")
fake_models = types.ModuleType("unstructured_inference.models")
fake_tables = types.ModuleType("unstructured_inference.models.tables")
fake_tables.tables_agent = types.SimpleNamespace(model=None)
fake_logger = types.ModuleType("unstructured_inference.logger")
fake_logger.logger = types.SimpleNamespace(info=lambda *a, **k: None, warning=lambda *a, **k: None, error=lambda *a, **k: None)
fake_models.tables = fake_tables
fake_unstructured.models = fake_models
sys.modules.setdefault("unstructured_inference", fake_unstructured)
sys.modules.setdefault("unstructured_inference.models", fake_models)
sys.modules.setdefault("unstructured_inference.models.tables", fake_tables)
sys.modules.setdefault("unstructured_inference.logger", fake_logger)

from sdk.nexent.data_process.unstructured_processor import UnstructuredProcessor


def setup_partition_mock(mocker: MockFixture, return_value):
    """Install a fake unstructured module chain and provide a mock partition.

    This avoids importing the real dependency and lets us assert calls.
    """
    fake_unstructured = types.ModuleType("unstructured")
    fake_partition_mod = types.ModuleType("unstructured.partition")
    fake_auto_mod = types.ModuleType("unstructured.partition.auto")

    mocker.patch.dict(sys.modules, {
        "unstructured": fake_unstructured,
        "unstructured.partition": fake_partition_mod,
        "unstructured.partition.auto": fake_auto_mod,
    })

    mock_partition = Mock(return_value=return_value)
    fake_auto_mod.partition = mock_partition
    return mock_partition


class TestUnstructuredProcessor:
    """Test suite for UnstructuredProcessor class"""

    @pytest.fixture
    def processor(self):
        """Create an UnstructuredProcessor instance for testing"""
        return UnstructuredProcessor()

    def test_process_file(self, processor, mocker: MockFixture):
        """Test process_file method"""
        mock_process_file = mocker.patch.object(
            processor, "_process_file", return_value=[{"content": "test content"}]
        )

        file_data = b"test file data"
        filename = "test.pdf"

        result = processor.process_file(file_data, "basic", filename)

        assert len(result) == 1
        assert result[0]["content"] == "test content"
        mock_process_file.assert_called_once_with(
            file_data=file_data, chunking_strategy="basic", filename=filename
        )

    def test_process_file_none_file_data(self, processor, mocker: MockFixture):
        """Test _process_file with None file data raises ValueError"""
        # Ensure import inside _process_file succeeds even when unstructured is absent
        setup_partition_mock(mocker, return_value=[])
        with pytest.raises(ValueError, match="Must provide binary file_data"):
            processor._process_file(None, "basic", "test.pdf")

    def test_create_single_document(self, processor):
        """Test creating single document"""
        element1 = Mock()
        element1.text = "First paragraph"
        element1.metadata = Mock()
        element1.metadata.to_dict = Mock(return_value={"languages": ["en"]})

        element2 = Mock()
        element2.text = "Second paragraph"

        elements = [element1, element2]
        filename = "test.pdf"

        result = processor._create_single_document(elements, filename)

        assert len(result) == 1
        assert "First paragraph" in result[0]["content"]
        assert "Second paragraph" in result[0]["content"]
        assert result[0]["filename"] == "test.pdf"
        assert result[0]["language"] == "en"

    def test_create_single_document_no_metadata(self, processor):
        """Test creating single document when element has no metadata"""
        element1 = Mock()
        element1.text = "Content"
        del element1.metadata

        elements = [element1]

        result = processor._create_single_document(elements, "test.pdf")

        assert len(result) == 1
        assert "language" not in result[0]

    def test_create_chunked_documents(self, processor):
        """Test creating chunked documents"""
        element1 = Mock()
        element1.text = "Chunk 1 content"
        element1.metadata = Mock()
        element1.metadata.to_dict = Mock(return_value={
            "languages": ["en"],
            "page_number": 1,
        })

        element2 = Mock()
        element2.text = "Chunk 2 content"
        element2.metadata = Mock()
        element2.metadata.to_dict = Mock(return_value={"languages": ["en"]})

        elements = [element1, element2]
        filename = "test.pdf"

        result = processor._create_chunked_documents(elements, filename)

        assert len(result) == 2
        assert result[0]["content"] == "Chunk 1 content"
        assert result[0]["filename"] == "test.pdf"
        assert result[0]["metadata"]["chunk_index"] == 0
        assert result[0]["metadata"]["page_number"] == 1
        assert result[0]["language"] == "en"
        assert result[1]["content"] == "Chunk 2 content"
        assert result[1]["metadata"]["chunk_index"] == 1

    def test_create_chunked_documents_with_coordinates(self, processor):
        """Test creating chunked documents with coordinates metadata"""
        element = Mock()
        element.text = "Content"
        element.metadata = Mock()
        element.metadata.to_dict = Mock(return_value={
            "coordinates": {"x": 100, "y": 200}
        })

        elements = [element]

        result = processor._create_chunked_documents(elements, "test.pdf")

        assert len(result) == 1
        assert result[0]["metadata"]["coordinates"] == {"x": 100, "y": 200}

    def test_create_chunked_documents_no_text(self, processor):
        """Test creating chunked documents skips elements without text"""
        element1 = Mock()
        element1.text = "Content"
        element1.metadata = Mock()
        element1.metadata.to_dict = Mock(return_value={})

        element2 = Mock(spec=[])  # No text attribute

        elements = [element1, element2]

        result = processor._create_chunked_documents(elements, "test.pdf")

        assert len(result) == 1

    def test_create_chunked_documents_no_metadata(self, processor):
        """Test creating chunked documents when element has no metadata"""
        element = Mock()
        element.text = "Content"
        del element.metadata

        elements = [element]

        result = processor._create_chunked_documents(elements, "test.pdf")

        assert len(result) == 1
        assert "language" not in result[0]

    def test_get_supported_formats(self, processor):
        """Test getting supported formats"""
        result = processor.get_supported_formats()

        assert ".txt" in result
        assert ".pdf" in result
        assert ".docx" in result
        assert ".doc" in result
        assert ".html" in result
        assert ".htm" in result
        assert ".md" in result
        assert ".rtf" in result
        assert ".odt" in result
        assert ".pptx" in result
        assert ".ppt" in result
        assert ".json" in result
        assert ".csv" in result
        assert ".xml" in result
        assert ".epub" in result
        assert len(result) == 15

    @pytest.mark.parametrize(
        "filename,expected",
        [
            ("test.pdf", True),
            ("test.PDF", True),
            ("test.docx", True),
            ("test.txt", True),
            ("test.html", True),
            ("test.md", True),
            ("test.unknown", False),
            ("test.exe", False),
            ("", False),
        ]
    )
    def test_validate_file_format(self, processor, filename, expected):
        """Test file format validation"""
        result = processor.validate_file_format(filename)
        assert result == expected

    def test_get_file_info_file_not_exists(self, processor, mocker: MockFixture):
        """Test getting file info when file doesn't exist"""
        mocker.patch("os.path.exists", return_value=False)

        with pytest.raises(FileNotFoundError, match="File does not exist"):
            processor.get_file_info("/path/to/nonexistent.pdf")

    def test_get_file_info_unsupported_format(self, processor, mocker: MockFixture):
        """Test getting file info for unsupported format"""
        mock_stat = Mock()
        mock_stat.st_size = 2048
        mock_stat.st_ctime = 1234567890.0
        mock_stat.st_mtime = 1234567891.0

        mocker.patch("os.path.exists", return_value=True)
        mocker.patch("os.stat", return_value=mock_stat)
        mocker.patch("os.path.basename", return_value="test.exe")
        mocker.patch("os.path.splitext", return_value=("test", ".exe"))

        result = processor.get_file_info("/path/to/test.exe")

        assert result["filename"] == "test.exe"
        assert result["extension"] == ".exe"
        assert result["is_supported"] is False

    @pytest.mark.parametrize(
        "chunking_strategy,expected_call",
        [
            ("basic", "basic"),
            ("by_title", "by_title"),
            ("none", "none"),
        ]
    )
    def test_process_file_different_strategies(self, processor, mocker: MockFixture, chunking_strategy, expected_call):
        """Test processing file with different chunking strategies"""
        mock_element = Mock()
        mock_element.text = "Content"
        mock_element.metadata = Mock()
        mock_element.metadata.to_dict = Mock(return_value={})

        mock_partition = setup_partition_mock(
            mocker, return_value=[mock_element])

        result = processor._process_file(
            b"data", chunking_strategy, "test.pdf")

        assert len(result) >= 1
        # Verify partition was called with correct strategy
        call_kwargs = mock_partition.call_args[1]
        if chunking_strategy == "none":
            assert call_kwargs["chunking_strategy"] is None
        else:
            assert call_kwargs["chunking_strategy"] == expected_call
