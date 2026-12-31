# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise real workbooks at the boundary between Edges and Triples/Add."""

from io import BytesIO
from unittest.mock import MagicMock
from zipfile import ZipFile

import pytest
from contracts.errors.exceptions import AppException
from ext_components.aidp.services import aidp_graph_service as graph
from ext_components.aidp.services import aidp_triple_spreadsheet as excel
from openpyxl import Workbook, load_workbook


def workbook(*rows):
    book = Workbook()
    for row in rows:
        book.active.append(row)
    buf = BytesIO()
    book.save(buf)
    return buf.getvalue()


def edge(i, mapping=False, *, total_count=None):
    row = {
        "head": {"id": "a", "node_type": "entity", "name": f"别名{i}", "attrs": {"term_code": "00A"}},
        "tail": {"id": "b", "node_type": "entity", "name": "=名称", "attrs": {"term_code": "0007"}},
        "edge": {
            "id": f"id{i}",
            "relation": "alias_of" if mapping else "is_a",
            "attrs": {"group_id": "001", "is_terminology": True, "score": 0.2, "is_confirmed": False},
        },
    }
    if total_count is not None:
        row["total_count"] = total_count
    return row


@pytest.mark.parametrize("language", ["zh", "en"])
@pytest.mark.parametrize("group", ["terminology", "mappings"])
def test_export_reimports_writable_values_only(monkeypatch, language, group):
    mapping = group == "mappings"
    request = MagicMock(return_value={"edges": [edge(0, mapping, total_count=1)]})
    monkeypatch.setattr(graph, "_graph_request", request)
    rows = excel.iter_export_items("url", "key", "kb", group)
    raw = excel.build_workbook(group, language, rows)
    ws = load_workbook(BytesIO(raw)).active
    assert ws.freeze_panes == "A3"
    assert ws.max_row == 3 and ws.max_column == (4 if mapping else 6)
    assert ws["A2"].font.bold and ws["A1"].alignment.wrap_text
    assert all(c.data_type == "s" for c in ws[3])
    if mapping:
        assert (ws["A3"].value, ws["B3"].value) == ("别名0", "=名称")
    result = excel.preview_workbook(group, raw)
    assert not result["errors"] and result["lines"] == [3]
    expected = (
        {"source": {"term": "=名称", "term_code": "0007"}, "target": {"alias": "别名0"}, "group_id": "001"}
        if mapping
        else {
            "source": {"term": "别名0", "term_code": "00A"},
            "target": {"term": "=名称", "term_code": "0007"},
            "relation": "is_a",
            "group_id": "001",
        }
    )
    assert result["items"] == [expected]
    request.return_value = {"add_count": 1}
    graph.add_graph_triples_impl("url", "key", "kb", "alias" if mapping else "terminology", result["items"])
    assert request.call_args.args[-1]["items"] == [expected]


@pytest.mark.parametrize("language", ["zh", "en"])
def test_template_examples_show_one_business_relation_and_one_alias(language):
    terms = load_workbook(BytesIO(excel.build_workbook("terminology", language, []))).active
    aliases = load_workbook(BytesIO(excel.build_workbook("mappings", language, []))).active
    example = (
        ("不间断电源", "包含", "蓄电池组")
        if language == "zh"
        else ("Uninterruptible power supply", "contains", "Battery pack")
    )
    assert all(word in cell.value for word, cell in zip(example, terms[1]))
    assert "UPS" in aliases["A1"].value and example[0] in aliases["B1"].value
    for sheet in (terms, aliases):
        assert ("第 3 行" if language == "zh" else "row 3") in sheet["A1"].value
    assert ("确认" if language == "zh" else "confirmed") in aliases["A1"].value
    assert ("分数" if language == "zh" else "scores") in aliases["A1"].value
    headers = ("别名", "标准名称（术语）") if language == "zh" else ("Alias", "Standard term")
    assert (aliases["A2"].value, aliases["B2"].value) == headers
    legacy = workbook(headers[::-1], [example[0], "UPS"])
    assert excel.preview_workbook("mappings", legacy)["items"] == [
        {"source": {"term": example[0]}, "target": {"alias": "UPS"}}
    ]
    assert all("is_a" not in cell.value and "is-a" not in cell.value for cell in terms[1])
    terms.append(example)
    out = BytesIO()
    terms.parent.save(out)
    assert excel.preview_workbook("terminology", out.getvalue())["items"] == [
        {"source": {"term": example[0]}, "relation": example[1], "target": {"term": example[2]}}
    ]


def test_blank_template_and_reordered_columns():
    blank = excel.build_workbook("terminology", "zh", [])
    assert load_workbook(BytesIO(blank)).active.max_row == 2
    assert excel.preview_workbook("terminology", blank)["errors"][0]["code"] == "empty"
    raw = workbook(["目标术语", "起始术语*", "关系"], [], ["支架", "心脏", " custom "])
    data = excel.preview_workbook("terminology", raw)
    assert data["lines"] == [3]
    assert data["items"] == [{"source": {"term": "心脏"}, "target": {"term": "支架"}, "relation": "custom"}]
    assert excel.preview_workbook("mappings", raw)["errors"][0]["code"] == "headers"


def test_rejects_unmapped_columns_and_multiple_sheets():
    raw = workbook(["标准名称（术语）", "别名", "分组编号拼错"], ["Term", "Alias", "007"])
    assert excel.preview_workbook("mappings", raw)["errors"][0]["code"] == "headers"
    book = load_workbook(BytesIO(raw))
    book.create_sheet("extra")
    buf = BytesIO()
    book.save(buf)
    assert excel.preview_workbook("mappings", buf.getvalue())["errors"][0]["code"] == "sheets"


