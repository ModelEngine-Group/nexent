# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Migration transaction scope, exclusions, dry runs and safe failure persistence."""

from unittest.mock import MagicMock, Mock

import pytest
from sqlalchemy.dialects import postgresql

from test.backend.database.test_model_outlet_db import database, profile, REGISTRY, row  # noqa: F401


def test_batch_locks_legacy_rows_preserves_credentials_and_references(database, profile):
    db, client, _ = database
    session = MagicMock()
    legacy = row(profile)
    legacy.update(profile_schema_version=None, api_key="controlled-key", delete_flag="Y")
    session.execute.return_value.mappings.return_value.all.return_value = [legacy]
    result = db.migrate_legacy_model_records(Mock(return_value=profile), registered_references=REGISTRY, db_session=session)
    assert result == [{"model_id": 12, "tenant_id": "tenant-one", "status": "migrated", "category": None}]
    read, write = [call.args[0] for call in session.execute.call_args_list]
    sql = str(read.compile(dialect=postgresql.dialect()))
    assert "FOR UPDATE" in sql and "profile_schema_version IS NULL" in sql and "model_type IN" in sql
    assert "delete_flag" not in sql.split("WHERE ", 1)[1]
    values = write.compile().params
    assert "api_key" not in values and "delete_flag" not in values and "model_id" not in values
    assert values["max_tokens"] is None and values["model_repo"] is None
    session.commit.assert_not_called()
    assert client.sessions == [session]


def test_stale_or_non_migration_review_never_writes(database, profile):
    db, _, errors = database
    session = MagicMock()
    session.execute.return_value.mappings.return_value.first.return_value = row(profile)
    with pytest.raises(errors.ModelOutletConflictError):
        db.confirm_model_outlet_migration(12, "tenant-one", "admin", 2,
            registered_references=REGISTRY, db_session=session)
    assert session.execute.call_count == 1
    session.reset_mock()
    with pytest.raises(errors.ModelOutletValidationError):
        db.confirm_model_outlet_migration(12, "tenant-one", "admin", 1,
            registered_references=REGISTRY, db_session=session)
    assert session.execute.call_count == 1
