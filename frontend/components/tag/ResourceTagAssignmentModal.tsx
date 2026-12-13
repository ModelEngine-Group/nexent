// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  Alert,
  App,
  Badge,
  Button,
  Empty,
  Flex,
  Input,
  Modal,
  Pagination,
  Progress,
  Select,
  Table,
  Typography,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import { useTranslation } from "react-i18next";

import { useTagAssignments } from "@/hooks/useTagManagement";
import {
  getTagDefinitionDisplayName,
  getTagValueDisplayName,
} from "@/lib/systemTagLabels";
import { tagManagementApi } from "@/services/tagManagementService";
import type {
  TagAssignment,
  TagAssignmentBulkOutcome,
  TagDefinition,
  TagSelectionMode,
} from "@/types/tagManagement";
import TagAssignmentPanel from "./TagAssignmentPanel";

interface ResourceTagAssignmentModalProps {
  open: boolean;
  onClose: () => void;
  resourceType: string;
  resourceId: string;
  definitions: TagDefinition[];
  /** True while the tag definitions are still being read. */
  definitionsLoading?: boolean;
  canEdit: boolean;
  provider?: string | null;
  knowledgeBaseId?: string | null;
  bulkResourceIds?: string[];
  initialSelection?: Record<number, number[]>;
  onSaved?: (assignment: TagAssignment) => void;
  onConfirmSelection?: (selection: Record<number, number[]>) => void;
  onManageDefinitions?: () => void;
  panelHeading?: { title: string; description: string };
}

interface BulkTarget {
  resourceId: string;
  provider?: string | null;
  knowledgeBaseId?: string | null;
}

const DEFINITION_PAGE_SIZE = 8;

function assignmentsToSelection(assignments: TagAssignment["assignments"]) {
  const selection: Record<number, number[]> = {};
  for (const { definition_id, value_id } of assignments) {
    (selection[definition_id] ??= []).push(value_id);
  }
  return selection;
}

