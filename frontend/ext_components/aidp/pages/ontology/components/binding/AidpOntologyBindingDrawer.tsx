// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useAidpPagedSearch } from "@/ext_components/aidp/shared/hooks/useAidpPagedSearch";
import React, { useState } from "react";
import { useTranslation } from "react-i18next";
import { useQuery } from "@tanstack/react-query";
import {
  App,
  Button,
  Drawer,
  Input,
  Skeleton,
  Table,
  type TableColumnsType,
} from "antd";

import { aidpTextColumn } from "@/ext_components/aidp/shared/components/AidpOverflowText";
import { useAidpQueryScope } from "@/ext_components/aidp/shared/hooks/useAidpQueryScope";
import { getAidpErrorMessage } from "@/ext_components/aidp/shared/utils/aidpErrorUtils";
import aidpKnowledgeService from "@/ext_components/aidp/shared/services/aidpKnowledgeService";
import aidpOntologyService from "@/ext_components/aidp/shared/services/aidpOntologyService";
import drawerStyles from "@/ext_components/aidp/shared/styles/AidpOntologyDrawer.module.css";
import AidpOntologyFieldLabel from "@/ext_components/aidp/shared/components/AidpOntologyFieldLabel";
import type { AidpKnowledgeBaseItem } from "@/ext_components/aidp/shared/types/knowledge";
import styles from "./AidpOntologyBindingDrawer.module.css";

interface AidpOntologyBindingDrawerProps {
  open: boolean;
  domainId: string;
  onClose: () => void;
  onBound: () => void;
}

const AidpOntologyBindingDrawer: React.FC<AidpOntologyBindingDrawerProps> = ({
  open,
  domainId,
  onClose,
  onBound,
}) => {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const scope = useAidpQueryScope();
  const [selectedKeys, setSelectedKeys] = useState<React.Key[]>([]);
  const [saving, setSaving] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const { searchInput, setSearchInput, search, page, setPage, resetSearch } =
    useAidpPagedSearch();
  const kbQuery = useQuery({
    queryKey: [
      ...scope.key,
      "ontology-binding-kb-options",
      domainId,
      page,
      search,
    ],
    queryFn: ({ signal }) =>
      aidpKnowledgeService.listKbs(page, 10, search, true, signal),
    enabled: scope.enabled && open,
    retry: false,
  });

  const handleClose = () => {
    resetSearch();
    setSelectedKeys([]);
    setErrorMessage(null);
    setSaving(false);
    onClose();
  };

  const selectKeys = (keys: React.Key[]) => {
    setSelectedKeys(keys);
    setErrorMessage(null);
  };

  const handleSubmit = async () => {
    setSaving(true);
    setErrorMessage(null);
    try {
      const outcomes = await Promise.allSettled(
        selectedKeys.map((kdsId) =>
          aidpOntologyService.createBinding(domainId, String(kdsId))
        )
      );
      const failedKeys = selectedKeys.filter(
        (_, index) => outcomes[index].status === "rejected"
      );
      const failure = outcomes.find((result) => result.status === "rejected");
      const hasSuccess = failedKeys.length < selectedKeys.length;
      if (hasSuccess) onBound();
      if (failure) {
        setSelectedKeys(failedKeys);
        if (hasSuccess) {
          if (page === 1) void kbQuery.refetch();
          else setPage(1);
        }
        const detail = getAidpErrorMessage(
          failure.reason,
          t,
          t("aidpKnowledge.ontologyBindingCreateFailed")
        );
        setErrorMessage(
          `${t("aidpKnowledge.ontologyBindingBatchFailed", {
            count: failedKeys.length,
          })}${detail ? `：${detail}` : ""}`
        );
        return;
      }
      message.success(t("aidpKnowledge.ontologyBindingCreated"));
      handleClose();
    } catch (error) {
      setErrorMessage(
        getAidpErrorMessage(
          error,
          t,
          t("aidpKnowledge.ontologyBindingCreateFailed")
        )
      );
    } finally {
      setSaving(false);
    }
  };

  const columns: TableColumnsType<AidpKnowledgeBaseItem> = [
    {
      title: t("aidpKnowledge.ontologyBindingColumnKbName"),
      dataIndex: "kds_name",
      key: "kds_name",
      width: 240,
      ...aidpTextColumn,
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
          <span className={styles.muted}>—</span>
        ),
    },
  ];

  return (
    <Drawer
      rootClassName={drawerStyles.drawer}
      open={open}
      width={720}
      closable={!saving}
      keyboard={!saving}
      maskClosable={!saving}
      onClose={handleClose}
      destroyOnHidden
      title={t("aidpKnowledge.ontologyBindingAddTitle")}
      footer={
        <div className={drawerStyles.footer}>
          {selectedKeys.length > 0 && (
            <div className="mr-auto flex items-center gap-2">
              <span>
                {t("aidpKnowledge.selectedCount", {
                  count: selectedKeys.length,
                })}
              </span>
              <Button
                type="link"
                size="small"
                disabled={saving}
                onClick={() => selectKeys([])}
              >
                {t("knowledgeBase.button.clearSelection")}
              </Button>
            </div>
          )}
          <Button disabled={saving} onClick={handleClose}>
            {t("common.cancel")}
          </Button>
          <Button
            type="primary"
            loading={saving}
            disabled={selectedKeys.length === 0}
            onClick={() => void handleSubmit()}
          >
            {t("common.confirm")}
          </Button>
        </div>
      }
    >
      <div className={styles.body}>
        <div className={styles.label}>
          <AidpOntologyFieldLabel
            label={t("aidpKnowledge.ontologyBindingSelectLabel")}
            help={t("aidpKnowledge.ontologyBindingSelectHelp")}
            required
          />
        </div>
        <Input
          allowClear
          disabled={saving}
          placeholder={t("aidpKnowledge.ontologyBindingSearchPlaceholder")}
          maxLength={200}
          value={searchInput}
          onChange={(event) => setSearchInput(event.target.value)}
        />
        {kbQuery.isLoading ? (
          <Skeleton active paragraph={{ rows: 6 }} />
        ) : (
          <Table<AidpKnowledgeBaseItem>
            rowKey="kds_id"
            size="middle"
            columns={columns}
            dataSource={kbQuery.data?.value ?? []}
            pagination={{
              disabled: saving,
              current: page,
              total: kbQuery.data?.total_count,
              onChange: setPage,
              pageSize: 10,
              showSizeChanger: false,
            }}
            rowSelection={{
              preserveSelectedRowKeys: true,
              getCheckboxProps: () => ({ disabled: saving }),
              selectedRowKeys: selectedKeys,
              onChange: selectKeys,
            }}
            locale={{
              emptyText: kbQuery.isError
                ? getAidpErrorMessage(
                    kbQuery.error,
                    t,
                    t("aidpKnowledge.ontologyBindKbLoadFailed")
                  )
                : t("aidpKnowledge.ontologyBindNoKb"),
            }}
          />
        )}
        {errorMessage && (
          <div className={drawerStyles.error} role="alert">
            {errorMessage}
          </div>
        )}
      </div>
    </Drawer>
  );
};

export default AidpOntologyBindingDrawer;
