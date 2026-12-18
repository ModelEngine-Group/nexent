# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Pin the original memory turn clock at the prepared-run boundary."""

import json
from datetime import datetime

import pytest
from pydantic import ValidationError

from contracts.agentos import RunInput


def test_original_memory_turn_time_keeps_its_offset_across_runtime_ingress():
    original = "2026-12-31T23:50:00+08:00"
    ingress = RunInput(query="I plan to visit the zoo tomorrow.", source_turn_time=datetime.fromisoformat(original))

    payload = ingress.model_dump_json()
    assert json.loads(payload)["source_turn_time"] == original

    restored = RunInput.model_validate_json(payload)
    assert restored.source_turn_time.isoformat() == original
    assert restored.query == ingress.query


def test_runtime_ingress_accepts_legacy_input_without_turn_time():
    payload = '{"query":"I plan to visit the zoo tomorrow."}'

    restored = RunInput.model_validate_json(payload)

    assert restored.source_turn_time is None
    assert "source_turn_time" not in restored.model_dump(mode="json")


def test_runtime_ingress_rejects_a_turn_time_without_an_offset():
    payload = '{"query":"I plan to visit the zoo tomorrow.","source_turn_time":"2026-12-31T23:50:00"}'

    with pytest.raises(ValidationError, match="timezone"):
        RunInput.model_validate_json(payload)
