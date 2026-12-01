// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useCallback, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  Alert,
  App,
  Button,
  Empty,
  Form,
  Input,
  Modal,
  Radio,
  Space,
  Table,
  Tabs,
  Tag,
  Tooltip,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import {
  DeleteOutlined,
  DownloadOutlined,
  PlusOutlined,
  ReloadOutlined,
  UploadOutlined,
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
import log from "@/lib/logger";

import AidpGraphMockNotice from "./AidpGraphMockNotice";

import {
  useAddAidpGraphTriples,
  useAidpGraphTriples,
  useDeleteAidpGraphTriples,
  useRejectAidpGraphAlias,
} from "./hooks/useAidpGraphQueries";
import {
  GRAPH_IMPORT_MAX_ITEMS,
  buildGraphImportTemplate,
  parseGraphImportJson,
  type GraphImportError,
  type GraphImportParseResult,
} from "./utils/graphJsonImport";

interface AidpGraphManagementTabProps {
  knowledgeBaseId: string;
  graphEnabled: boolean;
  canEdit: boolean;
}

type TripleTab = "terminology" | "ordinary" | "mappings";

const DASH = "\u2014";

const displayOrDash = (value: unknown): string => {
  if (value === undefined || value === null || value === "") return DASH;
  return String(value);
};

interface TripleFormValues {
  sourceTerm: string;
  sourceTermCode?: string;
  relation?: string;
  targetTerm?: string;
  targetTermCode?: string;
  groupId?: string;
  alias?: string;
}

const ALIAS_RELATION = "alias_of";

const edgeKindLabelKey = (kind: string): string => {
  if (kind === "terminology") return "aidpKnowledge.graphKindTerminology";
  if (kind === "alias") return "aidpKnowledge.graphKindAlias";
  if (kind === "fact") return "aidpKnowledge.graphKindFact";
  return "aidpKnowledge.graphKindUnknown";
};

/**
 * "Graph management" tab: three read models plus the existing write DTOs.
 *
 * Terminology, ordinary and mapping records are read through a temporary
 * adapter and rendered in separate tables. Only terminology rows are sent to
 * the terminology delete API; mappings are removed by rejecting the alias, and
 * ordinary graph facts are read-only. No edit action exists by product decision.
 */
const AidpGraphManagementTab: React.FC<AidpGraphManagementTabProps> = ({
  knowledgeBaseId,
  graphEnabled,
  canEdit,
}) => {
  const { t } = useTranslation();
  const { message, modal } = App.useApp();
  const [addOpen, setAddOpen] = useState(false);
  const [addType, setAddType] = useState<AidpGraphTripleType>("terminology");
  const [addSubmitting, setAddSubmitting] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [importParsed, setImportParsed] =
    useState<GraphImportParseResult | null>(null);
  const [importFileName, setImportFileName] = useState("");
  const [importSubmitting, setImportSubmitting] = useState(false);
  const [deletingKey, setDeletingKey] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<TripleTab>("terminology");

  const [form] = Form.useForm<TripleFormValues>();
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const triplesQuery = useAidpGraphTriples(knowledgeBaseId, graphEnabled);
  const addMutation = useAddAidpGraphTriples(knowledgeBaseId);
  const deleteMutation = useDeleteAidpGraphTriples(knowledgeBaseId);
  const rejectAliasMutation = useRejectAidpGraphAlias(knowledgeBaseId);

  const terminologyRows = useMemo(
    () => triplesQuery.data?.terminology || [],
    [triplesQuery.data]
  );
  const ordinaryRows = useMemo(
    () => triplesQuery.data?.ordinary || [],
    [triplesQuery.data]
  );
  const mappingRows = useMemo(
    () => triplesQuery.data?.mappings || [],
    [triplesQuery.data]
  );

  const loadError = triplesQuery.isError
    ? getAidpErrorMessage(
        triplesQuery.error,
        t,
        t("aidpKnowledge.graphTriplesLoadFailed")
      )
    : undefined;

  const refresh = useCallback(
    () => triplesQuery.refetch({ cancelRefetch: false }),
    [triplesQuery.refetch]
  );

  const handleDeleteTerminology = useCallback(
    async (record: AidpGraphTerminologyRecord, index: number) => {
      const sourceTerm = record.source?.term || "";
      const targetTerm = record.target?.term || "";
      const relation = record.relation || "";
      if (!sourceTerm || !targetTerm || !relation) {
        message.warning(t("aidpKnowledge.graphDeleteMissingTerms"));
        return;
      }
      const confirmed = await modal.confirm({
        title: t("aidpKnowledge.graphDeleteTripleTitle"),
        content: (
          <div className="space-y-1 text-sm">
            <p className="break-words">
              {sourceTerm} <span className="text-gray-500">{DASH}</span>{" "}
              {relation} <span className="text-gray-500">{DASH}</span>{" "}
              {targetTerm}
            </p>
            <p className="text-xs text-gray-500">
              {t("aidpKnowledge.graphDeleteTerminologyHint")}
            </p>
            <p className="text-xs text-red-600">
              {t("aidpKnowledge.graphMockDeletePath")}
            </p>
          </div>
        ),
        okText: t("common.delete"),
        cancelText: t("common.cancel"),
        okButtonProps: { danger: true },
        centered: true,
      });
      if (!confirmed) return;
      const key = `terminology-${index}`;
      setDeletingKey(key);
      try {
        const result = await deleteMutation.mutateAsync([
          {
            source: { term: sourceTerm },
            relation,
            target: { term: targetTerm },
          },
        ]);
        if ((result.deleted_count || 0) === 0) {
          message.warning(t("aidpKnowledge.graphDeleteNothing"));
        } else {
          message.success(
            t("aidpKnowledge.graphDeleteTerminologySuccess", {
              count: result.deleted_count,
            })
          );
        }
        void refresh();
      } catch (error) {
        log.error("Failed to delete AIDP terminology triple:", {
          id: knowledgeBaseId,
          sourceTerm,
          relation,
          targetTerm,
          error,
        });
        message.error(
          getAidpErrorMessage(
            error,
            t,
            t("aidpKnowledge.graphDeleteTripleFailed")
          )
        );
      } finally {
        setDeletingKey(null);
      }
    },
    [deleteMutation, knowledgeBaseId, message, modal, refresh, t]
  );

  const handleRejectMapping = useCallback(
    async (record: AidpGraphMappingRecord) => {
      const entity = record.entity || "";
      const standard = record.standard || "";
      if (!entity || !standard) {
        message.warning(t("aidpKnowledge.graphMappingMissingTerms"));
        return;
      }
      const confirmed = await modal.confirm({
        title: t("aidpKnowledge.graphRejectMappingTitle"),
        content: (
          <div className="space-y-1 text-sm">
            <p className="break-words">
              {entity} <span className="text-gray-500">&rarr;</span> {standard}
            </p>
            <p className="text-xs text-gray-500">
              {t("aidpKnowledge.graphRejectMappingHint")}
            </p>
            <p className="text-xs text-red-600">
              {t("aidpKnowledge.graphMockAliasDeletePath")}
            </p>
          </div>
        ),
        okText: t("common.delete"),
        cancelText: t("common.cancel"),
        okButtonProps: { danger: true },
        centered: true,
      });
      if (!confirmed) return;
      const key = `mapping-${entity}-${standard}`;
      setDeletingKey(key);
      try {
        await rejectAliasMutation.mutateAsync({ entity, standard });
        message.success(t("aidpKnowledge.graphDeleteAliasSuccess"));
        void refresh();
      } catch (error) {
        log.error("Failed to reject AIDP alias mapping:", {
          id: knowledgeBaseId,
          entity,
          standard,
          error,
        });
        message.error(
          getAidpErrorMessage(
            error,
            t,
            t("aidpKnowledge.graphDeleteTripleFailed")
          )
        );
      } finally {
        setDeletingKey(null);
      }
    },
    [knowledgeBaseId, message, modal, refresh, rejectAliasMutation, t]
  );

  const terminologyColumns: ColumnsType<AidpGraphTerminologyRecord> = useMemo(
    () => [
      {
        title: t("aidpKnowledge.graphTripleSource"),
        key: "source",
        width: 150,
        ellipsis: true,
        render: (_value, record) => record.source?.term || DASH,
      },
      {
        title: t("aidpKnowledge.graphTripleSourceCode"),
        key: "source_code",
        width: 120,
        ellipsis: true,
        render: (_value, record) => record.source?.term_code || DASH,
      },
      {
        title: t("aidpKnowledge.graphTripleRelation"),
        dataIndex: "relation",
        key: "relation",
        width: 130,
        ellipsis: true,
        render: (value: string | null) => displayOrDash(value),
      },
      {
        title: t("aidpKnowledge.graphTripleTarget"),
        key: "target",
        width: 150,
        ellipsis: true,
        render: (_value, record) => record.target?.term || DASH,
      },
      {
        title: t("aidpKnowledge.graphTripleTargetCode"),
        key: "target_code",
        width: 120,
        ellipsis: true,
        render: (_value, record) => record.target?.term_code || DASH,
      },
      {
        title: t("aidpKnowledge.graphTripleGroupId"),
        dataIndex: "group_id",
        key: "group_id",
        width: 110,
        ellipsis: true,
        render: (value: string | null) => displayOrDash(value),
      },
      {
        title: t("aidpKnowledge.graphTripleIsTerminology"),
        dataIndex: "is_terminoligy",
        key: "is_terminoligy",
        width: 100,
        render: (value: boolean | null | undefined) =>
          value === true
            ? t("common.yes")
            : value === false
              ? t("common.no")
              : DASH,
      },
      {
        title: t("aidpKnowledge.detailOperation"),
        key: "actions",
        width: 90,
        fixed: "right",
        render: (_value, record, index) => {
          const key = `terminology-${index}`;
          return (
            <Button
              type="link"
              size="small"
              danger
              className="px-0"
              icon={<DeleteOutlined />}
              disabled={!canEdit || deletingKey === key}
              loading={deletingKey === key}
              onClick={() => void handleDeleteTerminology(record, index)}
            >
              {t("common.delete")}
            </Button>
          );
        },
      },
    ],
    [canEdit, deletingKey, handleDeleteTerminology, t]
  );

  const ordinaryColumns: ColumnsType<AidpGraphOrdinaryTripleRecord> = useMemo(
    () => [
      {
        title: t("aidpKnowledge.graphTripleSource"),
        dataIndex: "source",
        key: "source",
        width: 150,
        ellipsis: true,
        render: (value: string | null) => displayOrDash(value),
      },
      {
        title: t("aidpKnowledge.graphTripleRelation"),
        dataIndex: "relation",
        key: "relation",
        width: 130,
        ellipsis: true,
        render: (value: string | null) => displayOrDash(value),
      },
      {
        title: t("aidpKnowledge.graphTripleTarget"),
        dataIndex: "target",
        key: "target",
        width: 160,
        ellipsis: true,
        render: (value: string | null) => displayOrDash(value),
      },
      {
        title: t("aidpKnowledge.graphTripleChunkIds"),
        dataIndex: "chunk_ids",
        key: "chunk_ids",
        render: (value: string[]) =>
          Array.isArray(value) && value.length > 0 ? (
            <div className="flex flex-wrap gap-1">
              {value.map((chunkId) => (
                <Tag key={chunkId} className="m-0">
                  {chunkId}
                </Tag>
              ))}
            </div>
          ) : (
            DASH
          ),
      },
      {
        title: t("aidpKnowledge.graphTripleReadonly"),
        key: "readonly",
        width: 90,
        render: () => (
          <Tag color="default" className="m-0">
            {t("aidpKnowledge.graphReadonlyTag")}
          </Tag>
        ),
      },
    ],
    [t]
  );

  const mappingColumns: ColumnsType<AidpGraphMappingRecord> = useMemo(
    () => [
      {
        title: t("aidpKnowledge.graphMappingEntity"),
        dataIndex: "entity",
        key: "entity",
        width: 150,
        ellipsis: true,
        render: (value: string | null) => displayOrDash(value),
      },
      {
        title: t("aidpKnowledge.graphTripleRelation"),
        dataIndex: "relation",
        key: "relation",
        width: 100,
        render: (value: string | null) => displayOrDash(value),
      },
      {
        title: t("aidpKnowledge.graphMappingStandard"),
        dataIndex: "standard",
        key: "standard",
        width: 160,
        ellipsis: true,
        render: (value: string | null) => displayOrDash(value),
      },
      {
        title: t("aidpKnowledge.graphMappingScore"),
        dataIndex: "score",
        key: "score",
        width: 80,
        render: (value: number | null) => displayOrDash(value),
      },
      {
        title: t("aidpKnowledge.graphMappingConfirmed"),
        dataIndex: "is_confirmed",
        key: "is_confirmed",
        width: 100,
        render: (value: boolean | null) =>
          value === true
            ? t("common.yes")
            : value === false
              ? t("common.no")
              : DASH,
      },
      {
        title: t("aidpKnowledge.graphMappingConfirmSource"),
        key: "confirm_source",
        width: 130,
        ellipsis: true,
        render: (_value, record) =>
          displayOrDash(record.confirm_source ?? record.confrim_source),
      },
      {
        title: t("aidpKnowledge.detailOperation"),
        key: "actions",
        width: 90,
        fixed: "right",
        render: (_value, record) => {
          const key = `mapping-${record.entity}-${record.standard}`;
          return (
            <Button
              type="link"
              size="small"
              danger
              className="px-0"
              icon={<DeleteOutlined />}
              disabled={
                !canEdit ||
                deletingKey === key ||
                !record.entity ||
                !record.standard
              }
              loading={deletingKey === key}
              onClick={() => void handleRejectMapping(record)}
            >
              {t("aidpKnowledge.graphRejectMapping")}
            </Button>
          );
        },
      },
    ],
    [canEdit, deletingKey, handleRejectMapping, t]
  );

  const handleAddSubmit = useCallback(async () => {
    let values: TripleFormValues;
    try {
      values = await form.validateFields();
    } catch {
      return;
    }
    const sourceTerm = values.sourceTerm.trim();
    const targetTerm = (values.targetTerm || "").trim();
    const alias = (values.alias || "").trim();
    const relation = (values.relation || "").trim();
    setAddSubmitting(true);
    try {
      let item: AidpGraphTripleItem;
      if (addType === "terminology") {
        const terminology: AidpGraphTerminologyTriple = {
          source: { term: sourceTerm },
          relation,
          target: { term: targetTerm },
        };
        if (values.sourceTermCode?.trim()) {
          terminology.source.term_code = values.sourceTermCode.trim();
        }
        if (values.targetTermCode?.trim()) {
          terminology.target.term_code = values.targetTermCode.trim();
        }
        if (values.groupId?.trim()) {
          terminology.group_id = values.groupId.trim();
        }
        item = terminology;
      } else {
        item = {
          source: { term: sourceTerm },
          target: { alias },
        };
      }
      const result = await addMutation.mutateAsync({
        type: addType,
        items: [item],
      });
      const added = result.added_count || 0;
      if (added === 0) {
        message.warning(t("aidpKnowledge.graphAddNothing"));
      } else {
        message.success(t("aidpKnowledge.graphAddSuccess", { count: added }));
      }
      setAddOpen(false);
      form.resetFields();
      void refresh();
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
  }, [addMutation, addType, form, knowledgeBaseId, message, refresh, t]);

  const importErrorText = useCallback(
    (error: GraphImportError): string => {
      switch (error.code) {
        case "invalidJson":
          return t("aidpKnowledge.graphImportInvalidJson");
        case "shape":
          return t("aidpKnowledge.graphImportShape");
        case "missingType":
          return t("aidpKnowledge.graphImportMissingType");
        case "unsupportedType":
          return t("aidpKnowledge.graphImportUnsupportedType", {
            type: error.detail || "",
          });
        case "emptyItems":
          return t("aidpKnowledge.graphImportEmptyItems", {
            type: error.detail || "",
          });
        case "missingField":
          return t("aidpKnowledge.graphImportMissingField", {
            index: error.index ?? 0,
            field: error.field || "",
          });
        case "selfLoop":
          return t("aidpKnowledge.graphImportSelfLoop", {
            index: error.index ?? 0,
          });
        case "tooMany":
          return t("aidpKnowledge.graphImportTooMany", {
            max: error.max ?? GRAPH_IMPORT_MAX_ITEMS,
          });
        default:
          return t("aidpKnowledge.graphImportInvalidFile");
      }
    },
    [t]
  );

  const handleImportFile = useCallback(async (file: File) => {
    setImportFileName(file.name);
    try {
      const content = await file.text();
      setImportParsed(parseGraphImportJson(content));
    } catch {
      setImportParsed({
        batches: [],
        itemCount: 0,
        errors: [{ code: "invalidJson" }],
      });
    }
  }, []);

  const handleImportSubmit = useCallback(async () => {
    if (!importParsed || importParsed.errors.length > 0) return;
    if (importParsed.batches.length === 0) return;
    setImportSubmitting(true);
    let added = 0;
    let completedItems = 0;
    try {
      for (const batch of importParsed.batches) {
        const result = await addMutation.mutateAsync({
          type: batch.type,
          items: batch.items,
        });
        added += result.added_count || 0;
        completedItems += batch.items.length;
      }
      message.success(t("aidpKnowledge.graphImportSuccess", { count: added }));
      setImportOpen(false);
      setImportParsed(null);
      setImportFileName("");
      void refresh();
    } catch (error) {
      log.error("Failed to import AIDP graph triples:", {
        id: knowledgeBaseId,
        error,
      });
      const failure = getAidpErrorMessage(
        error,
        t,
        t("aidpKnowledge.graphImportFailed")
      );
      message.error(
        completedItems > 0
          ? t("aidpKnowledge.graphImportPartial", {
              count: completedItems,
              message: failure,
            })
          : failure
      );
    } finally {
      setImportSubmitting(false);
    }
  }, [addMutation, importParsed, knowledgeBaseId, message, refresh, t]);

  const handleDownloadTemplate = useCallback(() => {
    const blob = new Blob([buildGraphImportTemplate()], {
      type: "application/json;charset=utf-8",
    });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "aidp-knowledge-graph-triples-template.json";
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  }, []);

  return (
    <div className="flex min-h-[400px] flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Tooltip title={t("aidpKnowledge.refresh")}>
            <Button
              aria-label={t("aidpKnowledge.refresh")}
              icon={<ReloadOutlined spin={triplesQuery.isFetching} />}
              onClick={() => void refresh()}
            />
          </Tooltip>
          <span className="text-xs text-gray-500">
            {t("aidpKnowledge.graphTriplesCounts", {
              terminology:
                triplesQuery.data?.counts?.terminology ??
                terminologyRows.length,
              ordinary:
                triplesQuery.data?.counts?.ordinary ?? ordinaryRows.length,
              mappings:
                triplesQuery.data?.counts?.mappings ?? mappingRows.length,
            })}
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="small"
            icon={<DownloadOutlined />}
            onClick={handleDownloadTemplate}
          >
            {t("aidpKnowledge.graphImportTemplate")}
          </Button>
          <Button
            size="small"
            icon={<UploadOutlined />}
            disabled={!canEdit}
            onClick={() => {
              setImportParsed(null);
              setImportFileName("");
              setImportOpen(true);
            }}
          >
            {t("aidpKnowledge.graphImportJson")}
          </Button>
          <Button
            type="primary"
            icon={<PlusOutlined />}
            disabled={!canEdit}
            onClick={() => {
              setAddType("terminology");
              form.resetFields();
              setAddOpen(true);
            }}
          >
            {t("aidpKnowledge.graphAddTriple")}
          </Button>
        </div>
      </div>

      <Alert
        type="info"
        showIcon
        title={t("aidpKnowledge.graphTripleListScope")}
      />
      <AidpGraphMockNotice title={t("aidpKnowledge.graphMockTypeTitle")}>
        {t("aidpKnowledge.graphMockTypeBody")}
      </AidpGraphMockNotice>
      <AidpGraphMockNotice title={t("aidpKnowledge.graphTripleQueryGapTitle")}>
        {t("aidpKnowledge.graphTripleQueryGapBody")}
      </AidpGraphMockNotice>
      {!canEdit && (
        <Alert
          type="warning"
          showIcon
          title={t("aidpKnowledge.graphReadonly")}
        />
      )}
      {loadError && <Alert type="error" showIcon title={loadError} />}

      <Tabs
        activeKey={activeTab}
        onChange={(key) => setActiveTab(key as TripleTab)}
        items={[
          {
            key: "terminology",
            label: t("aidpKnowledge.graphTripleTabTerminology", {
              count: terminologyRows.length,
            }),
            children: (
              <>
                <Table<AidpGraphTerminologyRecord>
                  rowKey={(record, index) =>
                    `${record.source?.term}|${record.relation}|${record.target?.term}|${index ?? 0}`
                  }
                  columns={terminologyColumns}
                  dataSource={terminologyRows}
                  loading={triplesQuery.isFetching}
                  pagination={false}
                  size="middle"
                  scroll={{ x: 1050 }}
                  locale={{
                    emptyText: loadError ? null : (
                      <Empty
                        description={t("aidpKnowledge.graphTriplesEmpty")}
                      />
                    ),
                  }}
                />
                <p className="mt-2 text-[11px] leading-4 text-gray-500">
                  {t("aidpKnowledge.graphTripleTerminologyHint", {
                    max: GRAPH_IMPORT_MAX_ITEMS,
                  })}
                </p>
              </>
            ),
          },
          {
            key: "ordinary",
            label: t("aidpKnowledge.graphTripleTabOrdinary", {
              count: ordinaryRows.length,
            }),
            children: (
              <>
                <Table<AidpGraphOrdinaryTripleRecord>
                  rowKey={(record, index) =>
                    `${record.source}|${record.relation}|${record.target}|${index ?? 0}`
                  }
                  columns={ordinaryColumns}
                  dataSource={ordinaryRows}
                  loading={triplesQuery.isFetching}
                  pagination={false}
                  size="middle"
                  scroll={{ x: 800 }}
                  locale={{
                    emptyText: loadError ? null : (
                      <Empty
                        description={t("aidpKnowledge.graphTriplesEmpty")}
                      />
                    ),
                  }}
                />
                <p className="mt-2 text-[11px] leading-4 text-gray-500">
                  {t("aidpKnowledge.graphTripleOrdinaryHint")}
                </p>
              </>
            ),
          },
          {
            key: "mappings",
            label: t("aidpKnowledge.graphTripleTabMappings", {
              count: mappingRows.length,
            }),
            children: (
              <>
                <Table<AidpGraphMappingRecord>
                  rowKey={(record, index) =>
                    `${record.entity}|${record.standard}|${index ?? 0}`
                  }
                  columns={mappingColumns}
                  dataSource={mappingRows}
                  loading={triplesQuery.isFetching}
                  pagination={false}
                  size="middle"
                  scroll={{ x: 950 }}
                  locale={{
                    emptyText: loadError ? null : (
                      <Empty
                        description={t("aidpKnowledge.graphTriplesEmpty")}
                      />
                    ),
                  }}
                />
                <p className="mt-2 text-[11px] leading-4 text-gray-500">
                  {t("aidpKnowledge.graphTripleMappingHint")}
                </p>
              </>
            ),
          },
        ]}
      />

      <Modal
        open={addOpen}
        title={t("aidpKnowledge.graphAddTripleTitle")}
        okText={t("common.confirm")}
        cancelText={t("common.cancel")}
        confirmLoading={addSubmitting}
        onOk={() => void handleAddSubmit()}
        onCancel={() => setAddOpen(false)}
        destroyOnHidden
        centered
      >
        <Form form={form} layout="vertical" preserve={false}>
          <Form.Item label={t("aidpKnowledge.graphTripleType")}>
            <Radio.Group
              value={addType}
              onChange={(event) => {
                setAddType(event.target.value as AidpGraphTripleType);
                form.resetFields();
              }}
            >
              <Radio.Button value="terminology">
                {t("aidpKnowledge.graphKindTerminology")}
              </Radio.Button>
              <Radio.Button value="alias">
                {t("aidpKnowledge.graphKindAlias")}
              </Radio.Button>
            </Radio.Group>
          </Form.Item>

          {addType === "terminology" ? (
            <>
              <Form.Item
                name="sourceTerm"
                label={t("aidpKnowledge.graphTripleSourceTerm")}
                rules={[
                  {
                    required: true,
                    whitespace: true,
                    message: t("aidpKnowledge.graphFieldRequired"),
                  },
                ]}
              >
                <Input maxLength={200} />
              </Form.Item>
              <Form.Item
                name="sourceTermCode"
                label={t("aidpKnowledge.graphTripleSourceCode")}
              >
                <Input maxLength={200} />
              </Form.Item>
              <Form.Item
                name="relation"
                label={t("aidpKnowledge.graphTripleRelationLabel")}
                rules={[
                  {
                    required: true,
                    whitespace: true,
                    message: t("aidpKnowledge.graphFieldRequired"),
                  },
                ]}
              >
                <Input maxLength={200} />
              </Form.Item>
              <Form.Item
                name="targetTerm"
                label={t("aidpKnowledge.graphTripleTargetTerm")}
                dependencies={["sourceTerm"]}
                rules={[
                  {
                    required: true,
                    whitespace: true,
                    message: t("aidpKnowledge.graphFieldRequired"),
                  },
                  ({ getFieldValue }) => ({
                    validator: async (_rule, value: string) => {
                      const source = getFieldValue("sourceTerm");
                      if (
                        typeof value === "string" &&
                        typeof source === "string" &&
                        value.trim() &&
                        value.trim() === source.trim()
                      ) {
                        throw new Error(t("aidpKnowledge.graphSelfLoopError"));
                      }
                    },
                  }),
                ]}
              >
                <Input maxLength={200} />
              </Form.Item>
              <Form.Item
                name="targetTermCode"
                label={t("aidpKnowledge.graphTripleTargetCode")}
              >
                <Input maxLength={200} />
              </Form.Item>
              <Form.Item
                name="groupId"
                label={t("aidpKnowledge.graphTripleGroupId")}
              >
                <Input maxLength={200} />
              </Form.Item>
              <p className="text-[11px] text-gray-500">
                {t("aidpKnowledge.graphTerminologyScopeNote")}
              </p>
            </>
          ) : (
            <>
              <Form.Item
                name="sourceTerm"
                label={t("aidpKnowledge.graphAliasStandard")}
                rules={[
                  {
                    required: true,
                    whitespace: true,
                    message: t("aidpKnowledge.graphFieldRequired"),
                  },
                ]}
                extra={t("aidpKnowledge.graphAliasStandardHint")}
              >
                <Input maxLength={200} />
              </Form.Item>
              <Form.Item
                name="alias"
                label={t("aidpKnowledge.graphAliasValue")}
                dependencies={["sourceTerm"]}
                rules={[
                  {
                    required: true,
                    whitespace: true,
                    message: t("aidpKnowledge.graphFieldRequired"),
                  },
                  ({ getFieldValue }) => ({
                    validator: async (_rule, value: string) => {
                      const standard = getFieldValue("sourceTerm");
                      if (
                        typeof value === "string" &&
                        typeof standard === "string" &&
                        value.trim() &&
                        value.trim() === standard.trim()
                      ) {
                        throw new Error(t("aidpKnowledge.graphSelfLoopError"));
                      }
                    },
                  }),
                ]}
              >
                <Input maxLength={200} />
              </Form.Item>
            </>
          )}
        </Form>
      </Modal>

      <Modal
        open={importOpen}
        title={t("aidpKnowledge.graphImportTitle")}
        okText={t("aidpKnowledge.graphImportSubmit")}
        cancelText={t("common.cancel")}
        confirmLoading={importSubmitting}
        okButtonProps={{
          disabled:
            !importParsed ||
            importParsed.errors.length > 0 ||
            importParsed.batches.length === 0,
        }}
        onOk={() => void handleImportSubmit()}
        onCancel={() => setImportOpen(false)}
        width={640}
        destroyOnHidden
        centered
      >
        <Space direction="vertical" size="middle" className="w-full">
          <p className="text-xs leading-5 text-gray-600">
            {t("aidpKnowledge.graphImportDescription", {
              max: GRAPH_IMPORT_MAX_ITEMS,
            })}
          </p>
          <AidpGraphMockNotice
            compact
            title={t("aidpKnowledge.graphMockImportTag")}
          >
            {t("aidpKnowledge.graphMockImportBody")}
          </AidpGraphMockNotice>
          <div className="flex flex-wrap items-center gap-2">
            <Button
              icon={<UploadOutlined />}
              onClick={() => fileInputRef.current?.click()}
            >
              {t("aidpKnowledge.graphImportChooseFile")}
            </Button>
            <Button
              type="link"
              size="small"
              className="px-0"
              onClick={handleDownloadTemplate}
            >
              {t("aidpKnowledge.graphImportTemplate")}
            </Button>
            {importFileName && (
              <span className="truncate text-xs text-gray-600">
                {importFileName}
              </span>
            )}
            <input
              ref={fileInputRef}
              type="file"
              accept=".json,application/json"
              className="hidden"
              onChange={(event) => {
                const file = event.target.files?.[0];
                if (file) void handleImportFile(file);
                event.target.value = "";
              }}
            />
          </div>

          {importParsed && importParsed.errors.length > 0 && (
            <Alert
              type="error"
              showIcon
              title={
                <div className="space-y-1">
                  {importParsed.errors.slice(0, 6).map((error, index) => (
                    <div key={`${error.code}-${index}`}>
                      {importErrorText(error)}
                    </div>
                  ))}
                  {importParsed.errors.length > 6 && (
                    <div>
                      {t("aidpKnowledge.graphImportMoreErrors", {
                        count: importParsed.errors.length - 6,
                      })}
                    </div>
                  )}
                </div>
              }
            />
          )}

          {importParsed && importParsed.errors.length === 0 && (
            <div className="space-y-2">
              <div className="text-xs text-gray-700">
                {t("aidpKnowledge.graphImportParsed", {
                  count: importParsed.itemCount,
                })}
              </div>
              <div className="max-h-48 overflow-y-auto rounded border border-gray-200">
                <table className="w-full text-xs">
                  <thead className="bg-gray-50 text-gray-600">
                    <tr>
                      <th className="px-2 py-1 text-left">
                        {t("aidpKnowledge.graphTripleType")}
                      </th>
                      <th className="px-2 py-1 text-left">
                        {t("aidpKnowledge.graphTripleSource")}
                      </th>
                      <th className="px-2 py-1 text-left">
                        {t("aidpKnowledge.graphTripleRelation")}
                      </th>
                      <th className="px-2 py-1 text-left">
                        {t("aidpKnowledge.graphTripleTarget")}
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {importParsed.batches.flatMap((batch) =>
                      batch.items.slice(0, 5).map((item, index) => {
                        const source =
                          "term" in item.source ? item.source.term : "";
                        const target =
                          "term" in item.target
                            ? item.target.term || ""
                            : item.target.alias || "";
                        const relation =
                          "relation" in item && item.relation
                            ? item.relation
                            : ALIAS_RELATION;
                        return (
                          <tr
                            key={`${batch.type}-${index}-${source}-${target}`}
                            className="border-t border-gray-100"
                          >
                            <td className="px-2 py-1">
                              {t(edgeKindLabelKey(batch.type))}
                            </td>
                            <td className="max-w-[140px] truncate px-2 py-1">
                              {source}
                            </td>
                            <td className="max-w-[120px] truncate px-2 py-1">
                              {relation}
                            </td>
                            <td className="max-w-[140px] truncate px-2 py-1">
                              {target}
                            </td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>
              {importParsed.itemCount > 5 && (
                <p className="text-[11px] text-gray-500">
                  {t("aidpKnowledge.graphImportPreviewOnly")}
                </p>
              )}
            </div>
          )}
        </Space>
      </Modal>
    </div>
  );
};

export default AidpGraphManagementTab;
