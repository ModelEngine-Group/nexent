# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit regressions for optional CAS presentation metadata."""

from copy import deepcopy
from unittest.mock import Mock

import pytest

from management.services.permission.identity import display as identity


@pytest.mark.parametrize("kind", ["agent", "skill"])
@pytest.mark.parametrize("author,linked,expected", [
    ("a@test", "a", True),
    ("External Author", "a", False),
    ("external@test", "a", False),
    ("a@test", None, False),
])
def test_repository_authors_require_explicit_id_and_matching_platform_email(monkeypatch, kind, author, linked, expected):
    monkeypatch.setattr(identity, "get_cas_identities", Mock(return_value={
        "a": {"cas_username": "作者", "email": "a@test"},
        "b": {"cas_username": "提交人", "email": "b@test"},
    }))
    snapshot = {"created_by": linked}
    if kind == "agent":
        snapshot = {"agent_id": 42, "agent_info": {"42": snapshot}}
    monkeypatch.setattr(identity, "get_repository_agent_identity_ids", Mock(return_value={9: {"author_id": linked}}))
    row = {"agent_repository_id": 9, f"{kind}_info_json": snapshot, "author": author,
           "publisher_user_id": "b", "submitted_by": "b@test"}
    identity.enrich_repository_identities([row], kind)
    assert (row.get("author_cas_username") == "作者") is expected
    assert row["author"] == author
    assert row["submitted_by"] == "b@test"
    assert row["submitted_by_cas_username"] == "提交人"


def test_repository_summary_resolves_versioned_creator_and_publisher_in_batches(monkeypatch):
    associations = Mock(return_value={9: {"author_id": "a", "submitter_id": "b"}})
    monkeypatch.setattr(identity, "get_repository_agent_identity_ids", associations)
    lookup = Mock(return_value={
        "a": {"cas_username": "作者", "email": "a@test"},
        "b": {"cas_username": "提交人", "email": "b@test"},
    })
    monkeypatch.setattr(identity, "get_cas_identities", lookup)
    row = {"agent_repository_id": 9, "author": "a@test", "submitted_by": "b@test"}
    identity.enrich_repository_identities([row], "agent")
    assert identity.repository_identity_fields(row) == {
        "author_cas_username": "作者", "submitted_by_cas_username": "提交人",
    }
    associations.assert_called_once_with({9})
    lookup.assert_called_once_with({"a", "b"})
    assert row["author"] == "a@test"


def test_repository_association_failure_preserves_unverified_author(monkeypatch):
    monkeypatch.setattr(identity, "get_repository_agent_identity_ids", Mock(side_effect=RuntimeError("unavailable")))
    lookup = Mock()
    monkeypatch.setattr(identity, "get_cas_identities", lookup)
    row = {"agent_repository_id": 9, "author": "a@test", "submitted_by": "b@test"}
    original = deepcopy(row)
    identity.enrich_repository_identities([row], "agent")
    assert row == original
    lookup.assert_not_called()


def test_unavailable_lookup_discards_cached_optional_name(monkeypatch):
    monkeypatch.setattr(identity, "get_cas_identities", Mock(side_effect=RuntimeError("unavailable")))
    row = {"id": "a", "username": "a@test", "cas_username": "stale username"}
    identity.enrich_cas_usernames([row], {"cas_username": "id"})
    assert row == {"id": "a", "username": "a@test"}
