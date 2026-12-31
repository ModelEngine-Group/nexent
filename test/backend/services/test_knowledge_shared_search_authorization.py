# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""UT-BE-DPR-SHARED-SEARCH-01 uses real own/asset SI projections and actual DAC."""

from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from agentos.knowledge.protocol import KnowledgeSearchAuthorization
from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from infrastructure.rdb import client, knowledge_search_records
from management.services.knowledge_base.search_authorization import (
    authorize_knowledge_search,
)
from nexent.storage.errors import ScopeDenied
from permission.authorization.grants import GrantAction, GrantRecord, GrantScope

from tools.knowledge.search import knowledge_search_revision
from test.backend.services.test_cleanse_authorization import (
    resources as resources,  # noqa: PLC0414
)
from test.backend.services.test_knowledge_file_reader import context
from test.backend.services.test_knowledge_file_reader import (
    reader as reader,  # noqa: PLC0414
)


def test_batch_grant_preserves_resource_tenants_and_requested_order(reader):
    s = reader
    s.update("cleanse_knowledge", embedding_model_id=2)
    grant = authorize_knowledge_search(KnowledgeSearchAuthorization(knowledge_ids=[2, 1]),
                                      s.actor, context=context(), reader=s.service)
    assert [(r.knowledge_id, r.resource_tenant_id) for r in grant.knowledge_bases] == [
        (2, ASSET_OWNER_TENANT_ID), (1, s.actor.tenant_id)]
    assert s.opened == []
    assert s.actor.user_id == "user-a" and s.actor.tenant_id == "tenant-a"


def test_live_search_grants_match_snapshot_revisions(reader, mocker):
    reader.update("cleanse_knowledge", embedding_model_id=2)
    table = reader.tables["cleanse_knowledge"]
    mocker.patch.object(knowledge_search_records, "KnowledgeRecord", SimpleNamespace(
        **dict(table.c),
        knowledge_name=sa.literal("Knowledge base").label("knowledge_name"),
        knowledge_describe=sa.literal("").label("knowledge_describe"),
    ))
    mocker.patch.object(client, "get_db_session", side_effect=lambda: Session(reader.actor_engine))

    def attach_grants(rows, *, session):
        for row in rows:
            row["knowledge_grants"] = (
                [GrantRecord(GrantScope.GROUPS, GrantAction.EDIT, 10)] if row["index_name"] == "kb-one" else []
            )
        return rows

    mocker.patch.object(knowledge_search_records, "attach_knowledge_grants", side_effect=attach_grants)

    compiled_rows = knowledge_search_records.read_knowledge_search_records(reader.actor.tenant_id, ["shared", "kb-one"])
    assert {row["index_name"]: len(row["knowledge_grants"]) for row in compiled_rows} == {"shared": 0, "kb-one": 1}

    request = KnowledgeSearchAuthorization(knowledge_ids=[2, 1], include_grants_in_revision=True)
    grant = authorize_knowledge_search(request, reader.actor, context=context(), reader=reader.service)
    assert [(item.knowledge_id, item.embedding_model_id) for item in grant.knowledge_bases] == [(2, 2), (1, 2)]
    assert {item.collection: item.revision for item in grant.knowledge_bases} == {
        row["index_name"]: knowledge_search_revision(row) for row in compiled_rows
    }
    metadata_request = KnowledgeSearchAuthorization(knowledge_ids=[2, 1])
    metadata_grant = authorize_knowledge_search(metadata_request, reader.actor, context=context(), reader=reader.service)
    assert metadata_request.model_dump() == {"knowledge_ids": [2, 1]}
    assert {item.collection: item.revision for item in metadata_grant.knowledge_bases} == {
        row["index_name"]: knowledge_search_revision({key: value for key, value in row.items() if key != "knowledge_grants"})
        for row in compiled_rows
    }


@pytest.mark.parametrize("fault", ["membership", "missing", "private", "closed", "model"])
def test_mixed_batch_never_returns_partial_authority(reader, fault):
    s = reader
    s.update("cleanse_knowledge", embedding_model_id=2)
    if fault == "membership":
        s.update("cleanse_memberships", delete_flag="Y")
    elif fault in {"private", "closed", "model"}:
        with s.actor_engine.begin() as connection:
            fields = {"ingroup_permission": "PRIVATE", "created_by": "other"} if fault == "private" else (
                {"deletion_request": {"scope": "full"}} if fault == "closed" else {"embedding_model_id": None})
            connection.execute(s.tables["cleanse_knowledge"].update().where(
                s.tables["cleanse_knowledge"].c.knowledge_id == 1).values(**fields))
    with pytest.raises(ScopeDenied):
        authorize_knowledge_search(KnowledgeSearchAuthorization(knowledge_ids=[2, 999 if fault == "missing" else 1]),
                                   s.actor, context=context(), reader=s.service)
    assert s.opened == []


def test_display_name_is_normalized_without_changing_existing_grant_digest():
    row = {"knowledge_id": 1, "index_name": "kb", "tenant_id": "tenant-a", "embedding_model_id": 2}
    expected = knowledge_search_revision(row)
    assert knowledge_search_revision({**row, "knowledge_name": "Display name"}) == expected
    assert knowledge_search_revision({**row, "tenant_id": ASSET_OWNER_TENANT_ID}) != expected


def test_search_revision_tracks_grant_changes_independently_of_group_order():
    def revision(grants):
        return knowledge_search_revision({"knowledge_id": 1, "knowledge_grants": grants})

    view = GrantRecord(GrantScope.GROUPS, GrantAction.VIEW, 7)
    edit = GrantRecord(GrantScope.GROUPS, GrantAction.EDIT, 8)
    expected = revision([view, edit])
    assert revision([edit, view]) == expected
    assert revision([view, GrantRecord(GrantScope.GROUPS, GrantAction.VIEW, 8)]) != expected
    assert revision([view]) != expected
    assert revision([GrantRecord(GrantScope.ALL, GrantAction.VIEW)]) != revision([view])
    assert revision(None) == revision([]) != revision([view])
