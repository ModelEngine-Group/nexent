// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { useTripleColumns } from "./hooks/useTripleColumns";
import { useGraphRelationNames } from "./hooks/useGraphRelationNames";

import {
  Alert,
  Pagination,
  App,
  Button,
  Empty,
  Space,
  Table,
  Tabs,
  Tooltip,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import {
  DeleteOutlined,
  EditOutlined,
  PlusOutlined,
  ReloadOutlined,
} from "@ant-design/icons";

import type {
  AidpGraphMappingRecord,
  AidpGraphOrdinaryTripleRecord,
  AidpGraphTerminologyRecord,
  AidpGraphTerminologyTriple,
  AidpGraphTripleItem,
  AidpGraphTripleType,
} from "@/ext_components/aidp/shared/types/graph";
import { getAidpErrorMessage } from "@/ext_components/aidp/shared/utils/aidpErrorUtils";
import { useConfirmModal } from "@/hooks/useConfirmModal";
import log from "@/lib/logger";

import {
  useAddAidpGraphTriples,
  useAidpGraphTriples,
  useChangeAidpGraphAlias,
  useDeleteAidpGraphTriples,
  useGraphInvalidation,
} from "./hooks/useAidpGraphQueries";
import {
  AddMappingDrawer,
  AddTerminologyDrawer,
  EditMappingDrawer,
} from "./TripleFormDrawers";
import { TripleSpreadsheet } from "./TripleSpreadsheet";

interface AidpGraphManagementTabProps {
  knowledgeBaseId: string;
  knowledgeBaseName?: string;
  canEdit: boolean;
}

type TripleTab = "terminology" | "ordinary" | "mappings";

const ALIAS_RELATION = "alias_of";

const keyedRows = <T extends { edge_id?: string }>(
  rows: T[],
  identity: (row: T) => unknown[]
) =>
  rows.map((row, index) => ({
    ...row,
    key: JSON.stringify([row.edge_id, index, ...identity(row)]),
  }));

const deletableTerm = (row: AidpGraphTerminologyRecord) =>
  !!(
    row.can_delete !== false &&
    row.relation &&
    row.relation !== ALIAS_RELATION &&
    row.source.term &&
    row.target.term
  );

const actionableMapping = (row: AidpGraphMappingRecord) =>
  !!(row.direction_known !== false && row.entity && row.standard);

/** Fetch one Edges page for the active tab. */
const AidpGraphManagementTab: React.FC<AidpGraphManagementTabProps> = ({
  knowledgeBaseId,
  knowledgeBaseName,
  canEdit,
}) => {
  const { t } = useTranslation();
  const relations = useGraphRelationNames();
  const { message } = App.useApp();
  const { confirm } = useConfirmModal();
  const [addType, setAddType] = useState<AidpGraphTripleType | null>(null);
  const [addSubmitting, setAddSubmitting] = useState(false);
  const [deletingKey, setDeletingKey] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<TripleTab>("ordinary");
  const [selectedKeys, setSelectedKeys] = useState<React.Key[]>([]);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);

  const triplesQuery = useAidpGraphTriples(knowledgeBaseId, {
    group: activeTab,
    page,
    page_size: pageSize,
  });
  const total =
    triplesQuery.data?.total_edge_count ?? triplesQuery.data?.total_count;
  const offset = (page - 1) * pageSize;
  const hasNext =
    total == null ? triplesQuery.data?.has_more : offset + pageSize < total;
  const changePage = (next: number, size: number) => {
    setSelectedKeys([]);
    setPage(next);
    setPageSize(size);
  };
  const addMutation = useAddAidpGraphTriples(knowledgeBaseId);
  const deleteMutation = useDeleteAidpGraphTriples(knowledgeBaseId);
  const aliasMutation = useChangeAidpGraphAlias(knowledgeBaseId);
  const [editing, setEditing] = useState<AidpGraphMappingRecord | null>(null);

  const terminologyRows = useMemo(
    () =>
      keyedRows(triplesQuery.data?.terminology || [], (row) => [
        row.source.term,
        row.relation,
        row.target.term,
      ]),
    [triplesQuery.data]
  );
  const ordinaryRows = useMemo(
    () =>
      keyedRows(triplesQuery.data?.ordinary || [], (row) => [
        row.source,
        row.relation,
        row.target,
      ]),
    [triplesQuery.data]
  );
  const mappingRows = useMemo(
    () =>
      keyedRows(triplesQuery.data?.mappings || [], (row) => [
        row.standard,
        row.entity,
      ]),
    [triplesQuery.data]
  );

  const loadError = triplesQuery.isError
    ? getAidpErrorMessage(
        triplesQuery.error,
        t,
        t("aidpKnowledge.graphTriplesLoadFailed")
      )
    : undefined;

  const refresh = useGraphInvalidation(knowledgeBaseId);
  const [bulkSubmitting, setBulkSubmitting] = useState(false);
  const writePending =
    bulkSubmitting ||
    deletingKey !== null ||
    aliasMutation.isPending ||
    addSubmitting;

  const saveMapping = async (newStandard: string) => {
    if (
      !canEdit ||
      writePending ||
      editing?.direction_known === false ||
      !editing?.entity ||
      !editing.standard ||
      !newStandard
    )
      return;
    try {
      await aliasMutation.mutateAsync({
        action: "edit",
        items: [
          {
            entity: editing.entity,
            standard: editing.standard,
            new_standard: newStandard,
          },
        ],
      });
      setEditing(null);
      setSelectedKeys([]);
      message.success(t("aidpKnowledge.graphEditMappingSuccess"));
      await refresh();
    } catch (error) {
      message.error(
        getAidpErrorMessage(error, t, t("aidpKnowledge.graphEditMappingFailed"))
      );
    }
  };

  const {
    terminology,
    ordinary: ordinaryColumns,
    mappings,
  } = useTripleColumns(terminologyRows, ordinaryRows, mappingRows);

  const deleteButton = (key: string, onDelete: () => void) => (
    <Tooltip title={t("common.delete")}>
      <Button
        type="text"
        size="small"
        aria-label={t("common.delete")}
        icon={<DeleteOutlined />}
        loading={deletingKey === key}
        disabled={!canEdit || writePending}
        onClick={onDelete}
      />
    </Tooltip>
  );

  const terminologyColumns: ColumnsType<AidpGraphTerminologyRecord> = [
    ...terminology,
    {
      title: t("aidpKnowledge.detailOperation"),
      key: "actions",
      width: 90,
      fixed: "right",
      render: (_, row, index) => {
        if (!deletableTerm(row)) return t("aidpKnowledge.graphReadonlyTag");
        const key = terminologyRows[index].key;
        return deleteButton(key, () => void handleDelete(key));
      },
    },
  ];

  const mappingColumns: ColumnsType<AidpGraphMappingRecord> = [
    ...mappings,
    {
      title: t("aidpKnowledge.detailOperation"),
      key: "actions",
      width: 110,
      fixed: "right",
      render: (_, row, index) => {
        if (!actionableMapping(row)) return t("aidpKnowledge.graphReadonlyTag");
        const key = mappingRows[index].key;
        return (
          <div className="flex items-center gap-2 whitespace-nowrap">
            <Tooltip title={t("aidpKnowledge.graphModify")}>
              <Button
                type="text"
                size="small"
                aria-label={t("aidpKnowledge.graphModify")}
                icon={<EditOutlined />}
                disabled={!canEdit || writePending}
                onClick={() => setEditing(row)}
              />
            </Tooltip>
            {deleteButton(key, () => void handleDelete(key))}
          </div>
        );
      },
    },
  ];

  const handleAddSubmit = async (item: AidpGraphTripleItem) => {
    if (!canEdit || !addType || writePending) return;
    setAddSubmitting(true);
    try {
      const result = await addMutation.mutateAsync({
        type: addType,
        items: [item],
      });
      const added = result.added_count;
      if (added == null) {
        message.success(t("aidpKnowledge.graphWriteAccepted"));
      } else if (added === 0) {
        message.warning(t("aidpKnowledge.graphAddNothing"));
      } else {
        message.success(t("aidpKnowledge.graphAddSuccess", { count: added }));
      }
      setAddType(null);
      await refresh();
    } catch (error) {
      log.error("Failed to add AIDP graph triple:", {
        id: knowledgeBaseId,
        type: addType,
        error,
      });
      message.error(
        getAidpErrorMessage(error, t, t("aidpKnowledge.graphAddFailed"))
      );
    } finally {
      setAddSubmitting(false);
    }
  };

  const handleDelete = async (key?: string) => {
    if (!canEdit || writePending) return;
    const selected = new Set(key ? [key] : selectedKeys);
    const terms = new Map<string, AidpGraphTerminologyTriple>();
    const aliases: { entity: string; standard: string }[] = [];
    if (activeTab === "terminology") {
      for (const row of terminologyRows) {
        if (!selected.has(row.key) || !deletableTerm(row) || !row.relation)
          continue;
        const item = {
          source: { term: row.source.term },
          relation: row.relation,
          target: { term: row.target.term },
        };
        terms.set(JSON.stringify(item), item);
      }
    } else if (activeTab === "mappings") {
      for (const row of mappingRows) {
        if (
          !selected.has(row.key) ||
          !actionableMapping(row) ||
          !row.entity ||
          !row.standard
        )
          continue;
        aliases.push({ entity: row.entity, standard: row.standard });
      }
    }
    const count = terms.size + aliases.length;
    if (!count) return;
    const items = [...terms.values()];
    const mapping = aliases.length > 0;
    const title = mapping
      ? t("aidpKnowledge.graphDeleteMappingTitle")
      : t("aidpKnowledge.graphDeleteTripleTitle");
    const detail = mapping
      ? t("aidpKnowledge.graphDeleteMappingConfirm", aliases[0])
      : t("aidpKnowledge.graphDeleteTermConfirm", {
          source: items[0].source.term,
          relation: relations.label(items[0].relation),
          target: items[0].target.term,
        });
    await confirm({
      title,
      danger: false,
      content: (
        <div className="space-y-2 break-words">
          <p>
            {key
              ? detail
              : t(
                  mapping
                    ? "aidpKnowledge.graphBulkAliasConfirm"
                    : "aidpKnowledge.graphBulkDeleteConfirm",
                  { count }
                )}
          </p>
          <p>
            {t(
              mapping
                ? "aidpKnowledge.graphDeleteMappingHint"
                : "aidpKnowledge.graphDeleteTerminologyHint"
            )}
          </p>
        </div>
      ),
      onOk: async () => {
        if (key) setDeletingKey(key);
        else setBulkSubmitting(true);
        try {
          let deleted = aliases.length;
          if (mapping) {
            await aliasMutation.mutateAsync({
              action: "reject",
              items: aliases,
            });
            message.success(t("aidpKnowledge.graphDeleteAliasSuccess"));
          } else {
            const result = await deleteMutation.mutateAsync(items);
            deleted = result.deleted_count ?? items.length;
            if (result.deleted_count == null)
              message.success(t("aidpKnowledge.graphWriteAccepted"));
            else if (result.deleted_count === 0)
              message.warning(t("aidpKnowledge.graphDeleteNothing"));
            else
              message.success(
                t("aidpKnowledge.graphDeleteTerminologySuccess", {
                  count: result.deleted_count,
                })
              );
          }
          // Invalidate before changing pages so the previous page is fetched
          // once, without first querying an empty offset after the last delete.
          const pageRows = mapping ? mappingRows : terminologyRows;
          if (page > 1 && hasNext === false && deleted >= pageRows.length) {
            await refresh("none");
            changePage(page - 1, pageSize);
          } else {
            setSelectedKeys([]);
            await refresh();
          }
        } catch (error) {
          message.error(
            getAidpErrorMessage(
              error,
              t,
              t("aidpKnowledge.graphDeleteTripleFailed")
            )
          );
          throw error;
        } finally {
          setDeletingKey(null);
          setBulkSubmitting(false);
        }
      },
    });
  };

  const selection = new Set(selectedKeys);
  const selectedItems: AidpGraphTripleItem[] =
    activeTab === "terminology"
      ? terminologyRows
          .filter((row) => selection.has(row.key))
          .map((row) => ({
            source: {
              term: row.source.term,
              term_code: row.source.term_code ?? undefined,
            },
            relation: row.relation ?? "",
            target: {
              term: row.target.term,
              term_code: row.target.term_code ?? undefined,
            },
            group_id: row.group_id ?? undefined,
          }))
      : mappingRows
          .filter((row) => selection.has(row.key))
          .map((row) => ({
            source: {
              term: row.standard ?? "",
              term_code: row.standard_code ?? undefined,
            },
            target: { alias: row.entity ?? "" },
            group_id: row.group_id ?? undefined,
          }));

  const descriptions = {
    ordinary: t("aidpKnowledge.graphOrdinaryHint"),
    terminology: t("aidpKnowledge.graphTerminologyHint"),
    mappings: t("aidpKnowledge.graphMappingsHint"),
  };
  const tabLabel = (tab: TripleTab, label: string) => (
    <Tooltip title={descriptions[tab]}>
      <span>{label}</span>
    </Tooltip>
  );

  const toolbar = (
    <>
      <div className="mb-4 flex flex-wrap items-center justify-end gap-2">
        <Tooltip title={t("aidpKnowledge.refresh")}>
          <Button
            aria-label={t("aidpKnowledge.refresh")}
            icon={<ReloadOutlined spin={triplesQuery.isFetching} />}
            onClick={() => {
              setSelectedKeys([]);
              void refresh();
            }}
          />
        </Tooltip>
        {canEdit && activeTab !== "ordinary" && (
          <Button
            aria-label={t("aidpKnowledge.graphBulkDelete")}
            disabled={writePending || selectedKeys.length === 0}
            loading={bulkSubmitting}
            onClick={() => void handleDelete()}
          >
            {t("common.delete")}
          </Button>
        )}
        {activeTab !== "ordinary" && (
          <TripleSpreadsheet
            key={activeTab}
            id={knowledgeBaseId}
            name={knowledgeBaseName || knowledgeBaseId}
            group={activeTab}
            canEdit={canEdit}
            disabled={writePending}
            selected={selectedItems}
            onChanged={() => {
              setSelectedKeys([]);
              void refresh();
            }}
          />
        )}
        {canEdit && activeTab !== "ordinary" && (
          <Button
            type="primary"
            icon={<PlusOutlined />}
            disabled={writePending}
            onClick={() =>
              setAddType(activeTab === "terminology" ? "terminology" : "alias")
            }
          >
            {t("aidpKnowledge.graphAdd")}
          </Button>
        )}
      </div>
      {!canEdit && (
        <Alert
          className="mb-3"
          type="warning"
          showIcon
          title={t("aidpKnowledge.graphReadonly")}
        />
      )}
      {loadError && (
        <Alert className="mb-3" type="error" showIcon title={loadError} />
      )}
    </>
  );

  const emptyText = loadError ? null : (
    <Empty description={t("aidpKnowledge.graphTriplesEmpty")} />
  );

  return (
    <div className="flex min-h-[400px] flex-col gap-3">
      <Tabs
        destroyOnHidden
        activeKey={activeTab}
        onChange={(key) => {
          setActiveTab(key as TripleTab);
          changePage(1, pageSize);
        }}
        items={[
          {
            key: "ordinary",
            label: tabLabel("ordinary", t("aidpKnowledge.graphSubTabOrdinary")),
            children: (
              <>
                {toolbar}
                <Table<AidpGraphOrdinaryTripleRecord>
                  rowKey="key"
                  columns={ordinaryColumns}
                  dataSource={ordinaryRows}
                  loading={triplesQuery.isFetching}
                  pagination={false}
                  size="middle"
                  scroll={{ x: 800 }}
                  locale={{ emptyText }}
                />
              </>
            ),
          },
          {
            key: "terminology",
            label: tabLabel(
              "terminology",
              t("aidpKnowledge.graphSubTabTerminology")
            ),
            children: (
              <>
                {toolbar}
                <Table<AidpGraphTerminologyRecord>
                  rowKey="key"
                  columns={terminologyColumns}
                  dataSource={terminologyRows}
                  loading={triplesQuery.isFetching}
                  rowSelection={{
                    getCheckboxProps: (record) => ({
                      disabled: writePending || !deletableTerm(record),
                    }),
                    selectedRowKeys: selectedKeys,
                    onChange: setSelectedKeys,
                  }}
                  pagination={false}
                  size="middle"
                  scroll={{ x: 750 }}
                  locale={{ emptyText }}
                />
              </>
            ),
          },
          {
            key: "mappings",
            label: tabLabel("mappings", t("aidpKnowledge.graphSubTabMappings")),
            children: (
              <>
                {toolbar}
                <Table<AidpGraphMappingRecord>
                  rowKey="key"
                  columns={mappingColumns}
                  dataSource={mappingRows}
                  loading={triplesQuery.isFetching}
                  rowSelection={{
                    getCheckboxProps: (record) => ({
                      disabled: writePending || !actionableMapping(record),
                    }),
                    selectedRowKeys: selectedKeys,
                    onChange: setSelectedKeys,
                  }}
                  pagination={false}
                  size="middle"
                  scroll={{ x: 820 }}
                  locale={{ emptyText }}
                />
              </>
            ),
          },
        ]}
      />

      <div className="flex flex-wrap items-center justify-end gap-3">
        {total != null && (
          <span className="mr-auto">
            {t("common.pagination.total", { total })}
          </span>
        )}
        {total != null && total > 0 ? (
          <Pagination
            current={page}
            pageSize={pageSize}
            total={Math.min(total, 100000 + pageSize)}
            pageSizeOptions={[10, 20, 50, 100]}
            showSizeChanger
            onChange={(next, size) =>
              changePage(size === pageSize ? next : 1, size)
            }
          />
        ) : (
          (page > 1 || hasNext) && (
            <Space>
              <Button
                disabled={page === 1}
                onClick={() => changePage(page - 1, pageSize)}
              >
                {t("aidpKnowledge.graphPrevPage")}
              </Button>
              <span>{page}</span>
              <Button
                disabled={!hasNext || offset + pageSize > 100000}
                onClick={() => changePage(page + 1, pageSize)}
              >
                {t("aidpKnowledge.graphNextPage")}
              </Button>
            </Space>
          )
        )}
      </div>

      <EditMappingDrawer
        open={!!editing}
        mapping={editing}
        onClose={() => setEditing(null)}
        onSubmit={saveMapping}
        busy={aliasMutation.isPending}
        disabled={!canEdit}
      />
      <AddTerminologyDrawer
        open={addType === "terminology"}
        busy={addSubmitting}
        disabled={!canEdit}
        onSubmit={handleAddSubmit}
        onClose={() => setAddType(null)}
      />
      <AddMappingDrawer
        open={addType === "alias"}
        busy={addSubmitting}
        disabled={!canEdit}
        onSubmit={handleAddSubmit}
        onClose={() => setAddType(null)}
      />
    </div>
  );
};

export default AidpGraphManagementTab;
