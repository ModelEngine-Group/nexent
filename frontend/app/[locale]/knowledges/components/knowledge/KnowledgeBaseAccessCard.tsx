// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useLayoutEffect, useRef, useState } from "react";
import { DownOutlined } from "@ant-design/icons";
import { App, Card, Checkbox, Select, Tag } from "antd";
import { useTranslation } from "react-i18next";

import { buildGroupSelectOptions } from "@/hooks/group/buildGroupSelectOptions";
import { usePermission } from "@/hooks/permission/usePermission";
import type { Group } from "@/services/groupService";
import knowledgeBasePollingService from "@/services/knowledgeBasePollingService";
import knowledgeBaseService from "@/services/knowledgeBaseService";
import type { KnowledgeBase } from "@/types/knowledgeBase";

interface KnowledgeBaseAccessCardProps {
  knowledgeBase: KnowledgeBase;
  groups: Group[];
  allGroups: Group[];
  onChange?: (knowledgeBase: KnowledgeBase) => void;
}

interface AccessSettings {
  permission: string;
  groupIds: number[];
}

type PendingSettings =
  | { access: AccessSettings }
  | { preserveSourceFile: boolean };

const groupPermissions = ["EDIT", "READ_ONLY", "PRIVATE"];

export default function KnowledgeBaseAccessCard({
  knowledgeBase,
  groups,
  allGroups,
  onChange,
}: KnowledgeBaseAccessCardProps) {
  const { t } = useTranslation("common");
  const { message } = App.useApp();
  const { can } = usePermission();
  const [pending, setPending] = useState<PendingSettings | null>(null);
  const [groupDraft, setGroupDraft] = useState<{
    knowledgeBaseId: KnowledgeBase["id"];
    ids: number[];
  } | null>(null);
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
  const saving = pending !== null;
  const canEditKnowledgeBase =
    Boolean(onChange) &&
    knowledgeBase.permission !== "READ_ONLY" &&
    can("kb:update");
  const canEdit = canEditKnowledgeBase && can("kb.groups:update");
  const canEditSourceCopy =
    canEditKnowledgeBase &&
    (!knowledgeBase.source ||
      knowledgeBase.source === "nexent" ||
      knowledgeBase.source === "elasticsearch");
  const canViewGroups = can("group:read");
  const savedPermission = knowledgeBase.ingroup_permission || "READ_ONLY";
  const savedGroups = knowledgeBase.group_ids ?? [];
  const pendingAccess =
    canEdit && pending && "access" in pending ? pending.access : null;
  const { permission, groupIds: persistedGroupIds } = pendingAccess ?? {
    permission: savedPermission,
    groupIds: savedPermission === "PRIVATE" ? [] : savedGroups,
  };
  const preserveSourceFile =
    pending && "preserveSourceFile" in pending
      ? pending.preserveSourceFile
      : knowledgeBase.preserve_source_file !== false;
  const isPrivate = permission === "PRIVATE";
  const activeDraft =
    canEdit && !isPrivate && groupDraft?.knowledgeBaseId === knowledgeBase.id
      ? groupDraft
      : null;
  const groupIds = activeDraft?.ids ?? persistedGroupIds;
  const groupOptions = buildGroupSelectOptions({
    groups: canEdit
      ? groups
      : allGroups.filter((group) => groupIds.includes(group.group_id)),
    allGroups,
    selectedGroupIds: groupIds,
    deletedGroupLabel: t("group.deleted"),
  });
  const selectableIds = new Set(groupOptions.map(({ value }) => value));
  const selectedGroups = groupIds.filter((id) => selectableIds.has(id));

  const save = (next: AccessSettings) => {
    if (!canEdit || saving) return;
    const permissionChanged = next.permission !== savedPermission;
    const groupsChanged =
      next.groupIds.length !== savedGroups.length ||
      next.groupIds.some((id) => !savedGroups.includes(id));
    if (!permissionChanged && !groupsChanged) return;

    const changes = {
      ...(permissionChanged && { ingroup_permission: next.permission }),
      ...((groupsChanged || next.permission === "PRIVATE") && {
        group_ids: next.groupIds,
      }),
    };
    void saveChanges(changes, { access: next });
  };

  const saveChanges = async (
    changes: Parameters<typeof knowledgeBaseService.updateKnowledgeBase>[1],
    next: PendingSettings
  ) => {
    if (saving) return;
    setPending(next);
    try {
      await knowledgeBaseService.updateKnowledgeBase(knowledgeBase.id, changes);
      const active = current.current;
      if (active?.knowledgeBase.id === knowledgeBase.id) {
        active.onChange?.({ ...active.knowledgeBase, ...changes });
      }
      knowledgeBasePollingService.triggerKnowledgeBaseListUpdate(true);
      message.success(t("tenantResources.knowledgeBase.updated"));
    } catch (error) {
      message.error(
        error instanceof Error
          ? error.message
          : t("tenantResources.knowledgeBase.updateFailed")
      );
    } finally {
      if (current.current?.knowledgeBase.id === knowledgeBase.id)
        setPending(null);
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
        <div className="space-y-1">
          <div className="text-xs text-[var(--color-text-secondary)]">
            {t("knowledgeBase.create.field.permission")}
          </div>
          {canEdit ? (
            <Select
              aria-label={t("knowledgeBase.create.field.permission")}
              className="w-full"
              value={permission}
              disabled={saving}
              options={groupPermissions.map((value) => ({
                value,
                label: t(`knowledgeBase.ingroup.permission.${value}`),
              }))}
              onChange={(value) =>
                void save({
                  permission: value,
                  groupIds: value === "PRIVATE" ? [] : groupIds,
                })
              }
            />
          ) : (
            <div>{t(`knowledgeBase.ingroup.permission.${permission}`)}</div>
          )}
        </div>
        {canViewGroups && (
          <div className="space-y-1">
            <div className="flex flex-wrap justify-between gap-1 text-xs text-[var(--color-text-secondary)]">
              <span>{t("knowledgeBase.create.field.groups")}</span>
              {canEdit && !isPrivate && groupOptions.length > 0 && (
                <span>
                  {t("knowledgeBase.detail.groupsSelected", {
                    selected: selectedGroups.length,
                    total: groupOptions.length,
                  })}
                </span>
              )}
            </div>
            {isPrivate || groupOptions.length === 0 ? (
              <span className="text-sm text-[var(--color-text-secondary)]">
                {t("knowledgeBase.create.permission.groupPlaceholder")}
              </span>
            ) : canEdit ? (
              <Select<number[]>
                aria-label={t("knowledgeBase.create.field.groups")}
                className="w-full"
                mode="multiple"
                showSearch={{ optionFilterProp: "label" }}
                suffixIcon={<DownOutlined />}
                placeholder={t("knowledgeBase.create.field.groups")}
                options={groupOptions}
                value={selectedGroups}
                disabled={saving}
                onOpenChange={(open) => {
                  if (open) {
                    setGroupDraft({ knowledgeBaseId: knowledgeBase.id, ids: groupIds });
                  } else if (activeDraft) {
                    setGroupDraft(null);
                    void save({ permission, groupIds: activeDraft.ids });
                  }
                }}
                onChange={(values) => {
                  const ids = [
                    ...groupIds.filter((id) => !selectableIds.has(id)),
                    ...values,
                  ];
                  if (activeDraft) {
                    setGroupDraft({ ...activeDraft, ids });
                  } else {
                    void save({ permission, groupIds: ids });
                  }
                }}
              />
            ) : (
              <div className="flex flex-wrap gap-1.5">
                {groupOptions.map(({ value, label }) => (
                  <Tag key={value}>{label}</Tag>
                ))}
              </div>
            )}
          </div>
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
                void saveChanges(
                  { preserve_source_file: checked },
                  { preserveSourceFile: checked }
                );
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
