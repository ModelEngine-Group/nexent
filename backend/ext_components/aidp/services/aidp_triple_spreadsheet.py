# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""One column schema for XLSX templates, paged exports and import previews."""

from __future__ import annotations

import io
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from zipfile import BadZipFile, ZipFile
from zlib import error as DecompressionError

from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.utils.exceptions import IllegalCharacterError, InvalidFileException

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from ext_components.aidp.services import aidp_graph_service as graph


MAX_ROWS = graph.MAX_PAGE_OFFSET + graph.MAX_PAGE_LIMIT
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_ISSUES = 20


@dataclass(frozen=True)
class Column:
    path: str
    zh: str
    en: str
    hint_zh: str
    hint_en: str
    required: bool = False


_GROUP = Column(
    "group_id", "分组编号", "Group ID", "同组关系填写相同编号，可留空。", "Use the same ID for related rows."
)
_COLUMNS = {
    "terminology": (
        Column(
            "source.term", "起始术语", "Source term", "关系的起点，例如霍乱。", "Starting term, e.g. Cholera.", True
        ),
        Column(
            "relation",
            "关系",
            "Relation",
            "填写原始关系名，例如 is_a 表示属于。",
            "Use the original relation, e.g. is_a.",
            True,
        ),
        Column(
            "target.term",
            "目标术语",
            "Target term",
            "关系的终点，不能与起始术语相同。",
            "Must differ from the source term.",
            True,
        ),
        Column(
            "source.term_code",
            "起始术语编码",
            "Source term code",
            "例如 A00，按文本填写。",
            "Enter as text, e.g. A00.",
        ),
        Column(
            "target.term_code",
            "目标术语编码",
            "Target term code",
            "例如 A00-A09，按文本填写。",
            "Enter as text, e.g. A00-A09.",
        ),
        _GROUP,
    ),
    "mappings": (
        Column(
            "source.term",
            "标准名称（术语）",
            "Standard term",
            "填写库中已有的标准名称，例如不间断电源。",
            "Use an existing standard term.",
            True,
        ),
        Column(
            "target.alias",
            "别名",
            "Alias",
            "每行一个别名，例如 UPS。导入后按人工确认处理。",
            "One alias per row. Imported aliases are confirmed manually.",
            True,
        ),
        Column(
            "source.term_code",
            "标准术语编码",
            "Standard term code",
            "按文本填写，保留前导零。",
            "Enter as text to keep leading zeros.",
        ),
        _GROUP,
    ),
}


def _export_failure(reason: str) -> AppException:
    return AppException(
        ErrorCode.AIDP_RESPONSE_ERROR, "Cannot export a complete triple list", details={"reason": reason}
    )


def iter_export_items(server_url: str, api_key: str, kds_id: str, group: str) -> Iterator[dict]:
    """Reuse list projections. Count once and fail closed on incomplete or overlapping pages."""
    total, offset = None, 0
    seen = set()
    while total is None or offset < total:
        result = graph.query_graph_triples_impl(
            server_url,
            api_key,
            kds_id,
            page=offset // graph.MAX_PAGE_LIMIT + 1,
            page_size=graph.MAX_PAGE_LIMIT,
            group=group,
            contains_count=offset == 0,
        )
        if total is None:
            total = result["total_edge_count"]
            if total is None or total < 0:
                raise _export_failure("incomplete")
            if total > MAX_ROWS:
                raise _export_failure("overflow")
        rows = result[group]
        if len(rows) != min(graph.MAX_PAGE_LIMIT, total - offset):
            raise _export_failure("incomplete")
        for row in rows:
            valid = row["direction_known"] if group == "mappings" else row["can_delete"]
            if not valid or row["edge_id"] in seen:
                raise _export_failure("incomplete")
            seen.add(row["edge_id"])
            if group == "mappings":
                yield {
                    "source": {"term": row["standard"], "term_code": row.get("standard_code")},
                    "target": {"alias": row["entity"]},
                    "group_id": row.get("group_id"),
                }
            else:
                yield row
        offset += len(rows)


def _value(item: dict, column: Column) -> str:
    parent, _, key = column.path.rpartition(".")
    fields = item.get(parent) if parent else item
    value = fields.get(key) if isinstance(fields, dict) else None
    if value is None and not column.required:
        return ""
    if not isinstance(value, str) or len(value) > 32767 or (column.required and not value.strip()):
        raise AppException(ErrorCode.COMMON_PARAMETER_INVALID, "Invalid spreadsheet cell")
    return value


