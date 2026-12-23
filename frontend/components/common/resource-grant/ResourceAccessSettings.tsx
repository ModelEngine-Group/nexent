// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, App, Button, Radio, Spin } from "antd";
import { useTranslation } from "react-i18next";
import { ErrorCode } from "@/const/errorCode";
import { ApiError } from "@/services/api";
import {
  getResourceGrants,
  grantQueryKeys,
} from "@/services/resourceGrantService";
import type { GrantDraft } from "@/types/resourceGrant";
import ResourceGrantTable from "./ResourceGrantTable";

const PRIVATE_GRANT: GrantDraft = { scope: "groups", items: [] };
const PUBLIC_GRANT: GrantDraft = { scope: "all", items: [], action: "view" };
type AccessMode = "private" | "groups" | "all";

type AccessProps = {
  tenantId: string | null;
  readOnly?: boolean;
  value?: GrantDraft;
} & (
  | {
      resourceType: "kb";
      onDraftChange: (grant: GrantDraft | undefined) => void;
      resourceId?: never;
      onSave?: never;
      allowedGroupIds?: never;
    }
  | {
      resourceType: "kb" | "agent";
      resourceId: string | undefined;
      onSave: (
        grant: GrantDraft,
        previous: GrantDraft
      ) => void | Promise<void | false>;
      onDraftChange?: never;
      allowedGroupIds?: number[];
    }
);

