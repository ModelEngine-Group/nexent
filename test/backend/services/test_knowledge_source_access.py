# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Live KB grants and committed storage ownership at the file read boundary."""

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from management.services.file import access
from nexent.storage.errors import DeadlineExceeded, Unavailable
from nexent.storage.models import StorageScope

from infrastructure.rdb.cleanse_resources import bind_cleanse_resources
from test.backend.services.test_cleanse_authorization import resources  # noqa: F401
from test.backend.services.test_knowledge_file_reader import reader  # noqa: F401
from test.backend.services.test_storage_object_deletion import deletion  # noqa: F401

ONE, TWO = "knowledge_base/one", "knowledge_base/two"
BINDING = ("user-a", "tenant-a", 1, 1)


@pytest.fixture
def source(deletion, monkeypatch):  # noqa: F811
    @contextmanager
    def ports(actor, *, context):
        with deletion.ledger_ports(actor.tenant_id, actor.user_id, context=context) as ledger:
            yield None, ledger, None

    @contextmanager
    def knowledge(tenant, user, *, context):
        scope = StorageScope("management", tenant, user, set(deletion.r.tables) - {"cleanse_files", "knowledge_file_history"})
        records = bind_cleanse_resources(scope, deletion.engine)
        try:
            yield records
        finally:
            records.close()

    monkeypatch.setattr(access, "document_quota_ports", ports)
    monkeypatch.setattr(access, "knowledge_resource_ports", knowledge)
    return deletion


def read(*names, unavailable=None):
    return access._knowledge_read_grants(list(names), "user-a", "tenant-a", unavailable=unavailable)


def add_second(source, knowledge_id=1):
    row = dict(source.row(), storage_object_id=2, object_name=TWO, knowledge_id=knowledge_id)
    with source.engine.begin() as conn:
        conn.execute(source.table.insert(), row)


def test_current_grant_and_revocation(source, mocker):
    assert read(ONE) == {ONE: BINDING}
    source.r.update("cleanse_knowledge", created_by="other", ingroup_permission="READ_ONLY")
    add_second(source)
    lookup = mocker.patch.object(
        access.KnowledgeFileAuthorization, "resolve_knowledge", autospec=True,
        side_effect=access.KnowledgeFileAuthorization.resolve_knowledge,
    )
    assert read(ONE, TWO, ONE, "knowledge_base/absent") == {
        ONE: BINDING, TWO: ("user-a", "tenant-a", 1, 2),
    }
    assert lookup.call_count == 1
    assert lookup.call_args.args[1] == 1 and lookup.call_args.kwargs["edit"] is False
    source.r.update("cleanse_knowledge", ingroup_permission="PRIVATE")
    assert read(ONE, TWO) == {}


@pytest.mark.parametrize("change", [
    {"knowledge_id": 10}, {"index_name": "absent"}, {"tenant_id": "foreign"},
    {"status": "DELETED"}, {"delete_flag": "Y"}, {"bucket_name": "foreign"},
])
def test_no_read_grant_for_stale_foreign_or_unknown_ledger(source, change):
    with source.engine.begin() as conn:
        conn.execute(source.table.update().values(**change))
    assert read(ONE) == {}


@pytest.mark.parametrize("change", [
    {"delete_flag": "Y"}, {"tenant_id": "other"}, {"deletion_request": "pending"},
])
def test_inactive_or_foreign_knowledge_denied(source, change):
    source.r.update("cleanse_knowledge", **change)
    assert read(ONE) == {}


@pytest.mark.parametrize("failure", ["missing", "duplicate", "partial", "foreign", "wrong-key"])
def test_missing_or_ambiguous_owner_denied_before_dac(source, mocker, failure):
    row = source.row()
    page = SimpleNamespace(items=[row], next_cursor=None)
    if failure == "missing":
        page.items.clear()
    elif failure == "duplicate":
        page.items *= 2
    elif failure == "partial":
        page.next_cursor = "more"
    elif failure == "foreign":
        row["tenant_id"] = "other"
    else:
        row["object_name"] = TWO
    ledger = mocker.Mock()
    ledger.query.return_value = page
    assert not access._knowledge_sources(ledger, [ONE], "tenant-a", None)


def test_missing_role_or_bucket_fails_closed(source, monkeypatch):
    monkeypatch.setattr("permission.authorization.dac.get_role_permissions", lambda *args, **kwargs: set())
    assert read(ONE) == {}
    monkeypatch.setattr(access.environment, "MINIO_DEFAULT_BUCKET", "")
    with pytest.raises(Unavailable):
        read(ONE)


@pytest.mark.parametrize("error", [Unavailable(), DeadlineExceeded()])
def test_policy_errors_propagate_without_disclosing_keys(source, mocker, caplog, error):
    mocker.patch.object(access.KnowledgeFileAuthorization, "resolve_knowledge", side_effect=error)
    with pytest.raises(type(error)):
        read(ONE)
    assert ONE not in caplog.text


def test_batch_preserves_grants_from_healthy_knowledge_bases(source, monkeypatch):
    add_second(source, knowledge_id=2)
    lookup = access.KnowledgeFileAuthorization.resolve_knowledge

    def resolve(self, knowledge_id, **kwargs):
        if knowledge_id == 2:
            raise Unavailable()
        return lookup(self, knowledge_id, **kwargs)

    monkeypatch.setattr(access.KnowledgeFileAuthorization, "resolve_knowledge", resolve)
    unavailable = set()
    assert read(ONE, TWO, unavailable=unavailable) == {ONE: BINDING}
    assert unavailable == {TWO}


@pytest.mark.asyncio
async def test_source_read_requires_current_actor_before_dispatch(mocker):
    dispatch = mocker.patch.object(access, "run_blocking", new_callable=AsyncMock)
    assert await access.read_file_grants([ONE], None, "tenant-a") == {}
    assert await access.read_file_grants([ONE], "user-a", "") == {}
    assert await access.read_file_grants([], "user-a", "tenant-a") == {}
    dispatch.assert_not_awaited()
    assert not access.partner_owns_knowledge_source(ONE, "", "")
