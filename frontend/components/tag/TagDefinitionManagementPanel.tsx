// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  Alert,
  App,
  Button,
  Empty,
  Form,
  Input,
  Modal,
  Popconfirm,
  Progress,
  Select,
  Space,
  Spin,
  Switch,
  Table,
  Tag,
  Typography,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import {
  ChevronRight,
  Hash,
  Pencil,
  Pin,
  Plus,
  Search,
  SquareCheck,
  Trash2,
} from "lucide-react";
import { useTranslation } from "react-i18next";

import { useTagDefinitions } from "@/hooks/useTagManagement";
import {
  getTagSearchMatches,
  getTagDefinitionDisplayName,
  getTagValueDisplayName,
} from "@/lib/systemTagLabels";
import HighlightedText from "@/components/common/HighlightedText";
import { ApiError } from "@/services/api";
import { tagManagementApi } from "@/services/tagManagementService";
import type {
  TagConflict,
  TagDefinition,
  TagSelectionMode,
  TagValue,
} from "@/types/tagManagement";

import styles from "./TagDefinitionManagementPanel.module.css";

const TAG_DEFINITION_CONFLICT_MESSAGE =
  "Cannot delete a tag definition with values or active assignments";
const TAG_VALUE_CONFLICT_MESSAGE = "Cannot delete a tag value that is in use";

/**
 * Tag conflict responses wrap the business message as
 * {message: {message, details}}, while missing ids surface a plain
 * {message: string} body. Map the known backend texts to localized copy and
 * fall back to the raw error text for anything the panel cannot translate.
 */
function resolveTagDeleteFailureText(
  error: unknown,
  t: (key: string, options?: Record<string, unknown>) => string
): string {
  if (!(error instanceof ApiError)) {
    return error instanceof Error ? error.message : String(error);
  }
  const wrapped = error.payload?.message as TagConflict | string | undefined;
  let backendMessage: string | null = null;
  let details: Record<string, unknown> = {};
  if (typeof wrapped === "string") {
    backendMessage = wrapped;
  } else if (typeof wrapped === "object" && wrapped !== null) {
    backendMessage =
      typeof wrapped.message === "string" ? wrapped.message : null;
    if (typeof wrapped.details === "object" && wrapped.details !== null) {
      details = wrapped.details as Record<string, unknown>;
    }
  }
  switch (backendMessage) {
    case TAG_DEFINITION_CONFLICT_MESSAGE: {
      // The backend raises this 409 when the definition still has values OR
      // still has active assignments; the assignments copy only reads right
      // when a usage count is present.
      const usageCount = Number(details.active_usage_count ?? 0);
      if (usageCount > 0) {
        return t("tagManagement.message.definitionInUse", {
          count: usageCount,
        });
      }
      return t("tagManagement.message.definitionHasValues");
    }
    case TAG_VALUE_CONFLICT_MESSAGE:
      return t("tagManagement.message.valueInUse");
    case "Tag definition not found":
      return t("tagManagement.message.definitionNotFound");
    case "Tag value not found":
      return t("tagManagement.message.valueNotFound");
    default:
      return error.message;
  }
}

interface TagDefinitionManagementPanelProps {
  bucketId: number;
  canManage: boolean;
  canCreate?: boolean;
  canDelete?: boolean;
  /**
   * Pins the table's scroll body to the height `scroll.y` already asks for.
   * The body is otherwise only as tall as the rows it currently holds, so a
   * host that sizes itself to the panel, such as a dialog, would resize on
   * every keystroke that filters rows out.
   */
  stableTableHeight?: boolean;
  documentTags?: boolean;
}

interface DefinitionFormValues {
  definition_name: string;
  selection_mode: TagSelectionMode;
  initial_values?: string[];
}

interface ValueFormValues {
  display_value: string;
}

