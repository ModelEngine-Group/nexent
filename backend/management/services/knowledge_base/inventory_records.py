# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read authorized list rows and display projections through StorageInterface."""

from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from contracts.access.roles import has_any_role
from management.services.knowledge_base.collection.metadata_authorization import (
    metadata_identity,
    metadata_permission,
)
from infrastructure.rdb.knowledge_search_records import attach_knowledge_grants
from infrastructure.rdb.serialization import convert_string_to_list
from nexent.storage.errors import (
    Conflict,
    ScopeDenied,
)
from nexent.storage.models import (
    Comparison,
    Junction,
    PageRequest,
    RecordQuery,
    Sort,
)

from infrastructure.storage.knowledge.collection_metadata import collection_metadata_ports
from infrastructure.storage.knowledge.listing import (
    CATALOG,
    TAGS,
    knowledge_listing_ports,
)
from permission.authorization.grants import GrantScope
from tools.knowledge.search import knowledge_search_revision


def _scope(records, actor, tenant):
    scope = records.scope
    if (scope.system or scope.resource_prefix or scope.service_role != 'management'
        or scope.actor_id != actor.user_id or scope.tenant_id != tenant):
        raise ScopeDenied()


def _pages(records, dataset, query, context):
    cursor, seen = None, set()
    while True:
        page = records.query(dataset, query, PageRequest(limit=500, cursor=cursor), context=context)
        yield from page.items
        if page.next_cursor is None:
            return
        if page.next_cursor in seen:
            raise Conflict()
        seen.add(page.next_cursor); cursor = page.next_cursor


class KnowledgeListingReader:
    def __init__(self, *, ports=knowledge_listing_ports, identities=collection_metadata_ports):
        self.ports, self.identities = ports, identities

    def view(self, actor, targets, *, context):
        with self.identities(actor, context=context) as (identity, permissions, _):
            _, roles, _ = metadata_identity(identity, permissions, actor, 'resources', context=context)
            if has_any_role(roles, {'ADMIN', 'SU'}) or len(roles) > 1 and not targets:
                return 'resources'
            try:
                metadata_identity(identity, permissions, actor, 'inventory', context=context)
            except ScopeDenied:
                return 'resources'
            if any(target != actor.tenant_id for target in targets):
                raise ScopeDenied()
            return 'inventory'

    def snapshot(self, actor, tenant_id, *, view, ordered, context):
        context.remaining()
        with self.identities(actor, context=context) as (identity, permissions, _):
            _, roles, groups = metadata_identity(identity, permissions, actor, view, context=context)
        if (view == 'inventory' and tenant_id != actor.tenant_id
            or tenant_id not in {actor.tenant_id, ASSET_OWNER_TENANT_ID} and not has_any_role(roles, {'SU'})):
            raise ScopeDenied()
        with self.ports(actor, tenant_id, context=context) as records:
            _scope(records, actor, tenant_id)
            ordering = (Sort('update_time', descending=True), Sort('knowledge_id', descending=True),
                        Sort('index_name', descending=True)) if ordered else (Sort('knowledge_id'),)
            result = []
            rows = [dict(row) for row in _pages(records, CATALOG, RecordQuery(order_by=ordering), context)
                    if row['knowledge_sources'] != 'datamate']
            attach_knowledge_grants(rows)
            for row in rows:
                permission = metadata_permission(row, actor, roles, groups, view)
                if permission is None:
                    continue
                grants = row.pop("knowledge_grants", [])
                row["grant_scope"] = (
                    GrantScope.ALL if any(grant.scope == GrantScope.ALL for grant in grants) else GrantScope.GROUPS
                )
                row['_metadata_revision'] = knowledge_search_revision(row)
                row['permission'] = permission
                if row['group_ids']:
                    row['group_ids'] = convert_string_to_list(row['group_ids'])
                else:
                    row['group_ids'] = []
                for field in ('create_time', 'update_time', 'last_summary_time'):
                    value = row.get(field)
                    if isinstance(value, str) and value.endswith('+00:00'):
                        row[field] = value[:-6] + 'Z'
                result.append(row)
            return result

    def tags(self, actor, tenant_id, rows, *, context):
        values = {}
        if rows:
            with self.ports(actor, tenant_id, context=context) as records:
                _scope(records, actor, tenant_id)
                for start in range(0, len(rows), 500):
                    ids = [row['index_name'] for row in rows[start:start+500]]
                    query = RecordQuery(where=Junction('and', (Comparison('resource_type', 'eq', 'knowledge_base'),
                        Comparison('resource_id', 'in', ids))), order_by=(Sort('resource_id'), Sort('assignment_id')))
                    for item in _pages(records, TAGS, query, context):
                        if item['display_value']:
                            values.setdefault(item['resource_id'], []).append(item['display_value'])
        return [{**row, 'tags': list(dict.fromkeys(values.get(row['index_name'], [])))} for row in rows]