def test_preview_reports_real_rows_and_prevents_partial_import():
    raw = workbook(
        ["起始术语", "关系", "目标术语"],
        ["A", "r", "B"],
        [],
        ["A", "", "C"],
        ["A", "r", "A"],
        ["A", "r", "B"],
        ["A", "=1", "B"],
        ["A", "alias_of", "B"],
    )
    data = excel.preview_workbook("terminology", raw)
    assert not data["items"]
    assert [(e["line"], e["code"]) for e in data["errors"]] == [
        (4, "missing"),
        (5, "same"),
        (6, "duplicate"),
        (7, "cell"),
        (8, "alias"),
    ]
    assert data["errors"][2]["first"] == 2


def test_numeric_codes_and_limit_with_blank_lines(monkeypatch):
    monkeypatch.setattr(excel, "MAX_IMPORT_ROWS", 1)
    raw = workbook(["标准名称（术语）", "别名", "分组编号"], [], [], ["S", "A", 7])
    assert excel.preview_workbook("mappings", raw)["lines"] == [4]
    book = load_workbook(BytesIO(raw))
    book.active["C4"].number_format = "0000"
    buf = BytesIO()
    book.save(buf)
    assert excel.preview_workbook("mappings", buf.getvalue())["errors"] == [
        {"line": 4, "field": "group_id", "code": "cell"},
    ]
    raw = workbook(["标准名称（术语）", "别名"], ["S", "A"], ["S", "B"])
    assert excel.preview_workbook("mappings", raw)["errors"][0]["code"] == "limit"


def test_bad_file_and_multi_batch_preview():
    assert excel.preview_workbook("mappings", b"not an xlsx")["errors"][0]["code"] == "invalid"
    raw = workbook(["标准名称（术语）", "别名"], *[["Term", f"A{i}"] for i in range(1501)])
    result = excel.preview_workbook("mappings", raw)
    assert len(result["items"]) == 1501 and result["lines"][-1] == 1502


def test_export_counts_first_page_only(monkeypatch):
    request = MagicMock(
        side_effect=[
            {"edges": [edge(i, total_count=1001) for i in range(1000)]},
            {"edges": [edge(1000)]},
        ]
    )
    monkeypatch.setattr(graph, "_graph_request", request)
    assert len(list(excel.iter_export_items("url", "key", "kb", "terminology"))) == 1001
    assert [call.args[-1] for call in request.call_args_list] == [
        {
            "edge_limit_begin": offset,
            "edge_limit_count": 1000,
            "contains_count": not offset,
            "relation_filter": {"is_terminology": True, "relation": {"ne": "alias_of"}},
        }
        for offset in (0, 1000)
    ]


@pytest.mark.parametrize(
    "response",
    [
        {"edges": [edge(0)]},
        {"edges": [{**edge(0, total_count=1), "head": {"id": "a"}}]},
        {"edges": [edge(0, total_count=101001)]},
        {"edges": [edge(0, total_count=2)]},
        {"edges": [edge(0, total_count=2), edge(0, total_count=2)]},
    ],
)
def test_no_partial_or_repeated_workbook(monkeypatch, response):
    monkeypatch.setattr(graph, "_graph_request", MagicMock(return_value=response))
    with pytest.raises(AppException):
        excel.build_workbook("terminology", "zh", excel.iter_export_items("url", "key", "kb", "terminology"))


def test_internal_preview_failure_is_not_a_file_error(monkeypatch):
    monkeypatch.setattr(excel, "_parse_row", MagicMock(side_effect=ValueError("internal")))
    with pytest.raises(ValueError, match="internal"):
        excel.preview_workbook("mappings", workbook(["Alias", "Standard term"], ["UPS", "Power"]))


def test_error_limit_retains_total_and_no_partial_rows():
    raw = workbook(["Alias", "Standard term"], ["UPS", "Power"], *[["A", "A"]] * 23)
    result = excel.preview_workbook("mappings", raw)
    assert result["error_count"] == 23 and len(result["errors"]) == 20
    assert result["items"] == result["lines"] == []


@pytest.mark.parametrize("alias,reason", [
    ("", "Invalid spreadsheet cell"),
    ("A\x00B", "Invalid spreadsheet text"),
])
def test_export_never_downloads_a_partial_sheet(alias, reason):
    rows = [{"source": {"term": "Power"}, "target": {"alias": value}} for value in ["UPS", alias]]
    with pytest.raises(AppException, match=reason):
        excel.build_workbook("mappings", "zh", rows)


def test_preview_rejects_macro_and_size_limits(monkeypatch):
    raw = workbook(["起始术语", "关系", "目标术语"], ["A", "包含", "B"])
    macro = BytesIO(raw)
    with ZipFile(macro, "a") as archive:
        archive.writestr("xl/vbaProject.bin", b"")
    assert excel.preview_workbook("terminology", macro.getvalue())["errors"] == [{"code": "invalid"}]

    monkeypatch.setattr(excel, "MAX_FILE_BYTES", len(raw) - 1)
    assert excel.preview_workbook("terminology", raw)["errors"] == [{"code": "large"}]
    compressed = workbook(["起始术语", "关系", "目标术语"], ["A", "包含", "B" * 30000], ["D", "包含", "E" * 30000])
    monkeypatch.setattr(excel, "MAX_FILE_BYTES", len(compressed))
    assert excel.preview_workbook("terminology", compressed)["errors"] == [{"code": "large"}]


def test_preview_rejects_unlabelled_values():
    raw = workbook(["起始术语", "关系", "目标术语"], ["A", "包含", "B", "extra"])
    assert excel.preview_workbook("terminology", raw)["errors"] == [{"code": "headers"}]
