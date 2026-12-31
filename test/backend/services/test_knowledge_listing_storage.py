# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""UT-BE-DPR-LIST-SI-01 prove scoped catalog, model and tag projections."""

from contextlib import contextmanager
from datetime import datetime
from time import monotonic
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from management.services.knowledge_base import inventory_records as module
from nexent.storage.errors import ScopeDenied
from nexent.storage.models import OperationContext

from agentos.identity import ServicePrincipal
from infrastructure.storage.knowledge.catalog import knowledge
from infrastructure.storage.knowledge.listing import (
    bind_listing_records,
    tag_assignments,
    tag_values,
)
from infrastructure.rdb.tenant_config_record import TenantConfig


@pytest.fixture
def storage(mocker):
    from permission.authorization.grants import GrantAction, GrantRecord, GrantScope

    def attach_grants(rows):
        for row in rows:
            row["knowledge_grants"] = {
                3: [GrantRecord(GrantScope.GROUPS, GrantAction.VIEW, 5)],
                4: [GrantRecord(GrantScope.GROUPS, GrantAction.VIEW, 8)],
            }.get(row["knowledge_id"], [])
        return rows

    mocker.patch.object(module, "attach_knowledge_grants", side_effect=attach_grants)
    mocker.patch("permission.authorization.dac.get_role_permissions", return_value={"kb:view", "kb:edit"})
    engine = sa.create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=sa.pool.StaticPool,
                              execution_options={'schema_translate_map': {'nexent': None}})
    models = sa.Table('model_record_t', sa.MetaData(), sa.Column('model_id', sa.Integer, primary_key=True),
        *(sa.Column(name, sa.String) for name in ('tenant_id', 'model_type', 'delete_flag')), schema='nexent')
    for table in (knowledge, tag_assignments, tag_values, TenantConfig.__table__, models):
        table.create(engine)
    actor = ServicePrincipal('reader', 'tenant-a')
    roles = ['DEV']
    @contextmanager
    def identities(*args, **kwargs):
        yield None, None, None
    mocker.patch.object(module, 'metadata_identity', side_effect=lambda *a, **kw: ({'tenant_id': 'tenant-a'}, tuple(roles), [5]))
    opened = []
    @contextmanager
    def ports(principal, tenant, *, context):
        assert principal == actor
        records = bind_listing_records(principal, tenant, engine)
        opened.append(records)
        try:
            yield records
        finally:
            records.close()
    with engine.begin() as conn:
        conn.execute(models.insert(), [
            {'model_id': 1, 'tenant_id': 'tenant-a', 'model_type': 'multi_embedding', 'delete_flag': 'N'},
            {'model_id': 2, 'tenant_id': 'tenant-b', 'model_type': 'multi_embedding', 'delete_flag': 'N'},
            {'model_id': 3, 'tenant_id': 'tenant-a', 'model_type': 'multi_embedding', 'delete_flag': 'Y'},
            {'model_id': 4, 'tenant_id': 'tenant-a', 'model_type': 'embedding', 'delete_flag': 'N'},
        ])
        for key, tenant, owner, permission, deleted, source in [(1,'tenant-a','reader','PRIVATE','N','elasticsearch'),
            (2,'tenant-a','other','PRIVATE','N','elasticsearch'), (3,'tenant-a','other','READ_ONLY','N','elasticsearch'),
            (4,'tenant-b','other','EDIT','N','elasticsearch'), (5,'tenant-a','reader','EDIT','Y','elasticsearch'),
            (6,'tenant-a','reader','EDIT','N','datamate')]:
            conn.execute(knowledge.insert(), {'knowledge_id':key,'tenant_id':tenant,'index_name':f'kb-{key}',
                'knowledge_name':f'Name {key}','knowledge_sources':source,'created_by':owner,'updated_by':owner,
                'ingroup_permission':permission,'group_ids':'5' if key==3 else None,'delete_flag':deleted,'version':1,
                'embedding_model_id':1 if key == 1 else None,
                'embedding_model_name':'Displayed' if key == 1 else None,
                'update_time':datetime(2026,1,key),'preserve_source_file':False})  # noqa: DTZ001 - Legacy timestamps are naive.
        conn.execute(TenantConfig.__table__.insert(), {'tenant_config_id':1,'tenant_id':'tenant-a',
            'config_key':'DEFAULT_GROUP_ID','config_value':'9','delete_flag':'N'})
        conn.execute(tag_values.insert(), [{'value_id':1,'tenant_id':'tenant-a','definition_id':1,'display_value':'First','delete_flag':'Y'},
            {'value_id':2,'tenant_id':'tenant-a','definition_id':1,'display_value':'Second','delete_flag':'N'}])
        for key, value, deleted in [(1,2,'N'),(2,1,'N'),(3,2,'N'),(4,1,'Y')]:
            conn.execute(tag_assignments.insert(), {'assignment_id':key,'tenant_id':'tenant-a','definition_id':1,
                'value_id':value,'resource_type':'knowledge_base','resource_id':'kb-1','delete_flag':deleted})
    reader = module.KnowledgeListingReader(ports=ports, identities=identities)
    yield SimpleNamespace(**locals())
    engine.dispose()


