# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Migration review and repair cannot confirm stale or cross-model snapshots."""

from unittest.mock import MagicMock, Mock

import pytest
from test.backend.database.model_outlet_helpers import REGISTRY, database, profile, row


@pytest.mark.parametrize("revision", [0, True, "1", 2**31])
def test_invalid_review_revision_never_opens_a_session(database, revision):
    db, client, errors = database
    with pytest.raises(errors.ModelOutletValidationError):
        db.confirm_model_outlet_migration(12, "tenant-one", "admin", revision, registered_references=REGISTRY)
    assert client.sessions == []


def test_review_cas_failure_does_not_claim_confirmation(database, profile):
    db, _, errors = database
    data = profile.model_dump()
    data["provenance"]["provider_metadata"]["migration"] = {"reviewed_revision": None}
    migrated = profile.__class__.model_validate(data)
    session = MagicMock()
    session.execute.return_value.mappings.return_value.first.return_value = row(migrated)
    session.execute.return_value.scalar_one_or_none.return_value = None
    with pytest.raises(errors.ModelOutletConflictError):
        db.confirm_model_outlet_migration(12, "tenant-one", "admin", 1,
            registered_references=REGISTRY, db_session=session)
    assert session.execute.call_count == 2
    session.commit.assert_not_called()
