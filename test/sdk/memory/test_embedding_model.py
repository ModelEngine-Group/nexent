# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Tests for embedding model metadata and the embedding client factory."""

from unittest.mock import MagicMock

from nexent.core.gateway import EmbeddingContext
from nexent.memory.embedding_model import (
    EmbeddingModelInfo,
    _sanitize_index_component,
    get_embedding_client,
)


# --------------------------------------------------------------------------- #
# _sanitize_index_component                                                    #
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# EmbeddingModelInfo                                                           #
# --------------------------------------------------------------------------- #

class TestEmbeddingModelInfo:
    """Tests for ``EmbeddingModelInfo`` as a pure value object."""

    def test_create_model_info(self):
        info = EmbeddingModelInfo(
            model_name="text-embedding-3-small",
            model_repo="openai",
            dimension=1536,
            base_url="https://api.openai.com/v1",
            api_key="sk-test",
        )
        assert info.model_name == "text-embedding-3-small"
        assert info.dimension == 1536
        assert info.model_repo == "openai"

    def test_get_index_name_without_repo(self):
        info = EmbeddingModelInfo(
            model_name="bge-m3",
            model_repo=None,
            dimension=1024,
            base_url="https://example.com",
            api_key="sk-test",
        )
        # Hyphens are preserved per the regex pattern [^a-z0-9_.-]
        assert info.get_index_name() == "mem_bge-m3_1024"

    def test_index_name_deterministic_across_calls(self):
        info = EmbeddingModelInfo(
            model_name="bge-m3",
            model_repo="local",
            dimension=1024,
            base_url="https://example.com",
            api_key="sk-test",
        )
        assert info.get_index_name() == info.get_index_name()

    def test_ssl_verify_default_true(self):
        info = EmbeddingModelInfo(
            model_name="test",
            dimension=256,
            base_url="https://example.com",
            api_key="sk-test",
        )
        assert info.ssl_verify is True


# --------------------------------------------------------------------------- #
# get_embedding_client                                                         #
# --------------------------------------------------------------------------- #

class TestEmbeddingClientFactory:
    """Tests for the embedding client factory."""

    def test_changed_endpoint_and_credentials_are_not_shared(self):
        """Same repo/name/dimension with a different endpoint, key or TLS setting
        must never reuse another caller's client.

        Real adapters are used because constructing one performs no I/O.
        """
        tenant_a = get_embedding_client(
            model_name="bge-m3",
            dimension=1024,
            base_url="https://api.siliconflow.cn/v1/embeddings",
            api_key="sk-tenant-a",
            model_repo="BAAI",
            ssl_verify=True,
        )
        tenant_b = get_embedding_client(
            model_name="bge-m3",
            dimension=1024,
            base_url="http://10.0.0.7:8000/v1/embeddings",
            api_key="sk-tenant-b",
            model_repo="BAAI",
            ssl_verify=False,
        )

        assert tenant_a is not tenant_b
        assert tenant_a._base_url == "https://api.siliconflow.cn/v1/embeddings"
        assert tenant_a._headers["Authorization"] == "Bearer sk-tenant-a"
        assert tenant_a._ssl_verify is True
        assert tenant_b._base_url == "http://10.0.0.7:8000/v1/embeddings"
        assert tenant_b._headers["Authorization"] == "Bearer sk-tenant-b"
        assert tenant_b._ssl_verify is False
