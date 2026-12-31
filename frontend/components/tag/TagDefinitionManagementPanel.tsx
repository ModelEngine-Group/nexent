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
  Radio,
  Select,
  Spin,
  Switch,
  Tag,
  Tooltip,
} from "antd";
import type { InputRef } from "antd";
import {
  ChevronRight,
  Hash,
  Pencil,
  Pin,
  Plus,
  Search,
  SquareCheck,
  Trash2,
  X,
  ListChecks,
  CircleDot,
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
  TagBucketKey,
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
  onClose?: () => void;
  library: TagBucketKey;
  capacity?: number;
  onDefinitionCountChange?: () => void;
}

interface DefinitionFormValues {
  definition_name: string;
  selection_mode: TagSelectionMode;
}

interface ValueFormValues {
  display_value: string;
}

function TagValueLabel({ label, keyword }: { label: string; keyword: string }) {
  return (
    <div className="flex min-w-0 items-center gap-2">
      <Hash
        size={14}
        className="shrink-0 text-[var(--color-icon-secondary)]"
        aria-hidden
      />
      <HighlightedText text={label} keyword={keyword} />
    </div>
  );
}

function TagLibraryHeading({ library }: { library: TagBucketKey }) {
  const { t } = useTranslation("common");
  const documents = library === "knowledge_content";
  return (
    <div className="min-w-0 flex-[1_1_14rem]">
      <div className="flex flex-wrap items-center gap-2 text-sm font-semibold">
        {t(
          documents
            ? "tagManagement.groupedFilter.documentTitle"
            : "tagManagement.libraries.default_resource"
        )}
        <code className="rounded-md bg-[var(--color-fill)] px-1.5 py-0.5 text-xs font-normal text-[var(--color-text-secondary)]">
          {library}
        </code>
      </div>
      <p className="mt-1 text-xs font-normal text-[var(--color-text-secondary)]">
        {t(
          documents
            ? "tagManagement.documentDrawer.description"
            : "tagManagement.assignmentPanel.resourceHint"
        )}
      </p>
    </div>
  );
}

function InlineDimension({
  onCancel,
  onCreate,
}: {
  onCancel: () => void;
  onCreate: (name: string, mode: TagSelectionMode) => Promise<void>;
}) {
  const { t } = useTranslation("common");
  const { message } = App.useApp();
  const [mode, setMode] = useState<TagSelectionMode>("multi_select");
  const [name, setName] = useState("");
  const [saving, setSaving] = useState(false);
  const submit = async () => {
    if (saving || !name.trim()) return;
    setSaving(true);
    try {
      await onCreate(name.trim(), mode);
    } catch (error) {
      message.error(error instanceof Error ? error.message : String(error));
    } finally {
      setSaving(false);
    }
  };
  return (
    <div
      className="@container rounded-lg border border-primary/20 bg-primary/[0.025] p-3"
      onKeyDown={(e) => {
        if (e.nativeEvent.isComposing) return;
        if (e.key === "Escape") {
          e.stopPropagation();
          if (!saving) onCancel();
        }
      }}
    >
      <div className={styles.dimensionForm}>
        <Radio.Group
          optionType="button"
          buttonStyle="outline"
          className={styles.modePicker}
          aria-label={t("tagManagement.form.selectionMode")}
          disabled={saving}
          value={mode}
          onChange={(event) => setMode(event.target.value)}
          options={[
            {
              value: "multi_select",
              label: t("tagManagement.form.multiSelect"),
            },
            {
              value: "single_select",
              label: t("tagManagement.form.singleSelect"),
            },
            { value: "no_value", label: t("tagManagement.form.noValue") },
          ]}
        />
        <Input
          autoFocus
          className="min-w-0"
          aria-label={t("tagManagement.form.definitionName")}
          placeholder={t("tagManagement.inline.name")}
          maxLength={255}
          value={name}
          disabled={saving}
          onChange={(e) => setName(e.target.value)}
          onPressEnter={(e) => {
            e.preventDefault();
            void submit();
          }}
        />
        <span
          className={`${styles.modeHint} text-xs text-[var(--color-text-secondary)]`}
        >
          {t(`tagManagement.inline.${mode}`)}
        </span>
        <div className={styles.dimensionActions}>
          <Button disabled={saving} onClick={onCancel}>
            {t("common.cancel")}
          </Button>
          <Button
            type="primary"
            loading={saving}
            disabled={!name.trim()}
            onClick={() => void submit()}
          >
            {t("tagManagement.inline.create")}
          </Button>
        </div>
      </div>
    </div>
  );
}

