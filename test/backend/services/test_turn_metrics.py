# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import pytest

from infrastructure.rdb.conversation_turn_metrics import confirm_turn_metrics


@pytest.fixture
def payload():
    return {
        "schema_version": 1, "run_id": "run", "usage": {"coverage": {}},
        "context": {"used_tokens": 1000, "window_tokens": 4096, "count_source": "estimated",
                    "checkpoint_used_tokens": 200, "checkpoint_before_tokens": 1000},
        "compaction": {"applied_count": 0},
    }


@pytest.mark.parametrize("saved,used,count", [(True, 200, 1), (False, 1000, 0)])
def test_finalization_uses_only_committed_checkpoint(payload, saved, used, count):
    result = confirm_turn_metrics(payload, "run", 1_000_000, 4_001_000_000, checkpoint_applied=saved)
    assert result["server_e2e_ms"] == 4000
    assert result["context"]["used_tokens"] == used
    assert "checkpoint_used_tokens" not in result["context"]
    assert result["compaction"]["applied_count"] == count
    assert (result["compaction"]["latest"] is not None) is saved


def test_unknown_or_invalid_start_and_cross_run_payload(payload):
    assert confirm_turn_metrics(payload, "run", None, 1, checkpoint_applied=False)["server_e2e_ms"] is None
    with pytest.raises(ValueError, match="do not match"):
        confirm_turn_metrics(payload, "different", 1, 2, checkpoint_applied=False)
