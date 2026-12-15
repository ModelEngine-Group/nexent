# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit tests for ``sdk.nexent.memory.providers.base``.

Covers:
- SearchableMemoryProvider / IngestibleMemoryProvider Protocols
- BaseMemoryProvider init / _build_headers / validate_config
"""

import pytest

from nexent.memory.providers.base import (
    BaseMemoryProvider,
    IngestibleMemoryProvider,
    SearchableMemoryProvider,
)


# ---------------------------------------------------------------------------
# Protocol satisfaction
# ---------------------------------------------------------------------------


class _SearchableConcrete:
    """Minimal concrete implementation of SearchableMemoryProvider."""

    @property
    def provider_name(self) -> str:
        return "searchable-1"

    async def search(self, request, limit=5, filters=None):
        return ["hit-1"]


class _IngestibleConcrete:
    """Minimal concrete implementation of IngestibleMemoryProvider."""

    @property
    def provider_name(self) -> str:
        return "ingestible-1"

    async def ingest(self, request):
        return "ok"


class _BothConcrete:
    """Implements both protocols."""

    @property
    def provider_name(self) -> str:
        return "both-1"

    async def search(self, request, limit=5, filters=None):
        return []

    async def ingest(self, request):
        return "ok"


def test_searchable_provider_protocol_satisfied_by_concrete_class():
    assert isinstance(_SearchableConcrete(), SearchableMemoryProvider)


def test_ingestible_provider_protocol_satisfied_by_concrete_class():
    assert isinstance(_IngestibleConcrete(), IngestibleMemoryProvider)


def test_provider_satisfies_both_protocols():
    assert isinstance(_BothConcrete(), SearchableMemoryProvider)
    assert isinstance(_BothConcrete(), IngestibleMemoryProvider)


def test_protocol_rejects_class_missing_required_methods():
    class _Incomplete:
        provider_name = "incomplete"

        async def search(self, request, limit=5, filters=None):
            return []

    # Missing `ingest` → should not satisfy IngestibleMemoryProvider.
    assert isinstance(_Incomplete(), SearchableMemoryProvider)
    assert not isinstance(_Incomplete(), IngestibleMemoryProvider)


def test_protocol_rejects_class_missing_search():
    class _Incomplete:
        provider_name = "incomplete"

        async def ingest(self, request):
            return "ok"

    assert not isinstance(_Incomplete(), SearchableMemoryProvider)
    assert isinstance(_Incomplete(), IngestibleMemoryProvider)


# ---------------------------------------------------------------------------
# BaseMemoryProvider: init / state
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# BaseMemoryProvider: _build_headers
# ---------------------------------------------------------------------------


def test_build_headers_includes_content_type_always():
    for key in (None, "valid-key"):
        p = BaseMemoryProvider(provider_name="p", api_key=key)
        headers = p._build_headers()
        assert headers["Content-Type"] == "application/json"


# ---------------------------------------------------------------------------
# BaseMemoryProvider: validate_config
# ---------------------------------------------------------------------------


def test_validate_config_via_subclass_rejects_empty_name():
    class _Subclass(BaseMemoryProvider):
        @property
        def provider_name(self):
            return self._provider_name

    provider = _Subclass(provider_name="")
    with pytest.raises(ValueError, match="provider_name is required"):
        provider.validate_config()


def test_validate_config_via_subclass_allows_misc_configurations():
    """validate_config only checks provider_name; other fields are not validated."""

    class _Subclass(BaseMemoryProvider):
        @property
        def provider_name(self):
            return self._provider_name

    provider = _Subclass(
        provider_name="custom",
        api_key=None,
        base_url=None,
        timeout=0,
    )
    provider.validate_config()
    assert provider.timeout == 0
