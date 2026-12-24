// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { useConfirmModal } from "@/ext_components/aidp/shared/hooks/useConfirmModal";
import { useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  App,
  Button,
  Empty,
  Input,
  Skeleton,
  Table,
  type TableColumnsType,
} from "antd";
import { ReloadOutlined, SearchOutlined } from "@ant-design/icons";

import { aidpTextColumn } from "@/ext_components/aidp/shared/components/AidpOverflowText";
import { useAidpQueryScope } from "@/ext_components/aidp/shared/hooks/useAidpQueryScope";
import { getAidpErrorMessage } from "@/ext_components/aidp/shared/utils/aidpErrorUtils";
import AidpPagination from "@/ext_components/aidp/shared/components/AidpPagination";
import AidpResizableTitle, {
  type AidpResizableTitleProps,
} from "@/ext_components/aidp/pages/knowledge-list/AidpResizableTitle";
import { AIDP_MIN_COLUMN_WIDTH } from "@/ext_components/aidp/pages/knowledge-list/utils/aidpKnowledgeColumnWidths";
import { useAidpOntologyColumnWidths } from "@/ext_components/aidp/shared/hooks/useAidpOntologyColumnWidths";
import aidpKnowledgeService from "@/ext_components/aidp/shared/services/aidpKnowledgeService";
import aidpOntologyService from "@/ext_components/aidp/shared/services/aidpOntologyService";
import type { AidpOntologyBinding } from "@/ext_components/aidp/shared/types/ontology";
import styles from "@/ext_components/aidp/shared/styles/AidpOntologyTable.module.css";
import AidpOntologyBindingDrawer from "./AidpOntologyBindingDrawer";
import bindingStyles from "./AidpOntologyBindingsTab.module.css";

interface AidpOntologyBindingsTabProps {
  domainId: string;
  boundKbCount: number | null;
  onChanged: () => void;
}

