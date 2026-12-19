// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useEffect, useState } from "react";
import { validOntologySearch } from "@/ext_components/aidp/shared/utils/aidpOntologyValidation";
import { useTranslation } from "react-i18next";
import { useQuery } from "@tanstack/react-query";
import {
  Button,
  Empty,
  Input,
  Skeleton,
  Table,
  type TableColumnsType,
} from "antd";
import { InfoCircleOutlined, SearchOutlined } from "@ant-design/icons";
import { useParams } from "next/navigation";

import AidpOverflowText from "@/ext_components/aidp/shared/components/AidpOverflowText";
import { useAidpQueryScope } from "@/ext_components/aidp/shared/hooks/useAidpQueryScope";
import { getAidpErrorMessage } from "@/ext_components/aidp/shared/utils/aidpErrorUtils";
import { formatAidpDateTime } from "@/ext_components/aidp/shared/utils/aidpTime";
import AidpPagination from "@/ext_components/aidp/shared/components/AidpPagination";
import aidpOntologyService from "@/ext_components/aidp/shared/services/aidpOntologyService";
import type { AidpOntologyDomain } from "@/ext_components/aidp/shared/types/ontology";
import tableStyles from "@/ext_components/aidp/shared/styles/AidpOntologyTable.module.css";
import AidpOntologyPreviewDrawer from "./AidpOntologyPreviewDrawer";
import styles from "./AidpCreateOntologyStep.module.css";

const SEARCH_DEBOUNCE_MS = 300;

interface AidpCreateOntologyStepProps {
  selectedDomainId: string | null;
  onSelect: (domainId: string | null) => void;
}

/**
 * Optional ontology picker shown between configuration and user groups.
 *
 * Single-select only; clicking the name opens a read-only preview instead of
 * selecting the row, so the selection and inspection actions stay separate.
 */
const AidpCreateOntologyStep: React.FC<AidpCreateOntologyStepProps> = ({
  selectedDomainId,
  onSelect,
}) => {
  const { t } = useTranslation();
  const params = useParams();
  const locale = (params?.locale as string) || "zh";
  const scope = useAidpQueryScope();
  const [page, setPage] = useState(1);
  const pageSize = 10;
  const [searchInput, setSearchInput] = useState("");
  const [search, setSearch] = useState("");
  const [previewDomainId, setPreviewDomainId] = useState<string | null>(null);

  const invalidSearch = !validOntologySearch(searchInput);
  useEffect(() => {
    if (invalidSearch) return;
    const timer = window.setTimeout(() => {
      const next = searchInput.trim();
      setSearch((current) => (current === next ? current : next));
      setPage(1);
    }, SEARCH_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [searchInput, invalidSearch]);

  const query = useQuery({
    queryKey: [...scope.key, "create-ontology-options", { page, search }],
    queryFn: () => aidpOntologyService.listDomains(page, pageSize, search),
    enabled: scope.enabled,
    staleTime: 30_000,
    retry: false,
  });

  const domains = query.data?.value ?? [];
  const total = query.data?.total_count ?? domains.length;

  const columns: TableColumnsType<AidpOntologyDomain> = [
    {
      title: t("aidpKnowledge.ontologyDomainColumnName"),
      dataIndex: "name",
      key: "name",
      width: 180,
      ellipsis: { showTitle: false },
      render: (value: string, record) => (
        <button
          type="button"
          className={styles.nameLink}
          onClick={(event) => {
            event.stopPropagation();
            setPreviewDomainId(record.domain_id);
          }}
        >
          <AidpOverflowText>{value}</AidpOverflowText>
        </button>
      ),
    },
    {
      title: t("aidpKnowledge.ontologyDomainColumnDescription"),
      dataIndex: "description",
      key: "description",
      ellipsis: true,
      render: (value: string) => value || "—",
    },
    {
      title: t("aidpKnowledge.ontologyMetadataColumnCreateTime"),
      dataIndex: "create_time",
      key: "create_time",
      width: 170,
      render: (value: string | number | null | undefined) =>
        formatAidpDateTime(value),
    },
  ];

  return (
    <section className={styles.step}>
      <div className={styles.banner}>
        <InfoCircleOutlined />
        <span>{t("aidpKnowledge.createOntologyBanner")}</span>
      </div>
      <div className={styles.toolbar}>
        <div className={styles.search}>
          <Input
            allowClear
            status={invalidSearch ? "error" : undefined}
            aria-invalid={invalidSearch}
            prefix={<SearchOutlined />}
            placeholder={t("aidpKnowledge.createOntologySearch")}
            value={searchInput}
            onChange={(event) => setSearchInput(event.target.value)}
            onPressEnter={() => {
              if (invalidSearch) return;
              setSearch(searchInput.trim());
              setPage(1);
            }}
          />
          {invalidSearch && (
            <div className="text-sm text-red-600" role="alert">
              {t("aidpKnowledge.validation.search")}
            </div>
          )}
        </div>
        {selectedDomainId && (
          <Button type="link" onClick={() => onSelect(null)}>
            {t("aidpKnowledge.createOntologyClear")}
          </Button>
        )}
      </div>
      <div className={styles.tableArea}>
        {query.isLoading ? (
          <Skeleton active paragraph={{ rows: 6 }} />
        ) : query.isError ? (
          <div className={styles.errorText} role="alert">
            {getAidpErrorMessage(
              query.error,
              t,
              t("aidpKnowledge.ontologyListLoadFailed")
            )}
          </div>
        ) : domains.length === 0 ? (
          <Empty
            className={styles.empty}
            image={Empty.PRESENTED_IMAGE_DEFAULT}
            description={
              search
                ? t("aidpKnowledge.ontologySearchEmpty")
                : t("aidpKnowledge.createOntologyEmpty")
            }
          >
            {!search && (
              <Button
                type="primary"
                onClick={() => {
                  window.open(
                    `/${locale}/knowledges/ontology/create`,
                    "_blank",
                    "noopener,noreferrer"
                  );
                }}
              >
                {t("aidpKnowledge.createOntologyEmptyAction")}
              </Button>
            )}
          </Empty>
        ) : (
          <Table<AidpOntologyDomain>
            rowKey="domain_id"
            size="middle"
            className={tableStyles.table}
            columns={columns}
            dataSource={domains}
            pagination={false}
            tableLayout="fixed"
            scroll={{ x: 900 }}
            rowSelection={{
              type: "radio",
              selectedRowKeys: selectedDomainId ? [selectedDomainId] : [],
              onChange: (keys) => onSelect(String(keys[0])),
            }}
            onRow={(record) => ({
              onClick: () => onSelect(record.domain_id),
            })}
          />
        )}
      </div>
      {total > 0 && (
        <AidpPagination
          currentPage={page}
          pageSize={pageSize}
          pageSizeOptions={[10]}
          total={total}
          totalReliable={query.data?.total_reliable !== false}
          hasMore={query.data?.has_more ?? false}
          showTotal
          onPageChange={setPage}
        />
      )}
      <AidpOntologyPreviewDrawer
        key={previewDomainId}
        open={!!previewDomainId}
        domainId={previewDomainId}
        onClose={() => setPreviewDomainId(null)}
      />
    </section>
  );
};

export default AidpCreateOntologyStep;
