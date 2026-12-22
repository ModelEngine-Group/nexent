# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Model catalog ports exclude credentials for Management and Runtime."""

from time import monotonic
from unittest.mock import Mock

import pytest
from nexent.storage.errors import InvalidInput, ScopeDenied
from nexent.storage.models import (
    OperationContext,
    PageRequest,
    RecordQuery,
    StorageScope,
)

from infrastructure.rdb.model_metadata import DATASET, bind_model_metadata


@pytest.mark.parametrize("role,fields", [("runtime", ("api_key",)), ("management", ("api_key",)), ("gateway", ())])
def test_catalog_rejects_privileged_fields_and_wrong_role_before_connection(role, fields):
    engine = Mock()
    engine.dialect.name = "postgresql"
    with pytest.raises((ScopeDenied, InvalidInput)):
        port = bind_model_metadata(StorageScope(role, "tenant", "user", {DATASET}), engine)
        assert not {"api_key", "http_headers", "base_url"} & set(port._tables[DATASET].c.keys())
        port.query(DATASET, RecordQuery(fields=fields), PageRequest(), context=OperationContext("query", monotonic() + 5))
    engine.connect.assert_not_called()


def test_metadata_projection_keeps_configured_dimension_as_a_nullable_integer():
    engine = Mock(); engine.dialect.name = 'postgresql'
    port = bind_model_metadata(StorageScope('runtime', 'tenant', 'user', {DATASET}), engine)
    assert 'max_tokens' in port._tables[DATASET].c
    assert not {'api_key', 'http_headers', 'base_url', 'access_token'} & set(port._tables[DATASET].c.keys())
    engine.connect.assert_not_called()


def test_management_catalog_filters_deleted_and_foreign_models_in_sql():
    import sqlalchemy as sa
    from infrastructure.rdb.model_metadata import FIELDS, ModelRecord

    source = ModelRecord.__table__
    engine = sa.create_engine("sqlite://", execution_options={"schema_translate_map": {source.schema: None}})
    table = sa.Table(source.name, sa.MetaData(), *(sa.Column(name, source.c[name].type) for name in FIELDS),
                     sa.Column("api_key", sa.String))
    table.create(engine)
    with engine.begin() as conn:
        conn.execute(table.insert(), [
            dict(model_id=i, tenant_id=tenant, delete_flag=flag, api_key="secret", model_type="embedding")
            for i, tenant, flag in [(1, "mine", "N"), (2, "mine", "Y"), (3, "other", "N")]
        ])
    port = bind_model_metadata(StorageScope("management", "mine", "user", {DATASET}), engine)
    context = OperationContext("lookup", monotonic() + 5)
    try:
        assert set(port.get(DATASET, 1, context=context)) == set(FIELDS)
        assert port.get(DATASET, 2, context=context) is None
        assert port.get(DATASET, 3, context=context) is None
        page = port.query(DATASET, RecordQuery(), PageRequest(), context=context)
        assert [row["model_id"] for row in page.items] == [1]
    finally:
        port.close()
        engine.dispose()
