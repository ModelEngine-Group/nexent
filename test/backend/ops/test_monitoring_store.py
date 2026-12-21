# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Bulk batch-failure reads keep scope, dates and database errors intact."""

from datetime import date
from unittest.mock import MagicMock

import pytest

from ops.db.monitoring.control import BATCH, ControlStore


START, END = date(2026, 11, 18), date(2026, 11, 19)


@pytest.fixture
def database():
    engine = MagicMock()
    return ControlStore(engine), engine.connect.return_value.__enter__.return_value


def test_empty_failure_scope_does_not_open_a_connection(database):
    store, _ = database
    assert store.failed_batch_tenants(iter(()), "model", START, END) == set()
    store.engine.connect.assert_not_called()


@pytest.mark.parametrize("failure", ["connect", "query"])
def test_bulk_failure_read_propagates_database_errors(database, failure):
    store, conn = database
    if failure == "connect":
        store.engine.connect.side_effect = RuntimeError("unavailable")
    else:
        conn.execute.side_effect = RuntimeError("unavailable")
    with pytest.raises(RuntimeError, match="unavailable"):
        store.failed_batch_tenants({"a"}, "model", START, END)
