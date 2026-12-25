// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useEffect, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Alert, Button, Radio, Spin } from "antd";
import { useTranslation } from "react-i18next";
import GrantGroupTable from "./GrantGroupTable";
import { fetchGroupTree } from "@/services/groupService";
import {
  getGrantConfig,
  getResourceGrants,
  grantQueryKeys,
} from "@/services/resourceGrantService";
import type { GrantDraft, GrantRow } from "@/types/resourceGrant";

type ResourceGrantTableProps = (
  | {
      resourceType: "mcp" | "skill";
      resourceId: string;
      savedGrant?: never;
      readOnly?: never;
    }
  | {
      resourceType: "agent" | "kb" | "model" | "mcp" | "skill";
      resourceId?: never;
      savedGrant: GrantDraft;
      readOnly: boolean;
    }
) & {
  onReadyChange?: (ready: boolean) => void;
  compact?: boolean;
  scopePicker?: ReactNode;
  allowedGroupIds?: number[];
  tenantId: string | null;
  value: GrantDraft | null;
  disabled: boolean;
  onChange: (draft: GrantDraft | null) => void;
};

export default function ResourceGrantTable({
  resourceType,
  tenantId,
  resourceId,
  savedGrant,
  readOnly: viewOnly,
  onReadyChange,
  compact = false,
  scopePicker,
  allowedGroupIds,
  value,
  disabled,
  onChange,
}: ResourceGrantTableProps) {
  const { t, i18n } = useTranslation("common");
  const [previousGroups, setPreviousGroups] = useState<GrantRow[] | null>(null);
  const config = useQuery({
    queryKey: ["resource-grant-config", resourceType],
    queryFn: () => getGrantConfig(resourceType),
    retry: false,
  });
  const existing = useQuery({
    queryKey: grantQueryKeys.resource(resourceType, resourceId),
    queryFn: () => getResourceGrants(resourceType, resourceId!),
    enabled: !!resourceId,
    retry: false,
  });
  const readOnly =
    viewOnly ||
    (resourceType === "skill" &&
      !!resourceId &&
      existing.data?.can_manage_grants !== true);
  const tree = useQuery({
    queryKey: ["resource-grant-group-tree", tenantId],
    queryFn: () => fetchGroupTree(tenantId!),
    enabled: !!tenantId && !readOnly,
    retry: false,
  });
  const failed =
    (!tenantId && (!savedGrant || !readOnly)) ||
    config.isError ||
    existing.isError ||
    (!readOnly && tree.isError);
  const saved = savedGrant ?? existing.data;
  const ready =
    !failed && !!config.data && !!saved && (readOnly || !!tree.data);
  useEffect(() => {
    onReadyChange?.(ready);
  }, [onReadyChange, ready]);

  if (!ready) {
    return (
      <div className="flex flex-col gap-4">
        {scopePicker}
        {failed ? (
          <Alert
            type="error"
            showIcon
            title={t("resourceGrant.loadFailed")}
            action={
              tenantId && (
                <Button
                  onClick={() => {
                    if (config.isError) void config.refetch();
                    if (existing.isError) void existing.refetch();
                    if (!readOnly && tree.isError) void tree.refetch();
                  }}
                >
                  {t("resourceGrant.retry")}
                </Button>
              )
            }
          />
        ) : (
          <Spin />
        )}
      </div>
    );
  }
  const draft = readOnly ? saved : (value ?? saved);
  const { scopes } = config.data;
  const tenantOption =
    (resourceType === "skill" || resourceType === "mcp") &&
    scopes.some((scope) => scope.code === "all");
  const privateMode =
    tenantOption &&
    draft.scope === "groups" &&
    !draft.items.length &&
    !draft.pendingGroupSelection;
  const language = i18n.language.startsWith("zh") ? "name_zh" : "name_en";
  const update = (items: GrantRow[], makePrivate = false) => {
    // Keep the choice in the parent draft when a wizard unmounts this step.
    if (tenantOption && !makePrivate && !items.length) {
      onChange({ scope: "groups", items, pendingGroupSelection: true });
      return;
    }
    const original = new Map(
      saved.items.map((row) => [row.group_id, row.action])
    );
    const unchanged =
      saved.scope === "groups" &&
      original.size === items.length &&
      items.every((row) => original.get(row.group_id) === row.action);
    onChange(unchanged ? null : { scope: "groups", items });
  };

  const picker =
    scopePicker ??
    (!readOnly && (tenantOption || (!savedGrant && saved.scope === "all")) && (
      <Radio.Group
        aria-label={t("resourceGrant.scope")}
        className="!flex flex-wrap gap-2"
        disabled={disabled}
        value={privateMode ? "private" : draft.scope}
        onChange={(event) => {
          const next = event.target.value;
          if (draft.scope === "groups" && !privateMode)
            setPreviousGroups(draft.items);
          if (next === "private") {
            update([], true);
          } else if (next === "all") {
            onChange(
              saved.scope === "all"
                ? null
                : { scope: "all", items: [], action: "view" }
            );
          } else {
            update(previousGroups ?? saved.items);
          }
        }}
      >
        {tenantOption && (
          <Radio value="private">
            {t("knowledgeBase.create.access.PRIVATE")}
          </Radio>
        )}
        <Radio value="groups">
          {tenantOption
            ? t("resourceGrant.specificGroups")
            : scopes.find((scope) => scope.code === "groups")?.[language]}
        </Radio>
        <Radio value="all">{t("resourceGrant.tenantPublic")}</Radio>
      </Radio.Group>
    ));

  return (
    <div className="flex min-w-0 flex-col gap-4">
      {(privateMode || (draft.scope === "all" && readOnly)) && picker}
      {privateMode ? (
        <p className="text-body-1 text-[var(--color-text-secondary)]">
          {t(
            resourceType === "skill"
              ? "resourceGrant.skillHelp"
              : "resourceGrant.mcpHelp"
          )}
        </p>
      ) : draft.scope === "all" && readOnly ? (
        <p>
          {t(
            draft.action === "edit"
              ? "resourceGrant.allEdit"
              : draft.action === "use"
                ? "resourceGrant.allUse"
                : "resourceGrant.tenantView"
          )}
        </p>
      ) : (
        <GrantGroupTable
          key={draft.scope}
          resourceType={resourceType}
          config={config.data}
          groupList={tree.data ?? []}
          saved={saved}
          draft={draft}
          disabled={disabled}
          readOnly={readOnly}
          compact={compact}
          scopePicker={picker}
          allowedGroupIds={allowedGroupIds}
          onChange={update}
        />
      )}
    </div>
  );
}