export default function ResourceAccessSettings({
  resourceType,
  resourceId,
  tenantId,
  readOnly,
  value,
  onSave,
  onDraftChange,
  allowedGroupIds,
}: AccessProps) {
  const { t } = useTranslation("common");
  const { message } = App.useApp();
  const client = useQueryClient();
  const resourceKey = grantQueryKeys.resource(resourceType, resourceId);
  const existing = useQuery({
    queryKey: resourceKey,
    queryFn: () => getResourceGrants(resourceType, resourceId!),
    enabled: !!resourceId && !value,
    retry: false,
  });
  const [saving, setSaving] = useState(false);
  const [mode, setMode] = useState<AccessMode>();
  const [groups, setGroups] = useState<GrantDraft | null>(null);
  const saved = onDraftChange
    ? PRIVATE_GRANT
    : (value ?? (resourceId ? existing.data : PRIVATE_GRANT));
  if (resourceId && !value && existing.isError) {
    if (
      resourceType === "kb" &&
      existing.error instanceof ApiError &&
      ["403", ErrorCode.FORBIDDEN].includes(String(existing.error.code))
    ) {
      return (
        <Alert
          type="warning"
          showIcon
          title={t("resourceGrant.knowledgeAccessLost")}
        />
      );
    }
    return (
      <Alert
        type="error"
        showIcon
        title={t("resourceGrant.loadFailed")}
        action={
          <Button onClick={() => void existing.refetch()}>
            {t("resourceGrant.retry")}
          </Button>
        }
      />
    );
  }
  if (!saved) return <Spin />;

  const original =
    saved.scope === "all" ? "all" : saved.items.length ? "groups" : "private";
  const disabled = !!readOnly || !tenantId || (!resourceId && !onDraftChange);
  const selected = onDraftChange
    ? value
      ? value.scope
      : "private"
    : disabled
      ? original
      : (mode ?? original);
  const draft =
    (onDraftChange ? value : groups) ??
    (saved.scope === "groups" ? saved : PRIVATE_GRANT);
  const dirty = selected !== original || (selected === "groups" && !!groups);
  const reset = () => {
    setMode(undefined);
    setGroups(null);
  };

  const autoSave = resourceType === "kb" && !!onSave;
  const saveKnowledgeGrant = async (next: GrantDraft) => {
    if (!onSave || disabled || saving) return;
    setSaving(true);
    try {
      // Keep the committed rows visible until any confirmation and write finish.
      if ((await onSave(next, saved)) === false) return;
      await client.cancelQueries({ queryKey: resourceKey, exact: true });
      client.setQueryData(resourceKey, next);
      void client.invalidateQueries({
        queryKey: ["grants-by-group", tenantId],
      });
      message.success(t("resourceGrant.saveSuccess"));
    } catch {
      message.error(t("resourceGrant.saveFailed"));
    } finally {
      // Discard the pending selection and display the last committed grants.
      reset();
      setSaving(false);
    }
  };

  const changeMode = (next: AccessMode) => {
    if (onDraftChange) {
      if (selected === "groups") setGroups(draft);
      onDraftChange(
        next === "private"
          ? undefined
          : next === "all"
            ? PUBLIC_GRANT
            : (groups ?? PRIVATE_GRANT)
      );
    } else if (autoSave && next !== "groups") {
      if (next === original) reset();
      else
        void saveKnowledgeGrant(next === "all" ? PUBLIC_GRANT : PRIVATE_GRANT);
    } else {
      // Opening the group picker alone must not change access.
      setMode(next);
    }
  };

  const changeGroups = (next: GrantDraft | null) => {
    if (onDraftChange) {
      onDraftChange(next ?? PRIVATE_GRANT);
    } else if (autoSave) {
      // The table emits null for unchanged selections, and [] for revocation.
      if (next) void saveKnowledgeGrant(next);
    } else {
      setGroups(next);
    }
  };

  const scopePicker = (
    <div className="flex flex-wrap items-center gap-4">
      {resourceType === "agent" && (
        <span className="font-medium">
          {t("agentConfig.layout.agentPermission")}
        </span>
      )}
      <Radio.Group
        className="!flex flex-wrap gap-2"
        aria-label={t(
          resourceType === "agent"
            ? "agentConfig.layout.agentPermission"
            : "knowledgeBase.detail.access"
        )}
        disabled={disabled || saving}
        value={selected}
        onChange={(event) => changeMode(event.target.value)}
      >
        <Radio value="private">
          {t(
            resourceType === "agent"
              ? "agentConfig.layout.permissionPrivate"
              : "knowledgeBase.create.access.PRIVATE"
          )}
        </Radio>
        <Radio value="groups">{t("resourceGrant.specificGroups")}</Radio>
        <Radio value="all">{t("resourceGrant.tenantPublic")}</Radio>
      </Radio.Group>
      {saving && (
        <span
          role="status"
          className="text-body-1 text-[var(--color-text-secondary)]"
        >
          {t("common.saving")}
        </span>
      )}
    </div>
  );
  const showPublicSummary =
    selected === "all" && (disabled || (resourceType === "kb" && !!resourceId));

  return (
    <div className="flex min-w-0 flex-col gap-4">
      {(showPublicSummary || selected === "private") && scopePicker}
      {showPublicSummary ? (
        <p className="text-body-1 text-[var(--color-text-secondary)]">
          {t(
            saved.scope === "all" && saved.action === "edit"
              ? "resourceGrant.allEdit"
              : "resourceGrant.tenantView"
          )}
        </p>
      ) : selected === "private" ? (
        <p className="text-body-1 text-[var(--color-text-secondary)]">
          {t(
            resourceType === "agent"
              ? "resourceGrant.agentHelp"
              : "resourceGrant.knowledgeHelp"
          )}
        </p>
      ) : (
        <ResourceGrantTable
          resourceType={resourceType}
          savedGrant={saved}
          scopePicker={scopePicker}
          tenantId={tenantId}
          value={
            selected === "all"
              ? saved.scope === "all"
                ? saved
                : PUBLIC_GRANT
              : draft
          }
          disabled={disabled || saving}
          readOnly={disabled}
          compact={resourceType === "kb" && !!resourceId}
          allowedGroupIds={allowedGroupIds}
          onChange={changeGroups}
        />
      )}
      {resourceType === "agent" && onSave && !disabled && dirty && (
        <div className="flex justify-end gap-2">
          <Button onClick={reset}>{t("common.cancel")}</Button>
          <Button
            type="primary"
            disabled={selected === "groups" && !draft.items.length}
            onClick={() => {
              onSave(
                selected === "private"
                  ? PRIVATE_GRANT
                  : selected === "all"
                    ? PUBLIC_GRANT
                    : draft,
                saved
              );
              reset();
            }}
          >
            {t("resourceGrant.savePermissions")}
          </Button>
        </div>
      )}
    </div>
  );
}
