# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""One column schema for XLSX templates, paged exports and import previews."""

from __future__ import annotations

import io
import logging
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from functools import cached_property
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


logger = logging.getLogger(__name__)
MAX_IMPORT_ROWS = 101_000
MAX_EXPORT_ROWS = graph.MAX_PAGE_OFFSET + graph.MAX_PAGE_LIMIT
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

    @cached_property
    def keys(self) -> tuple[str, str]:
        parent, _, key = self.path.rpartition(".")
        return parent, key


_GROUP = Column(
    "group_id",
    "分组编号",
    "Group ID",
    "需要分组时，同一组的行填相同编号。无需分组就留空。",
    "Use the same ID for rows in one group. Leave blank if you do not group rows.",
)
_COLUMNS = {
    "terminology": (
        Column(
            "source.term",
            "起始术语",
            "Source term",
            "从第 3 行开始，每行填写一条关系。先填第一个术语的标准名称，例如“不间断电源”。",
            "Start on row 3. Enter one relationship per row. Use the first standard term, e.g. “Uninterruptible power supply”.",
            True,
        ),
        Column(
            "relation",
            "关系",
            "Relation",
            "这两个名称有什么关系？例如“包含”。按实际情况填写。",
            "How are the two terms related? Use your own wording, e.g. “contains”.",
            True,
        ),
        Column(
            "target.term",
            "目标术语",
            "Target term",
            "填第二个术语的标准名称，例如“蓄电池组”。连起来读就是“不间断电源包含蓄电池组”。",
            "Enter the second standard term, e.g. “Battery pack”. Read the first three cells as a sentence.",
            True,
        ),
        Column(
            "source.term_code",
            "起始术语编码",
            "Source term code",
            "第一个术语已有编码就照填，例如“0012”。没有就留空。",
            "Enter the first term’s code, e.g. “0012”, if it has one.",
        ),
        Column(
            "target.term_code",
            "目标术语编码",
            "Target term code",
            "第二个术语已有编码就照填，例如“0035”。没有就留空。",
            "Enter the second term’s code, e.g. “0035”, if it has one.",
        ),
        _GROUP,
    ),
    "mappings": (
        Column(
            "target.alias",
            "别名",
            "Alias",
            "从第 3 行开始，每行填一个别名，例如“UPS”。导入后映射会直接确认，不保留原分数和确认状态。",
            "Start on row 3. Enter one alias per row, e.g. “UPS”. Mappings are confirmed on import. Previous scores and confirmation status are discarded.",
            True,
        ),
        Column(
            "source.term",
            "标准名称（术语）",
            "Standard term",
            "填别名对应的标准名称，例如“不间断电源”。请使用“术语三元组”中已有的起始术语或目标术语。",
            "Use a source or target term from the terminology triples, e.g. “Uninterruptible power supply”.",
            True,
        ),
        Column(
            "source.term_code",
            "标准术语编码",
            "Standard term code",
            "填标准名称的编码，例如“0012”。没有就留空。",
            "Enter the standard term’s code, e.g. “0012”, if it has one.",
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
            if total > MAX_EXPORT_ROWS:
                raise _export_failure("overflow")
        rows = result[group]
        if len(rows) != min(graph.MAX_PAGE_LIMIT, total - offset):
            raise _export_failure("incomplete")
        for row in rows:
            if group == "mappings":
                valid = row["entity"] and row["standard"] and row["entity"] != row["standard"]
            else:
                source, target = row["source"]["term"], row["target"]["term"]
                valid = source and target and source != target and row["relation"] and row["relation"] != "alias_of"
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
    parent, key = column.keys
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
    sheet.row_dimensions[1].height = 108
    sheet.row_dimensions[2].height = 24
    instructions, headers = [], []
    for index, column in enumerate(columns, 1):
        dim = sheet.column_dimensions[get_column_letter(index)]
        dim.width = 36 if column.required else 30
        dim.number_format = "@"
        if language == "zh":
            label, hint, kind = column.zh, column.hint_zh, "必填" if column.required else "选填"
        else:
            label, hint, kind = column.en, column.hint_en, "Required" if column.required else "Optional"
        note = WriteOnlyCell(sheet, value=f"{kind}\n{hint}")
        note.font = Font(size=11, color="444444")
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
    except Exception:
        # Saving is the public write-only cleanup path. Keep the original failure if cleanup fails.
        try:
            book.save(output)
        except Exception as exc:
            logger.warning("Triple export cleanup failed: %s", type(exc).__name__)
        raise
    book.save(output)
    return output.getvalue()


def _issue(code: str) -> dict:
    return {"items": [], "lines": [], "errors": [{"code": code}], "error_count": 1}


class _InvalidWorkbook(Exception):
    """A format error from the archive or worksheet reader."""


def _read_rows(raw: bytes):
    """Keep library format failures separate from application validation errors."""
    try:
        with ZipFile(io.BytesIO(raw)) as archive:
            if sum(entry.file_size for entry in archive.infolist()) > MAX_FILE_BYTES * 8:
                raise _InvalidWorkbook("large")
            if any(name.endswith("vbaProject.bin") for name in archive.namelist()):
                raise _InvalidWorkbook("invalid")
        book = load_workbook(io.BytesIO(raw), read_only=True, data_only=False, keep_links=False)
        try:
            if len(book.worksheets) != 1:
                raise _InvalidWorkbook("sheets")
            sheet = book.worksheets[0]
            sheet.reset_dimensions()
            yield from sheet.iter_rows()
        finally:
            book.close()
    except (BadZipFile, InvalidFileException, DecompressionError, OSError, SyntaxError,
            ValueError, KeyError, IndexError, EOFError) as exc:
        raise _InvalidWorkbook("invalid") from exc


def preview_workbook(group: str, raw: bytes) -> dict:
    """Reject the whole sheet on any invalid row; never submit a partial preview."""
    if len(raw) > MAX_FILE_BYTES:
        return _issue("large")
    rows = _read_rows(raw)
    try:
        return _parse_rows(group, rows)
    except _InvalidWorkbook as exc:
        return _issue(str(exc))
    finally:
        rows.close()


def _header(columns: tuple[Column, ...], rows: Iterator) -> dict[int, Column]:
    names = {name.casefold(): col for col in columns for name in (col.zh, col.en)}
    for _ in range(2):
        line, row = next(rows, (0, ()))
        labels = {
            i: str(cell.value).strip().rstrip("*").strip().casefold()
            for i, cell in enumerate(row) if cell.value is not None and str(cell.value).strip()
        }
        header = {i: names[name] for i, name in labels.items() if name in names}
        if line == 1 and not header:
            continue  # Optional instructions above the column labels.
        found = set(header.values())
        if len(found) != len(labels) or any(col.required and col not in found for col in columns):
            raise _InvalidWorkbook("headers")
        return header
    raise _InvalidWorkbook("headers")


def _parse_row(row, header: dict[int, Column], values: dict[int, str]) -> tuple[dict, dict | None]:
    item = {}
    for index, column in header.items():
        text = values.get(index)
        if not text:
            if column.required:
                return {}, {"code": "missing", "field": column.path}
            continue
        cell = row[index]
        # Formulas and formatted numbers can change identifiers during conversion.
        plain_number = cell.data_type == "n" and cell.number_format in ("General", "0", "@") and len(text) <= 15
        if cell.data_type not in ("s", "inlineStr") and not plain_number:
            return {}, {"code": "cell", "field": column.path}
        parent, key = column.keys
        fields = item.setdefault(parent, {}) if parent else item
        fields[key] = text
    if item["source"]["term"] == item["target"].get("term", item["target"].get("alias")):
        return {}, {"code": "same"}
    if item.get("relation") == "alias_of":
        return {}, {"code": "alias"}
    return item, None


def _parse_rows(group: str, rows: Iterable) -> dict:
    numbered = enumerate(rows, 1)
    header = _header(_COLUMNS[group], numbered)
    items, lines, errors = [], [], []
    seen = {}
    count = 0
    for line, row in numbered:
        values = {
            i: text for i, cell in enumerate(row)
            if cell.value is not None and (text := str(cell.value).strip())
        }
        if not values:
            continue
        if not values.keys() <= header.keys():
            return _issue("headers")
        if len(items) + count >= MAX_IMPORT_ROWS:
            return _issue("limit")
        item, issue = _parse_row(row, header, values)
        if not issue:
            key = tuple(values.get(i, "") for i in header)
            if key in seen:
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
