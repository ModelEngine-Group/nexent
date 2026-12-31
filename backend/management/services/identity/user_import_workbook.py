# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read and write the bounded Excel user-import workbook."""

from dataclasses import asdict, dataclass
from io import BytesIO
from zipfile import BadZipFile, ZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.utils.exceptions import InvalidFileException

from contracts.access.identity import MAX_BULK_USERS

WORKBOOK_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_WORKBOOK_BYTES = 2 * 1024 * 1024
_MAX_EXPANDED_BYTES = 16 * 1024 * 1024
INPUT_FIELDS = ("name", "email", "roles", "groups", "password")
INPUT_HEADERS = ("用户名", "邮箱", "角色", "用户组", "密码")
RESULT_FIELDS = ("email", "name", "roles", "groups", "password")
RESULT_HEADERS = ("邮箱", "用户名", "角色", "用户组", "密码")
_TEMPLATE_COLUMNS = (
    ("新建用户时必填，最多 100 个字符，不含 @。用户名全局唯一，不区分大小写；更新时保留原用户名。", 22),
    ("必填。系统按邮箱判断新建或更新；同一文件内不可重复。", 32),
    ("填写内置角色名称或代码，也可填写本租户自定义角色名称或 ID（如 R10001）。多个角色用逗号分隔，如「普通用户,测试」。名称含逗号或有歧义时请用 ID。新建时留空默认为普通用户，更新时留空保留原角色。", 24),
    ("填写本租户内名称唯一的现有用户组，多个组以逗号分隔。名称含逗号或双引号时用英文双引号包住，名称内部双引号写两次。如 \"研发,测试\",运维。若有歧义，请给每个组名加引号。新建时留空不加入组，更新时留空保留原组。", 24),
    ("新建时可留空以随机生成。手动填写至少 8 个字符，含大写字母、小写字母和数字，UTF-8 编码后最多 1024 字节。更新时此列忽略。", 25),
)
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


def _save_workbook(workbook: Workbook) -> bytes:
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def write_import_template() -> bytes:
    workbook = Workbook()
    users = workbook.active
    users.title = "Users"
    users.freeze_panes = "A2"
    users.append(INPUT_HEADERS)

    guide = workbook.create_sheet("填写说明与示例")
    guide.append(("请在 Users 工作表第 2 行起填写。当前工作表的说明和示例不会被导入。",))
    guide.merge_cells("A1:E1")
    guide.append(("列名", "填写说明"))
    for index, (header, (description, width)) in enumerate(zip(INPUT_HEADERS, _TEMPLATE_COLUMNS), 1):
        letter = get_column_letter(index)
        users.column_dimensions[letter].width = width
        guide.column_dimensions[letter].width = width
        comment = Comment(description, "Nexent")
        comment.width = 320
        comment.height = 100
        users.cell(1, index).comment = comment
        guide.append((header, description))
        line = guide.max_row
        guide.merge_cells(start_row=line, start_column=2, end_row=line, end_column=5)
        guide.cell(line, 2).alignment = Alignment(wrap_text=True, vertical="center")
        guide.row_dimensions[line].height = 30

    example_title = guide.max_row + 1
    guide.append(("示例数据（仅供参考）",))
    guide.merge_cells(start_row=example_title, start_column=1, end_row=example_title, end_column=5)
    guide.append(INPUT_HEADERS)
    guide.append(("示例用户", "sample.user@example.com", "普通用户", None, None))

    header_fill = PatternFill(fill_type="solid", fgColor="E6F2FD")
    header_font = Font(bold=True, color="191919")
    for row in (users[1], guide[1], guide[2], guide[example_title], guide[example_title + 1]):
        for cell in row:
            cell.fill = header_fill
            cell.font = header_font
    return _save_workbook(workbook)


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
    return _save_workbook(workbook)
