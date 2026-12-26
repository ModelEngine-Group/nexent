// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { useTripleColumns } from "./hooks/useTripleColumns";
import { useGraphRelationNames } from "./hooks/useGraphRelationNames";

import { Alert, App, Button, Empty, Input, Space, Tabs, Tooltip } from "antd";
import type { ColumnsType } from "antd/es/table";
import {
  DeleteOutlined,
  EditOutlined,
  PlusOutlined,
  ReloadOutlined,
  SearchOutlined,
} from "@ant-design/icons";

import { useDeployment } from "@/components/providers/deploymentProvider";
import type {
  AidpGraphMappingRecord,
  AidpGraphOrdinaryTripleRecord,
  AidpGraphTerminologyRecord,
  AidpGraphTerminologyTriple,
  AidpGraphTripleItem,
  AidpGraphTripleType,
} from "@/ext_components/aidp/shared/types/graph";
import AidpPagination from "@/ext_components/aidp/shared/components/AidpPagination";
import { getTripleErrorMessage } from "@/ext_components/aidp/shared/utils/aidpErrorUtils";
import { useConfirmModal } from "@/hooks/useConfirmModal";
import log from "@/lib/logger";

import {
  useAddAidpGraphTriples,
  useAidpGraphAliasMappings,
  useAidpGraphTriples,
  useChangeAidpGraphAlias,
  useDeleteAidpGraphTriples,
} from "./hooks/useAidpGraphQueries";
import {
  AddMappingDrawer,
  AddTerminologyDrawer,
  EditMappingDrawer,
} from "./TripleFormDrawers";
import { TripleSpreadsheet } from "./TripleSpreadsheet";
import { TripleTable, useTripleColumnWidths } from "./TripleTable";
import { isMappingConfirmed } from "./utils/mappingConfirm";

interface AidpGraphManagementTabProps {
  knowledgeBaseId: string;
  knowledgeBaseName?: string;
  canEdit: boolean;
  pollingPaused: boolean;
}

type TripleTab = "terminology" | "ordinary" | "mappings";

const ALIAS_RELATION = "alias_of";

const deletableTerm = (
  row: AidpGraphTerminologyRecord
): row is AidpGraphTerminologyRecord & { relation: string } =>
  !!(
    row.relation &&
    row.relation !== ALIAS_RELATION &&
    row.source.term &&
    row.target.term &&
    row.source.term !== row.target.term
  );

const actionableMapping = (
  row: AidpGraphMappingRecord
): row is AidpGraphMappingRecord & { entity: string; standard: string } =>
  !!(row.entity && row.standard && row.entity !== row.standard);

