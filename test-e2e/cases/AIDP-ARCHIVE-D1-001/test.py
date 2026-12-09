# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""AIDP-ARCHIVE-D1-001: archive stage metrics are parsed safely."""

import math

import pytest
from ext_components.aidp.services.aidp_service import (
    _normalize_archive_payload,
    _parse_stage_metric_map,
)

CASE_ID = "AIDP-ARCHIVE-D1-001"

pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D1"), pytest.mark.be_ut]


def test_valid_stage_json_strings_and_total_duration_are_parsed():
    data = {
        "file_uuid": "00000000-0000-4000-8000-000000000001",
        "file_name": "guide.pdf",
        "status": "COMPLETED",
        "stage_durations": '{"ocr": 12, "chunker": 3.5, "vdb": 0}',
        "stage_progresses": '{"ocr": 100, "chunker": 100.0, "vdb": 50.5}',
        "total_duration": 31.25,
        "extra_field": {"nested": True},
    }

    parsed = _normalize_archive_payload(
        data, kds_id="kb-a", file_uuid="00000000-0000-4000-8000-000000000001"
    )

    assert parsed["stage_durations"] == {"ocr": 12.0, "chunker": 3.5, "vdb": 0.0}
    assert parsed["stage_progresses"] == {"ocr": 100.0, "chunker": 100.0, "vdb": 50.5}
    assert parsed["total_duration"] == 31.25
    assert parsed["file_uuid"] == data["file_uuid"]
    assert parsed["file_name"] == "guide.pdf"
    assert parsed["status"] == "COMPLETED"
    assert parsed["extra_field"] == {"nested": True}


def test_invalid_stage_entries_are_skipped_without_failing_the_record():
    metrics = _parse_stage_metric_map(
        '{"ocr": 100, "bad": "unknown", "negative": -3, "empty": "", '
        '"nan": NaN, "inf": Infinity, "chunker": 0}',
        context="test",
    )

    assert metrics == {"ocr": 100.0, "chunker": 0.0}


def test_unreadable_stage_fields_degrade_to_an_empty_mapping():
    for value in ("", "not-json", "{broken", None, 42, []):
        assert _parse_stage_metric_map(value, context="test") == {}, value


def test_dict_input_and_invalid_total_duration_are_normalized():
    parsed = _normalize_archive_payload(
        {
            "stage_durations": {"ocr": "7", "vdb": 1.5},
            "stage_progresses": {"ocr": 100},
            "total_duration": "not-a-number",
            "extraction_failure_reason": '{"error_code": 1, "msg": "boom"}',
        },
        kds_id="kb-a",
        file_uuid="00000000-0000-4000-8000-000000000002",
    )

    assert parsed["stage_durations"] == {"ocr": 7.0, "vdb": 1.5}
    assert parsed["stage_progresses"] == {"ocr": 100.0}
    assert parsed["total_duration"] is None
    assert parsed["extraction_failure_reason"] == '{"error_code": 1, "msg": "boom"}'


def test_missing_stage_fields_become_empty_mappings():
    parsed = _normalize_archive_payload(
        {"file_uuid": "x"}, kds_id="kb-a", file_uuid="x"
    )

    assert parsed["stage_durations"] == {}
    assert parsed["stage_progresses"] == {}
    assert parsed["total_duration"] is None


def test_boolean_and_infinite_total_durations_are_rejected():
    for value in (True, False, math.inf, -math.inf, -1):
        parsed = _normalize_archive_payload(
            {"total_duration": value}, kds_id="kb-a", file_uuid="x"
        )
        assert parsed["total_duration"] is None, value