def context():
    return OperationContext('listing-storage', monotonic()+10)


def test_catalog_dac_sorting_explicit_groups_and_original_timestamp_format(storage):
    s = storage
    rows = s.reader.snapshot(s.actor, 'tenant-a', view='resources', ordered=True, context=context())
    assert [r['knowledge_id'] for r in rows] == [3,1]
    assert rows[0]['permission']=='READ_ONLY' and rows[0]['group_ids']==[5]
    assert rows[1]['permission']=='CREATOR' and rows[1]['group_ids']==[]
    assert rows[1]['update_time']=='2026-01-01T00:00:00Z'


@pytest.mark.parametrize("phase", ["files", "collection_submitting", "metadata_pending"])
def test_catalog_excludes_deleting_knowledge_before_cleanup(storage, phase):
    with storage.engine.begin() as conn:
        conn.execute(knowledge.update().where(knowledge.c.knowledge_id == 1).values(
            deletion_request={"knowledge_id": 1, "phase": phase}
        ))
    rows = storage.reader.snapshot(storage.actor, "tenant-a", view="resources", ordered=True, context=context())
    assert [row["knowledge_id"] for row in rows] == [3]
    with storage.engine.connect() as conn:
        assert conn.scalar(sa.select(knowledge.c.delete_flag).where(knowledge.c.knowledge_id == 1)) == "N"


def test_tags_preserve_join_order_dedup_and_legacy_deleted_value_semantics(storage):
    s = storage
    rows = s.reader.tags(s.actor, 'tenant-a', [{'index_name':'kb-1'}], context=context())
    assert rows[0]['tags']==['Second','First']


@pytest.mark.parametrize('model_id, expected', [(1, True), (2, False), (3, False), (4, False), (None, False), (99, False)])
def test_model_projection_uses_one_tenant_scoped_join(storage, model_id, expected):
    s = storage
    with s.engine.begin() as conn:
        conn.execute(knowledge.update().where(knowledge.c.knowledge_id == 1).values(embedding_model_id=model_id))
    statements = []
    sa.event.listen(s.engine, 'before_cursor_execute',
                    lambda conn, cursor, statement, *args: statements.append(statement))
    rows = s.reader.snapshot(s.actor, 'tenant-a', view='resources', ordered=False, context=context())
    owned, shared = rows
    assert (owned['embedding_model_name'], owned['is_multimodal']) == ('Displayed', expected)
    assert (shared['embedding_model_name'], shared['is_multimodal']) == (None, False)
    knowledge_queries = [statement for statement in statements if 'knowledge_record_t' in statement]
    assert len(knowledge_queries) == 1 and 'LEFT OUTER JOIN' in knowledge_queries[0]
    assert [statement for statement in statements if 'model_record_t' in statement] == knowledge_queries
    assert 'api_key' not in knowledge_queries[0] and 'http_headers' not in knowledge_queries[0]


def test_foreign_tenant_requires_live_su_without_changing_actor(storage):
    s = storage
    with pytest.raises(ScopeDenied):
        s.reader.snapshot(s.actor,'tenant-b',view='resources',ordered=False,context=context())
    s.roles[:]=['SU']
    rows = s.reader.snapshot(s.actor,'tenant-b',view='resources',ordered=False,context=context())
    assert [r['knowledge_id'] for r in rows]==[4] and s.opened[-1].scope.actor_id=='reader'


def test_list_indices_distinguishes_public_and_group_read_access(storage, mocker):
    from permission.authorization.grants import GrantAction, GrantRecord, GrantScope

    def attach_grants(rows):
        for row in rows:
            row["knowledge_grants"] = {
                2: [GrantRecord(GrantScope.ALL, GrantAction.VIEW)],
                3: [GrantRecord(GrantScope.GROUPS, GrantAction.VIEW, 5)],
            }.get(row["knowledge_id"], [])
        return rows

    mocker.patch.object(module, "attach_knowledge_grants", side_effect=attach_grants)
    rows = storage.reader.snapshot(storage.actor, "tenant-a", view="resources", ordered=True, context=context())
    result = {row["knowledge_id"]: row for row in rows}
    assert result[2]["grant_scope"] == "all"
    assert result[3]["grant_scope"] == "groups"
    assert result[2]["permission"] == result[3]["permission"] == "READ_ONLY"
    assert all("knowledge_grants" not in row for row in rows)
