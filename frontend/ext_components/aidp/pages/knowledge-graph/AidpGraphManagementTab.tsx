// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useCallback, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useTripleColumns } from "./hooks/useTripleColumns";
import { useGraphRelationNames } from "./hooks/useGraphRelationNames";

import {
  Alert,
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

import {
  useAddAidpGraphTriples,
  useAidpGraphTriples,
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
  canEdit: boolean;
}

type TripleTab = "terminology" | "ordinary" | "mappings";

const DASH = "\u2014";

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

// A logical mapping can have two directed rows. Assign keys before keyword filtering.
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

const edgeKindLabelKey = (kind: string): string => {
  if (kind === "terminology") return "aidpKnowledge.graphKindTerminology";
  if (kind === "alias") return "aidpKnowledge.graphKindAlias";
  if (kind === "fact") return "aidpKnowledge.graphKindFact";
  return "aidpKnowledge.graphKindUnknown";
};

/** Only fetch the active page. Alias lookups use the authoritative mapping endpoint. */
const AidpGraphManagementTab: React.FC<AidpGraphManagementTabProps> = ({
  knowledgeBaseId,
  canEdit,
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
  const [activeTab, setActiveTab] = useState<TripleTab>("terminology");
  const [keyword, setKeyword] = useState("");
  const [selectedKeys, setSelectedKeys] = useState<React.Key[]>([]);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [relationInput, setRelationInput] = useState("");
  const [relation, setRelation] = useState<string>();
  const [lookupBy, setLookupBy] = useState<"entity" | "term">("term");
  const [lookupText, setLookupText] = useState("");
  const [lookup, setLookup] = useState("");
  const resetFilter = () => {
    setPage(1);
    setSelectedKeys([]);
    setKeyword("");
  };
  const applyRelation = (value: string) => {
    const name = value.trim();
    setRelation(name || undefined);
    setRelationInput(name);
    resetFilter();
  };

  const [form] = Form.useForm<TripleFormValues>();
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const triplesQuery = useAidpGraphTriples(knowledgeBaseId, {
    group: activeTab,
    page,
    page_size: pageSize,
    relation: activeTab === "ordinary" ? relation : undefined,
    lookup:
      activeTab === "mappings" && lookup
        ? lookupBy === "term"
          ? { term: lookup }
          : { entity: lookup }
        : undefined,
  });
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
        row.source,
        row.target,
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
    importSubmitting ||
    addSubmitting;

  const handleDeleteTerminology = useCallback(
    async (record: AidpGraphTerminologyRecord, key: string) => {
      if (!canEdit || !deletableTerm(record)) return;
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
              {t("aidpKnowledge.graphTripleDeleteHint")}
            </p>
          </div>
        ),
        okText: t("common.delete"),
        cancelText: t("common.cancel"),
        okButtonProps: { danger: true },
        centered: true,
      });
      if (!confirmed) return;
      setDeletingKey(key);
      try {
        const result = await deleteMutation.mutateAsync([
          {
            source: { term: sourceTerm },
            relation,
            target: { term: targetTerm },
          },
        ]);
        setSelectedKeys([]);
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
    [
      canEdit,
      deleteMutation,
      knowledgeBaseId,
      message,
      modal,
      refresh,
      relations,
      t,
    ]
  );

  const handleRejectMapping = useCallback(
    async (record: AidpGraphMappingRecord, key: string) => {
      if (!canEdit || record.direction_known === false) return;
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
              {t("aidpKnowledge.graphAliasDeleteHint")}
            </p>
          </div>
        ),
        okText: t("common.delete"),
        cancelText: t("common.cancel"),
        okButtonProps: { danger: true },
        centered: true,
      });
      if (!confirmed) return;
      setDeletingKey(key);
      try {
        await aliasMutation.mutateAsync({
          action: "reject",
          items: [{ entity, standard }],
        });
        setSelectedKeys([]);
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
    [canEdit, knowledgeBaseId, message, modal, refresh, aliasMutation, t]
  );

  const handleConfirmMapping = useCallback(
    async (record: AidpGraphMappingRecord) => {
      if (
        !canEdit ||
        record.direction_known === false ||
        record.is_confirmed !== false
      )
        return;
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
    [canEdit, aliasMutation, message, refresh, t]
  );

  const saveMapping = async () => {
    if (
      !canEdit ||
      editing?.direction_known === false ||
      !editing?.entity ||
      !editing.standard ||
      !newStandard.trim()
    )
      return;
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

  const {
    terminology,
    ordinary: ordinaryColumns,
    mappings,
    renderRelation,
  } = useTripleColumns(terminologyRows, ordinaryRows, mappingRows, aliasEdges);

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
          record.target,
          ...(record.chunk_ids ?? [])
        )
      ),
    [matchesKeyword, ordinaryRows, relations]
  );
  const filteredMappingRows = useMemo(
    () =>
      mappingRows.filter((record) =>
        matchesKeyword(
          record.entity,
          record.source,
          record.target,
          record.standard_code,
          relations.full(record.relation || ALIAS_RELATION),
          record.standard,
          record.confirm_source,
          record.confrim_source
        )
      ),
    [mappingRows, matchesKeyword, relations]
  );

  const terminologyColumns: ColumnsType<AidpGraphTerminologyRecord> = [
    ...terminology,
    {
      title: t("aidpKnowledge.detailOperation"),
      key: "actions",
      width: 128,
      fixed: "right",
      render: (_, row, index) => {
        if (!deletableTerm(row)) {
          return row.relation === ALIAS_RELATION ? (
            <Button
              type="link"
              size="small"
              className="px-0"
              onClick={() => {
                const alias =
                  row.standard_side === "source"
                    ? row.target.term
                    : row.standard_side === "target"
                      ? row.source.term
                      : "";
                setLookupBy("entity");
                setLookup(alias);
                setLookupText(alias);
                setActiveTab("mappings");
                resetFilter();
              }}
            >
              {t("aidpKnowledge.graphViewMappings")}
            </Button>
          ) : (
            t("aidpKnowledge.graphReadonlyTag")
          );
        }
        const key = filteredTerminologyRows[index].key;
        return (
          <Button
            type="link"
            size="small"
            danger
            className="px-0"
            icon={<DeleteOutlined />}
            loading={deletingKey === key}
            disabled={!canEdit || writePending}
            onClick={() => void handleDeleteTerminology(row, key)}
          >
            {t("common.delete")}
          </Button>
        );
      },
    },
  ];

  const mappingColumns: ColumnsType<AidpGraphMappingRecord> = [
    ...mappings,
    {
      title: t("aidpKnowledge.detailOperation"),
      key: "actions",
      width: 175,
      fixed: "right",
      render: (_, row, index) => {
        if (!actionableMapping(row)) return t("aidpKnowledge.graphReadonlyTag");
        const key = filteredMappingRows[index].key;
        const disabled = !canEdit || writePending;
        return (
          <div className="flex items-center gap-2">
            {row.is_confirmed === false && (
              <Button
                type="link"
                size="small"
                className="px-0"
                disabled={disabled}
                onClick={() => void handleConfirmMapping(row)}
              >
                {t("aidpKnowledge.graphConfirm")}
              </Button>
            )}
            <Button
              type="link"
              size="small"
              className="px-0"
              disabled={disabled}
              onClick={() => {
                setNewStandard("");
                setEditing(row);
              }}
            >
              {t(
                row.is_confirmed === true
                  ? "aidpKnowledge.graphUpdate"
                  : "aidpKnowledge.graphModify"
              )}
            </Button>
            <Button
              type="link"
              size="small"
              className="px-0"
              danger
              icon={<DeleteOutlined />}
              disabled={disabled}
              loading={deletingKey === key}
              onClick={() => void handleRejectMapping(row, key)}
            >
              {t("common.delete")}
            </Button>
          </div>
        );
      },
    },
  ];

  const handleAddSubmit = useCallback(async () => {
    if (!canEdit) return;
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
  }, [
    canEdit,
    addMutation,
    addType,
    form,
    knowledgeBaseId,
    message,
    refresh,
    t,
  ]);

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
    if (!canEdit || !importParsed || importParsed.errors.length > 0) return;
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
  }, [
    canEdit,
    addMutation,
    importParsed,
    knowledgeBaseId,
    message,
    refresh,
    t,
  ]);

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

  const handleBulkDelete = async () => {
    if (!canEdit || writePending || selectedKeys.length === 0) return;
    const selected = new Set(selectedKeys);
    const terms = new Map<string, AidpGraphTerminologyTriple>();
    const aliases = new Map<string, { entity: string; standard: string }>();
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
        const item = { entity: row.entity, standard: row.standard };
        aliases.set(JSON.stringify(item), item);
      }
    }
    const count = terms.size + aliases.size;
    if (!count) return;
    const confirmed = await modal.confirm({
      title: t("aidpKnowledge.graphBulkDelete"),
      content: aliases.size
        ? t("aidpKnowledge.graphBulkAliasConfirm", {
            count,
            rows: selectedKeys.length,
          })
        : t("aidpKnowledge.graphBulkDeleteConfirm", { count }),
      okText: t("common.delete"),
      cancelText: t("common.cancel"),
      okButtonProps: { danger: true },
      centered: true,
    });
    if (!confirmed) return;
    setBulkSubmitting(true);
    try {
      if (terms.size) {
        const result = await deleteMutation.mutateAsync([...terms.values()]);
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
      } else {
        await aliasMutation.mutateAsync({
          action: "reject",
          items: [...aliases.values()],
        });
        message.success(t("aidpKnowledge.graphDeleteAliasSuccess"));
      }
      setSelectedKeys([]);
      await refresh();
    } catch (error) {
      message.error(
        getAidpErrorMessage(
          error,
          t,
          t("aidpKnowledge.graphDeleteTripleFailed")
        )
      );
    } finally {
      setBulkSubmitting(false);
    }
  };

  return (
    <div className="flex min-h-[400px] flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          {activeTab === "ordinary" && (
            <Input.Search
              aria-label={t("aidpKnowledge.graphTripleRelation")}
              placeholder={t("aidpKnowledge.graphRelationQuery")}
              style={{ width: 260 }}
              value={relationInput}
              allowClear
              onChange={(event) => setRelationInput(event.target.value)}
              onSearch={applyRelation}
            />
          )}
          {activeTab === "mappings" && (
            <Space.Compact>
              <Select
                value={lookupBy}
                style={{ width: 175 }}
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
          {activeTab !== "ordinary" && (
            <Button
              size="small"
              icon={<PlusOutlined />}
              disabled={!canEdit || writePending}
              onClick={() => {
                setAddType(
                  activeTab === "terminology" ? "terminology" : "alias"
                );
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

      {activeTab === "ordinary" && relation && (
        <Alert
          showIcon
          type="info"
          title={t("aidpKnowledge.graphRelationScope", { relation })}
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
          setActiveTab(key as TripleTab);
          resetFilter();
        }}
        items={[
          {
            key: "terminology",
            label: t("aidpKnowledge.graphSubTabTerminology"),
            children: (
              <>
                <Table<AidpGraphTerminologyRecord>
                  rowKey="key"
                  columns={terminologyColumns}
                  dataSource={filteredTerminologyRows}
                  loading={triplesQuery.isFetching}
                  rowSelection={{
                    getCheckboxProps: (record) => ({
                      disabled:
                        !canEdit || writePending || !deletableTerm(record),
                    }),
                    selectedRowKeys: selectedKeys,
                    onChange: setSelectedKeys,
                  }}
                  pagination={false}
                  size="middle"
                  scroll={{ x: 750 }}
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
            label: t("aidpKnowledge.graphSubTabOrdinary"),
            children: (
              <>
                <Table<AidpGraphOrdinaryTripleRecord>
                  rowKey="key"
                  columns={ordinaryColumns}
                  dataSource={filteredOrdinaryRows}
                  loading={triplesQuery.isFetching}
                  pagination={false}
                  size="middle"
                  scroll={{ x: 800 }}
                  locale={{
                    emptyText: loadError ? null : (
                      <Empty
                        description={t("aidpKnowledge.graphOrdinaryPageEmpty")}
                      />
                    ),
                  }}
                />
              </>
            ),
          },
          {
            key: "mappings",
            label: t("aidpKnowledge.graphSubTabMappings"),
            children: (
              <>
                <Table<AidpGraphMappingRecord>
                  rowKey="key"
                  columns={mappingColumns}
                  dataSource={filteredMappingRows}
                  loading={triplesQuery.isFetching}
                  rowSelection={{
                    getCheckboxProps: (record) => ({
                      disabled:
                        !canEdit || writePending || !actionableMapping(record),
                    }),
                    selectedRowKeys: selectedKeys,
                    onChange: setSelectedKeys,
                  }}
                  pagination={false}
                  size="middle"
                  scroll={{ x: 820 }}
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
              activeTab !== "mappings" || aliasEdges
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
