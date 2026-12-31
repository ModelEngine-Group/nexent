// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useMemo, useRef, useState } from "react";
import { App } from "antd";
import { useTranslation } from "react-i18next";
import { useTagAssignments } from "./useTagManagement";
import { tagManagementApi } from "@/services/tagManagementService";
import type { TagAssignment } from "@/types/tagManagement";

export interface ResourceTagAssignmentOptions {
  resourceType: string;
  resourceId: string;
  provider?: string | null;
  knowledgeBaseId?: string | null;
  canEdit: boolean;
  definitionsLoading?: boolean;
  initialSelection?: Record<number, number[]>;
  onSaved?: (assignment: TagAssignment) => void;
}

function assignmentsToSelection(assignments: TagAssignment["assignments"]) {
  const selection: Record<number, number[]> = {};
  for (const { definition_id, value_id } of assignments) {
    (selection[definition_id] ??= []).push(value_id);
  }
  return selection;
}

/** Keep a pending selection visible without reloading the panel on every click. */
export function useResourceTagAssignment({
  resourceType,
  resourceId,
  provider,
  knowledgeBaseId,
  canEdit,
  definitionsLoading,
  initialSelection,
  onSaved,
}: ResourceTagAssignmentOptions) {
  const { t } = useTranslation("common");
  const { message } = App.useApp();
  const { data, loading, error, refresh } = useTagAssignments(
    resourceType,
    resourceId,
    { provider, knowledgeBaseId }
  );
  const [pending, setPending] = useState<Record<number, number[]> | null>(null);
  const [saved, setSaved] = useState<TagAssignment | null>(null);
  const savingRef = useRef(false);
  const assignments = saved?.assignments ?? data?.assignments;
  const selected = useMemo(() => {
    if (pending) return pending;
    if (!saved && !assignments?.length) return initialSelection ?? {};
    return assignmentsToSelection(assignments ?? []);
  }, [pending, saved, assignments, initialSelection]);

  const save = async (next: Record<number, number[]>) => {
    if (
      !canEdit ||
      !data ||
      loading ||
      error ||
      definitionsLoading ||
      savingRef.current
    )
      return;
    const valueIds = Object.values(next).flat();
    if (valueIds.length > data.assignment_capacity) {
      message.warning(t("tagManagement.warning.assignmentCapacity"));
      return;
    }
    savingRef.current = true;
    setPending(next);
    try {
      const result = await tagManagementApi.replaceAssignments(
        resourceType,
        resourceId,
        { value_ids: valueIds },
        { provider, knowledgeBaseId }
      );
      setSaved(result);
      onSaved?.(result);
      const projection = result.projection_status;
      if (projection && projection.status !== "synced") {
        message.warning(
          t("tagManagement.warning.projectionPending", {
            status: projection.status,
          })
        );
      }
    } catch (cause) {
      message.error(cause instanceof Error ? cause.message : String(cause));
    } finally {
      savingRef.current = false;
      setPending(null);
    }
  };
  return {
    selected,
    assignments,
    save,
    saving: pending !== null,
    loading: loading || !!definitionsLoading || (!data && !error),
    error,
    refresh,
  };
}
