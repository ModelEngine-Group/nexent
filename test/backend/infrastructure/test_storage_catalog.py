# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""SI-001/002/011: logical queries cannot override catalog scope policies."""

import pytest
from nexent.storage.errors import CapabilityUnsupported, InvalidInput, ScopeDenied
from nexent.storage.models import Comparison, Junction, RecordQuery, Sort, StorageScope

from infrastructure.storage.catalog import (
    DatasetCatalog,
    DatasetDefinition,
    FieldDefinition,
)


@pytest.fixture
def catalog():
    return DatasetCatalog(
        (
            DatasetDefinition(
                name="documents",
                primary_key="id",
                tenant_field="tenant_id",
                fields=(
                    FieldDefinition("id", "integer"),
                    FieldDefinition("tenant_id", "string"),
                    FieldDefinition("delete_flag", "string"),
                    FieldDefinition("title", "string"),
                ),
                read_roles=frozenset({"management", "runtime"}),
                write_roles=frozenset({"management"}),
                active_field="delete_flag",
            ),
        )
    )


def scope(role="management", tenant="t1"):
    return StorageScope(role, tenant, "actor", frozenset({"documents"}))


def test_explicit_system_scope_requires_catalog_permission(catalog):
    system = StorageScope(
        "management", None, "actor", frozenset({"documents"}), system=True
    )
    with pytest.raises(ScopeDenied):
        catalog.query("documents", system, RecordQuery())


def test_overly_complex_predicates_are_rejected(catalog):
    predicate = Comparison("id", "eq", 1)
    for _ in range(10):
        predicate = Junction("and", (predicate,))
    with pytest.raises(InvalidInput):
        catalog.query("documents", scope(), RecordQuery(where=predicate))
