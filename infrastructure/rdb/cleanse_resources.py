# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read-only, credential-free resource catalogs for Management cleansing authorization."""

from nexent.storage.errors import ScopeDenied
from sqlalchemy import literal, or_, select

from infrastructure.rdb.account_record import (
    TenantGroupInfo,
    TenantGroupUser,
    UserAccount,
    UserTenant,
)
from infrastructure.rdb.knowledge_deletion_metadata import knowledge
from infrastructure.rdb.knowledge_file_record import KnowledgeFileLifecycle
from infrastructure.rdb.record_audit import RecordAudit
from infrastructure.rdb.record_store import SQLRecordStore
from infrastructure.storage.catalog import (
    DatasetCatalog,
    DatasetDefinition,
    FieldDefinition,
)

accounts = UserAccount.__table__
members = UserTenant.__table__
group_links = TenantGroupUser.__table__
groups = TenantGroupInfo.__table__
TABLES = {
    "cleanse_files": KnowledgeFileLifecycle.__table__,
    "knowledge_file_history": KnowledgeFileLifecycle.__table__,
    "cleanse_knowledge": knowledge,
    "cleanse_memberships": UserTenant.__table__,
    "cleanse_accounts": select(
        accounts.c.account_id,
        accounts.c.user_id,
        accounts.c.user_roles,
        accounts.c.delete_flag,
        members.c.tenant_id,
    )
    .select_from(accounts.join(members, accounts.c.user_id == members.c.user_id))
    .where(members.c.delete_flag == "N")
    .subquery("cleanse_accounts"),
    "cleanse_group_memberships": select(
        group_links.c.group_user_id,
        group_links.c.user_id,
        group_links.c.group_id,
        group_links.c.delete_flag,
        groups.c.tenant_id,
    )
    .select_from(group_links.join(groups, group_links.c.group_id == groups.c.group_id))
    .where(groups.c.delete_flag == "N")
    .subquery("cleanse_group_memberships"),
    "cleanse_groups": TenantGroupInfo.__table__,
}
FIELDS = {
    "cleanse_files": "file_id tenant_id knowledge_id original_filename status stage source_generation source_space source_key source_revision source_sha256 bucket_name object_name local_source_path file_size uploaded_at create_time update_time created_by updated_by deletion_request delete_flag",
    "cleanse_knowledge": "knowledge_id tenant_id index_name embedding_model_id created_by group_ids ingroup_permission knowledge_sources preserve_source_file deletion_request delete_flag",
    "cleanse_memberships": "user_tenant_id user_id tenant_id delete_flag",
    "cleanse_accounts": "account_id tenant_id user_id user_roles delete_flag",
    "cleanse_group_memberships": "group_user_id tenant_id user_id group_id delete_flag",
    "cleanse_groups": "group_id tenant_id delete_flag",
}
FIELDS["knowledge_file_history"] = FIELDS["cleanse_files"]
INTEGER_FIELDS = {
    "file_size",
    "embedding_model_id",
    "knowledge_id",
    "source_generation",
    "user_tenant_id",
    "account_id",
    "group_user_id",
    "group_id",
}


def _dataset_definitions(tables):
    definitions = []
    for name, table in tables.items():
        fields = tuple(
            FieldDefinition(
                field,
                "integer"
                if field in INTEGER_FIELDS
                else "boolean"
                if field == "preserve_source_file"
                else "array"
                if field == "user_roles"
                else "object"
                if field == "deletion_request"
                else "string",
                nullable=table.c[field].nullable,
            )
            for field in FIELDS[name].split()
        )
        definitions.append(
            DatasetDefinition(
                name,
                next(
                    iter(
                        table.primary_key.columns
                        if hasattr(table.primary_key, "columns")
                        else table.primary_key
                    )
                ).name,
                fields,
                frozenset({"management"}),
                tenant_field="tenant_id" if "tenant_id" in table.c else None,
                active_field=None if name == "knowledge_file_history" else "delete_flag",
            )
        )
    return definitions


def _identity_tenant_match(column, tenant_id):
    return or_(column == tenant_id, column == "", column.is_(None))


def bind_identity_resources(scope, engine, *, groups=False):
    """Bind a user's own active identity rows, including legacy tenantless rows."""
    if not scope.actor_id:
        raise ScopeDenied()
    namespaces = {"cleanse_memberships", "cleanse_accounts"}
    if groups:
        namespaces |= {"cleanse_group_memberships", "cleanse_groups"}
    if not namespaces <= set(TABLES):
        raise ScopeDenied()
    members = TABLES["cleanse_memberships"]
    accounts = TABLES["cleanse_accounts"]
    membership_rows = (
        select(
            members.c.user_tenant_id,
            members.c.user_id,
            members.c.tenant_id,
            members.c.delete_flag,
            literal(scope.tenant_id).label("scope_tenant_id"),
        )
        .where(
            members.c.user_id == scope.actor_id,
            _identity_tenant_match(members.c.tenant_id, scope.tenant_id),
        )
        .subquery("identity_memberships")
    )
    account_rows = (
        select(
            accounts.c.account_id,
            accounts.c.tenant_id,
            accounts.c.user_id,
            accounts.c.user_roles,
            accounts.c.delete_flag,
            literal(scope.tenant_id).label("scope_tenant_id"),
        )
        .where(
            accounts.c.user_id == scope.actor_id,
            _identity_tenant_match(accounts.c.tenant_id, scope.tenant_id),
        )
        .subquery("identity_accounts")
    )
    definitions = [
        DatasetDefinition(
            "cleanse_memberships",
            "user_tenant_id",
            (
                FieldDefinition("user_tenant_id", "integer"),
                FieldDefinition("user_id", "string"),
                FieldDefinition("tenant_id", "string", nullable=True),
                FieldDefinition("delete_flag", "string"),
                FieldDefinition("scope_tenant_id", "string"),
            ),
            frozenset({"management"}),
            tenant_field="scope_tenant_id",
            active_field="delete_flag",
        ),
        DatasetDefinition(
            "cleanse_accounts",
            "account_id",
            (
                FieldDefinition("account_id", "integer"),
                FieldDefinition("tenant_id", "string", nullable=True),
                FieldDefinition("user_id", "string"),
                FieldDefinition("user_roles", "array"),
                FieldDefinition("delete_flag", "string"),
                FieldDefinition("scope_tenant_id", "string"),
            ),
            frozenset({"management"}),
            tenant_field="scope_tenant_id",
            active_field="delete_flag",
        ),
    ]
    tables = {
        "cleanse_memberships": membership_rows,
        "cleanse_accounts": account_rows,
    }
    if groups:
        group_tables = {
            name: TABLES[name]
            for name in ("cleanse_group_memberships", "cleanse_groups")
        }
        definitions.extend(_dataset_definitions(group_tables))
        tables.update(group_tables)
    return SQLRecordStore(
        scope, DatasetCatalog(tuple(definitions)), tables, engine, revision_fields={}
    )


def bind_cleanse_resources(scope, engine):
    if not scope.namespaces <= set(TABLES):
        raise ScopeDenied()
    tables = {name: table for name, table in TABLES.items() if name in scope.namespaces}
    definitions = _dataset_definitions(tables)
    return SQLRecordStore(
        scope, DatasetCatalog(tuple(definitions)), tables, engine, revision_fields={},
        audit_mappings={name: RecordAudit('create_time','update_time','created_by','updated_by',
            extra_dates=frozenset({'uploaded_at'})) for name in ('cleanse_files','knowledge_file_history') if name in tables},
    )
