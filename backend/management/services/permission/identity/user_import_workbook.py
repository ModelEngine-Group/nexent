# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read and write the bounded Excel user-import workbook."""

from dataclasses import asdict, dataclass
from io import BytesIO
from zipfile import BadZipFile, ZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from management.services.permission.identity.managed_deletion import MAX_BULK_USERS

WORKBOOK_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_WORKBOOK_BYTES = 2 * 1024 * 1024
_MAX_EXPANDED_BYTES = 16 * 1024 * 1024
INPUT_FIELDS = ("name", "email", "roles", "groups", "password")
INPUT_HEADERS = ("用户名", "邮箱", "角色", "用户组", "密码")
RESULT_FIELDS = ("email", "name", "roles", "groups", "password")
RESULT_HEADERS = ("邮箱", "用户名", "角色", "用户组", "密码")
_ACCEPTED_HEADERS = (
    INPUT_HEADERS,
    ("姓名", *INPUT_HEADERS[1:]),
    ("username", "email", "roles", "groups", "password"),
    ("name", "email", "roles", "groups", "password"),
)


@dataclass(frozen=True)
class ImportRow:
    line: int
    name: str
    email: str
    roles: str
    groups: str
    password: str
    invalid_cells: tuple[str, ...]

    def work_values(self):
        row = asdict(self)
        return tuple(row[field] for field in INPUT_FIELDS)


class ImportWorkbookError(ValueError):
    """A workbook cannot be accepted by the importer."""


def _text(value):
    return "" if value is None else str(value).strip()


def _check_archive(data: bytes):
    if not data or len(data) > MAX_WORKBOOK_BYTES:
        raise ImportWorkbookError("workbook_size")
    with ZipFile(BytesIO(data)) as archive:
        entries = archive.infolist()
        if sum(entry.file_size for entry in entries) > _MAX_EXPANDED_BYTES or any(
            entry.flag_bits & 1 for entry in entries
        ):
            raise ImportWorkbookError("workbook_size")


def read_import_workbook(data: bytes) -> list[ImportRow]:
    try:
        _check_archive(data)
        workbook = load_workbook(BytesIO(data), read_only=True, keep_links=False)
        try:
            if not workbook.worksheets:
                raise ImportWorkbookError("workbook_invalid")
            sheet = workbook.worksheets[0]
            cells = sheet.iter_rows(max_col=6)
            headers = tuple(_text(cell.value).lower() for cell in next(cells, ())[:5])
            if headers not in _ACCEPTED_HEADERS:
                raise ImportWorkbookError("workbook_headers")
            rows = []
            for line, row in enumerate(cells, 2):
                if line > MAX_BULK_USERS + 1:
                    raise ImportWorkbookError("workbook_row_limit")
                values = [_text(cell.value) for cell in row[:5]]
                if not any(values) and not row[5].value:
                    continue
                # Passwords can contain leading and trailing spaces.
                values[4] = "" if row[4].value is None else str(row[4].value)
                invalid = [
                    field for field, cell in zip(INPUT_FIELDS, row)
                    if cell.data_type in {"f", "e"} or len(_text(cell.value)) > 2048
                ]
                if row[5].value is not None:
                    invalid.append("extra_column")
                rows.append(ImportRow(line, *values, tuple(invalid)))
            if not rows:
                raise ImportWorkbookError("workbook_empty")
            return rows
        finally:
            workbook.close()
    except ImportWorkbookError:
        raise
    except (BadZipFile, InvalidFileException, KeyError, OSError, SyntaxError, TypeError, ValueError):
        raise ImportWorkbookError("workbook_invalid") from None


def write_workbook(headers, rows=()) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Users"
    sheet.freeze_panes = "A2"
    sheet.append(headers)
    for values in rows:
        for column, value in enumerate(values, 1):
            if column == 1:
                line = sheet.max_row + 1
            cell = sheet.cell(line, column, str(value))
            cell.data_type = "s"  # Keep leading equals signs as literal cell text.
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
