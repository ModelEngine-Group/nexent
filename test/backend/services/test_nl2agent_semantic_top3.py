# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Independent language/pool quotas and raw-cosine cutoff regression proofs."""
import math

import pytest

from infrastructure import nl2agent_semantic_retrieval as retrieval
from test.backend.services.test_nl2agent_semantic_retrieval import environment, resource


@pytest.mark.parametrize("threshold,expected", [(.6, ["tool:1"]), (.60001, [])])
async def test_raw_cosine_threshold_is_inclusive_and_never_fills_top3(environment, mocker, threshold, expected):
    _, adapter, _ = environment
    adapter.get_embeddings.side_effect = lambda texts, **kw: [
        [.6, .8] if text.startswith("tool_1\n") else [0., 1.] if "\n" in text else [1., 0.]
        for text in texts]
    mocker.patch.object(retrieval, "NL2AGENT_EMBEDDING_MIN_SIMILARITY", threshold)
    model = await retrieval.resolve_model("tenant")
    result = await retrieval.retrieve("tenant", model, {"r": {"zh": "查询", "en": "query"}},
                                      [resource(i) for i in range(5)], [], None)
    assert [row[1]["candidate_ref"] for row in result["r"]["installed"]] == expected
