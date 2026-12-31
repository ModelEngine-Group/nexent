# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import types
from io import BytesIO

import pytest

pytest.importorskip("ijson")
pytest.importorskip("openpyxl")
pytest.importorskip("pypdf")

def test_split_csv_recursively_preserves_header_and_rows(file_splitter_module):
    splitter = file_splitter_module.FileSplitter()
    source = b"name,value\nalpha,111111\nbeta,222222\ngamma,333333\n"

    parts = splitter.split_csv_by_size(source, max_size=25)

    assert len(parts) == 3
    assert all(part.getvalue().startswith(b"name,value") for part in parts)
    assert b"alpha,111111" in parts[0].getvalue()
    assert b"gamma,333333" in parts[-1].getvalue()


def test_copy_images_safe_ignores_image_construction_failure(file_splitter_module, monkeypatch):
    splitter = file_splitter_module.FileSplitter()

    class ImageSource:
        anchor = "A1"

        def _data(self):
            return b"invalid-image"

    destination = types.SimpleNamespace(add_image=lambda *args: pytest.fail("image should not be added"))
    monkeypatch.setattr(
        "openpyxl.drawing.image.Image",
        lambda _buffer: (_ for _ in ()).throw(ValueError("invalid image")),
    )

    splitter.copy_images_safe(types.SimpleNamespace(_images=[ImageSource()]), destination)


def test_split_excel_skips_blank_header_sheet(file_splitter_module, monkeypatch):
    splitter = file_splitter_module.FileSplitter()

    class Worksheet:
        def iter_rows(self, values_only=True):
            return iter([(None, None)])

    class Workbook:
        sheetnames = ["blank"]

        def __getitem__(self, _name):
            return Worksheet()

    monkeypatch.setattr("openpyxl.load_workbook", lambda *args, **kwargs: Workbook())

    assert splitter.split_excel(b"x" * 20, max_size=5) == []


def test_split_markdown_without_headers_recurses_to_terminal_level(file_splitter_module, monkeypatch):
    splitter = file_splitter_module.FileSplitter()

    class Document:
        page_content = "plain content"
        metadata = {}

    class MarkdownSplitter:
        def __init__(self, headers_to_split_on):
            self.headers_to_split_on = headers_to_split_on

        def split_text(self, _content):
            return [Document()]

    monkeypatch.setattr("langchain_text_splitters.MarkdownHeaderTextSplitter", MarkdownSplitter)

    parts = splitter.split_markdown(b"plain content", max_size=3)

    assert [part.getvalue() for part in parts] == [b"plain content"]


def test_split_markdown_rebuilds_parent_header(file_splitter_module, monkeypatch):
    splitter = file_splitter_module.FileSplitter()

    class Document:
        def __init__(self, content, metadata):
            self.page_content = content
            self.metadata = metadata

    class MarkdownSplitter:
        def __init__(self, headers_to_split_on):
            self.level = len(headers_to_split_on[0][0])

        def split_text(self, content):
            if self.level == 2:
                return [
                    Document("first", {"h2": "One"}),
                    Document("second", {"h2": "Two"}),
                ]
            return [Document(content, {})]

    monkeypatch.setattr("langchain_text_splitters.MarkdownHeaderTextSplitter", MarkdownSplitter)

    parts = splitter.split_markdown(b"## One\nfirst\n## Two\nsecond", max_size=8)

    assert parts[0].getvalue().startswith(b"## One\n")
    assert parts[1].getvalue().startswith(b"## Two\n")


def test_split_pdf_by_parts_returns_empty_for_document_without_pages(file_splitter_module, monkeypatch):
    splitter = file_splitter_module.FileSplitter()
    monkeypatch.setattr("pypdf.PdfReader", lambda _buffer: types.SimpleNamespace(pages=[]))

    assert splitter.split_pdf_by_parts(b"%PDF", target_parts=2) == []


def test_convert_bytes_with_libreoffice_uses_discovered_output(file_splitter_module, monkeypatch, tmp_path):
    splitter = file_splitter_module.FileSplitter()
    output_file = tmp_path / "converted.PDF"

    class TemporaryDirectory:
        def __enter__(self):
            return str(tmp_path)

        def __exit__(self, *args):
            return False

    def run_conversion(*args, **kwargs):
        output_file.write_bytes(b"converted")

    monkeypatch.setattr(
        file_splitter_module.tempfile, "TemporaryDirectory",
        lambda: TemporaryDirectory(),
    )
    monkeypatch.setattr(file_splitter_module.subprocess, "run", run_conversion)

    result = splitter._convert_bytes_with_libreoffice(b"source", ".docx", ".pdf")

    assert result == b"converted"


def test_file_process_pdf_with_target_parts_uses_part_splitter(file_splitter_module, monkeypatch):
    splitter = file_splitter_module.FileSplitter()
    expected = [BytesIO(b"one"), BytesIO(b"two")]
    captured = {}

    def split_by_parts(file_data, target_parts):
        captured.update(file_data=file_data, target_parts=target_parts)
        return expected

    monkeypatch.setattr(splitter, "split_pdf_by_parts", split_by_parts)

    result = splitter.file_process(b"%PDF", "report.pdf", target_parts=2)

    assert result == expected
    assert captured == {"file_data": b"%PDF", "target_parts": 2}