/** Fetch one Edges page for the active tab. */
const AidpGraphManagementTab: React.FC<AidpGraphManagementTabProps> = ({
  knowledgeBaseId,
  knowledgeBaseName,
  canEdit,
  pollingPaused,
}) => {
  const { t } = useTranslation();
  const { aidpPocMode } = useDeployment();
  const commercial = !aidpPocMode;
  const relations = useGraphRelationNames();
  const { message } = App.useApp();
  const { confirm } = useConfirmModal();
  const [addType, setAddType] = useState<AidpGraphTripleType | null>(null);
  const [addSubmitting, setAddSubmitting] = useState(false);
  const [deletingKey, setDeletingKey] = useState<string | null>(null);
  const [tabState, setTabState] = useState<TripleTab>("ordinary");
  const activeTab: TripleTab = commercial ? "mappings" : tabState;
  const [selectedKeys, setSelectedKeys] = useState<React.Key[]>([]);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [searchInput, setSearchInput] = useState("");
  const [searchKeyword, setSearchKeyword] = useState("");

  const [editing, setEditing] = useState<AidpGraphMappingRecord | null>(null);
  const [importOpen, setImportOpen] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [bulkSubmitting, setBulkSubmitting] = useState(false);
  const [confirmingKey, setConfirmingKey] = useState<string | null>(null);
  const [bulkConfirming, setBulkConfirming] = useState(false);
  const addMutation = useAddAidpGraphTriples(knowledgeBaseId);
  const deleteMutation = useDeleteAidpGraphTriples(knowledgeBaseId);
  const aliasMutation = useChangeAidpGraphAlias(knowledgeBaseId);
  const writePending =
    bulkSubmitting ||
    bulkConfirming ||
    confirmingKey !== null ||
    deletingKey !== null ||
    aliasMutation.isPending ||
    addSubmitting;
  const paused = !!(
    pollingPaused ||
    selectedKeys.length ||
    editing ||
    addType ||
    confirming ||
    importOpen ||
    writePending
  );
  const triplesQuery = useAidpGraphTriples(
    knowledgeBaseId,
    {
      group: activeTab,
      page,
      page_size: pageSize,
    },
    paused,
    aidpPocMode
  );
  const aliasSearchRequest = useMemo(
    () =>
      commercial && searchKeyword
        ? { keyword: searchKeyword, page, page_size: pageSize }
        : null,
    [commercial, searchKeyword, page, pageSize]
  );
  const aliasSearchQuery = useAidpGraphAliasMappings(
    knowledgeBaseId,
    aliasSearchRequest,
    commercial && Boolean(searchKeyword)
  );
  const searchActive = commercial && Boolean(searchKeyword);
  const refresh = () => {
    setSelectedKeys([]);
    if (commercial) {
      return searchKeyword
        ? aliasSearchQuery.refetch()
        : Promise.resolve(undefined);
    }
    return triplesQuery.refetch();
  };
  const {
    terminology: terminologyRows = [],
    ordinary: ordinaryRows = [],
    mappings: mappingRows = [],
  } = (commercial ? aliasSearchQuery.data : triplesQuery.data) ?? {};
  const total = commercial
    ? aliasSearchQuery.data?.total_edge_count
    : triplesQuery.data?.total_edge_count;
  const offset = (page - 1) * pageSize;
  const hasNext = commercial
    ? aliasSearchQuery.data?.has_more
    : total == null
      ? triplesQuery.data?.has_more
      : offset + pageSize < total;
  const changePage = (next: number, size: number) => {
    setSelectedKeys([]);
    setPage(next);
    setPageSize(size);
  };
  const lastPage =
    total == null ? page : Math.max(1, Math.ceil(total / pageSize));
  const activeSuccess = commercial
    ? aliasSearchQuery.isSuccess
    : triplesQuery.isSuccess;
  if (activeSuccess && page > lastPage) changePage(lastPage, pageSize);

  const activeFetching = commercial
    ? aliasSearchQuery.isFetching
    : triplesQuery.isFetching;
  const activePending = commercial
    ? aliasSearchQuery.isPending
    : triplesQuery.isPending;
  const loadError = commercial
    ? aliasSearchQuery.isError && searchActive
      ? t("aidpKnowledge.graphMappingSearchFailed")
      : undefined
    : triplesQuery.isError
      ? getTripleErrorMessage(
          triplesQuery.error,
          t("aidpKnowledge.graphTriplesLoadFailed")
        )
      : undefined;

  const submitMappingSearch = () => {
    const keyword = searchInput.trim();
    setSelectedKeys([]);
    setPage(1);
    if (keyword === searchKeyword) {
      if (keyword && page === 1) void aliasSearchQuery.refetch();
      return;
    }
    setSearchKeyword(keyword);
  };
  const changeSearchInput = (value: string) => {
    setSearchInput(value);
    if (!value.trim() && searchKeyword) {
      setSelectedKeys([]);
      setPage(1);
      setSearchKeyword("");
    }
  };

  const saveMapping = async (newStandard: string) => {
    if (
      !canEdit ||
      writePending ||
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
      message.success(t("aidpKnowledge.graphEditMappingSuccess"));
      await refresh();
    } catch (error) {
      message.error(
        getTripleErrorMessage(error, t("aidpKnowledge.graphEditMappingFailed"))
      );
    }
  };

  const {
    terminology,
    ordinary: ordinaryColumns,
    mappings,
  } = useTripleColumns();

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
      render: (_, row) => {
        if (!deletableTerm(row)) return t("aidpKnowledge.graphReadonlyTag");
        const key = row.edge_id;
        return deleteButton(key, () => void handleDelete(key));
      },
    },
  ];

  const mappingColumns: ColumnsType<AidpGraphMappingRecord> = [
    ...mappings,
    {
      title: t("aidpKnowledge.detailOperation"),
      key: "actions",
      width: 170,
      fixed: "right",
      render: (_, row) => {
        if (!actionableMapping(row)) return t("aidpKnowledge.graphReadonlyTag");
        const key = row.edge_id;
        const confirmed = isMappingConfirmed(row);
        return (
          <div className="flex items-center gap-2 whitespace-nowrap">
            {!confirmed && (
              <Button
                type="link"
                size="small"
                className="px-0"
                disabled={!canEdit || writePending}
                loading={confirmingKey === key}
                onClick={() => void handleConfirmMapping([row], key)}
              >
                {t("aidpKnowledge.graphConfirm")}
              </Button>
            )}
            <Tooltip title={t("aidpKnowledge.graphModify")}>
              <Button
                type="text"
                size="small"
                aria-label={t("aidpKnowledge.graphModify")}
                icon={<EditOutlined />}
                disabled={!canEdit || writePending}
                onClick={() => {
                  aliasMutation.reset();
                  setEditing(row);
                }}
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
        getTripleErrorMessage(error, t("aidpKnowledge.graphAddFailed"))
      );
    } finally {
      setAddSubmitting(false);
    }
  };

  const getSelectedItems = (keys: React.Key[]): AidpGraphTripleItem[] => {
    const selection = new Set(keys);
    return activeTab === "terminology"
      ? terminologyRows
          .filter(deletableTerm)
          .filter((row) => selection.has(row.edge_id))
          .map((row) => ({
            source: {
              term: row.source.term,
              term_code: row.source.term_code ?? undefined,
            },
            relation: row.relation,
            target: {
              term: row.target.term,
              term_code: row.target.term_code ?? undefined,
            },
            group_id: row.group_id ?? undefined,
          }))
      : mappingRows
          .filter(actionableMapping)
          .filter((row) => selection.has(row.edge_id))
          .map((row) => ({
            source: {
              term: row.standard,
              term_code: row.standard_code ?? undefined,
            },
            target: { alias: row.entity },
            group_id: row.group_id ?? undefined,
          }));
  };
  const selectedItems = getSelectedItems(selectedKeys);
  const selectedUnconfirmedMappings = mappingRows
    .filter(actionableMapping)
    .filter((row) => selectedKeys.includes(row.edge_id))
    .filter((row) => !isMappingConfirmed(row));

  const handleConfirmMapping = async (
    rows: (AidpGraphMappingRecord & { entity: string; standard: string })[],
    key?: string
  ) => {
    if (!canEdit || writePending || !rows.length) return;
    if (key) setConfirmingKey(key);
    else setBulkConfirming(true);
    try {
      await aliasMutation.mutateAsync({
        action: "confirm",
        items: rows.map((row) => ({
          entity: row.entity,
          standard: row.standard,
        })),
      });
      message.success(
        t("aidpKnowledge.graphConfirmMappingSuccess", { count: rows.length })
      );
      setSelectedKeys([]);
      await refresh();
    } catch (error) {
      message.error(
        getTripleErrorMessage(
          error,
          t("aidpKnowledge.graphConfirmMappingFailed")
        )
      );
    } finally {
      setConfirmingKey(null);
      setBulkConfirming(false);
    }
  };

  const handleDelete = async (key?: string) => {
    if (!canEdit || writePending) return;
    const rows = key ? getSelectedItems([key]) : selectedItems;
    const count = rows.length;
    if (!count) return;
    const items: AidpGraphTerminologyTriple[] = [];
    const aliases: { entity: string; standard: string }[] = [];
    for (const row of rows) {
      if ("relation" in row) {
        items.push({
          source: { term: row.source.term },
          relation: row.relation,
          target: { term: row.target.term },
        });
      } else {
        aliases.push({ entity: row.target.alias, standard: row.source.term });
      }
    }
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
    let mappingFailed = false;
    setConfirming(true);
    const dialog = confirm({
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
        dialog.update({
          keyboard: false,
          cancelButtonProps: { disabled: true },
        });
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
            else if (result.deleted_count < items.length)
              message.warning(
                t("aidpKnowledge.graphDeletePartial", {
                  count: result.deleted_count,
                  total: items.length,
                })
              );
            else
              message.success(
                t("aidpKnowledge.graphDeleteTerminologySuccess", {
                  count: result.deleted_count,
                })
              );
          }
          const pageRows = mapping ? mappingRows : terminologyRows;
          if (page > 1 && hasNext === false && deleted >= pageRows.length) {
            changePage(page - 1, pageSize);
          } else {
            await refresh();
          }
        } catch (error) {
          mappingFailed = mapping;
          dialog.update({
            keyboard: true,
            cancelButtonProps: { disabled: false },
          });
          message.error(
            getTripleErrorMessage(
              error,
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
    const accepted = await dialog;
    setConfirming(false);
    if (!accepted && mappingFailed) await refresh();
  };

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

  const toolbarActions = (
    <>
      <Tooltip title={t("aidpKnowledge.refresh")}>
        <Button
          aria-label={t("aidpKnowledge.refresh")}
          icon={<ReloadOutlined spin={activeFetching} />}
          disabled={activeFetching || writePending}
          onClick={() => void refresh()}
        />
      </Tooltip>
      {canEdit && activeTab !== "ordinary" && (
        <Button
          aria-label={t("aidpKnowledge.graphBulkDelete")}
          disabled={writePending || selectedItems.length === 0}
          loading={bulkSubmitting}
          onClick={() => void handleDelete()}
        >
          {t("common.delete")}
        </Button>
      )}
      {canEdit && activeTab === "mappings" && (
        <Button
          aria-label={t("aidpKnowledge.graphBulkConfirm")}
          disabled={writePending || selectedUnconfirmedMappings.length === 0}
          loading={bulkConfirming}
          onClick={() => void handleConfirmMapping(selectedUnconfirmedMappings)}
        >
          {t("aidpKnowledge.graphBulkConfirm")}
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
          showExport={aidpPocMode}
          selected={selectedItems}
          open={importOpen}
          onOpenChange={setImportOpen}
          onChanged={() => void refresh()}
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
    </>
  );
  const toolbarNotices = (
    <>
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
  const toolbar = (
    <>
      <div className="mb-4 flex flex-wrap items-center justify-end gap-2">
        {toolbarActions}
      </div>
      {toolbarNotices}
    </>
  );

  const mappingSearchBox = (
    <div className="flex w-full items-center gap-2">
      <Input
        allowClear
        prefix={<SearchOutlined className="text-gray-400" />}
        placeholder={t("aidpKnowledge.graphMappingSearchPlaceholder")}
        value={searchInput}
        onChange={(event) => changeSearchInput(event.target.value)}
        onPressEnter={submitMappingSearch}
        aria-label={t("aidpKnowledge.graphMappingSearchPlaceholder")}
      />
      <Button onClick={submitMappingSearch}>{t("common.search")}</Button>
    </div>
  );

  const emptyText = commercial ? (
    !aliasSearchQuery.isSuccess ? null : (
      <Empty description={t("aidpKnowledge.graphMappingSearchEmpty")} />
    )
  ) : !triplesQuery.isSuccess ? null : (
    <Empty description={t("aidpKnowledge.graphTriplesEmpty")} />
  );

  const ordinaryHeaders = useTripleColumnWidths(ordinaryColumns);
  const termHeaders = useTripleColumnWidths(terminologyColumns);
  const mappingHeaders = useTripleColumnWidths(mappingColumns);
  const tableKey = `${activeTab}-${page}-${pageSize}`;
  const tableProps = {
    loading: commercial ? aliasSearchQuery.isFetching : triplesQuery.isLoading,
    locale: { emptyText },
  };

  const pagination = (
    <div className="mt-3 flex shrink-0 flex-wrap items-center justify-end gap-3 border-t border-gray-200 pt-3">
      {total != null && (
        <span className="mr-auto shrink-0">
          {t("common.pagination.total", { total })}
        </span>
      )}
      {total != null && total > 0 ? (
        <div className="min-w-0 flex-1">
          <AidpPagination
            key={activeTab}
            currentPage={page}
            pageSize={pageSize}
            total={Math.min(total, 100000 + pageSize)}
            totalReliable
            hasMore={!!hasNext}
            showTotal={false}
            onPageChange={(next) => changePage(next, pageSize)}
            onPageSizeChange={(size) => changePage(1, size)}
          />
        </div>
      ) : (
        !activePending &&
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
  );

  const dialogs = (
    <>
      <EditMappingDrawer
        open={!!editing}
        mapping={editing}
        onClose={() => {
          setEditing(null);
          if (aliasMutation.isError) void refresh();
        }}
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
    </>
  );

  if (commercial) {
    return (
      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        {!searchActive ? (
          <>
            <div className="mb-4 flex justify-end">
              {canEdit && (
                <TripleSpreadsheet
                  id={knowledgeBaseId}
                  name={knowledgeBaseName || knowledgeBaseId}
                  group="mappings"
                  canEdit={canEdit}
                  disabled={writePending}
                  showExport={false}
                  selected={[]}
                  open={importOpen}
                  onOpenChange={setImportOpen}
                  onChanged={() => void refresh()}
                />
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
            <div className="flex min-h-[280px] flex-1 flex-col items-center justify-center gap-3">
              <div className="w-full max-w-xl">{mappingSearchBox}</div>
              <p className="text-center text-sm text-gray-500">
                {t("aidpKnowledge.graphMappingSearchHint")}
              </p>
            </div>
          </>
        ) : (
          <>
            <div className="mb-4 flex flex-wrap items-center gap-2">
              <div className="w-full min-w-[240px] max-w-xl flex-1">
                {mappingSearchBox}
              </div>
              <div className="ml-auto flex flex-wrap items-center justify-end gap-2">
                {toolbarActions}
              </div>
            </div>
            {toolbarNotices}
            <TripleTable<AidpGraphMappingRecord>
              key={`mappings-${searchKeyword}-${page}-${pageSize}`}
              {...tableProps}
              columns={mappingHeaders}
              dataSource={mappingRows}
              rowSelection={{
                getCheckboxProps: (record) => ({
                  disabled: writePending || !actionableMapping(record),
                }),
                selectedRowKeys: selectedKeys,
                onChange: setSelectedKeys,
              }}
            />
            {pagination}
          </>
        )}
        {dialogs}
      </div>
    );
  }

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col">
      <Tabs
        className="shrink-0 [&>.ant-tabs-content-holder]:hidden"
        activeKey={activeTab}
        onChange={(key) => {
          setTabState(key as TripleTab);
          changePage(1, pageSize);
        }}
        items={[
          {
            key: "ordinary",
            label: tabLabel("ordinary", t("aidpKnowledge.graphSubTabOrdinary")),
          },
          {
            key: "terminology",
            label: tabLabel(
              "terminology",
              t("aidpKnowledge.graphSubTabTerminology")
            ),
          },
          {
            key: "mappings",
            label: tabLabel("mappings", t("aidpKnowledge.graphSubTabMappings")),
          },
        ]}
      />
      <div className="shrink-0">{toolbar}</div>
      {activeTab === "ordinary" ? (
        <TripleTable<AidpGraphOrdinaryTripleRecord>
          key={tableKey}
          {...tableProps}
          columns={ordinaryHeaders}
          dataSource={ordinaryRows}
        />
      ) : activeTab === "terminology" ? (
        <TripleTable<AidpGraphTerminologyRecord>
          key={tableKey}
          {...tableProps}
          columns={termHeaders}
          dataSource={terminologyRows}
          rowSelection={{
            getCheckboxProps: (record) => ({
              disabled: writePending || !deletableTerm(record),
            }),
            selectedRowKeys: selectedKeys,
            onChange: setSelectedKeys,
          }}
        />
      ) : (
        <TripleTable<AidpGraphMappingRecord>
          key={tableKey}
          {...tableProps}
          columns={mappingHeaders}
          dataSource={mappingRows}
          rowSelection={{
            getCheckboxProps: (record) => ({
              disabled: writePending || !actionableMapping(record),
            }),
            selectedRowKeys: selectedKeys,
            onChange: setSelectedKeys,
          }}
        />
      )}

      {pagination}
      {dialogs}
    </div>
  );
};

export default AidpGraphManagementTab;
