# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Browser knowledge source reads require both ownership and current DAC."""

from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from management.services.file import access
from nexent.storage.errors import ScopeDenied

KEY = "knowledge_base/station.txt"


@pytest.fixture
def source(mocker):
    row = dict(tenant_id="tenant-a", knowledge_id=12, index_name="observatory")
    ledger = mocker.Mock()
    catalog = mocker.Mock()
    for port in (ledger, catalog):
        port.query.return_value = SimpleNamespace(items=[dict(row)], next_cursor=None)
    mocker.patch.object(access, "document_quota_ports", return_value=nullcontext((catalog, ledger, None)))
    mocker.patch.object(access, "resolve_storage_reference",
                        return_value=SimpleNamespace(bucket_name="test", object_name=KEY))
    reader = mocker.patch.object(access, "KnowledgeFileReader").return_value
    reader.knowledge.return_value = dict(row)
    return ledger.query.return_value, catalog.query.return_value, reader


@pytest.mark.parametrize("user", ["creator", "group-reader"])
def test_current_grant_and_revocation(source, user):
    _, _, reader = source
    assert access.check_file_access(KEY, user, "tenant-a")
    index, actor = reader.knowledge.call_args.args
    assert (index, actor.user_id, actor.tenant_id) == ("observatory", user, "tenant-a")
    reader.knowledge.side_effect = ScopeDenied()
    assert not access.check_file_access(KEY, user, "tenant-a")
    assert not access.check_file_access(KEY, user, "tenant-b")
    assert reader.knowledge.call_count == 2


@pytest.mark.parametrize("port", [0, 1])
@pytest.mark.parametrize("failure", ["missing", "duplicate", "partial", "foreign"])
def test_missing_or_ambiguous_owner_denied_before_dac(source, port, failure):
    page = source[port]
    if failure == "missing":
        page.items.clear()
    elif failure == "duplicate":
        page.items *= 2
    elif failure == "partial":
        page.next_cursor = "more"
    else:
        page.items[0]["tenant_id"] = "other"
    assert not access.check_file_access(KEY, "reader", "tenant-a")
    source[2].knowledge.assert_not_called()


def test_changed_knowledge_or_unavailable_policy_fails_closed(source, caplog):
    reader = source[2]
    reader.knowledge.return_value["knowledge_id"] = 13
    assert not access.check_file_access(KEY, "reader", "tenant-a")
    reader.knowledge.side_effect = RuntimeError("sensitive-value")
    assert not access.check_file_access(KEY, "reader", "tenant-a")
    assert "sensitive-value" not in caplog.text
    assert KEY not in caplog.text
