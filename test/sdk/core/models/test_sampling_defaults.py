# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Omitted Top P uses the service default and explicit values keep precision."""

from unittest.mock import MagicMock

import pytest
from nexent.core.agents.contracts.config import ModelConfig
from nexent.core.models.openai_llm import OpenAIModel
from nexent.core.models.openai_long_context_model import OpenAILongContextModel


@pytest.mark.parametrize("sampling", [{}, {"temperature": None, "top_p": None}])
@pytest.mark.parametrize("model_type", [OpenAIModel, OpenAILongContextModel])
def test_config_and_openai_constructor_share_sampling_defaults(sampling, model_type):
    config = ModelConfig(cite_name="fixture", model_name="fixture", url="http://fixture.invalid", **sampling)
    model = model_type(observer=MagicMock(), model_id="fixture", api_key="fixture", **sampling)
    assert (config.temperature, config.top_p) == (None, None)
    assert (model.temperature, model.top_p) == (None, None)
