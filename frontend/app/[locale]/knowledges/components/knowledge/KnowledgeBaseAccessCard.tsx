// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useLayoutEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Alert, App, Button, Card, Checkbox, Spin, Table } from "antd";
import { useTranslation } from "react-i18next";

import ResourceAccessSettings from "@/components/common/resource-grant/ResourceAccessSettings";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { useKnowledgeGrantConfirmation } from "@/hooks/knowledge/useKnowledgeGrantConfirmation";
import { usePermission } from "@/hooks/permission/usePermission";
import type { Group } from "@/services/groupService";
import knowledgeBasePollingService from "@/services/knowledgeBasePollingService";
import knowledgeBaseService from "@/services/knowledgeBaseService";
import {
  getResourceGrants,
  grantQueryKeys,
  toGrantPayload,
} from "@/services/resourceGrantService";
import type { KnowledgeBase } from "@/types/knowledgeBase";
import type { GrantDraft } from "@/types/resourceGrant";

interface KnowledgeBaseAccessCardProps {
  knowledgeBase: KnowledgeBase;
  groups: Group[];
  onChange?: (knowledgeBase: KnowledgeBase) => void;
  onAccessLost?: () => void;
}

function KnowledgeGrantList({ id }: { id: string }) {
  const { t } = useTranslation("common");
  const { data, isError, refetch } = useQuery({
    queryKey: grantQueryKeys.resource("kb", id),
    queryFn: () => getResourceGrants("kb", id),
    retry: false,
  });
  if (isError) {
    return (
      <Alert
        type="error"
        title={t("resourceGrant.loadFailed")}
        action={
          <Button onClick={() => void refetch()}>
            {t("resourceGrant.retry")}
          </Button>
        }
      />
    );
  }
  if (!data) return <Spin size="small" />;
  if (data.scope === "groups" && !data.items.length) {
    return <p>{t("knowledgeBase.create.access.PRIVATE")}</p>;
  }

  const rows =
    data.scope === "all"
      ? [
          {
            id: "all",
            name: t("resourceGrant.tenantPublic"),
            action: data.action,
          },
        ]
      : data.items.map((item) => ({
          id: String(item.group_id),
          name: item.group_path || item.group_name,
          action: item.action,
        }));
  return (
    <Table
      aria-label={t("knowledgeBase.detail.access")}
      size="small"
      tableLayout="fixed"
      pagination={false}
      rowKey="id"
      dataSource={rows}
      classNames={{
        content: "max-h-64 overflow-y-auto",
        header: { wrapper: "sticky top-0 z-10" },
      }}
      columns={[
        {
          title: t("resourceGrant.group"),
          dataIndex: "name",
          render: (name: string) => (
            <div className="[overflow-wrap:anywhere]">{name}</div>
          ),
        },
        {
          title: t("resourceGrant.permission"),
          width: 142,
          render: (_, row) =>
            row.action ? t(`resourceGrant.actions.${row.action}`) : "—",
        },
      ]}
    />
  );
}