export default function TagDefinitionManagementPanel({
  bucketId,
  canManage,
  canCreate = canManage,
  canDelete = canManage,
  stableTableHeight = false,
  documentTags = false,
}: TagDefinitionManagementPanelProps) {
  const { t } = useTranslation("common");
  const { message } = App.useApp();
  const {
    data: definitions,
    loading,
    error,
    refresh,
  } = useTagDefinitions(bucketId);
  const [definitionModalOpen, setDefinitionModalOpen] = useState(false);
  const [editingDefinition, setEditingDefinition] =
    useState<TagDefinition | null>(null);
  const [valueModal, setValueModal] = useState<{
    open: boolean;
    definition: TagDefinition | null;
    editingValue: TagValue | null;
  }>({ open: false, definition: null, editingValue: null });
  const [definitionPage, setDefinitionPage] = useState(1);
  const [definitionSearch, setDefinitionSearch] = useState("");
  const [expandedRowKeys, setExpandedRowKeys] = useState<number[]>([]);
  const [hasValues, setHasValues] = useState(true);
  const [definitionForm] = Form.useForm<DefinitionFormValues>();
  const [valueForm] = Form.useForm<ValueFormValues>();
  // Rows the current search opened on the user's behalf, tracked apart from the
  // user's own expansions so a new keyword retracts only its own.
  const autoExpandedKeysRef = useRef<number[]>([]);

  const handleCreateDefinition = useCallback(async () => {
    const values = await definitionForm.validateFields();
    const initialValues = (values.initial_values ?? [])
      .map((item) => item.trim())
      .filter(Boolean);
    try {
      await tagManagementApi.createDefinition(bucketId, {
        definition_name: values.definition_name,
        selection_mode: hasValues ? values.selection_mode : "no_value",
        initial_values: initialValues,
      });
      message.success(t("tagManagement.message.definitionSaved"));
      setDefinitionModalOpen(false);
      definitionForm.resetFields();
      void refresh();
    } catch (error) {
      message.error(error instanceof Error ? error.message : String(error));
    }
  }, [bucketId, definitionForm, hasValues, message, refresh, t]);

  const handleUpdateDefinition = useCallback(async () => {
    if (!editingDefinition) return;
    const values = await definitionForm.validateFields();
    try {
      await tagManagementApi.updateDefinition(
        bucketId,
        editingDefinition.definition_id,
        {
          definition_name: values.definition_name,
          selection_mode: values.selection_mode,
        }
      );
      message.success(t("tagManagement.message.definitionSaved"));
      setDefinitionModalOpen(false);
      setEditingDefinition(null);
      definitionForm.resetFields();
      void refresh();
    } catch (error) {
      message.error(error instanceof Error ? error.message : String(error));
    }
  }, [bucketId, definitionForm, editingDefinition, message, refresh, t]);

  const openCreateDefinition = useCallback(() => {
    setEditingDefinition(null);
    definitionForm.resetFields();
    setHasValues(true);
    definitionForm.setFieldValue("selection_mode", "multi_select");
    setDefinitionModalOpen(true);
  }, [definitionForm]);

  const openEditDefinition = useCallback(
    (definition: TagDefinition) => {
      setEditingDefinition(definition);
      definitionForm.setFieldsValue({
        definition_name: definition.definition_name,
        selection_mode: definition.selection_mode,
      });
      setHasValues(definition.selection_mode !== "no_value");
      setDefinitionModalOpen(true);
    },
    [definitionForm]
  );
  const toggleDefinitionStatus = useCallback(
    async (definition: TagDefinition) => {
      try {
        await tagManagementApi.updateDefinitionStatus(
          bucketId,
          definition.definition_id,
          {
            status: definition.status === "active" ? "disabled" : "active",
          }
        );
        void refresh();
      } catch (error) {
        message.error(error instanceof Error ? error.message : String(error));
      }
    },
    [bucketId, message, refresh]
  );

  const moveDefinitionToTop = useCallback(
    async (definition: TagDefinition) => {
      try {
        await tagManagementApi.moveDefinitionToTop(
          bucketId,
          definition.definition_id
        );
        setDefinitionPage(1);
        void refresh();
      } catch (error) {
        message.error(error instanceof Error ? error.message : String(error));
      }
    },
    [bucketId, message, refresh]
  );

  const deleteDefinition = useCallback(
    async (definition: TagDefinition) => {
      try {
        // The backend refuses to delete a definition that still holds values
        // (even unused ones), so check usage first: a referenced definition is
        // reported and kept, while an unreferenced one has its values removed
        // before the definition itself is deleted.
        const usage = await tagManagementApi.getDefinitionUsage(
          bucketId,
          definition.definition_id
        );
        if (usage.active_usage_count > 0) {
          message.warning(
            t("tagManagement.message.definitionInUse", {
              count: usage.active_usage_count,
            })
          );
          return;
        }
        for (const value of definition.values ?? []) {
          await tagManagementApi.deleteValue(
            bucketId,
            definition.definition_id,
            value.value_id
          );
        }
        await tagManagementApi.deleteDefinition(
          bucketId,
          definition.definition_id
        );
        message.success(t("tagManagement.message.definitionDeleted"));
        void refresh();
      } catch (error) {
        message.error(resolveTagDeleteFailureText(error, t));
      }
    },
    [bucketId, message, refresh, t]
  );

  const handleSaveValue = useCallback(async () => {
    const definition = valueModal.definition;
    if (!definition) return;
    const values = await valueForm.validateFields();
    try {
      if (valueModal.editingValue) {
        await tagManagementApi.updateValue(
          bucketId,
          definition.definition_id,
          valueModal.editingValue.value_id,
          { display_value: values.display_value }
        );
      } else {
        await tagManagementApi.createValue(bucketId, definition.definition_id, {
          display_value: values.display_value,
        });
      }
      message.success(t("tagManagement.message.valueSaved"));
      setValueModal({ open: false, definition: null, editingValue: null });
      valueForm.resetFields();
      void refresh();
    } catch (error) {
      message.error(error instanceof Error ? error.message : String(error));
    }
  }, [bucketId, message, refresh, t, valueForm, valueModal]);

  const toggleValueStatus = useCallback(
    async (definition: TagDefinition, tagValue: TagValue) => {
      try {
        await tagManagementApi.updateValueStatus(
          bucketId,
          definition.definition_id,
          tagValue.value_id,
          { status: tagValue.status === "active" ? "disabled" : "active" }
        );
        void refresh();
      } catch (error) {
        message.error(error instanceof Error ? error.message : String(error));
      }
    },
    [bucketId, message, refresh]
  );

  const deleteValue = useCallback(
    async (definition: TagDefinition, tagValue: TagValue) => {
      try {
        await tagManagementApi.deleteValue(
          bucketId,
          definition.definition_id,
          tagValue.value_id
        );
        message.success(t("tagManagement.message.valueDeleted"));
        void refresh();
      } catch (error) {
        message.error(resolveTagDeleteFailureText(error, t));
      }
    },
    [bucketId, message, refresh, t]
  );
  const valueColumns = useCallback(
    (definition: TagDefinition): ColumnsType<TagValue> => [
      {
        title: t("tagManagement.column.displayValue"),
        dataIndex: "display_value",
        key: "display_value",
        render: (_, tagValue) => (
          <HighlightedText
            text={getTagValueDisplayName(
              definition.definition_key,
              tagValue.display_value,
              t
            )}
            keyword={definitionSearch}
          />
        ),
      },
      {
        title: t("tagManagement.column.status"),
        dataIndex: "status",
        key: "status",
        width: 100,
        render: (status: string) => (
          <Tag color={status === "active" ? "green" : "default"}>{status}</Tag>
        ),
      },
      {
        title: t("tagManagement.column.actions"),
        key: "actions",
        width: 240,
        render: (_, tagValue) => (
          <Space size="small">
            <Button
              size="small"
              disabled={!canManage}
              onClick={() => {
                valueForm.setFieldsValue({
                  display_value: tagValue.display_value,
                });
                setValueModal({
                  open: true,
                  definition,
                  editingValue: tagValue,
                });
              }}
            >
              {t("tagManagement.action.edit")}
            </Button>
            <Button
              size="small"
              disabled={!canManage}
              onClick={() => toggleValueStatus(definition, tagValue)}
            >
              {tagValue.status === "active"
                ? t("tagManagement.action.disable")
                : t("tagManagement.action.enable")}
            </Button>
            <Popconfirm
              title={t("tagManagement.confirm.deleteValue")}
              okText={t("tagManagement.action.confirm")}
              cancelText={t("common.cancel")}
              onConfirm={() => deleteValue(definition, tagValue)}
            >
              <Button size="small" danger disabled={!canDelete}>
                {t("tagManagement.action.delete")}
              </Button>
            </Popconfirm>
          </Space>
        ),
      },
    ],
    [canManage, canDelete, definitionSearch, deleteValue, t, toggleValueStatus, valueForm]
  );

  const columns: ColumnsType<TagDefinition> = [
    {
      title: t("tagManagement.column.name"),
      dataIndex: "definition_name",
      key: "definition_name",
      width: 280,
      render: (_, definition) => (
        <HighlightedText
          text={getTagDefinitionDisplayName(
            definition.definition_key,
            definition.definition_name,
            t
          )}
          keyword={definitionSearch}
        />
      ),
    },
    {
      title: t("tagManagement.column.mode"),
      dataIndex: "selection_mode",
      key: "selection_mode",
      width: 140,
      render: (mode: TagSelectionMode) => (
        <Tag>
          {mode === "no_value"
            ? t("tagManagement.form.noValue")
            : mode === "single_select"
              ? t("tagManagement.form.singleSelect")
              : t("tagManagement.form.multiSelect")}
        </Tag>
      ),
    },
    {
      title: t("tagManagement.column.status"),
      dataIndex: "status",
      key: "status",
      width: 100,
      render: (status: string) => (
        <Tag color={status === "active" ? "green" : "default"}>{status}</Tag>
      ),
    },
    {
      title: t("tagManagement.column.valueCapacity"),
      key: "capacity",
      width: 180,
      render: (_, definition) => (
        <Progress
          percent={
            definition.selection_mode === "no_value"
              ? 0
              : Math.min(
                  100,
                  Math.round(
                    (definition.active_value_count /
                      definition.value_capacity) *
                      100
                  )
                )
          }
          size="small"
          format={() =>
            definition.selection_mode === "no_value"
              ? "—"
              : `${definition.active_value_count}/${definition.value_capacity}`
          }
        />
      ),
    },
    {
      title: t("tagManagement.column.actions"),
      key: "actions",
      render: (_, definition) => (
        <Space size="small">
          <Button
            size="small"
            disabled={!canManage}
            onClick={() => openEditDefinition(definition)}
          >
            {t("tagManagement.action.edit")}
          </Button>
          <Button
            size="small"
            disabled={!canManage}
            onClick={() => toggleDefinitionStatus(definition)}
          >
            {definition.status === "active"
              ? t("tagManagement.action.disable")
              : t("tagManagement.action.enable")}
          </Button>
          <Button
            size="small"
            disabled={
              !canManage ||
              definitions?.[0]?.definition_id === definition.definition_id
            }
            onClick={() => moveDefinitionToTop(definition)}
          >
            {t("tagManagement.action.moveToTop")}
          </Button>
          <Popconfirm
            title={
              definition.active_value_count > 0
                ? t("tagManagement.confirm.deleteDefinitionWithValues", {
                    count: definition.active_value_count,
                  })
                : t("tagManagement.confirm.deleteDefinition")
            }
            okText={t("tagManagement.action.confirm")}
            cancelText={t("common.cancel")}
            onConfirm={() => deleteDefinition(definition)}
          >
            <Button size="small" danger disabled={!canDelete}>
              {t("tagManagement.action.delete")}
            </Button>
          </Popconfirm>
        </Space>
      ),
    },
  ];

  // The table renders localized names and expands into per-value rows, so the
  // search has to run over the same localized texts plus each value. Matching on
  // the raw definition_name/definition_key fields alone hides rows the user can
  // see, for example the translated "关键词" name or a value such as "Cache".
  const hasDefinitionSearch = definitionSearch.trim().length > 0;
  const definitionSearchMatches = useMemo(
    () => getTagSearchMatches(definitions ?? [], definitionSearch, t),
    [definitions, definitionSearch, t]
  );

  const filteredDefinitions = useMemo(() => {
    const allDefinitions = definitions ?? [];
    if (!definitionSearchMatches) return allDefinitions;
    return allDefinitions.filter((definition) =>
      definitionSearchMatches.has(definition.definition_id)
    );
  }, [definitions, definitionSearchMatches]);

  // A row that matched through its own name or key highlights in place, because
  // the matched text is already on screen. A row that matched only through one
  // of its values has nothing to point at, so the search opens the row and the
  // inner table lists just the values that matched.
  const autoExpandedKeys = useMemo(() => {
    if (!definitionSearchMatches) return [];
    return Array.from(definitionSearchMatches.entries())
      .filter(
        ([, match]) =>
          !match.definitionMatched && match.matchedValueIds.length > 0
      )
      .map(([definitionId]) => definitionId);
  }, [definitionSearchMatches]);

  useEffect(() => {
    const previouslyAutoExpanded = autoExpandedKeysRef.current;
    autoExpandedKeysRef.current = autoExpandedKeys;
    // Only act on a change of the auto-expanded set. Re-running with the same
    // set must not reopen a row the user collapsed by hand.
    const added = autoExpandedKeys.filter(
      (key) => !previouslyAutoExpanded.includes(key)
    );
    const retracted = previouslyAutoExpanded.filter(
      (key) => !autoExpandedKeys.includes(key)
    );
    if (added.length === 0 && retracted.length === 0) return;

    setExpandedRowKeys((previous) => {
      const next = previous.filter((key) => !retracted.includes(key));
      added.forEach((key) => {
        if (!next.includes(key)) next.push(key);
      });
      return next;
    });
  }, [autoExpandedKeys]);

  const handleExpandToggle = useCallback(
    (expanded: boolean, definition: TagDefinition) => {
      setExpandedRowKeys((previous) =>
        expanded
          ? previous.includes(definition.definition_id)
            ? previous
            : [...previous, definition.definition_id]
          : previous.filter((key) => key !== definition.definition_id)
      );
    },
    []
  );

  const openValueEditor = (
    definition: TagDefinition,
    value: TagValue | null
  ) => {
    if (value) valueForm.setFieldsValue({ display_value: value.display_value });
    else valueForm.resetFields();
    setValueModal({ open: true, definition, editingValue: value });
  };

  const changeSearch = (value: string) => {
    setDefinitionSearch(value);
    setDefinitionPage(1);
  };

  const emptyText = t(
    hasDefinitionSearch
      ? "tagManagement.empty.noMatchingDefinitions"
      : "tagManagement.empty.noDefinitions"
  );
  const switchClassName = "[&.ant-switch-checked]:!bg-[var(--color-success)]";

  return (
    <div className="min-w-0">
      {error && (
        <Alert
          type="error"
          showIcon
          title={error}
          className="mb-3"
          action={
            <Button onClick={() => void refresh()}>{t("common.retry")}</Button>
          }
        />
      )}
      {documentTags ? (
        <>
          <div className="space-y-2 border-b border-[var(--color-border-separator)] px-5 py-3">
            <div className="flex items-center gap-2">
              <Input
                allowClear
                aria-label={t("tagManagement.documentDrawer.search")}
                placeholder={t("tagManagement.documentDrawer.search")}
                prefix={<Search size={15} aria-hidden />}
                value={definitionSearch}
                onChange={(event) => changeSearch(event.target.value)}
              />
              {canCreate && (
                <Button
                  type="primary"
                  icon={<Plus size={16} aria-hidden />}
                  onClick={openCreateDefinition}
                >
                  {t("tagManagement.documentDrawer.addDimension")}
                </Button>
              )}
            </div>
            <p className="text-right text-xs text-[var(--color-text-secondary)]">
              {t("tagManagement.documentDrawer.capacity", {
                dimensions: definitions?.length ?? 0,
                values:
                  definitions?.reduce(
                    (total, definition) =>
                      total + (definition.values?.length ?? 0),
                    0
                  ) ?? 0,
              })}
            </p>
          </div>
          <Spin spinning={loading}>
            <div className="space-y-3 p-5">
              {filteredDefinitions.length === 0 && !loading && (
                <Empty
                  image={Empty.PRESENTED_IMAGE_SIMPLE}
                  description={emptyText}
                />
              )}
              {filteredDefinitions.map((definition) => {
                const name = getTagDefinitionDisplayName(
                  definition.definition_key,
                  definition.definition_name,
                  t
                );
                const noValue = definition.selection_mode === "no_value";
                const active = definition.status === "active";
                const expanded = expandedRowKeys.includes(
                  definition.definition_id
                );
                const match = definitionSearchMatches?.get(
                  definition.definition_id
                );
                const values = (definition.values ?? []).filter(
                  ({ value_id }) =>
                    !match ||
                    match.definitionMatched ||
                    match.matchedValueIds.includes(value_id)
                );
                return (
                  <section
                    key={definition.definition_id}
                    aria-label={name}
                    className="overflow-hidden rounded-lg border border-[var(--color-border-separator)]"
                  >
                    <div className="space-y-2 px-3 py-2.5">
                      <div className="flex items-center justify-between gap-2">
                        {noValue ? (
                          <div className="flex min-w-0 items-center gap-2">
                            <SquareCheck
                              size={14}
                              className="shrink-0 text-[var(--color-warning-bold)]"
                              aria-hidden
                            />
                            <HighlightedText
                              text={name}
                              keyword={definitionSearch}
                            />
                          </div>
                        ) : (
                          <button
                            type="button"
                            aria-expanded={expanded}
                            className="flex min-w-0 items-center gap-2 text-left"
                            onClick={() =>
                              handleExpandToggle(!expanded, definition)
                            }
                          >
                            <ChevronRight
                              size={14}
                              className={`shrink-0 text-[var(--color-icon-secondary)] ${expanded ? "rotate-90" : ""}`}
                              aria-hidden
                            />
                            <HighlightedText
                              text={name}
                              keyword={definitionSearch}
                            />
                          </button>
                        )}
                        <div className="flex shrink-0 items-center gap-1">
                          <Switch
                            size="small"
                            className={switchClassName}
                            checked={active}
                            disabled={!canManage}
                            aria-label={name}
                            onChange={() =>
                              void toggleDefinitionStatus(definition)
                            }
                          />
                          <span className="ml-1 text-xs text-[var(--color-text-secondary)]">
                            {t(active ? "common.enabled" : "common.disabled")}
                          </span>
                          {(canManage || canDelete) && (
                            <div className="ml-1 flex items-center border-l border-[var(--color-border-separator)] pl-1">
                              <Button
                                type="text"
                                size="small"
                                title={t("tagManagement.action.moveToTop")}
                                aria-label={t("tagManagement.action.moveToTop")}
                                icon={<Pin size={14} aria-hidden />}
                                disabled={
                                  !canManage ||
                                  definitions?.[0]?.definition_id ===
                                  definition.definition_id
                                }
                                onClick={() =>
                                  void moveDefinitionToTop(definition)
                                }
                              />
                              <Button disabled={!canManage}
                                type="text"
                                size="small"
                                title={t("tagManagement.action.edit")}
                                aria-label={t("tagManagement.action.edit")}
                                icon={<Pencil size={14} aria-hidden />}
                                onClick={() => openEditDefinition(definition)}
                              />
                              <Popconfirm
                                title={
                                  definition.active_value_count > 0
                                    ? t(
                                        "tagManagement.confirm.deleteDefinitionWithValues",
                                        { count: definition.active_value_count }
                                      )
                                    : t(
                                        "tagManagement.confirm.deleteDefinition"
                                      )
                                }
                                okText={t("tagManagement.action.confirm")}
                                cancelText={t("common.cancel")}
                                onConfirm={() => deleteDefinition(definition)}
                              >
                                <Button disabled={!canDelete}
                                  type="text"
                                  size="small"
                                  title={t("tagManagement.action.delete")}
                                  aria-label={t("tagManagement.action.delete")}
                                  icon={<Trash2 size={14} aria-hidden />}
                                />
                              </Popconfirm>
                            </div>
                          )}
                        </div>
                      </div>
                      <div className="ml-5 flex flex-wrap items-center gap-2">
                        <Tag
                          color={noValue ? "warning" : "processing"}
                          className="!me-0"
                        >
                          {t(
                            noValue
                              ? "tagManagement.documentDrawer.noValue"
                              : definition.selection_mode === "single_select"
                                ? "tagManagement.form.singleSelect"
                                : "tagManagement.form.multiSelect"
                          )}
                        </Tag>
                        {noValue ? (
                          <span className="text-xs text-[var(--color-text-secondary)]">
                            {t("tagManagement.documentDrawer.noValueHint")}
                          </span>
                        ) : (
                          <div className="ml-auto w-28 text-xs">
                            <Progress
                              size="small"
                              percent={Math.min(
                                100,
                                (100 * definition.active_value_count) /
                                  Math.max(1, definition.value_capacity)
                              )}
                              format={() =>
                                `${definition.active_value_count} / ${definition.value_capacity}`
                              }
                            />
                          </div>
                        )}
                      </div>
                    </div>
                    {!noValue && expanded && (
                      <div className="border-t border-[var(--color-border-separator)] bg-[var(--color-fill)] px-3 py-2">
                        {values.map((value) => {
                          const label = getTagValueDisplayName(
                            definition.definition_key,
                            value.display_value,
                            t
                          );
                          return (
                            <div
                              key={value.value_id}
                              className="flex min-h-9 items-center justify-between gap-2"
                            >
                              <div className="flex min-w-0 items-center gap-2">
                                <Hash
                                  size={14}
                                  className="shrink-0 text-[var(--color-icon-secondary)]"
                                  aria-hidden
                                />
                                <HighlightedText
                                  text={label}
                                  keyword={definitionSearch}
                                />
                              </div>
                              <div className="flex shrink-0 items-center gap-1">
                                <Switch
                                  size="small"
                                  className={switchClassName}
                                  checked={value.status === "active"}
                                  disabled={!canManage}
                                  aria-label={label}
                                  onChange={() =>
                                    void toggleValueStatus(definition, value)
                                  }
                                />
                                {(canManage || canDelete) && (
                                  <>
                                    <Button disabled={!canManage}
                                      type="link"
                                      size="small"
                                      onClick={() =>
                                        openValueEditor(definition, value)
                                      }
                                    >
                                      {t("tagManagement.action.edit")}
                                    </Button>
                                    <Popconfirm
                                      title={t(
                                        "tagManagement.confirm.deleteValue"
                                      )}
                                      okText={t("tagManagement.action.confirm")}
                                      cancelText={t("common.cancel")}
                                      onConfirm={() =>
                                        deleteValue(definition, value)
                                      }
                                    >
                                      <Button disabled={!canDelete} type="link" size="small" danger>
                                        {t("tagManagement.action.delete")}
                                      </Button>
                                    </Popconfirm>
                                  </>
                                )}
                              </div>
                            </div>
                          );
                        })}
                        {canCreate && (
                          <Button
                            type="link"
                            size="small"
                            icon={<Plus size={14} aria-hidden />}
                            onClick={() => openValueEditor(definition, null)}
                          >
                            {t("tagManagement.documentDrawer.addValue")}
                          </Button>
                        )}
                      </div>
                    )}
                  </section>
                );
              })}
            </div>
          </Spin>
        </>
      ) : (
        <>
          <div className="mb-3 flex items-center justify-between">
            <Typography.Text type="secondary">
              {t("tagManagement.libraryCapacity", {
                count: definitions?.length ?? 0,
              })}
            </Typography.Text>
            {canCreate && (
              <Button type="primary" onClick={openCreateDefinition}>
                {t("tagManagement.action.addDefinition")}
              </Button>
            )}
          </div>
          <Input.Search
            allowClear
            className="mb-3 max-w-sm"
            placeholder={t("tagManagement.form.searchTags")}
            value={definitionSearch}
            onChange={(event) => changeSearch(event.target.value)}
          />
          <div
            className={stableTableHeight ? styles.stableTableHeight : undefined}
          >
            <Table
              rowKey="definition_id"
              dataSource={filteredDefinitions}
              columns={(canManage || canDelete) ? columns : columns.filter((column) => column.key !== "actions")}
              loading={loading}
              locale={{
                emptyText,
              }}
              size="small"
              expandable={{
                rowExpandable: (definition) =>
                  definition.selection_mode !== "no_value",
                expandedRowKeys,
                onExpand: handleExpandToggle,
                expandedRowRender: (definition) => {
                  // Only a value-only match narrows the inner rows: a row the user can
                  // already see keeps all of its values when it is opened.
                  const match = definitionSearchMatches?.get(
                    definition.definition_id
                  );
                  const matchedValueIds =
                    match && !match.definitionMatched
                      ? match.matchedValueIds
                      : null;
                  const values = definition.values ?? [];
                  return (
                    <div className="p-2">
                      <div className="mb-2 flex items-center gap-2">
                        {matchedValueIds && (
                          <Typography.Text type="secondary" className="text-xs">
                            {t("tagManagement.hint.matchedValues")}
                          </Typography.Text>
                        )}
                        {canCreate && (
                          <Button
                            className="ml-auto"
                            size="small"
                            onClick={() => {
                              valueForm.resetFields();
                              setValueModal({
                                open: true,
                                definition,
                                editingValue: null,
                              });
                            }}
                          >
                            {t("tagManagement.action.addValue")}
                          </Button>
                        )}
                      </div>
                      <Table
                        rowKey="value_id"
                        dataSource={
                          matchedValueIds
                            ? values.filter((value) =>
                                matchedValueIds.includes(value.value_id)
                              )
                            : values
                        }
                        columns={(canManage || canDelete) ? valueColumns(definition) : valueColumns(definition).filter((column) => column.key !== "actions")}
                        size="small"
                        pagination={false}
                        scroll={{ x: 650 }}
                      />
                    </div>
                  );
                },
              }}
              pagination={{
                current: definitionPage,
                pageSize: 10,
                size: "small",
                onChange: setDefinitionPage,
              }}
              scroll={{ x: 1060, y: 500 }}
            />
          </div>
        </>
      )}

      <Modal
        title={
          editingDefinition
            ? t("tagManagement.title.editDefinition")
            : t("tagManagement.title.addDefinition")
        }
        open={definitionModalOpen}
        onCancel={() => {
          setDefinitionModalOpen(false);
          setEditingDefinition(null);
        }}
        onOk={() =>
          editingDefinition
            ? handleUpdateDefinition()
            : handleCreateDefinition()
        }
        okText={t("tagManagement.action.confirm")}
        cancelText={t("common.cancel")}
        destroyOnHidden
        zIndex={1300}
      >
        <Form form={definitionForm} layout="vertical">
          <Form.Item
            name="definition_name"
            label={t("tagManagement.form.definitionName")}
            rules={[{ required: true }]}
          >
            <Input
              addonAfter={
                !editingDefinition ? (
                  <Space size={4}>
                    <span>{t("tagManagement.form.hasValues")}</span>
                    <Switch checked={hasValues} onChange={setHasValues} />
                  </Space>
                ) : null
              }
            />
          </Form.Item>
          {hasValues && (
            <Form.Item
              name="selection_mode"
              label={t("tagManagement.form.selectionMode")}
              rules={[{ required: true }]}
            >
              <Select
                options={[
                  {
                    label: t("tagManagement.form.multiSelect"),
                    value: "multi_select",
                  },
                  {
                    label: t("tagManagement.form.singleSelect"),
                    value: "single_select",
                  },
                ]}
              />
            </Form.Item>
          )}
          {!editingDefinition && hasValues && (
            <Form.Item
              name="initial_values"
              label={t("tagManagement.form.initialValues")}
              rules={[
                {
                  validator: (_, values?: string[]) =>
                    Array.isArray(values) &&
                    values.some((value) => value.trim())
                      ? Promise.resolve()
                      : Promise.reject(
                          new Error(
                            t("tagManagement.validation.initialValuesRequired")
                          )
                        ),
                },
              ]}
            >
              <Select
                mode="tags"
                placeholder={t("tagManagement.form.initialValuesPlaceholder")}
                tokenSeparators={[]}
                maxCount={1000}
              />
            </Form.Item>
          )}
        </Form>
      </Modal>

      <Modal
        title={
          valueModal.editingValue
            ? t("tagManagement.title.editValue")
            : t("tagManagement.title.addValue")
        }
        open={valueModal.open}
        onCancel={() =>
          setValueModal({ open: false, definition: null, editingValue: null })
        }
        onOk={handleSaveValue}
        okText={t("tagManagement.action.confirm")}
        cancelText={t("common.cancel")}
        destroyOnHidden
        zIndex={1300}
      >
        <Form form={valueForm} layout="vertical">
          <Form.Item
            name="display_value"
            label={t("tagManagement.form.displayValue")}
            rules={[{ required: true }]}
          >
            <Input />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  );
}
