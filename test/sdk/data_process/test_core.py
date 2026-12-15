# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import sys
import types
from io import BytesIO
from unittest.mock import MagicMock, Mock

import pytest
from pytest_mock import MockFixture

fake_unstructured = types.ModuleType("unstructured_inference")
fake_models = types.ModuleType("unstructured_inference.models")
fake_tables = types.ModuleType("unstructured_inference.models.tables")
fake_tables.tables_agent = types.SimpleNamespace(model=None)
fake_logger = types.ModuleType("unstructured_inference.logger")
fake_logger.logger = types.SimpleNamespace(info=lambda *a, **k: None, warning=lambda *a, **k: None, error=lambda *a, **k: None)
fake_models.tables = fake_tables
fake_unstructured.models = fake_models
fake_partition = types.ModuleType("unstructured.partition")
fake_partition_auto = types.ModuleType("unstructured.partition.auto")
fake_partition_auto.partition = lambda *args, **kwargs: []
fake_partition.auto = fake_partition_auto
sys.modules.setdefault("unstructured_inference", fake_unstructured)
sys.modules.setdefault("unstructured_inference.models", fake_models)
sys.modules.setdefault("unstructured_inference.models.tables", fake_tables)
sys.modules.setdefault("unstructured_inference.logger", fake_logger)
sys.modules.setdefault("unstructured", types.ModuleType("unstructured"))
sys.modules.setdefault("unstructured.partition", fake_partition)
sys.modules.setdefault("unstructured.partition.auto", fake_partition_auto)

from sdk.nexent.data_process.core import DataProcessCore


def _unpack_chunks(result):
    if isinstance(result, tuple):
        return result[0]
    return result


def _unpack_images(result):
    if isinstance(result, tuple):
        return result[1]
    return []