const AidpOntologyBindingsTab: React.FC<AidpOntologyBindingsTabProps> = ({
  domainId,
  boundKbCount,
  onChanged,
}) => {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const confirm = useConfirmModal();
  const scope = useAidpQueryScope();
  const queryClient = useQueryClient();
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [selectedKeys, setSelectedKeys] = useState<React.Key[]>([]);

  const query = useQuery({
    queryKey: [...scope.key, "ontology-bindings", domainId],
    queryFn: () => aidpOntologyService.listBindings(domainId),
    enabled: scope.enabled && !!domainId,
    staleTime: 0,
    retry: false,
  });

  const bindings = useMemo(() => query.data?.value ?? [], [query.data?.value]);
  const batches = useMemo(() => {
    const ids = [...new Set(bindings.map(({ kds_id }) => kds_id))].sort();
    const groups = [];
    const batchSize = 100;
    for (let offset = 0; offset < ids.length; offset += batchSize) {
      groups.push(ids.slice(offset, offset + batchSize));
    }
    return groups;
  }, [bindings]);
  const detailQueries = useQueries({
    queries: batches.map((ids) => ({
      queryKey: [...scope.key, "ontology-binding-kb-details", domainId, ids],
      queryFn: () => aidpKnowledgeService.batchGetKbs(ids),
      enabled: scope.enabled,
      staleTime: 30_000,
      retry: false,
    })),
  });
  const details = new Map(
    detailQueries
      .flatMap(({ data }) => data?.value ?? [])
      .map((item) => [item.kds_id, item])
  );
  const displayBindings = bindings.map((binding) => {
    const detail = details.get(binding.kds_id);
    return {
      ...binding,
      kds_name: detail?.kds_name || binding.kds_name,
      description: detail?.description || "",
    };
  });
  const needle = search.trim().toLowerCase();
  const filteredBindings = needle
    ? displayBindings.filter((binding) =>
        (binding.kds_name ?? "").toLowerCase().includes(needle)
      )
    : displayBindings;
  const total = query.data?.total_count ?? boundKbCount ?? bindings.length;
  const currentPage = Math.min(
    page,
    Math.ceil(filteredBindings.length / pageSize) || 1
  );
  const pagedBindings = filteredBindings.slice(
    (currentPage - 1) * pageSize,
    currentPage * pageSize
  );
  const selectedBindings = displayBindings.filter((binding) =>
    selectedKeys.includes(binding.kds_id)
  );
  const errorMessage = query.error
    ? getAidpErrorMessage(
        query.error,
        t,
        t("aidpKnowledge.ontologyBindingLoadFailed")
      )
    : undefined;

  const refresh = () => {
    void queryClient.invalidateQueries({
      queryKey: [...scope.key, "ontology-bindings", domainId],
    });
    onChanged();
  };

  const removeBindings = async (rows: AidpOntologyBinding[]) => {
    const outcomes = await Promise.allSettled(
      rows.map((binding) =>
        aidpOntologyService.deleteBinding(domainId, binding.kds_id)
      )
    );
    const failed = outcomes.filter(
      (outcome) => outcome.status === "rejected"
    ).length;
    if (failed > 0) {
      message.warning(
        t("aidpKnowledge.ontologyBindingBatchPartial", { count: failed })
      );
    } else {
      message.success(t("aidpKnowledge.ontologyUnbindSuccess"));
    }
    setSelectedKeys([]);
    refresh();
  };

  const openCancelConfirm = (rows: AidpOntologyBinding[]) => {
    confirm({
      title: t("aidpKnowledge.ontologyBindingCancelTitle"),
      content: (
        <div className={bindingStyles.confirmBody}>
          <p>
            {t("aidpKnowledge.ontologyBindingCancelCount", {
              count: rows.length,
            })}
          </p>
          <div className={bindingStyles.confirmNames}>
            {rows.map((binding) => (
              <span key={binding.kds_id}>
                {binding.kds_name || binding.kds_id}
              </span>
            ))}
          </div>
          <p>{t("aidpKnowledge.ontologyBindingCancelBody")}</p>
        </div>
      ),
      width: 560,
      okText: t("aidpKnowledge.ontologyBindingCancelConfirm"),
      cancelText: t("common.cancel"),
      centered: true,
      onOk: () => removeBindings(rows),
    });
  };

  const handleBatchCancel = () => {
    if (selectedBindings.length === 0) {
      message.warning(t("aidpKnowledge.ontologyBindingCancelSelectRequired"));
      return;
    }
    openCancelConfirm(selectedBindings);
  };

  const columns: TableColumnsType<AidpOntologyBinding> = [
    {
      title: t("aidpKnowledge.ontologyBindingColumnKbName"),
      dataIndex: "kds_name",
      key: "kds_name",
      width: 280,
      ...aidpTextColumn,
      render: (value: string | null, record) =>
        aidpTextColumn.render(value || String(record.kds_id)),
    },
    {
      title: t("aidpKnowledge.ontologyBindingColumnDescription"),
      dataIndex: "description",
      key: "description",
      ...aidpTextColumn,
      render: (value: string | null | undefined) =>
        value ? (
          aidpTextColumn.render(value)
        ) : (
          <span className={styles.metadataMore}>—</span>
        ),
    },
    {
      title: t("aidpKnowledge.ontologyColumnActions"),
      key: "actions",
      width: 120,
      render: (_value, record) => (
        <div className={styles.rowActions}>
          <Button
            type="link"
            size="small"
            onClick={() => openCancelConfirm([record])}
          >
            {t("aidpKnowledge.ontologyBindCancelShort")}
          </Button>
        </div>
      ),
    },
  ];

  const columnKeys = columns.map((column) => String(column.key));
  const { tableContainer, columnWidths, totalWidth, handleResize } =
    useAidpOntologyColumnWidths(columnKeys, {
      kds_name: 1.5,
      description: 1.9,
      actions: 0.9,
    });
  const resizableColumns = columns.map((column, index) => {
    const key = columnKeys[index];
    const nextKey = columnKeys[index + 1];
    return {
      ...column,
      width: columnWidths[key],
      onHeaderCell: () =>
        ({
          width: columnWidths[key],
          maxWidth: nextKey
            ? columnWidths[key] + columnWidths[nextKey] - AIDP_MIN_COLUMN_WIDTH
            : undefined,
          "data-column-key": key,
          onResize: nextKey
            ? (delta: number, rendered: Record<string, number>) =>
                handleResize(key, nextKey, delta, rendered)
            : undefined,
        }) as AidpResizableTitleProps,
    };
  });

  const renderBody = () => {
    if (query.isLoading) {
      return (
        <div className={styles.stateBlock}>
          <Skeleton active title={false} paragraph={{ rows: 4 }} />
        </div>
      );
    }
    if (query.isError) {
      return (
        <div className={styles.stateBlock}>
          <div className={styles.errorText} role="alert">
            {errorMessage}
          </div>
          <Button onClick={() => void query.refetch()}>
            {t("aidpKnowledge.retry")}
          </Button>
        </div>
      );
    }
    if (bindings.length === 0) {
      return (
        <Empty
          className={styles.emptyState}
          description={t("aidpKnowledge.ontologyBindingEmpty")}
        >
          <Button type="primary" onClick={() => setDrawerOpen(true)}>
            {t("aidpKnowledge.ontologyBindingAdd")}
          </Button>
        </Empty>
      );
    }
    return (
      <div className={styles.tableArea} ref={tableContainer}>
        <Table<AidpOntologyBinding>
          rowKey={(record) => record.kds_id}
          size="middle"
          className={styles.table}
          columns={resizableColumns}
          dataSource={pagedBindings}
          pagination={false}
          tableLayout="fixed"
          components={{ header: { cell: AidpResizableTitle } }}
          scroll={{ x: totalWidth }}
          rowSelection={{
            preserveSelectedRowKeys: true,
            selectedRowKeys: selectedKeys,
            onChange: setSelectedKeys,
          }}
          locale={{ emptyText: t("aidpKnowledge.ontologyBindingSearchEmpty") }}
        />
      </div>
    );
  };

  return (
    <div className={styles.tab}>
      <div className={styles.toolbar}>
        <Input
          allowClear
          className={styles.searchInput}
          prefix={<SearchOutlined />}
          placeholder={t("aidpKnowledge.ontologyBindingSearchPlaceholder")}
          value={search}
          onChange={(event) => {
            setSearch(event.target.value);
            setPage(1);
          }}
        />
        <div className={styles.toolbarActions}>
          <Button
            type="text"
            aria-label={t("aidpKnowledge.refresh")}
            icon={<ReloadOutlined spin={query.isFetching} />}
            onClick={refresh}
          />
          <Button
            disabled={selectedKeys.length === 0}
            onClick={handleBatchCancel}
          >
            {t("aidpKnowledge.ontologyBindCancelShort")}
          </Button>
          <Button type="primary" onClick={() => setDrawerOpen(true)}>
            {t("aidpKnowledge.ontologyBindingAdd")}
          </Button>
        </div>
      </div>

      {query.isError && bindings.length > 0 && (
        <div className={styles.inlineError} role="alert">
          {errorMessage}
        </div>
      )}
      {detailQueries.some((query) => query.isError) && (
        <div className={styles.inlineError} role="alert">
          {t("aidpKnowledge.ontologyBindingDetailsFailed")}
          <Button
            type="link"
            onClick={() =>
              detailQueries.forEach((query) => {
                if (query.isError) void query.refetch();
              })
            }
          >
            {t("common.retry")}
          </Button>
        </div>
      )}
      {renderBody()}
      {filteredBindings.length > 0 && (
        <div className={styles.paginationRow}>
          <AidpPagination
            currentPage={currentPage}
            pageSize={pageSize}
            pageSizeOptions={[10, 20, 50, 100]}
            total={search.trim() ? filteredBindings.length : total}
            totalReliable
            hasMore={currentPage * pageSize < filteredBindings.length}
            selectionHint={
              selectedKeys.length
                ? t("aidpKnowledge.selectedCount", {
                    count: selectedKeys.length,
                  })
                : undefined
            }
            onPageChange={setPage}
            onPageSizeChange={(nextSize) => {
              setPageSize(nextSize);
              setPage(1);
            }}
          />
        </div>
      )}
      <AidpOntologyBindingDrawer
        open={drawerOpen}
        domainId={domainId}
        onClose={() => setDrawerOpen(false)}
        onBound={refresh}
      />
    </div>
  );
};

export default AidpOntologyBindingsTab;
