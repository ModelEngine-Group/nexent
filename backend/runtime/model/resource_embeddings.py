# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Construct local embeddings for Runtime resource discovery."""

from tools.knowledge.search import embedding_adapter_spec
from nexent.core.model_service.adapters.factory import build_adapter_fresh


def create_embedding_model(config: dict):
    model, modality, slot = embedding_adapter_spec(config)
    return build_adapter_fresh(model, modality, slot, None)
