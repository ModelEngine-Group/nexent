// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useCallback, useMemo, useRef, useState } from "react";

import {
  Alert,
  App,
  Button,
  Flex,
  Modal,
  Progress,
  Table,
  Typography,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import { useTranslation } from "react-i18next";

import TagPicker from "./TagPicker";
import { useTagAssignments } from "@/hooks/useTagManagement";
import TagSelectionPanel from "./TagSelectionPanel";
import { tagManagementApi } from "@/services/tagManagementService";
import type {
  TagAssignment,
  TagAssignmentBulkOutcome,
  TagDefinition,
} from "@/types/tagManagement";
import TagAssignmentPanel from "./TagAssignmentPanel";

interface ResourceTagAssignmentModalProps {
  open: boolean;
  onClose?: () => void;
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
  onManageDefinitions?: () => void;
  inline?: boolean;
  panelHeading?: { title: string; description: string };
}

interface BulkTarget {
  resourceId: string;
  provider?: string | null;
  knowledgeBaseId?: string | null;
}

function assignmentsToSelection(assignments: TagAssignment["assignments"]) {
  const selection: Record<number, number[]> = {};
  for (const { definition_id, value_id } of assignments) {
    (selection[definition_id] ??= []).push(value_id);
  }
  return selection;
}

export default function ResourceTagAssignmentModal(
  props: ResourceTagAssignmentModalProps
) {
  if (!props.open) return null;
  // Scope both the fetched snapshot and unsaved edits to one resource session.
  const key = JSON.stringify([
    props.resourceType,
    props.resourceId,
    props.provider,
    props.knowledgeBaseId,
    props.bulkResourceIds,
  ]);
  return <AssignmentSession key={key} {...props} />;
}

function AssignmentSession({
  open,
  onClose = () => {},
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
  onManageDefinitions,
  inline,
  panelHeading,
}: ResourceTagAssignmentModalProps) {
  const { t } = useTranslation("common");
  const { message } = App.useApp();
  const isPanel = Boolean(inline || panelHeading);
  const assignmentState = useTagAssignments(
    resourceType,
    open ? resourceId : null,
    { provider, knowledgeBaseId }
  );
  const [edits, setSelected] = useState<Record<number, number[]> | null>(null);
  const selected = useMemo(() => {
    if (edits) return edits;
    const loaded = assignmentsToSelection(
      assignmentState.data?.assignments ?? []
    );
    return Object.keys(loaded).length ? loaded : (initialSelection ?? {});
  }, [edits, initialSelection, assignmentState.data]);
  const [saving, setSaving] = useState(false);
  const savingSingleRef = useRef(false);
  const bulkTargets = useMemo<BulkTarget[]>(
    () =>
      (bulkResourceIds?.length ? bulkResourceIds : [resourceId]).map((id) => ({
        resourceId: id,
        provider,
        knowledgeBaseId,
      })),
    [bulkResourceIds, resourceId, provider, knowledgeBaseId]
  );
  const [bulkOutcomes, setBulkOutcomes] = useState<TagAssignmentBulkOutcome[]>(
    []
  );
  const totalSelected = useMemo(
    () => Object.values(selected).reduce((sum, ids) => sum + ids.length, 0),
    [selected]
  );

  const assignmentsReady = Boolean(
    assignmentState.data && !assignmentState.loading && !assignmentState.error
  );
  const assignmentsUnavailable =
    !assignmentState.loading && Boolean(assignmentState.error);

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

  const capacityPercent = Math.min(
    100,
    Math.round((totalSelected / 100) * 100)
  );

  if (inline) {
    if (assignmentsUnavailable) {
      return (
        <Button type="link" onClick={() => void assignmentState.refresh()}>
          {t("tagManagement.message.assignmentsLoadFailed")} ·{" "}
          {t("repository.common.retry")}
        </Button>
      );
    }
    return (
      <TagPicker
        definitions={definitions}
        value={Object.values(selected).flat()}
        assignments={assignmentState.data?.assignments}
        loading={!assignmentsReady || definitionsLoading}
        readOnly={!canEdit}
        viewLabel={
          !canEdit && resourceType === "knowledge_base"
            ? t("knowledgeBase.action.viewTags")
            : undefined
        }
        saving={saving}
        onSelectionChange={(next) => void saveSingle(next)}
        onManageDefinitions={onManageDefinitions}
      />
    );
  }

  if (panelHeading) {
    return (
      <TagAssignmentPanel
        {...panelHeading}
        definitions={definitions}
        document={resourceType === "knowledge_document"}
        selected={selected}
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
      okText={t("tagManagement.action.save")}
      cancelText={t("common.cancel")}
      confirmLoading={saving}
      okButtonProps={{
        disabled: !canEdit || saving || !assignmentsReady || definitionsLoading,
      }}
      width={640}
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
        <TagSelectionPanel
          definitions={definitions}
          selected={selected}
          onChange={setSelected}
          readOnly={!canEdit}
          disabled={!assignmentsReady || definitionsLoading || saving}
        />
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