export default function KnowledgeBaseAccessCard({
  knowledgeBase,
  groups,
  onChange,
  onAccessLost,
}: KnowledgeBaseAccessCardProps) {
  const { t } = useTranslation("common");
  const { message } = App.useApp();
  const { can } = usePermission();
  const { user } = useAuthorizationContext();
  const confirmAccessLoss = useKnowledgeGrantConfirmation(can);
  const [pendingCopy, setPendingCopy] = useState<boolean | null>(null);
  const current = useRef<{
    knowledgeBase: KnowledgeBase;
    onChange: typeof onChange;
  } | null>(null);
  useLayoutEffect(() => {
    current.current = { knowledgeBase, onChange };
    return () => {
      current.current = null;
    };
  }, [knowledgeBase, onChange]);
  const saving = pendingCopy !== null;
  const canEditKnowledgeBase =
    Boolean(onChange) &&
    knowledgeBase.permission !== "READ_ONLY" &&
    can("kb:update");
  const canManageGroups = can("kb.groups:update");
  const canEditSourceCopy =
    canEditKnowledgeBase &&
    (!knowledgeBase.source ||
      knowledgeBase.source === "nexent" ||
      knowledgeBase.source === "elasticsearch");
  const canShare =
    canEditKnowledgeBase &&
    (canManageGroups ||
      (canEditSourceCopy &&
        (knowledgeBase.permission === "CREATOR" ||
          knowledgeBase.permission === "EDIT")));
  const canViewGroups = can("group:read");
  const saveGrants = async (draft: GrantDraft, previous: GrantDraft) => {
    const confirmation = confirmAccessLoss(
      knowledgeBase.permission,
      draft,
      previous
    );
    if (confirmation) {
      const confirmed = await confirmation;
      if (!confirmed || current.current?.knowledgeBase.id !== knowledgeBase.id)
        return false as const;
    }
    await knowledgeBaseService.updateKnowledgeBase(knowledgeBase.id, {
      grant: toGrantPayload(draft),
    });
    if (confirmation && current.current?.knowledgeBase.id === knowledgeBase.id)
      onAccessLost?.();
    knowledgeBasePollingService.triggerKnowledgeBaseListUpdate(true);
  };
  const preserveSourceFile =
    pendingCopy ?? knowledgeBase.preserve_source_file !== false;
  const saveCopy = async (checked: boolean) => {
    if (saving) return;
    setPendingCopy(checked);
    const changes = { preserve_source_file: checked };
    try {
      await knowledgeBaseService.updateKnowledgeBase(knowledgeBase.id, changes);
      const active = current.current;
      if (active?.knowledgeBase.id === knowledgeBase.id) {
        active.onChange?.({ ...active.knowledgeBase, ...changes });
      }
      knowledgeBasePollingService.triggerKnowledgeBaseListUpdate(true);
      message.success(t("tenantResources.knowledgeBase.updated"));
    } catch {
      message.error(t("tenantResources.knowledgeBase.updateFailed"));
    } finally {
      if (current.current?.knowledgeBase.id === knowledgeBase.id)
        setPendingCopy(null);
    }
  };

  return (
    <Card
      size="small"
      variant="borderless"
      className="!shadow-none ring-1 ring-inset ring-gray-100 hover:ring-gray-200 focus-within:ring-gray-200"
      title={t("knowledgeBase.detail.access")}
    >
      <div className="space-y-3">
        {canShare ? (
          <ResourceAccessSettings
            key={knowledgeBase.id}
            resourceType="kb"
            resourceId={knowledgeBase.id}
            tenantId={knowledgeBase.tenant_id || user?.tenantId || null}
            allowedGroupIds={
              canManageGroups
                ? groups.map((group) => group.group_id)
                : undefined
            }
            onSave={saveGrants}
          />
        ) : canViewGroups ? (
          <KnowledgeGrantList id={knowledgeBase.id} />
        ) : (
          <p>
            {t(
              knowledgeBase.permission === "EDIT" ||
                knowledgeBase.permission === "CREATOR"
                ? "resourceGrant.actions.edit"
                : "resourceGrant.actions.view"
            )}
          </p>
        )}
        <div className="flex items-center justify-between gap-2 border-t border-[var(--color-border-separator-subtle)] pt-3">
          <div>
            <p>{t("knowledgeBase.detail.preserveSource")}</p>
            <p className="text-xs text-[var(--color-text-secondary)]">
              {t("knowledgeBase.detail.preserveSourceHint")}
            </p>
          </div>
          <Checkbox
            className="shrink-0"
            aria-label={t("knowledgeBase.detail.preserveSource")}
            checked={preserveSourceFile}
            disabled={!canEditSourceCopy || saving}
            onChange={({ target: { checked } }) => {
              if (canEditSourceCopy && checked !== preserveSourceFile) {
                void saveCopy(checked);
              }
            }}
          />
        </div>
        {saving && (
          <p
            role="status"
            className="text-xs text-[var(--color-text-secondary)]"
          >
            {t("common.saving")}
          </p>
        )}
      </div>
    </Card>
  );
}