function InlineValue({
  name,
  onAdd,
}: {
  name: string;
  onAdd: (value: string) => Promise<void>;
}) {
  const { t } = useTranslation("common");
  const { message } = App.useApp();
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [saving, setSaving] = useState(false);
  const input = useRef<InputRef>(null);
  const cancel = () => {
    setOpen(false);
    setText("");
  };
  const submit = async () => {
    if (saving || !text.trim()) return;
    setSaving(true);
    try {
      await onAdd(text.trim());
      setText("");
    } catch (error) {
      message.error(error instanceof Error ? error.message : String(error));
    } finally {
      setSaving(false);
      input.current?.focus();
    }
  };
  if (!open)
    return (
      <button
        type="button"
        className="flex min-h-9 items-center gap-2 px-1 text-primary hover:underline"
        onClick={() => setOpen(true)}
      >
        <Plus size={14} aria-hidden />
        {t("tagManagement.documentDrawer.addValue")}
      </button>
    );
  return (
    <div className="flex min-h-10 items-center gap-2 px-1">
      <Input
        autoFocus
        ref={input}
        aria-label={t("tagManagement.form.displayValue")}
        placeholder={t("tagManagement.inline.value", { name })}
        value={text}
        readOnly={saving}
        onChange={(e) => setText(e.target.value)}
        onPressEnter={(e) => {
          e.preventDefault();
          void submit();
        }}
        onKeyDown={(e) => {
          if (e.key === "Escape" && !e.nativeEvent.isComposing) {
            e.stopPropagation();
            if (!saving) cancel();
          }
        }}
      />
      <Button type="text" size="small" disabled={saving} onClick={cancel}>
        {t("common.cancel")}
      </Button>
      <Button
        type="link"
        size="small"
        loading={saving}
        disabled={!text.trim()}
        onClick={() => void submit()}
      >
        {t("tagManagement.inline.add")}
      </Button>
    </div>
  );
}

