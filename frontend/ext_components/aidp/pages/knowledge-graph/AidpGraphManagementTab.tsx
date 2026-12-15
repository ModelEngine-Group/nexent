// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useCallback, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useGraphRelationNames } from "./hooks/useGraphRelationNames";

import {
  Alert,
  AutoComplete,
  Pagination,
  Select,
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
  useAidpGraphStatistics,
  useChangeAidpGraphAlias,
  useDeleteAidpGraphTriples,
  useGraphInvalidation,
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
  /** When set, the parent tab already selected one triple group. */
  activeType?: "ordinary" | "terminology" | "mappings";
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

const terminologyKey = (record: AidpGraphTerminologyRecord) =>
  JSON.stringify([record.source.term, record.relation, record.target.term]);
const mappingKey = (record: AidpGraphMappingRecord) =>
  JSON.stringify([record.entity, record.standard]);

const edgeKindLabelKey = (kind: string): string => {
  if (kind === "terminology") return "aidpKnowledge.graphKindTerminology";
  if (kind === "alias") return "aidpKnowledge.graphKindAlias";
  if (kind === "fact") return "aidpKnowledge.graphKindFact";
  return "aidpKnowledge.graphKindUnknown";
};

/** Only fetch the active page. Alias lookups use the authoritative mapping endpoint. */
const AidpGraphManagementTab: React.FC<AidpGraphManagementTabProps> = ({
  knowledgeBaseId,
  graphEnabled,
  canEdit,
  activeType,
}) => {
  const { t } = useTranslation();
  const relations = useGraphRelationNames();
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
  const [internalTab, setInternalTab] = useState<TripleTab>("terminology");
  const activeTab = activeType ?? internalTab;
  const [keyword, setKeyword] = useState("");
  const [selectedKeys, setSelectedKeys] = useState<React.Key[]>([]);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [relationInput, setRelationInput] = useState<string>();
  const [relation, setRelation] = useState<string>();
  const [lookupBy, setLookupBy] = useState<"entity" | "term">("term");
  const [lookupText, setLookupText] = useState("");
  const [lookup, setLookup] = useState("");
  const stats = useAidpGraphStatistics(
    knowledgeBaseId,
    graphEnabled && activeTab === "ordinary",
    100
  );
  const options = Object.keys(stats.data?.edge_statistics ?? {})
    .filter((name) => !relations.isBuiltin(name))
    .map((value) => ({ value }));
  const selectedRelation =
    activeTab === "ordinary"
      ? (relation ??
        (options.length ? options.map(({ value }) => value) : undefined))
      : undefined;
  const resetFilter = () => {
    setPage(1);
    setSelectedKeys([]);
    setKeyword("");
  };
  const applyRelation = (value: string) => {
    const name = value.trim();
    if (relations.isBuiltin(name)) {
      message.warning(t("aidpKnowledge.graphBusinessRelationOnly"));
      return;
    }
    setRelation(name || undefined);
    setRelationInput(name || undefined);
    resetFilter();
  };

  const [form] = Form.useForm<TripleFormValues>();
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const triplesQuery = useAidpGraphTriples(
    knowledgeBaseId,
    graphEnabled && (activeTab !== "ordinary" || !!selectedRelation),
    {
      group: activeTab,
      page,
      page_size: pageSize,
      relation: selectedRelation,
      lookup:
        activeTab === "mappings" && lookup
          ? lookupBy === "term"
            ? { term: lookup }
            : { entity: lookup }
          : undefined,
    }
  );
  const total =
    triplesQuery.data?.total_edge_count ?? triplesQuery.data?.total_count;
  const offset = (page - 1) * pageSize;
  const hasNext =
    total == null ? triplesQuery.data?.has_more : offset + pageSize < total;
  const aliasEdges = activeTab === "mappings" && !lookup;
  const changePage = (next: number, size: number) => {
    setSelectedKeys([]);
    setPage(next);
    setPageSize(size);
  };
  const addMutation = useAddAidpGraphTriples(knowledgeBaseId);
  const deleteMutation = useDeleteAidpGraphTriples(knowledgeBaseId);
  const aliasMutation = useChangeAidpGraphAlias(knowledgeBaseId);
  const [editing, setEditing] = useState<AidpGraphMappingRecord | null>(null);
  const [newStandard, setNewStandard] = useState("");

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

  const refresh = useGraphInvalidation(knowledgeBaseId);
  const [bulkSubmitting, setBulkSubmitting] = useState(false);
  const writePending =
    bulkSubmitting ||
    deletingKey !== null ||
    aliasMutation.isPending ||
    importSubmitting ||
    addSubmitting;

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
              {relations.full(relation)}{" "}
              <span className="text-gray-500">{DASH}</span> {targetTerm}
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
        if (result.deleted_count == null) {
          message.success(t("aidpKnowledge.graphWriteAccepted"));
        } else if (result.deleted_count === 0) {
          message.warning(t("aidpKnowledge.graphDeleteNothing"));
        } else {
          message.success(
            t("aidpKnowledge.graphDeleteTerminologySuccess", {
              count: result.deleted_count,
            })
          );
        }
        await refresh();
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
    [deleteMutation, knowledgeBaseId, message, modal, refresh, relations, t]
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
        await aliasMutation.mutateAsync({
          action: "reject",
          items: [{ entity, standard }],
        });
        message.success(t("aidpKnowledge.graphDeleteAliasSuccess"));
        await refresh();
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
    [knowledgeBaseId, message, modal, refresh, aliasMutation, t]
  );

  const handleConfirmMapping = useCallback(
    async (record: AidpGraphMappingRecord) => {
      const entity = record.entity || "";
      const standard = record.standard || "";
      if (!entity || !standard) {
        message.warning(t("aidpKnowledge.graphMappingMissingTerms"));
        return;
      }
      try {
        await aliasMutation.mutateAsync({
          action: "confirm",
          items: [{ entity, standard }],
        });
        message.success(t("aidpKnowledge.graphConfirmMappingSuccess"));
        await refresh();
      } catch (error) {
        message.error(
          getAidpErrorMessage(
            error,
            t,
            t("aidpKnowledge.graphConfirmMappingFailed")
          )
        );
      }
    },
    [aliasMutation, message, refresh, t]
  );

  const saveMapping = async () => {
    if (!editing?.entity || !editing.standard || !newStandard.trim()) return;
    try {
      await aliasMutation.mutateAsync({
        action: "edit",
        items: [
          {
            entity: editing.entity,
            standard: editing.standard,
            new_standard: newStandard.trim(),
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

  const renderStatus = useCallback(
    (status: "importing" | "imported" | "not_imported" | null | undefined) => {
      if (!status) return DASH;
      const meta =
        status === "importing"
          ? { color: "#1677ff", label: t("aidpKnowledge.graphStatusImporting") }
          : status === "imported"
            ? {
                color: "#16a34a",
                label: t("aidpKnowledge.graphStatusImported"),
              }
            : {
                color: "#94a3b8",
                label: t("aidpKnowledge.graphStatusNotImported"),
              };
      return (
        <span className="inline-flex items-center gap-1 text-xs">
          <i
            className="h-1.5 w-1.5 rounded-full"
            style={{ backgroundColor: meta.color }}
          />
          {meta.label}
        </span>
      );
    },
    [t]
  );

  const matchesKeyword = useCallback(
    (...values: Array<string | null | undefined>) => {
      const query = keyword.trim().toLowerCase();
      if (!query) return true;
      return values.some((value) =>
        String(value || "")
          .toLowerCase()
          .includes(query)
      );
    },
    [keyword]
  );

  const renderRelation = useCallback(
    (value: string | null) => {
      if (!value) return DASH;
      return (
        <Tooltip title={relations.full(value)}>
          <span className="block truncate">{relations.label(value)}</span>
        </Tooltip>
      );
    },
    [relations]
  );

  const filteredTerminologyRows = useMemo(
    () =>
      terminologyRows.filter((record) =>
        matchesKeyword(
          record.source?.term,
          record.source?.term_code,
          relations.full(record.relation || ""),
          record.target?.term,
          record.target?.term_code,
          record.group_id
        )
      ),
    [matchesKeyword, terminologyRows, relations]
  );
  const filteredOrdinaryRows = useMemo(
    () =>
      ordinaryRows.filter((record) =>
        matchesKeyword(
          record.source,
          relations.full(record.relation || ""),
          record.target
        )
      ),
    [matchesKeyword, ordinaryRows, relations]
  );
  const filteredMappingRows = useMemo(
    () =>
      mappingRows.filter((record) =>
        matchesKeyword(
          record.entity,
          relations.full(record.relation || ALIAS_RELATION),
          record.standard,
          record.confirm_source,
          record.confrim_source
        )
      ),
    [mappingRows, matchesKeyword, relations]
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
        render: renderRelation,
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
        title: t("aidpKnowledge.graphStatus"),
        dataIndex: "status",
        key: "status",
        width: 100,
        render: (value) => renderStatus(value),
      },
      {
        title: t("aidpKnowledge.detailOperation"),
        key: "actions",
        width: 170,
        fixed: "right",
        render: (_value, record, index) => {
          const key = `terminology-${index}`;
          return (
            <div className="flex items-center gap-2">
              <Tooltip title={t("aidpKnowledge.graphModifyPending")}>
                <Button type="link" size="small" className="px-0" disabled>
                  {t("aidpKnowledge.graphModify")}
                </Button>
              </Tooltip>
              <Button
                type="link"
                size="small"
                danger
                className="px-0"
                icon={<DeleteOutlined />}
                disabled={!canEdit || writePending}
                loading={deletingKey === key}
                onClick={() => void handleDeleteTerminology(record, index)}
              >
                {t("common.delete")}
              </Button>
            </div>
          );
        },
      },
    ],
    [
      canEdit,
      deletingKey,
      handleDeleteTerminology,
      renderStatus,
      renderRelation,
      t,
      writePending,
    ]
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
        render: renderRelation,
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
        title: t("aidpKnowledge.graphStatus"),
        dataIndex: "status",
        key: "status",
        width: 100,
        render: (value) => renderStatus(value),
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
    [renderStatus, renderRelation, t]
  );

  const mappingColumns: ColumnsType<AidpGraphMappingRecord> = useMemo(
    () => [
      {
        title: t("aidpKnowledge.graphMappingEntity"),
        dataIndex: "entity",
        key: "entity",
        width: 150,
        ellipsis: true,
        render: (value: string | null, record) =>
          record.direction_known === false ? (
            <Tooltip title={t("aidpKnowledge.graphUnknownDirection")}>
              <span>{displayOrDash(value)} *</span>
            </Tooltip>
          ) : (
            displayOrDash(value)
          ),
      },
      {
        title: t("aidpKnowledge.graphTripleRelation"),
        dataIndex: "relation",
        key: "relation",
        width: 100,
        render: (value: string | null) =>
          renderRelation(value || ALIAS_RELATION),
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
        title: t("aidpKnowledge.graphStatus"),
        dataIndex: "status",
        key: "status",
        width: 100,
        render: (value) => renderStatus(value),
      },
      {
        title: t("aidpKnowledge.detailOperation"),
        key: "actions",
        width: 170,
        fixed: "right",
        render: (_value, record) => {
          const key = `mapping-${record.entity}-${record.standard}`;
          return (
            <div className="flex items-center gap-2">
              {record.is_confirmed === false &&
                record.direction_known !== false && (
                  <Button
                    type="link"
                    size="small"
                    className="px-0"
                    disabled={
                      !canEdit ||
                      writePending ||
                      !record.entity ||
                      !record.standard
                    }
                    onClick={() => void handleConfirmMapping(record)}
                  >
                    {t("aidpKnowledge.graphConfirm")}
                  </Button>
                )}
              <Button
                type="link"
                size="small"
                className="px-0"
                disabled={
                  !canEdit ||
                  writePending ||
                  record.direction_known === false ||
                  !record.entity ||
                  !record.standard
                }
                onClick={() => {
                  setNewStandard("");
                  setEditing(record);
                }}
              >
                {t(
                  record.is_confirmed === true
                    ? "aidpKnowledge.graphUpdate"
                    : "aidpKnowledge.graphModify"
                )}
              </Button>
              <Button
                type="link"
                size="small"
                danger
                className="px-0"
                icon={<DeleteOutlined />}
                disabled={
                  !canEdit ||
                  writePending ||
                  record.direction_known === false ||
                  !record.entity ||
                  !record.standard
                }
                loading={deletingKey === key}
                onClick={() => void handleRejectMapping(record)}
              >
                {t("common.delete")}
              </Button>
            </div>
          );
        },
      },
    ],
    [
      canEdit,
      deletingKey,
      handleConfirmMapping,
      handleRejectMapping,
      writePending,
      renderStatus,
      renderRelation,
      t,
    ]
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
      const added = result.added_count;
      if (added == null) {
        message.success(t("aidpKnowledge.graphWriteAccepted"));
      } else if (added === 0) {
        message.warning(t("aidpKnowledge.graphAddNothing"));
      } else {
        message.success(t("aidpKnowledge.graphAddSuccess", { count: added }));
      }
      setAddOpen(false);
      form.resetFields();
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
    let added: number | undefined = 0;
    let completedItems = 0;
    try {
      for (const batch of importParsed.batches) {
        const result = await addMutation.mutateAsync({
          type: batch.type,
          items: batch.items,
        });
        added =
          result.added_count == null || added == null
            ? undefined
            : added + result.added_count;
        completedItems += batch.items.length;
      }
      message.success(
        added == null
          ? t("aidpKnowledge.graphWriteAccepted")
          : t("aidpKnowledge.graphImportSuccess", { count: added })
      );
      setImportOpen(false);
      setImportParsed(null);
      setImportFileName("");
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
      if (completedItems > 0) await refresh();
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

  const handleBulkDelete = useCallback(async () => {
    if (selectedKeys.length === 0) return;
    const confirmed = await modal.confirm({
      title: t("aidpKnowledge.graphBulkDelete"),
      content: t("aidpKnowledge.graphBulkDeleteConfirm", {
        count: selectedKeys.length,
      }),
      okText: t("common.delete"),
      cancelText: t("common.cancel"),
      okButtonProps: { danger: true },
      centered: true,
    });
    if (!confirmed) return;
    let changed = false;
    setBulkSubmitting(true);
    const selected = new Set(selectedKeys);
    try {
      if (activeTab === "terminology") {
        const items = terminologyRows
          .filter((record) => selected.has(terminologyKey(record)))
          .map((record) => ({
            source: { term: record.source?.term || "" },
            relation: record.relation || "",
            target: { term: record.target?.term || "" },
          }))
          .filter(
            (item) => item.source.term && item.relation && item.target.term
          );
        if (items.length > 0) {
          await deleteMutation.mutateAsync(items);
          changed = true;
        }
      } else if (activeTab === "mappings") {
        const items = mappingRows.flatMap((record) =>
          selected.has(mappingKey(record)) &&
          record.direction_known !== false &&
          record.entity &&
          record.standard
            ? [{ entity: record.entity, standard: record.standard }]
            : []
        );
        if (!items.length) return;
        await aliasMutation.mutateAsync({ action: "reject", items });
        changed = true;
      }
      setSelectedKeys([]);
      message.success(t("aidpKnowledge.graphBulkDeleteSuccess"));
    } catch (error) {
      message.error(
        getAidpErrorMessage(
          error,
          t,
          t("aidpKnowledge.graphDeleteTripleFailed")
        )
      );
    } finally {
      if (changed) await refresh();
      setBulkSubmitting(false);
    }
  }, [
    activeTab,
    deleteMutation,
    mappingRows,
    message,
    modal,
    refresh,
    aliasMutation,
    selectedKeys,
    t,
    terminologyRows,
  ]);

  return (
    <div className="flex min-h-[400px] flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          {activeTab === "ordinary" && (
            <AutoComplete
              style={{ width: 260 }}
              value={relationInput ?? relation ?? ""}
              allowClear
              onClear={() => applyRelation("")}
              options={options}
              filterOption={(input, option) =>
                (option?.value ?? "")
                  .toLowerCase()
                  .includes(input.toLowerCase())
              }
              onChange={setRelationInput}
              onSelect={applyRelation}
            >
              <Input.Search
                aria-label={t("aidpKnowledge.graphTripleRelation")}
                placeholder={t("aidpKnowledge.graphRelationQuery")}
                onSearch={applyRelation}
                loading={stats.isLoading}
              />
            </AutoComplete>
          )}
          {activeTab === "mappings" && (
            <Space.Compact>
              <Select
                value={lookupBy}
                style={{ width: 140 }}
                onChange={(value) => {
                  setLookupBy(value);
                  setLookup("");
                  setLookupText("");
                  resetFilter();
                }}
                options={[
                  {
                    value: "term",
                    label: t("aidpKnowledge.graphMappingStandard"),
                  },
                  {
                    value: "entity",
                    label: t("aidpKnowledge.graphMappingEntity"),
                  },
                ]}
              />
              <Input.Search
                allowClear
                style={{ width: 220 }}
                value={lookupText}
                placeholder={t("aidpKnowledge.graphAliasLookup")}
                onChange={(event) => setLookupText(event.target.value)}
                onSearch={(value) => {
                  setLookup(value.trim());
                  resetFilter();
                }}
              />
            </Space.Compact>
          )}
          <Input
            allowClear
            prefix={<span className="text-gray-400">⌕</span>}
            value={keyword}
            onChange={(event) => {
              setKeyword(event.target.value);
              setSelectedKeys([]);
            }}
            placeholder={t("aidpKnowledge.graphTripleSearchPlaceholder")}
            style={{ width: 220 }}
          />
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="small"
            hidden={activeTab === "ordinary"}
            disabled={!canEdit || writePending || selectedKeys.length === 0}
            loading={bulkSubmitting}
            onClick={() => void handleBulkDelete()}
          >
            {t("aidpKnowledge.graphBulkDelete")}
          </Button>
          <Button
            size="small"
            icon={<UploadOutlined />}
            disabled={!canEdit || writePending}
            onClick={() => {
              setImportParsed(null);
              setImportFileName("");
              setImportOpen(true);
            }}
          >
            {t("aidpKnowledge.graphUploadJson")}
          </Button>
          {activeTab === "mappings" && (
            <Button
              size="small"
              icon={<PlusOutlined />}
              disabled={!canEdit || writePending}
              onClick={() => {
                setAddType("alias");
                form.resetFields();
                setAddOpen(true);
              }}
            >
              {t("aidpKnowledge.graphManualAdd")}
            </Button>
          )}
          <Tooltip title={t("aidpKnowledge.graphImportToGraphPending")}>
            <Button size="small" disabled>
              {t("aidpKnowledge.graphImportToGraph")}
            </Button>
          </Tooltip>
          <Tooltip title={t("aidpKnowledge.refresh")}>
            <Button
              aria-label={t("aidpKnowledge.refresh")}
              size="small"
              icon={<ReloadOutlined spin={triplesQuery.isFetching} />}
              onClick={() => {
                setSelectedKeys([]);
                void refresh();
              }}
            />
          </Tooltip>
        </div>
      </div>

      {activeTab === "ordinary" && (
        <Alert
          showIcon
          type={stats.isError ? "warning" : "info"}
          title={
            relation
              ? t("aidpKnowledge.graphRelationScope", { relation })
              : t(
                  stats.isError
                    ? "aidpKnowledge.graphRelationStatsError"
                    : "aidpKnowledge.graphRelationTopScope"
                )
          }
        />
      )}
      {aliasEdges && (
        <Alert
          showIcon
          type="info"
          title={t("aidpKnowledge.graphMappingEdgeScope")}
        />
      )}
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
        onChange={(key) => {
          setInternalTab(key as TripleTab);
          resetFilter();
        }}
        tabBarStyle={activeType ? { display: "none" } : undefined}
        items={[
          {
            key: "terminology",
            label: t("aidpKnowledge.graphTripleTabTerminology", {
              count: terminologyRows.length,
            }),
            children: (
              <>
                <Table<AidpGraphTerminologyRecord>
                  rowKey={terminologyKey}
                  columns={terminologyColumns}
                  dataSource={filteredTerminologyRows}
                  loading={triplesQuery.isFetching}
                  rowSelection={{
                    selectedRowKeys: selectedKeys,
                    onChange: setSelectedKeys,
                  }}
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
                  rowKey={(_record, index) => `ordinary-${index ?? 0}`}
                  columns={ordinaryColumns}
                  dataSource={filteredOrdinaryRows}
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
                  rowKey={mappingKey}
                  columns={mappingColumns}
                  dataSource={filteredMappingRows}
                  loading={triplesQuery.isFetching}
                  rowSelection={{
                    getCheckboxProps: (record) => ({
                      disabled:
                        !canEdit ||
                        record.direction_known === false ||
                        !record.entity ||
                        !record.standard,
                    }),
                    selectedRowKeys: selectedKeys,
                    onChange: setSelectedKeys,
                  }}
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
              </>
            ),
          },
        ]}
      />

      <div className="flex flex-wrap items-center justify-end gap-3">
        {total != null && (
          <span>
            {t(
              aliasEdges
                ? "aidpKnowledge.graphEdgeTotal"
                : "aidpKnowledge.graphTripleTotal",
              { total }
            )}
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

      <Modal
        open={!!editing}
        title={t("aidpKnowledge.graphEditMapping")}
        onCancel={() => setEditing(null)}
        onOk={() => void saveMapping()}
        okText={t("aidpKnowledge.graphConfirm")}
        cancelText={t("common.cancel")}
        confirmLoading={aliasMutation.isPending}
        okButtonProps={{
          disabled:
            !canEdit ||
            !newStandard.trim() ||
            newStandard.trim() === editing?.standard ||
            newStandard.trim() === editing?.entity,
        }}
      >
        <p className="mb-3 break-words">
          {editing?.entity} → {editing?.standard}
        </p>
        <Input
          maxLength={200}
          value={newStandard}
          placeholder={t("aidpKnowledge.graphNewStandard")}
          onChange={(event) => setNewStandard(event.target.value)}
        />
        <p className="mt-2 text-xs text-gray-500">
          {t("aidpKnowledge.graphAliasStandardHint")}
        </p>
      </Modal>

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
                    {importParsed.batches
                      .slice(0, 5)
                      .flatMap((batch) =>
                        batch.items
                          .slice(0, 5)
                          .map((item) => ({ type: batch.type, item }))
                      )
                      .slice(0, 5)
                      .map(({ type, item }, index) => {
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
                            key={`${type}-${index}-${source}-${target}`}
                            className="border-t border-gray-100"
                          >
                            <td className="px-2 py-1">
                              {t(edgeKindLabelKey(type))}
                            </td>
                            <td className="max-w-[140px] truncate px-2 py-1">
                              {source}
                            </td>
                            <td className="max-w-[120px] truncate px-2 py-1">
                              {renderRelation(relation)}
                            </td>
                            <td className="max-w-[140px] truncate px-2 py-1">
                              {target}
                            </td>
                          </tr>
                        );
                      })}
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
