// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { formatAidpDateTime } from "@/ext_components/aidp/shared/utils/aidpTime";
import { useAidpPagedSearch } from "@/ext_components/aidp/shared/hooks/useAidpPagedSearch";
import React, { useState } from "react";
import { useTranslation } from "react-i18next";
import { useQuery } from "@tanstack/react-query";
import {
  Empty,
  Input,
  Segmented,
  Skeleton,
  Table,
  Tag,
  Typography,
  type TableColumnsType,
} from "antd";
import { ApartmentOutlined, SearchOutlined } from "@ant-design/icons";

import AidpOverflowText, {
  aidpTextColumn,
  aidpTextTooltipProps,
} from "@/ext_components/aidp/shared/components/AidpOverflowText";
import { AIDP_METADATA_TYPE_LABEL_KEYS } from "@/ext_components/aidp/pages/ontology/utils/aidpOntologyMetadata";
import { useAidpMetadataFields } from "@/ext_components/aidp/shared/hooks/useAidpMetadataFields";
import { useAidpQueryScope } from "@/ext_components/aidp/shared/hooks/useAidpQueryScope";
import AidpRelationTags from "@/ext_components/aidp/shared/components/AidpRelationTags";
import AidpPagination from "@/ext_components/aidp/shared/components/AidpPagination";
import aidpOntologyService from "@/ext_components/aidp/shared/services/aidpOntologyService";
import type {
  AidpOntologyEntity,
  AidpOntologyMetadataField,
  AidpOntologyRule,
} from "@/ext_components/aidp/shared/types/ontology";
import tableStyles from "@/ext_components/aidp/shared/styles/AidpOntologyTable.module.css";
import styles from "./AidpKnowledgeOntologyTab.module.css";

interface AidpKnowledgeOntologyTabProps {
  /** AIDP KDS detail bind_lib_id; the domain ID when bind_lib_type=ontology. */
  bindingId?: number | string | null;
  /** AIDP KDS detail bind_lib_type: ontology / jargon / none. */
  bindingType?: string | null;
  /** AIDP KDS detail bind_lib_name. */
  bindingName?: string | null;
  bindingLoading: boolean;
}

type ReadonlyView = "metadata" | "entities" | "rules";