def build_workbook(group: str, language: str, items: Iterable[dict]) -> bytes:
    columns = _COLUMNS[group]
    book = Workbook(write_only=True)
    sheet = book.create_sheet(group)
    sheet.freeze_panes = "A3"
    sheet.row_dimensions[1].height = 60
    sheet.row_dimensions[2].height = 24
    instructions, headers = [], []
    for index, column in enumerate(columns, 1):
        dim = sheet.column_dimensions[get_column_letter(index)]
        dim.width = 32 if column.required else 25
        dim.number_format = "@"
        if language == "zh":
            label, hint, kind = column.zh, column.hint_zh, "必填" if column.required else "选填"
        else:
            label, hint, kind = column.en, column.hint_en, "Required" if column.required else "Optional"
        note = WriteOnlyCell(sheet, value=f"{kind}\n{hint}")
        note.font = Font(italic=True, color="666666")
        note.alignment = Alignment(wrap_text=True, vertical="top")
        instructions.append(note)
        header = WriteOnlyCell(sheet, value=label)
        header.font = Font(bold=True)
        header.fill = PatternFill("solid", fgColor="FFF7E6" if column.required else "F0F5FF")
        headers.append(header)
    sheet.append(instructions)
    sheet.append(headers)
    output = io.BytesIO()
    try:
        for item in items:
            cells = []
            for column in columns:
                try:
                    cell = WriteOnlyCell(sheet, value=_value(item, column))
                except IllegalCharacterError as exc:
                    raise AppException(ErrorCode.COMMON_PARAMETER_INVALID, "Invalid spreadsheet text") from exc
                # Treat even names beginning with '=' as literal text.
                cell.data_type = "s"
                cell.number_format = "@"
                cells.append(cell)
            sheet.append(cells)
    finally:
        # Finalize the write-only sheet and remove its temporary XML even on a provider failure.
        book.save(output)
    return output.getvalue()


def _issue(code: str) -> dict:
    return {"items": [], "lines": [], "errors": [{"code": code}], "error_count": 1}


def preview_workbook(group: str, raw: bytes) -> dict:
    """Read a single data sheet without evaluating formulas or retaining uploaded files."""
    if len(raw) > MAX_FILE_BYTES:
        return _issue("large")
    try:
        with ZipFile(io.BytesIO(raw)) as archive:
            if sum(entry.file_size for entry in archive.infolist()) > MAX_FILE_BYTES * 8:
                return _issue("large")
            if any(name.endswith("vbaProject.bin") for name in archive.namelist()):
                return _issue("invalid")
        book = load_workbook(io.BytesIO(raw), read_only=True, data_only=False, keep_links=False)
        try:
            if len(book.worksheets) != 1:
                return _issue("sheets")
            sheet = book.worksheets[0]
            sheet.reset_dimensions()
            return _parse_rows(group, sheet.iter_rows())
        finally:
            book.close()
    except (
        BadZipFile,
        InvalidFileException,
        IllegalCharacterError,
        DecompressionError,
        OSError,
        SyntaxError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        OverflowError,
        RuntimeError,
        EOFError,
    ):
        # Malformed ZIP, workbook XML and unsupported cell types have different library exceptions.
        return _issue("invalid")


def _parse_rows(group: str, rows: Iterable) -> dict:
    columns = _COLUMNS[group]
    names = {name.casefold(): col for col in columns for name in (col.zh, col.en)}
    header = {}
    items, lines, errors = [], [], []
    seen = {}
    count = 0
    for line, row in enumerate(rows, 1):
        if not header:
            for index, cell in enumerate(row):
                name = str(cell.value or "").strip().rstrip("*").strip().casefold()
                if column := names.get(name):
                    if column in header.values():
                        return _issue("headers")
                    header[index] = column
            if not header and line == 1:
                continue
            if any(col.required and col not in header.values() for col in columns) or any(
                index not in header and cell.value is not None and str(cell.value).strip()
                for index, cell in enumerate(row)
            ):
                return _issue("headers")
            continue
        filled = {i for i, cell in enumerate(row) if cell.value is not None and str(cell.value).strip()}
        if not filled:
            continue
        if not filled.issubset(header):
            return _issue("headers")
        if len(items) + count >= MAX_ROWS:
            return _issue("limit")
        item, issue = {}, None
        for index, column in header.items():
            cell = row[index] if index < len(row) else None
            value = cell.value if cell is not None else None
            text = str(value).strip() if value is not None else ""
            if not text:
                if column.required:
                    issue = {"code": "missing", "field": column.path}
                    break
                continue
            # Formatting and precision loss can change identifiers during Excel's numeric conversion.
            is_text = cell.data_type in ("s", "inlineStr")
            plain_number = cell.data_type == "n" and cell.number_format in ("General", "0", "@") and len(text) <= 15
            if not (is_text or plain_number):
                issue = {"code": "cell", "field": column.path}
                break
            parent, _, key = column.path.rpartition(".")
            fields = item.setdefault(parent, {}) if parent else item
            fields[key] = text
        if not issue:
            key = tuple(_value(item, col) for col in columns)
            if item["source"]["term"] == item["target"].get("term", item["target"].get("alias")):
                issue = {"code": "same"}
            elif item.get("relation") == "alias_of":
                issue = {"code": "alias"}
            elif key in seen:
                issue = {"code": "duplicate", "first": seen[key]}
            else:
                seen[key] = line
        if issue:
            count += 1
            if len(errors) < MAX_ISSUES:
                errors.append({"line": line, **issue})
        else:
            items.append(item)
            lines.append(line)
    if not count and not items:
        return _issue("empty")
    return {"items": [] if count else items, "lines": [] if count else lines, "errors": errors, "error_count": count}
