// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, App, Button, Flex, Modal, Spin } from "antd";
import { useTranslation } from "react-i18next";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { fetchGroupTree } from "@/services/groupService";
import {
  getGrantConfig,
  getResourceGrants,
  grantQueryKeys,
} from "@/services/resourceGrantService";
import type { GrantDraft, GrantResourceType } from "@/types/resourceGrant";
import { ResourceGrantDialog } from "./ResourceGrantDialog";

interface ResourceGrantFieldProps {
  resourceType: GrantResourceType;
  resourceId?: string;
  tenantId?: string | null;
  value?: GrantDraft;
  onChange?: (value: GrantDraft) => void;
  onSave?: (value: GrantDraft) => Promise<void>;
  resourceName?: string;
  help?: string;
  hideTitle?: boolean;
  summaryClassName?: string;
}

export function ResourceGrantField({
  resourceType,
  resourceId,
  tenantId: targetTenantId,
  value,
  onChange,
  onSave,
  resourceName,
  help,
  hideTitle = false,
  summaryClassName = "",
}: ResourceGrantFieldProps) {
  const { t } = useTranslation("common");
  const { user } = useAuthorizationContext();
  const tenantId =
    targetTenantId || (resourceType === "kb" ? user?.tenantId : undefined);
  const [open, setOpen] = useState(false);
  const resourceKey =
    resourceType === "model"
      ? [...grantQueryKeys.resource(resourceType, resourceId), tenantId]
      : grantQueryKeys.resource(resourceType, resourceId);
  const existing = useQuery({
    queryKey: resourceKey,
    queryFn: () =>
      resourceType === "model"
        ? getResourceGrants(resourceType, resourceId!, tenantId ?? undefined)
        : getResourceGrants(resourceType, resourceId!),
    enabled: Boolean(resourceId) && (!value || resourceType === "skill"),
    retry: false,
  });
  const draft = value ?? existing.data;
  const config = useQuery({
    queryKey: ["resource-grant-config", resourceType],
    queryFn: () => getGrantConfig(resourceType),
    // A new resource starts from the configured default and the summary names configured options.
    enabled: open || !resourceId || Boolean(draft),
    retry: false,
  });
  const tree = useQuery({
    queryKey: ["resource-grant-group-tree", tenantId],
    queryFn: () => fetchGroupTree(tenantId!),
    enabled: open && Boolean(tenantId),
    retry: false,
  });
  const readOnly =
    (!onChange && !onSave) ||
    (resourceType === "skill" &&
      !!resourceId &&
      existing.data?.can_manage_grants !== true);
  const label = t(readOnly ? "resourceGrant.view" : "resourceGrant.edit");
  const close = () => setOpen(false);
  const client = useQueryClient();
  const { message } = App.useApp();
  const save = useMutation({
    mutationFn: onSave,
    onSuccess: (_, next) => {
      client.setQueryData(resourceKey, next);
      void client.invalidateQueries({
        queryKey: ["grants-by-group", tenantId],
      });
      close();
      void message.success(t("resourceGrant.saveSuccess"));
    },
    onError: () => {
      void message.error(t("resourceGrant.saveFailed"));
    },
  });
  let summary = t(
    resourceType === "model"
      ? "resourceGrant.modelNoGroups"
      : "resourceGrant.empty"
  );
  if (
    draft?.scope === "all" ||
    (!draft && !resourceId && config.data?.default_scope === "all")
  ) {
    const action = draft?.action ?? config.data?.default_action;
    summary = t(
      action === "view"
        ? "resourceGrant.tenantPublic"
        : action === "use"
          ? "resourceGrant.allUse"
          : "resourceGrant.allEdit"
    );
  } else if (draft?.items.length) {
    summary = t("resourceGrant.summary", {
      count: draft.items.length,
      names: draft.items
        .slice(0, 3)
        .map((item) => item.group_name)
        .join(t("resourceGrant.separator")),
    });
    if (draft.items.length > 3) summary += t("resourceGrant.more");
    // A resource with a single action has no permission counts to add.
    if (config.data?.actions.length !== 1) {
      summary += t("resourceGrant.actionCounts", {
        edit: draft.items.filter((item) => item.action === "edit").length,
        view: draft.items.filter((item) => item.action === "view").length,
      });
    }
  }

  const existingError = Boolean(resourceId && !value && existing.isError);
  // The options decide the summary of a new resource and of any resource with a draft.
  const needsConfig = !resourceId || Boolean(draft);
  const failed = existingError || (needsConfig && config.isError);
  const loading =
    !failed && (Boolean(resourceId && !draft) || (needsConfig && !config.data));
  return (
    <div>
      {!hideTitle && (
        <div className="mb-1 font-medium">{t("resourceGrant.title")}</div>
      )}
      <Flex justify="space-between" align="center" gap="middle">
        {loading ? (
          <Spin size="small" />
        ) : (
          <span
            className={`min-w-0 [overflow-wrap:anywhere] ${summaryClassName}`}
          >
            {failed ? t("resourceGrant.loadFailed") : summary}
          </span>
        )}
        <Button
          className="shrink-0"
          disabled={!tenantId || loading}
          onClick={() => {
            if (existingError) void existing.refetch();
            setOpen(true);
          }}
        >
          {label}
        </Button>
      </Flex>
      {help && <div className="mt-1 text-xs opacity-70">{help}</div>}
      {open &&
        (config.data && tree.data && (!resourceId || draft) ? (
          <ResourceGrantDialog
            resourceType={resourceType}
            config={config.data}
            groups={tree.data}
            initial={draft ?? { scope: config.data.default_scope, items: [] }}
            resourceName={resourceName}
            saving={save.isPending}
            readOnly={readOnly}
            onCancel={close}
            onConfirm={(next) => {
              if (!readOnly && onSave) {
                save.mutate(next);
                return;
              }
              if (!readOnly) onChange?.(next);
              close();
            }}
          />
        ) : (
          <Modal open centered title={label} onCancel={close} footer={null}>
            {config.isError || tree.isError || existingError ? (
              <Alert
                type="error"
                showIcon
                title={t("resourceGrant.loadFailed")}
                action={
                  <Button
                    onClick={() => {
                      if (config.isError) void config.refetch();
                      if (tree.isError) void tree.refetch();
                      if (existingError) void existing.refetch();
                    }}
                  >
                    {t("resourceGrant.retry")}
                  </Button>
                }
              />
            ) : (
              <Spin />
            )}
          </Modal>
        ))}
    </div>
  );
}