const AidpKnowledgeOntologyTab: React.FC<AidpKnowledgeOntologyTabProps> = ({
  bindingId,
  bindingType,
  bindingName,
  bindingLoading,
}) => {
  const { t } = useTranslation();
  const scope = useAidpQueryScope();
  const [view, setView] = useState<ReadonlyView>("entities");
  const { searchInput, setSearchInput, search, page, setPage, resetSearch } =
    useAidpPagedSearch();
  const pageSize = 10;

  const isOntologyBound = bindingType === "ontology";
  const domainId = isOntologyBound ? bindingId?.toString() : undefined;
  const isJargonBound = bindingType === "jargon";

  const domainQuery = useQuery({
    queryKey: [...scope.key, "ontology-domain", domainId],
    queryFn: () => aidpOntologyService.getDomain(domainId as string),
    enabled: scope.enabled && !!domainId,
    staleTime: 30_000,
    retry: false,
  });

  const metadataQuery = useAidpMetadataFields(
    view === "metadata" ? domainId : null
  );
  const entitiesQuery = useQuery({
    queryKey: [...scope.key, "kb-ontology-entities", domainId, page, search],
    queryFn: () =>
      aidpOntologyService.listEntities(
        domainId as string,
        page,
        pageSize,
        search
      ),
    enabled: scope.enabled && !!domainId && view === "entities",
    staleTime: 0,
    retry: false,
  });
  const rulesQuery = useQuery({
    // AIDP allows at most 100 rules per ontology. Filter and page this list locally.
    queryKey: [...scope.key, "kb-ontology-rules", domainId],
    queryFn: () => aidpOntologyService.listRules(domainId as string, 1, 100),
    enabled: scope.enabled && !!domainId && view === "rules",
    staleTime: 0,
    retry: false,
  });

  const metadataColumns: TableColumnsType<AidpOntologyMetadataField> = [
    {
      title: t("aidpKnowledge.ontologyMetadataFieldName"),
      dataIndex: "field_name",
      key: "field_name",
      width: 220,
      ...aidpTextColumn,
    },
    {
      title: t("aidpKnowledge.ontologyMetadataFieldType"),
      dataIndex: "field_type",
      key: "field_type",
      width: 120,
      render: (value: AidpOntologyMetadataField["field_type"]) =>
        t(AIDP_METADATA_TYPE_LABEL_KEYS[value]),
    },
  ];

  const entityColumns: TableColumnsType<AidpOntologyEntity> = [
    {
      title: t("aidpKnowledge.ontologyEntityNameLabel"),
      key: "name",
      width: 160,
      dataIndex: "display_name",
      ...aidpTextColumn,
      render: (value: string, record) =>
        aidpTextColumn.render(value || record.api_name),
    },
    {
      title: t("aidpKnowledge.ontologyEntityApiName"),
      dataIndex: "api_name",
      key: "api_name",
      width: 160,
      ...aidpTextColumn,
    },
    {
      title: t("aidpKnowledge.ontologyEntityParent"),
      key: "parent",
      width: 140,
      render: (_value, record) => (
        <AidpRelationTags relations={record.parent_entities} />
      ),
    },
    {
      title: t("aidpKnowledge.ontologyEntitySynonym"),
      key: "synonym",
      width: 140,
      render: (_value, record) => (
        <AidpRelationTags relations={record.synonym_entities} />
      ),
    },
    {
      title: t("aidpKnowledge.ontologyEntityChild"),
      key: "child",
      width: 140,
      render: (_value, record) => (
        <AidpRelationTags relations={record.child_entities} />
      ),
    },
    {
      title: t("aidpKnowledge.ontologyMetadataColumnCreateTime"),
      key: "create_time",
      width: 170,
      render: (_value, record) =>
        aidpTextColumn.render(formatAidpDateTime(record.create_time)),
    },
    {
      title: t("aidpKnowledge.ontologyEntityDescription"),
      dataIndex: "description",
      key: "description",
      ...aidpTextColumn,
    },
  ];

  const ruleColumns: TableColumnsType<AidpOntologyRule> = [
    {
      title: t("aidpKnowledge.ontologyRulesName"),
      dataIndex: "name",
      key: "name",
      ...aidpTextColumn,
    },
    {
      title: t("aidpKnowledge.ontologyRulesDescription"),
      dataIndex: "description",
      key: "description",
      ...aidpTextColumn,
    },
    {
      title: t("aidpKnowledge.ontologyRulesEnabled"),
      dataIndex: "enabled",
      key: "enabled",
      width: 120,
      render: (value: boolean) => (
        <Tag color={value ? "green" : "default"}>
          {value
            ? t("aidpKnowledge.ontologyRulesEnabled")
            : t("aidpKnowledge.ontologyRulesDisabled")}
        </Tag>
      ),
    },
    {
      title: t("aidpKnowledge.ontologyRulesUpdatedAt"),
      dataIndex: "updated_at",
      key: "updated_at",
      width: 180,
      render: (value: string | number | null | undefined) =>
        formatAidpDateTime(value),
    },
  ];

  const description = domainQuery.data?.description || "—";
  const keyword = search.toLowerCase();
  const metadataRows = (metadataQuery.data?.value ?? []).filter((field) =>
    field.field_name.toLowerCase().includes(keyword)
  );
  const entityRows = entitiesQuery.data?.value ?? [];
  const ruleRows = (rulesQuery.data?.value ?? []).filter((rule) =>
    (rule.name ?? "").toLowerCase().includes(keyword)
  );
  const total =
    view === "metadata"
      ? metadataRows.length
      : view === "entities"
        ? (entitiesQuery.data?.total_count ?? entityRows.length)
        : ruleRows.length;
  const hasMore =
    view === "entities"
      ? (entitiesQuery.data?.has_more ?? page * pageSize < total)
      : page * pageSize < total;

  const renderReadonly = () => {
    if (view === "metadata") {
      if (metadataQuery.isLoading)
        return <Skeleton active paragraph={{ rows: 4 }} />;
      return (
        <Table<AidpOntologyMetadataField>
          rowKey={(record) => String(record.id ?? record.field_name)}
          size="middle"
          className={tableStyles.table}
          columns={metadataColumns}
          dataSource={metadataRows.slice(
            (page - 1) * pageSize,
            page * pageSize
          )}
          pagination={false}
          scroll={{ x: 760 }}
        />
      );
    }
    if (view === "entities") {
      if (entitiesQuery.isLoading)
        return <Skeleton active paragraph={{ rows: 4 }} />;
      return (
        <Table<AidpOntologyEntity>
          rowKey={(record) => record.entity_id ?? record.api_name}
          size="middle"
          className={tableStyles.table}
          tableLayout="fixed"
          columns={entityColumns}
          dataSource={entityRows}
          pagination={false}
          scroll={{ x: 1100 }}
        />
      );
    }
    if (rulesQuery.isError)
      return (
        <div role="alert">{t("aidpKnowledge.ontologyRulesLoadFailed")}</div>
      );
    if (rulesQuery.isLoading)
      return <Skeleton active paragraph={{ rows: 4 }} />;
    return (
      <Table<AidpOntologyRule>
        rowKey="rule_id"
        size="middle"
        className={tableStyles.table}
        columns={ruleColumns}
        dataSource={ruleRows.slice((page - 1) * pageSize, page * pageSize)}
        pagination={false}
        scroll={{ x: 760 }}
      />
    );
  };

  if (bindingLoading) {
    return <Skeleton active paragraph={{ rows: 4 }} />;
  }

  if (isJargonBound) {
    return (
      <div className={styles.emptyBlock}>
        <Empty
          image={
            <ApartmentOutlined
              className={styles.emptyIcon}
              aria-hidden="true"
            />
          }
          description={t("aidpKnowledge.ontologyKbJargonBound", {
            name: bindingName || "—",
          })}
        />
      </div>
    );
  }

  if (!isOntologyBound) {
    return (
      <div className={styles.emptyBlock}>
        <Empty
          image={
            <ApartmentOutlined
              className={styles.emptyIcon}
              aria-hidden="true"
            />
          }
          description={t("aidpKnowledge.ontologyKbEmpty")}
        />
      </div>
    );
  }

  return (
    <div className={styles.tab}>
      <section className={styles.overview}>
        <div className={styles.overviewText}>
          <div className={styles.titleRow}>
            <h2 className={styles.title}>
              <AidpOverflowText focusable>
                {t("aidpKnowledge.ontologyKbHeaderPrefix") +
                  (bindingName || domainQuery.data?.name || domainId)}
              </AidpOverflowText>
            </h2>
          </div>
          <Typography.Paragraph
            className={styles.description}
            ellipsis={{
              rows: 2,
              tooltip: { title: description, ...aidpTextTooltipProps },
            }}
          >
            {description}
          </Typography.Paragraph>
        </div>
      </section>

      <Segmented<ReadonlyView>
        value={view}
        onChange={(next) => {
          setView(next);
          resetSearch();
        }}
        options={[
          {
            value: "entities",
            label: t("aidpKnowledge.ontologyTabEntities"),
          },
          {
            value: "metadata",
            label: t("aidpKnowledge.ontologyTabMetadata"),
          },
          { value: "rules", label: t("aidpKnowledge.ontologyTabRules") },
        ]}
      />
      <div className={styles.contentToolbar}>
        <Input
          allowClear
          className={styles.contentSearch}
          prefix={<SearchOutlined />}
          maxLength={view === "entities" ? 128 : undefined}
          value={searchInput}
          onChange={(event) => {
            setSearchInput(event.target.value);
          }}
          placeholder={
            view === "metadata"
              ? t("aidpKnowledge.ontologyMetadataSearchPlaceholder")
              : view === "entities"
                ? t("aidpKnowledge.ontologyEntitySearchPlaceholder")
                : t("aidpKnowledge.ontologyKbSearchRules")
          }
        />
      </div>
      <div className={styles.tableArea}>{renderReadonly()}</div>
      {total > 0 && (
        <AidpPagination
          currentPage={page}
          pageSize={pageSize}
          pageSizeOptions={[10]}
          total={total}
          totalReliable
          hasMore={hasMore}
          onPageChange={setPage}
          onPageSizeChange={() => undefined}
        />
      )}
    </div>
  );
};

export default AidpKnowledgeOntologyTab;