export default function TagDefinitionManagementPanel({
  bucketId,
  canManage,
  canCreate = canManage,
  canDelete = canManage,
  onClose,
  library,
  capacity = 100,
  onDefinitionCountChange,
}: TagDefinitionManagementPanelProps) {
  const { t } = useTranslation("common");
  const { message } = App.useApp();
  const {
    data: definitions,
    loading,
    error,
    refresh,
  } = useTagDefinitions(bucketId);
  const [addingDimension, setAddingDimension] = useState(false);
  const [editingDefinition, setEditingDefinition] =
    useState<TagDefinition | null>(null);
  const [valueModal, setValueModal] = useState<{
    definition: TagDefinition;
    editingValue: TagValue;
  } | null>(null);
  const [definitionSearch, setDefinitionSearch] = useState("");
  const [expandedRowKeys, setExpandedRowKeys] = useState<number[]>([]);
  const [definitionForm] = Form.useForm<DefinitionFormValues>();
  const [valueForm] = Form.useForm<ValueFormValues>();
  // Rows the current search opened on the user's behalf, tracked apart from the
  // user's own expansions so a new keyword retracts only its own.
  const autoExpandedKeysRef = useRef<number[]>([]);

  const handleUpdateDefinition = useCallback(async () => {
    if (!editingDefinition) return;
    const values = await definitionForm.validateFields();
    try {
      await tagManagementApi.updateDefinition(
        bucketId,
        editingDefinition.definition_id,
        {
          definition_name: values.definition_name,
          selection_mode:
            editingDefinition.selection_mode === "no_value"
              ? "no_value"
              : values.selection_mode,
        }
      );
      message.success(t("tagManagement.message.definitionSaved"));
      setEditingDefinition(null);
      definitionForm.resetFields();
      void refresh();
    } catch (error) {
      message.error(error instanceof Error ? error.message : String(error));
    }
  }, [bucketId, definitionForm, editingDefinition, message, refresh, t]);

  const openEditDefinition = useCallback(
    (definition: TagDefinition) => {
      setEditingDefinition(definition);
      definitionForm.setFieldsValue({
        definition_name: definition.definition_name,
        selection_mode: definition.selection_mode,
      });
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
        onDefinitionCountChange?.();
        void refresh();
      } catch (error) {
        message.error(resolveTagDeleteFailureText(error, t));
      }
    },
    [bucketId, message, onDefinitionCountChange, refresh, t]
  );

  const handleSaveValue = useCallback(async () => {
    if (!valueModal) return;
    const values = await valueForm.validateFields();
    try {
      await tagManagementApi.updateValue(
        bucketId,
        valueModal.definition.definition_id,
        valueModal.editingValue.value_id,
        { display_value: values.display_value }
      );
      message.success(t("tagManagement.message.valueSaved"));
      setValueModal(null);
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
  // expanded card lists just the values that matched.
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

  const openValueEditor = (definition: TagDefinition, value: TagValue) => {
    valueForm.setFieldsValue({ display_value: value.display_value });
    setValueModal({ definition, editingValue: value });
  };

  const changeSearch = (value: string) => {
    setDefinitionSearch(value);
    setStandaloneOpen(true);
  };

  const emptyText = t(
    hasDefinitionSearch
      ? "tagManagement.empty.noMatchingDefinitions"
      : "tagManagement.empty.noDefinitions"
  );
  const switchClassName = "[&.ant-switch-checked]:!bg-[var(--color-success)]";

  const [standaloneOpen, setStandaloneOpen] = useState(true);
  const standalone = filteredDefinitions.filter(
    (item) => item.selection_mode === "no_value"
  );
  const dimensions = filteredDefinitions.filter(
    (item) => item.selection_mode !== "no_value"
  );
  const standaloneTitle = t("tagManagement.documentDrawer.noValue");

  function renderDefinitionActions(definition: TagDefinition, name: string) {
    const active = definition.status === "active";
    return (
      <div className="flex shrink-0 items-center gap-1">
        <Switch
          size="small"
          className={switchClassName}
          checked={active}
          disabled={!canManage}
          aria-label={name}
          onChange={() => void toggleDefinitionStatus(definition)}
        />
        <span
          className={`ml-1 text-xs ${active ? "text-[var(--color-success)]" : "text-[var(--color-text-secondary)]"}`}
        >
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
                definitions?.[0]?.definition_id === definition.definition_id
              }
              onClick={() => void moveDefinitionToTop(definition)}
            />
            <Button
              type="text"
              size="small"
              title={t("tagManagement.action.edit")}
              aria-label={t("tagManagement.action.edit")}
              disabled={!canManage}
              icon={<Pencil size={14} aria-hidden />}
              onClick={() => openEditDefinition(definition)}
            />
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
              <Button
                type="text"
                size="small"
                title={t("tagManagement.action.delete")}
                aria-label={t("tagManagement.action.delete")}
                disabled={!canDelete}
                icon={<Trash2 size={14} aria-hidden />}
              />
            </Popconfirm>
          </div>
        )}
      </div>
    );
  }

  return (
    <div className="min-w-0">
      <div className="flex items-center gap-3 border-b border-[var(--color-border-separator)] px-5 py-4">
        <div className="flex min-w-0 flex-1 flex-wrap items-center justify-between gap-x-4 gap-y-1">
          <TagLibraryHeading library={library} />
          {definitions && (
            <p className="ml-auto shrink-0 text-right text-xs text-[var(--color-text-secondary)]">
              {t("tagManagement.documentDrawer.capacity", {
                dimensions: definitions?.length ?? 0,
                capacity,
                values:
                  definitions?.reduce(
                    (total, definition) =>
                      total + (definition.values?.length ?? 0),
                    0
                  ) ?? 0,
              })}
            </p>
          )}
        </div>
        {onClose && (
          <Button
            type="text"
            aria-label={t("common.close")}
            icon={<X size={16} />}
            onClick={onClose}
          />
        )}
      </div>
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
      <div className="border-b border-[var(--color-border-separator)] px-5 py-3">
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
              disabled={addingDimension}
              onClick={() => setAddingDimension(true)}
            >
              {t("tagManagement.documentDrawer.addDimension")}
            </Button>
          )}
        </div>
      </div>
      <Spin spinning={loading}>
        <div className="space-y-3 px-5 py-4 [overflow-wrap:anywhere]">
          {canCreate && addingDimension && (
            <InlineDimension
              onCancel={() => setAddingDimension(false)}
              onCreate={async (name, mode) => {
                const created = await tagManagementApi.createDefinition(
                  bucketId,
                  {
                    definition_name: name,
                    selection_mode: mode,
                    initial_values: [],
                  }
                );
                setAddingDimension(false);
                changeSearch("");
                if (mode !== "no_value") handleExpandToggle(true, created);
                onDefinitionCountChange?.();
                message.success(t("tagManagement.message.definitionSaved"));
                await refresh();
              }}
            />
          )}
          {!addingDimension &&
            filteredDefinitions.length === 0 &&
            !loading &&
            !error && (
              <Empty
                image={Empty.PRESENTED_IMAGE_SIMPLE}
                description={emptyText}
              />
            )}
          {dimensions.map((definition) => {
            const name = getTagDefinitionDisplayName(
              definition.definition_key,
              definition.definition_name,
              t
            );

            const expanded = expandedRowKeys.includes(definition.definition_id);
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
                <div className="px-3 py-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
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
                      <Tag
                        color="processing"
                        className="!me-0 !inline-flex items-center gap-1 !border-0"
                      >
                        {definition.selection_mode === "single_select" ? (
                          <CircleDot size={12} aria-hidden />
                        ) : (
                          <ListChecks size={12} aria-hidden />
                        )}
                        {t(
                          definition.selection_mode === "single_select"
                            ? "tagManagement.form.singleSelect"
                            : "tagManagement.form.multiSelect"
                        )}
                      </Tag>
                      <Tooltip
                        title={t("tagManagement.valueUsage", {
                          used: definition.active_value_count,
                          capacity: definition.value_capacity,
                        })}
                      >
                        <span
                          className="whitespace-nowrap text-xs tabular-nums text-[var(--color-text-secondary)]"
                          tabIndex={0}
                        >
                          {t("tagManagement.valueCount", {
                            count:
                              definition.values?.length ??
                              definition.active_value_count,
                          })}
                        </span>
                      </Tooltip>
                    </div>
                    {renderDefinitionActions(definition, name)}
                  </div>
                </div>
                {expanded && (
                  <div className="border-t border-[var(--color-border-separator)] bg-primary/[0.025] px-3 py-1.5">
                    {values.map((value) => {
                      const label = getTagValueDisplayName(
                        definition.definition_key,
                        value.display_value,
                        t
                      );
                      return (
                        <div
                          key={value.value_id}
                          role="group"
                          aria-label={label}
                          className="flex min-h-9 items-center justify-between gap-2 rounded-md px-1 transition-colors hover:bg-primary/5"
                        >
                          <TagValueLabel
                            label={label}
                            keyword={definitionSearch}
                          />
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
                                <Button
                                  disabled={!canManage}
                                  type="link"
                                  size="small"
                                  onClick={() =>
                                    openValueEditor(definition, value)
                                  }
                                >
                                  {t("tagManagement.action.edit")}
                                </Button>
                                <Popconfirm
                                  title={t("tagManagement.confirm.deleteValue")}
                                  okText={t("tagManagement.action.confirm")}
                                  cancelText={t("common.cancel")}
                                  onConfirm={() =>
                                    deleteValue(definition, value)
                                  }
                                >
                                  <Button
                                    disabled={!canDelete}
                                    type="link"
                                    size="small"
                                    danger
                                  >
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
                      <InlineValue
                        name={name}
                        onAdd={async (value) => {
                          await tagManagementApi.createValue(
                            bucketId,
                            definition.definition_id,
                            { display_value: value }
                          );
                          await refresh();
                        }}
                      />
                    )}
                  </div>
                )}
              </section>
            );
          })}
          {standalone.length > 0 && (
            <section
              aria-label={standaloneTitle}
              className="overflow-hidden rounded-lg border border-[var(--color-border-separator)]"
            >
              <button
                type="button"
                aria-label={standaloneTitle}
                aria-expanded={standaloneOpen}
                onClick={() => setStandaloneOpen((open) => !open)}
                className="flex w-full flex-wrap items-center gap-2 px-3 py-2.5 text-left hover:bg-primary/[0.025]"
              >
                <ChevronRight
                  size={14}
                  aria-hidden
                  className={`text-[var(--color-icon-secondary)] ${standaloneOpen ? "rotate-90" : ""}`}
                />
                <SquareCheck
                  size={14}
                  aria-hidden
                  className="text-[var(--color-warning-bold)]"
                />
                <span>{standaloneTitle}</span>
                <span className="rounded-md bg-primary/5 px-1.5 text-xs leading-5 tabular-nums text-[var(--color-text-secondary)]">
                  {standalone.length}
                </span>
                <span className="text-xs text-[var(--color-text-secondary)]">
                  {t(
                    library === "knowledge_content"
                      ? "tagManagement.documentDrawer.noValueHint"
                      : "tagManagement.resourceNoValueHint"
                  )}
                </span>
              </button>
              {standaloneOpen &&
                standalone.map((definition) => {
                  const name = getTagDefinitionDisplayName(
                    definition.definition_key,
                    definition.definition_name,
                    t
                  );
                  return (
                    <div
                      key={definition.definition_id}
                      role="group"
                      aria-label={name}
                      className="flex min-h-11 items-center justify-between gap-2 border-t border-[var(--color-border-separator)] pl-4 pr-3 py-2 hover:bg-primary/[0.025]"
                    >
                      <TagValueLabel label={name} keyword={definitionSearch} />
                      {renderDefinitionActions(definition, name)}
                    </div>
                  );
                })}
            </section>
          )}
        </div>
      </Spin>
      <Modal
        title={t("tagManagement.title.editDefinition")}
        open={!!editingDefinition}
        onCancel={() => setEditingDefinition(null)}
        onOk={handleUpdateDefinition}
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
            <Input />
          </Form.Item>
          {editingDefinition?.selection_mode !== "no_value" && (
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
        </Form>
      </Modal>

      <Modal
        title={t("tagManagement.title.editValue")}
        open={!!valueModal}
        onCancel={() => setValueModal(null)}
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