export default function ResourceTagAssignmentModal({
  open,
  onClose,
  resourceType,
  resourceId,
  definitions,
  definitionsLoading = false,
  canEdit,
  provider,
  knowledgeBaseId,
  bulkResourceIds,
  initialSelection,
  onSaved,
  onConfirmSelection,
  onManageDefinitions,
  panelHeading,
}: ResourceTagAssignmentModalProps) {
  const { t } = useTranslation("common");
  const { message } = App.useApp();
  const isPanel = Boolean(panelHeading);
  const isDraftSelection = Boolean(onConfirmSelection);
  const assignmentState = useTagAssignments(
    resourceType,
    open && !isDraftSelection ? resourceId : null,
    { provider, knowledgeBaseId }
  );
  const [selected, setSelected] = useState<Record<number, number[]>>({});
  const [saving, setSaving] = useState(false);
  const savingSingleRef = useRef(false);
  const [bulkTargets, setBulkTargets] = useState<BulkTarget[]>([]);
  const [bulkOutcomes, setBulkOutcomes] = useState<TagAssignmentBulkOutcome[]>(
    []
  );
  const [activeDefinitionId, setActiveDefinitionId] = useState<number | null>(
    null
  );
  const [definitionPage, setDefinitionPage] = useState(1);
  const [definitionSearch, setDefinitionSearch] = useState("");
  // Track which resource the loaded assignments belong to so a stale snapshot
  // from the previously opened resource can never be saved.
  const assignmentKey =
    open && !isDraftSelection ? `${resourceType}:${resourceId}` : null;
  const [loadedAssignmentKey, setLoadedAssignmentKey] = useState<string | null>(
    null
  );
  const lastAssignmentDataRef = useRef(assignmentState.data);

  useEffect(() => {
    if (!assignmentKey) {
      lastAssignmentDataRef.current = assignmentState.data;
      setLoadedAssignmentKey(null);
      return;
    }
    // Only a snapshot that arrived after opening counts: the hook keeps the
    // previous resource's data until this request finishes.
    if (
      !assignmentState.loading &&
      assignmentState.data &&
      assignmentState.data !== lastAssignmentDataRef.current
    ) {
      lastAssignmentDataRef.current = assignmentState.data;
      setLoadedAssignmentKey(assignmentKey);
    }
  }, [assignmentKey, assignmentState.data, assignmentState.loading]);

  useEffect(() => {
    if (!open) {
      setSelected({});
      setBulkOutcomes([]);
      setActiveDefinitionId(null);
      setDefinitionPage(1);
      setDefinitionSearch("");
      return;
    }
    if (isDraftSelection) {
      setSelected(initialSelection ?? {});
      return;
    }
    const next = assignmentsToSelection(
      assignmentState.data?.assignments ?? []
    );
    if (Object.keys(next).length === 0 && initialSelection) {
      for (const [definitionId, valueIds] of Object.entries(initialSelection)) {
        next[Number(definitionId)] = valueIds;
      }
    }
    setSelected(next);
    if (bulkResourceIds && bulkResourceIds.length > 0) {
      setBulkTargets(
        bulkResourceIds.map((targetResourceId) => ({
          resourceId: targetResourceId,
          provider,
          knowledgeBaseId,
        }))
      );
    } else {
      setBulkTargets([{ resourceId, provider, knowledgeBaseId }]);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    open,
    assignmentState.data,
    bulkResourceIds,
    initialSelection,
    isDraftSelection,
  ]);

  const activeDefinitions = useMemo(
    () => definitions.filter((definition) => definition.status === "active"),
    [definitions]
  );

  const filteredDefinitions = useMemo(() => {
    const search = definitionSearch.trim().toLocaleLowerCase();
    if (!search) return activeDefinitions;
    return activeDefinitions.filter((definition) => {
      const name = getTagDefinitionDisplayName(
        definition.definition_key,
        definition.definition_name,
        t
      ).toLocaleLowerCase();
      return (
        name.includes(search) ||
        definition.definition_key.toLocaleLowerCase().includes(search) ||
        (isPanel &&
          definition.values?.some(
            (value) =>
              value.status === "active" &&
              getTagValueDisplayName(
                definition.definition_key,
                value.display_value,
                t
              )
                .toLocaleLowerCase()
                .includes(search)
          ))
      );
    });
  }, [activeDefinitions, definitionSearch, isPanel, t]);

  useEffect(() => {
    if (!open || filteredDefinitions.length === 0) return;
    setActiveDefinitionId((current) => {
      const currentDefinition = filteredDefinitions.find(
        (definition) => definition.definition_id === current
      );
      if (
        currentDefinition &&
        currentDefinition.selection_mode !== "no_value"
      ) {
        return current;
      }
      return (
        filteredDefinitions.find(
          (definition) => definition.selection_mode !== "no_value"
        )?.definition_id ?? filteredDefinitions[0].definition_id
      );
    });
  }, [filteredDefinitions, open]);

  const definitionPageCount = Math.max(
    1,
    Math.ceil(filteredDefinitions.length / DEFINITION_PAGE_SIZE)
  );
  const visibleDefinitions = filteredDefinitions.slice(
    (definitionPage - 1) * DEFINITION_PAGE_SIZE,
    definitionPage * DEFINITION_PAGE_SIZE
  );

  useEffect(() => {
    setDefinitionPage((current) => Math.min(current, definitionPageCount));
  }, [definitionPageCount]);

  const totalSelected = useMemo(
    () => Object.values(selected).reduce((sum, ids) => sum + ids.length, 0),
    [selected]
  );

  const assignmentsReady =
    isDraftSelection ||
    (assignmentKey !== null &&
      loadedAssignmentKey === assignmentKey &&
      !assignmentState.loading &&
      !assignmentState.error);
  const assignmentsUnavailable =
    assignmentKey !== null &&
    !assignmentState.loading &&
    !assignmentsReady &&
    Boolean(assignmentState.error);

  const saveSingle = useCallback(
    async (next = selected) => {
      if (
        !canEdit ||
        !assignmentsReady ||
        definitionsLoading ||
        savingSingleRef.current
      )
        return;
      const valueIds = Object.values(next).flat();
      if (valueIds.length > 100) {
        message.warning(t("tagManagement.warning.assignmentCapacity"));
        return;
      }
      if (onConfirmSelection) {
        onConfirmSelection(next);
        onClose();
        return;
      }
      savingSingleRef.current = true;
      setSaving(true);
      if (isPanel) setSelected(next);
      try {
        const payload = { value_ids: valueIds };
        const result = isPanel
          ? await tagManagementApi.replaceAssignments(
              resourceType,
              resourceId,
              payload,
              {
                provider,
                knowledgeBaseId,
              }
            )
          : await assignmentState.replace(payload);
        if (isPanel) setSelected(assignmentsToSelection(result.assignments));
        onSaved?.(result);
        if (!isPanel)
          message.success(t("tagManagement.message.assignmentsSaved"));
        const projection = result.projection_status;
        if (projection && projection.status !== "synced") {
          message.warning(
            t("tagManagement.warning.projectionPending", {
              status: projection.status,
            })
          );
        }
        if (!isPanel) onClose();
      } catch (error) {
        if (isPanel) setSelected(selected);
        message.error(error instanceof Error ? error.message : String(error));
      } finally {
        savingSingleRef.current = false;
        setSaving(false);
      }
    },
    [
      assignmentState,
      assignmentsReady,
      canEdit,
      definitionsLoading,
      isPanel,
      knowledgeBaseId,
      message,
      onClose,
      onConfirmSelection,
      onSaved,
      provider,
      resourceId,
      resourceType,
      selected,
      t,
    ]
  );

  const saveBulk = useCallback(async () => {
    if (!canEdit || !assignmentsReady || definitionsLoading) return;
    const targets = bulkTargets.filter((target) => target.resourceId.trim());
    if (targets.length === 0) return;
    const valueIds = Object.values(selected).flat();
    setSaving(true);
    try {
      const outcomes = await tagManagementApi.replaceAssignmentsBulk(
        resourceType,
        {
          targets: targets.map((target) => ({
            resource_id: target.resourceId,
            provider: target.provider ?? undefined,
            knowledge_base_id: target.knowledgeBaseId ?? undefined,
            value_ids: valueIds,
          })),
        }
      );
      setBulkOutcomes(outcomes);
      const failed = outcomes.filter(
        (outcome) => outcome.outcome !== "updated"
      );
      if (failed.length === 0) {
        message.success(t("tagManagement.message.assignmentsSaved"));
        onClose();
      } else {
        message.warning(
          t("tagManagement.warning.bulkPartialFailure", {
            count: failed.length,
          })
        );
      }
    } catch (error) {
      message.error(error instanceof Error ? error.message : String(error));
    } finally {
      setSaving(false);
    }
  }, [
    assignmentsReady,
    bulkTargets,
    canEdit,
    definitionsLoading,
    message,
    onClose,
    resourceType,
    selected,
    t,
  ]);

  const outcomeColumns: ColumnsType<TagAssignmentBulkOutcome> = [
    {
      title: t("tagManagement.column.resource"),
      dataIndex: "resource_id",
      key: "resource_id",
    },
    {
      title: t("tagManagement.column.outcome"),
      dataIndex: "outcome",
      key: "outcome",
      width: 180,
      render: (outcome: string) => (
        <Typography.Text type={outcome === "updated" ? "success" : "danger"}>
          {outcome}
        </Typography.Text>
      ),
    },
    {
      title: t("tagManagement.column.message"),
      dataIndex: "message",
      key: "message",
      render: (value: string | null | undefined) => value ?? "—",
    },
  ];

  const renderDefinitionControl = (definition: TagDefinition) => {
    const definitionName = getTagDefinitionDisplayName(
      definition.definition_key,
      definition.definition_name,
      t
    );
    if (definition.selection_mode === "no_value") {
      return (
        <Empty
          image={Empty.PRESENTED_IMAGE_SIMPLE}
          description={t("tagManagement.form.noValueDirectHint")}
        />
      );
    }

    const valueIds = selected[definition.definition_id] ?? [];
    const options = (definition.values ?? [])
      .filter((tagValue) => tagValue.status === "active")
      .map((tagValue) => ({
        label: getTagValueDisplayName(
          definition.definition_key,
          tagValue.display_value,
          t
        ),
        value: tagValue.value_id,
      }));
    const single =
      definition.selection_mode === ("single_select" as TagSelectionMode);
    return (
      <div className="flex flex-col gap-2">
        <div>
          <Typography.Text strong>{definitionName}</Typography.Text>
          <Typography.Paragraph type="secondary" className="!mb-0 !text-xs">
            {single
              ? t("tagManagement.form.singleSelectHint")
              : t("tagManagement.form.multiSelectHint")}
          </Typography.Paragraph>
        </div>
        <Select
          mode={single ? undefined : "multiple"}
          allowClear
          placeholder={t("tagManagement.form.assignPlaceholder")}
          options={options}
          value={single ? (valueIds[0] ?? undefined) : valueIds}
          disabled={!canEdit}
          onChange={(nextValue: number | number[]) => {
            setSelected((current) => ({
              ...current,
              [definition.definition_id]: Array.isArray(nextValue)
                ? nextValue
                : nextValue == null
                  ? []
                  : [nextValue],
            }));
          }}
          style={{ width: "100%" }}
        />
      </div>
    );
  };

  const capacityPercent = Math.min(
    100,
    Math.round((totalSelected / 100) * 100)
  );
  const activeDefinition = filteredDefinitions.find(
    (definition) => definition.definition_id === activeDefinitionId
  );

  if (panelHeading) {
    return (
      <TagAssignmentPanel
        {...panelHeading}
        definitions={filteredDefinitions}
        activeDefinition={activeDefinition}
        selected={selected}
        search={definitionSearch}
        onSearchChange={setDefinitionSearch}
        onActivate={setActiveDefinitionId}
        onChange={(next) => void saveSingle(next)}
        canEdit={canEdit}
        ready={assignmentsReady && !definitionsLoading}
        loading={definitionsLoading || assignmentState.loading}
        error={assignmentsUnavailable ? assignmentState.error : null}
        onRetry={() => void assignmentState.refresh()}
        saving={saving}
        onClose={onClose}
      />
    );
  }

  return (
    <Modal
      title={
        <Flex align="center" gap={8}>
          <span>
            {bulkTargets.length > 1
              ? t("tagManagement.title.bulkAssignTags")
              : t("tagManagement.action.editTags")}
          </span>
          {onManageDefinitions ? (
            <Button type="link" size="small" onClick={onManageDefinitions}>
              {t("tagManagement.action.manageDefinitions")}
            </Button>
          ) : null}
        </Flex>
      }
      open={open}
      onCancel={onClose}
      onOk={() => (bulkTargets.length > 1 ? saveBulk() : saveSingle())}
      okText={t(
        onConfirmSelection ? "common.confirm" : "tagManagement.action.save"
      )}
      cancelText={t("common.cancel")}
      confirmLoading={saving}
      okButtonProps={{
        disabled: !canEdit || saving || !assignmentsReady || definitionsLoading,
      }}
      width={880}
      zIndex={1100}
      centered
      destroyOnHidden
    >
      <div className="flex flex-col gap-3">
        {assignmentsUnavailable && (
          <Alert
            type="error"
            showIcon
            title={t("tagManagement.message.assignmentsLoadFailed")}
            description={assignmentState.error ?? undefined}
            className="mb-3"
            action={
              <Button
                size="small"
                onClick={() => void assignmentState.refresh()}
              >
                {t("repository.common.retry")}
              </Button>
            }
          />
        )}
        <Progress
          percent={capacityPercent}
          size="small"
          format={() => `${totalSelected}/100`}
        />
        {activeDefinitions.length > 0 ? (
          <div className="grid min-h-[320px] grid-cols-1 gap-4 md:grid-cols-[220px_minmax(0,1fr)]">
            <div className="rounded-md border border-slate-200 bg-slate-50 p-2">
              <div className="mb-2 px-2 text-xs font-medium text-slate-500">
                {t("tagManagement.form.keys")}
              </div>
              <Input.Search
                allowClear
                size="small"
                className="mb-2"
                placeholder={t("tagManagement.form.searchTags")}
                value={definitionSearch}
                onChange={(event) => {
                  setDefinitionSearch(event.target.value);
                  setDefinitionPage(1);
                }}
              />
              <div className="flex flex-col gap-1">
                {visibleDefinitions.map((definition) => {
                  const selectedCount =
                    selected[definition.definition_id]?.length ?? 0;
                  const noValueId = definition.values?.find(
                    (tagValue) => tagValue.status === "active"
                  )?.value_id;
                  const isNoValue = definition.selection_mode === "no_value";
                  const isNoValueSelected = Boolean(
                    noValueId &&
                    selected[definition.definition_id]?.includes(noValueId)
                  );
                  const isActive =
                    !isNoValue &&
                    definition.definition_id ===
                      activeDefinition?.definition_id;
                  return (
                    <Button
                      key={definition.definition_id}
                      type={isActive ? "primary" : "text"}
                      className="!flex !h-auto !items-center !justify-between !px-3 !py-2 !text-left"
                      disabled={isNoValue && (!canEdit || !noValueId)}
                      aria-pressed={isNoValue ? isNoValueSelected : isActive}
                      onClick={() => {
                        if (!isNoValue || !noValueId) {
                          setActiveDefinitionId(definition.definition_id);
                          return;
                        }
                        setSelected((current) => ({
                          ...current,
                          [definition.definition_id]: isNoValueSelected
                            ? []
                            : [noValueId],
                        }));
                      }}
                    >
                      <span className="truncate">
                        {getTagDefinitionDisplayName(
                          definition.definition_key,
                          definition.definition_name,
                          t
                        )}
                      </span>
                      {selectedCount > 0 ? (
                        <Badge
                          count={selectedCount}
                          overflowCount={99}
                          color={isActive ? "#ffffff" : "#1677ff"}
                          className={
                            isActive
                              ? "[&_.ant-badge-count]:!text-blue-600"
                              : ""
                          }
                        />
                      ) : null}
                    </Button>
                  );
                })}
              </div>
              <Pagination
                className="mt-3 flex justify-center"
                current={definitionPage}
                pageSize={DEFINITION_PAGE_SIZE}
                total={filteredDefinitions.length}
                size="small"
                showSizeChanger={false}
                hideOnSinglePage
                onChange={setDefinitionPage}
              />
            </div>
            <div className="rounded-md border border-slate-200 p-4">
              {activeDefinition ? (
                renderDefinitionControl(activeDefinition)
              ) : (
                <Empty
                  image={Empty.PRESENTED_IMAGE_SIMPLE}
                  description={t("tagManagement.empty.noMatchingDefinitions")}
                />
              )}
            </div>
          </div>
        ) : (
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description={t("tagManagement.empty.noActiveDefinitions")}
          >
            {canEdit && onManageDefinitions ? (
              <Button type="primary" onClick={onManageDefinitions}>
                {t("tagManagement.action.manageDefinitions")}
              </Button>
            ) : null}
          </Empty>
        )}
        {bulkOutcomes.length > 0 && (
          <Table
            rowKey="resource_id"
            dataSource={bulkOutcomes}
            columns={outcomeColumns}
            size="small"
            pagination={false}
          />
        )}
      </div>
    </Modal>
  );
}
