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
  Radio,
  Select,
  Space,
  Spin,
  Switch,
  Table,
  Tag,
  Tooltip,
  Typography,
} from "antd";
import type { InputRef } from "antd";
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
  /**
   * Pins the table's scroll body to the height `scroll.y` already asks for.
   * The body is otherwise only as tall as the rows it currently holds, so a
   * host that sizes itself to the panel, such as a dialog, would resize on
   * every keystroke that filters rows out.
   */
  stableTableHeight?: boolean;
  onClose?: () => void;
  cardLibrary?: TagBucketKey;
  capacity?: number;
  onDefinitionCountChange?: () => void;
}

interface DefinitionFormValues {
  definition_name: string;
  selection_mode: TagSelectionMode;
  initial_values?: string[];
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
  stableTableHeight = false,
  onClose,
  cardLibrary,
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
        initial_values: hasValues ? initialValues : [],
      });
      message.success(t("tagManagement.message.definitionSaved"));
      onDefinitionCountChange?.();
      setDefinitionModalOpen(false);
      definitionForm.resetFields();
      void refresh();
    } catch (error) {
      message.error(error instanceof Error ? error.message : String(error));
    }
  }, [
    bucketId,
    definitionForm,
    hasValues,
    message,
    onDefinitionCountChange,
    refresh,
    t,
  ]);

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
        onDefinitionCountChange?.();
        void refresh();
      } catch (error) {
        message.error(resolveTagDeleteFailureText(error, t));
      }
    },
    [bucketId, message, onDefinitionCountChange, refresh, t]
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
    [
      canManage,
      canDelete,
      definitionSearch,
      deleteValue,
      t,
      toggleValueStatus,
      valueForm,
    ]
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
    setStandaloneOpen(true);
    setDefinitionPage(1);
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
      {cardLibrary && (
        <div className="flex items-center gap-3 border-b border-[var(--color-border-separator)] px-5 py-4">
          <div className="flex min-w-0 flex-1 flex-wrap items-center justify-between gap-x-4 gap-y-1">
            <TagLibraryHeading library={cardLibrary} />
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
      )}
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
      {cardLibrary ? (
        <>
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
                                      title={t(
                                        "tagManagement.confirm.deleteValue"
                                      )}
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
                        cardLibrary === "knowledge_content"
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
                          <TagValueLabel
                            label={name}
                            keyword={definitionSearch}
                          />
                          {renderDefinitionActions(definition, name)}
                        </div>
                      );
                    })}
                </section>
              )}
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
              columns={
                canManage || canDelete
                  ? columns
                  : columns.filter((column) => column.key !== "actions")
              }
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
                        columns={
                          canManage || canDelete
                            ? valueColumns(definition)
                            : valueColumns(definition).filter(
                                (column) => column.key !== "actions"
                              )
                        }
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
