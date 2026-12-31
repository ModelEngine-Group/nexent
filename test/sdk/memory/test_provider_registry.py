# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Tests for provider registry."""

import pytest

from nexent.memory.providers.registry import (
    ProviderRegistry,
    get_provider_registry,
    reset_provider_registry,
)
from nexent.memory.providers.base import BaseMemoryProvider, SearchableMemoryProvider


class MockSearchableProvider:
    """Mock searchable provider for testing."""

    def __init__(self, name: str):
        self._name = name

    @property
    def provider_name(self) -> str:
        return self._name

    async def search(self, request, limit=5, filters=None):
        return []


class TestProviderRegistry:
    """Tests for ProviderRegistry."""

    def setup_method(self):
        self.registry = ProviderRegistry()

    def test_get_registered_provider(self):
        provider = MockSearchableProvider("test-provider")
        self.registry.register(provider)
        retrieved = self.registry.get("test-provider")
        assert retrieved is provider

    def test_unregister_provider(self):
        provider = MockSearchableProvider("test-provider")
        self.registry.register(provider)
        result = self.registry.unregister("test-provider")
        assert result is True
        assert "test-provider" not in self.registry.list_providers()

    def test_unregister_nonexistent(self):
        result = self.registry.unregister("nonexistent")
        assert result is False

class TestGlobalRegistry:
    """Tests for global registry functions."""

    def setup_method(self):
        reset_provider_registry()

    def teardown_method(self):
        reset_provider_registry()

    def test_get_global_registry(self):
        reg1 = get_provider_registry()
        reg2 = get_provider_registry()
        assert reg1 is reg2