class TestDataProcessCore:
    """Test suite for DataProcessCore class"""

    @pytest.fixture
    def core(self):
        """Create a DataProcessCore instance for testing"""
        return DataProcessCore()

    def test_file_process_with_explicit_processor(self, core, mocker: MockFixture):
        """Test file processing with explicitly specified processor"""
        mock_processor = Mock()
        mock_processor.process_file.return_value = [{"content": "test"}]
        core.processors["Unstructured"] = mock_processor
        core.processors["UniversalImageExtractor"] = Mock(
            process_file=Mock(return_value=[])
        )

        file_data = b"data"
        filename = "test.xlsx"

        # Explicitly use Unstructured processor for Excel file
        result = core.file_process(
            file_data, filename, chunking_strategy="basic", processor="Unstructured"
        )

        chunks = _unpack_chunks(result)
        assert len(chunks) == 1
        mock_processor.process_file.assert_called_once()

    def test_file_process_invalid_chunking_strategy(self, core):
        """Test file processing with invalid chunking strategy"""
        file_data = b"data"
        filename = "test.pdf"

        with pytest.raises(ValueError, match="Unsupported chunking strategy"):
            core.file_process(file_data, filename, chunking_strategy="invalid")

    def test_file_process_invalid_processor(self, core):
        """Test file processing with invalid processor"""
        file_data = b"data"
        filename = "test.pdf"

        with pytest.raises(ValueError, match="Unsupported processor type"):
            core.file_process(
                file_data, filename, chunking_strategy="basic", processor="InvalidProcessor"
            )

    def test_file_process_unsupported_processor_type(self, core):
        """Test file processing when processor is not in processors dict"""
        file_data = b"data"
        filename = "test.pdf"

        # Remove Unstructured processor
        core.processors.pop("Unstructured", None)

        with pytest.raises(ValueError, match="Unsupported processor"):
            core.file_process(file_data, filename, chunking_strategy="basic")

    def test_file_process_processing_error(self, core, mocker: MockFixture):
        """Test file processing when processor raises an exception"""
        mock_processor = Mock()
        mock_processor.process_file.side_effect = Exception(
            "Processing failed")
        core.processors["Unstructured"] = mock_processor

        file_data = b"data"
        filename = "test.pdf"

        with pytest.raises(Exception, match="Processing failed"):
            core.file_process(file_data, filename, chunking_strategy="basic")

    def test_get_supported_file_types(self, core):
        """Test getting supported file types"""
        result = core.get_supported_file_types()

        assert "excel" in result
        assert "generic" in result
        assert ".xlsx" in result["excel"]
        assert ".xls" in result["excel"]
        assert len(result["generic"]) > 0

    def test_get_supported_file_types_with_unstructured_formats(self, core, mocker: MockFixture):
        """Test getting supported file types when UnstructuredProcessor has get_supported_formats"""
        mock_processor = MagicMock()
        mock_processor.get_supported_formats.return_value = [
            ".pdf", ".docx", ".txt"]

        # Need to make isinstance check pass
        mocker.patch(
            "sdk.nexent.data_process.core.isinstance",
            return_value=True
        )
        core.processors["Unstructured"] = mock_processor

        result = core.get_supported_file_types()

        assert result["generic"] == [".pdf", ".docx", ".txt"]

    def test_get_supported_strategies(self, core):
        """Test getting supported chunking strategies"""
        result = core.get_supported_strategies()

        assert "basic" in result
        assert "by_title" in result
        assert "none" in result
        assert len(result) == 3

    def test_get_supported_processors(self, core):
        """Test getting supported processor types"""
        result = core.get_supported_processors()

        assert "Unstructured" in result
        assert "OpenPyxl" in result
        assert "UniversalImageExtractor" in result
        assert len(result) == 3

    @pytest.mark.parametrize(
        "filename,expected",
        [
            ("test.xlsx", True),
            ("test.xls", True),
            ("test.pdf", True),
            ("test.docx", True),
            ("test.txt", True),
            ("test.unknown", False),
            ("test.exe", False),
            ("", False),
        ]
    )
    def test_validate_file_type(self, core, filename, expected):
        """Test file type validation"""
        result = core.validate_file_type(filename)
        assert result == expected

    @pytest.mark.parametrize(
        "filename,expected_type,expected_ext",
        [
            ("test.xlsx", "excel", ".xlsx"),
            ("test.xls", "excel", ".xls"),
            ("test.pdf", "generic", ".pdf"),
            ("test.docx", "generic", ".docx"),
            ("test.txt", "generic", ".txt"),
        ]
    )
    def test_get_processor_info(self, core, filename, expected_type, expected_ext):
        """Test getting processor information"""
        result = core.get_processor_info(filename)

        assert result["processor_type"] == expected_type
        assert result["file_extension"] == expected_ext
        assert "is_supported" in result

    def test_file_process_returns_images_when_extractor_available(self, core, mocker: MockFixture):
        """Test image extraction is returned for supported file types."""
        mock_processor = Mock()
        mock_processor.process_file.return_value = [{"content": "test"}]
        mock_extractor = Mock()
        mock_extractor.process_file.return_value = [
            {"image_bytes": b"img", "image_format": "png", "position": {"page_number": 1}}
        ]
        core.processors["Unstructured"] = mock_processor
        core.processors["UniversalImageExtractor"] = mock_extractor

        result = core.file_process(
            b"data", "sample.pdf", chunking_strategy="basic", model_type="multi_embedding"
        )

        chunks = _unpack_chunks(result)
        images = _unpack_images(result)
        assert len(chunks) == 1
        assert len(images) == 1
        mock_extractor.process_file.assert_called_once()

    def test_file_split_unsupported_extension_returns_original_bytes(self, core):
        """Unsupported extensions should bypass splitting and return original bytes."""
        data = b"raw-bytes"
        parts = core.file_split(data, "archive.bin")
        assert len(parts) == 1
        assert isinstance(parts[0], BytesIO)
        assert parts[0].getvalue() == data

    def test_file_split_passes_target_parts(self, core):
        splitter = Mock()
        splitter.file_process.return_value = [BytesIO(b"p1"), BytesIO(b"p2")]
        core.processors["FileSplitter"] = splitter

        parts = core.file_split(b"csv-data", "data.csv", target_parts=2)

        assert len(parts) == 2
        splitter.file_process.assert_called_once_with(
            b"csv-data", "data.csv", max_size=None, target_parts=2
        )

    def test_file_split_invalid_split_result_falls_back(self, core):
        """Non-BytesIO split result should gracefully fall back to original bytes."""
        splitter = Mock()
        splitter.file_process.return_value = ["not-bytesio"]
        core.processors["FileSplitter"] = splitter

        data = b"hello"
        parts = core.file_split(data, "data.txt", max_size=10)

        assert len(parts) == 1
        assert parts[0].getvalue() == data

    def test_file_split_splitter_exception_falls_back(self, core):
        """Exceptions from splitter should gracefully fall back to original bytes."""
        splitter = Mock()
        splitter.file_process.side_effect = RuntimeError("split failed")
        core.processors["FileSplitter"] = splitter

        data = b"hello"
        parts = core.file_split(data, "data.txt", max_size=10)

        assert len(parts) == 1
        assert parts[0].getvalue() == data

    def test_lazy_processor_loading_and_model_registry_hooks(self, core, monkeypatch):
        processor_classes = {
            "unstructured_processor": ("UnstructuredProcessor",),
            "openpyxl_processor": ("OpenPyxlProcessor",),
            "extract_image": ("UniversalImageExtractor",),
            "file_splitter": ("FileSplitter",),
        }
        for module_name, class_names in processor_classes.items():
            module = types.ModuleType(f"sdk.nexent.data_process.{module_name}")
            for class_name in class_names:
                setattr(module, class_name, type(class_name, (), {}))
            monkeypatch.setitem(sys.modules, f"sdk.nexent.data_process.{module_name}", module)

        assert core._load_processor("Unstructured").__class__.__name__ == "UnstructuredProcessor"
        assert core._load_processor("OpenPyxl").__class__.__name__ == "OpenPyxlProcessor"
        assert core._load_processor("UniversalImageExtractor").__class__.__name__ == "UniversalImageExtractor"
        assert core._load_processor("FileSplitter").__class__.__name__ == "FileSplitter"
        with pytest.raises(ValueError, match="Unsupported processor"):
            core._load_processor("unknown")

        core.processors["FileSplitter"] = None
        assert core._get_processor("FileSplitter").__class__.__name__ == "FileSplitter"
        with pytest.raises(ValueError, match="Unsupported processor"):
            core._get_processor("missing")
        core.processors["Unstructured"] = None
        assert core._get_processor("Unstructured").__class__.__name__ == "UnstructuredProcessor"

        core.model_registry.model_paths = {"unstructured_default": "default", "table_transformer": "table"}
        model_calls = []
        monkeypatch.setattr(core, "ensure_model", lambda alias: model_calls.append(alias))
        core.processors["Unstructured"] = Mock(process_file=Mock(return_value=[{"content": "ok"}]))
        core.processors["UniversalImageExtractor"] = Mock(process_file=Mock(return_value=[]))
        chunks, images = core.file_process(b"data", "sample.pdf", model_type="multi_embedding")
        assert chunks == [{"content": "ok"}] and images == []
        assert model_calls == ["unstructured_default", "unstructured_default", "table_transformer"]

        monkeypatch.setattr(core.model_registry, "preload", lambda _aliases: {"loaded": object()})
        assert "loaded" in core.preload_models(["unstructured_default"])

    def test_file_split_unknown_splitter_falls_back(self, core):
        """A requested splitter that is unavailable should retain the input bytes."""
        data = b"hello"

        parts = core.file_split(data, "data.txt", splitter="MissingSplitter")

        assert len(parts) == 1
        assert parts[0].getvalue() == data
