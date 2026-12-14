// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { Button, Checkbox, InputNumber, Radio, Segmented, Select } from "antd";
import { Lock, Users } from "lucide-react";
import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Can } from "@/components/permission/Can";
import type { Group } from "@/services/groupService";

const permissions = [
  { value: "PRIVATE", icon: Lock },
  { value: "READ_ONLY", icon: Users },
  { value: "EDIT", icon: Users },
] as const;

const quotaUnits = { GB: 1024 ** 3, MB: 1024 ** 2 };
const optionListClassName =
  "!flex w-full flex-col !gap-0 divide-y divide-[var(--color-border-separator)] overflow-hidden rounded-lg border border-[var(--color-border-separator)]";
const optionRowClassName =
  "!m-0 h-14 w-full shrink-0 !items-center !gap-2 !px-3 [&>span:last-child]:min-w-0 [&>span:last-child]:flex-1";
// Selected rows use a lighter tint than the brand selection blue
// (`--color-select`, #E6F2FD) so the highlight reads as a soft light blue.
const selectedOptionRowClassName = "bg-[#f2f8fe]";

interface KnowledgeBaseCreateSettingsProps {
  preserveSourceFile: boolean;
  onPreserveSourceFileChange?: (preserve: boolean) => void;
  quotaLimitBytes?: number | null;
  onQuotaLimitBytesChange?: (bytes: number | null) => void;
  grantField?: ReactNode;
  permission?: string;
  onPermissionChange?: (permission: string) => void;
  groups: Group[];
  selectedGroupIds: number[];
  onGroupsChange: (ids: number[]) => void;
}

export default function KnowledgeBaseCreateSettings({
  preserveSourceFile,
  onPreserveSourceFileChange,
  quotaLimitBytes,
  onQuotaLimitBytesChange,
  grantField,
  permission,
  onPermissionChange,
  groups,
  selectedGroupIds,
  onGroupsChange,
}: KnowledgeBaseCreateSettingsProps) {
  const { t } = useTranslation();
  const [quotaUnit, setQuotaUnit] = useState<keyof typeof quotaUnits>("GB");
  const selectedGroups = groups.filter((group) =>
    selectedGroupIds.includes(group.group_id)
  );
  const allSelected =
    groups.length > 0 && selectedGroups.length === groups.length;
  const copyLabel = t("knowledgeBase.create.field.preserve");
  const quotaLabel = t("knowledgeBase.create.field.quota");
  const groupLabel = t("knowledgeBase.create.field.groups");

  return (
    <>
      <section className="space-y-4 border-t border-[var(--color-border-separator)] px-6 py-5">
        <div className="grid gap-1">
          <h3 className="text-body-3 font-semibold">
            {t("knowledgeBase.create.advancedSettings")}
          </h3>
          <p className="text-body-1 text-[var(--color-text-secondary)]">
            {t("knowledgeBase.create.storageHint")}
          </p>
        </div>
        {onPreserveSourceFileChange && (
          <div className="grid gap-2">
            <label htmlFor="kb-create-copy" className="text-body-2 font-medium">
              {copyLabel} <span className="text-[var(--color-error)]">*</span>
            </label>
            <Select
              id="kb-create-copy"
              className="!h-8 w-full"
              size="middle"
              value={preserveSourceFile ? "original" : "chunks"}
              onChange={(value) =>
                onPreserveSourceFileChange(value === "original")
              }
              aria-describedby="kb-create-copy-hint"
              options={[
                {
                  value: "original",
                  label: t("knowledgeBase.create.preserveSourceFile"),
                },
                {
                  value: "chunks",
                  label: t("knowledgeBase.create.chunksOnly"),
                },
              ]}
            />
            <p
              id="kb-create-copy-hint"
              className="text-body-1 text-[var(--color-text-secondary)]"
            >
              {t("knowledgeBase.create.copyHint")}
            </p>
          </div>
        )}
        {onQuotaLimitBytesChange && (
          <div className="grid gap-2">
            <label htmlFor="kb-create-quota" className="text-body-2 font-medium">
              {quotaLabel}{" "}
              <span className="text-body-1 font-normal text-[var(--color-text-secondary)]">
                {t("knowledgeBase.create.optional")}
              </span>
            </label>
            <div className="flex flex-wrap items-center gap-2">
              <InputNumber
                id="kb-create-quota"
                size="middle"
                className="!h-8 w-40"
                min={0}
                value={
                  quotaLimitBytes == null
                    ? null
                    : quotaLimitBytes / quotaUnits[quotaUnit]
                }
                onChange={(value) =>
                  onQuotaLimitBytesChange(
                    value == null
                      ? null
                      : Math.round(value * quotaUnits[quotaUnit])
                  )
                }
                placeholder={t("quota.unlimited")}
                aria-describedby="kb-create-quota-hint"
              />
              <Segmented
                aria-label={t("knowledgeBase.create.quotaUnit")}
                className="!h-8"
                size="middle"
                options={["GB", "MB"]}
                value={quotaUnit}
                onChange={setQuotaUnit}
              />
            </div>
            <p
              id="kb-create-quota-hint"
              className="text-body-1 text-[var(--color-text-secondary)]"
            >
              {t("knowledgeBase.create.quotaHint")}
            </p>
          </div>
        )}
      </section>

      {grantField ?? (<Can permission="kb.groups:update">
        <section className="space-y-4 border-t border-[var(--color-border-separator)] px-6 py-5">
          <div>
            <h3 id="kb-create-access" className="text-body-3 font-semibold">
              {t("knowledgeBase.detail.access")}
            </h3>
            <p className="text-body-1 text-[var(--color-text-secondary)]">
              {t("knowledgeBase.create.accessHint")}
            </p>
          </div>
          <Radio.Group
            aria-labelledby="kb-create-access"
            value={permission}
            onChange={(event) => onPermissionChange?.(event.target.value)}
            className={optionListClassName}
          >
            {permissions.map(({ value, icon: Icon }) => (
              <Radio
                key={value}
                value={value}
                className={`${optionRowClassName} ${permission === value ? selectedOptionRowClassName : ""}`}
              >
                <span className="flex items-center gap-3">
                  <Icon
                    size={17}
                    aria-hidden
                    className="shrink-0 text-[var(--color-text-secondary)]"
                  />
                  <span className="min-w-0">
                    <span className="block truncate text-body-2">
                      {t(`knowledgeBase.create.access.${value}`)}
                    </span>
                    <span
                      className="block truncate text-body-1 text-[var(--color-text-secondary)]"
                      title={t(`knowledgeBase.create.access.${value}.hint`)}
                    >
                      {t(`knowledgeBase.create.access.${value}.hint`)}
                    </span>
                  </span>
                </span>
              </Radio>
            ))}
          </Radio.Group>
          {permission !== "PRIVATE" && (
            <div className="space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <span id="kb-create-groups" className="text-body-2 font-medium">
                    {groupLabel}
                  </span>{" "}
                  <span className="text-body-1 text-[var(--color-text-secondary)]">
                    {t("knowledgeBase.create.groupsSelected", {
                      selected: selectedGroups.length,
                      total: groups.length,
                    })}
                  </span>
                </div>
                <Button
                  type="link"
                  size="small"
                  disabled={groups.length === 0}
                  onClick={() =>
                    onGroupsChange(
                      allSelected ? [] : groups.map((group) => group.group_id)
                    )
                  }
                >
                  {t(allSelected ? "common.deselectAll" : "common.selectAll")}
                </Button>
              </div>
              {selectedGroups.length === 0 && (
                <p className="text-body-1 text-[var(--color-text-secondary)]">
                  {t("knowledgeBase.create.defaultGroupHint")}
                </p>
              )}
              {groups.length > 0 && (
                <Checkbox.Group
                  aria-labelledby="kb-create-groups"
                  value={selectedGroups.map((group) => group.group_id)}
                  onChange={onGroupsChange}
                  className={optionListClassName}
                >
                  {groups.map((group) => (
                    <Checkbox
                      key={group.group_id}
                      value={group.group_id}
                      className={`${optionRowClassName} ${selectedGroupIds.includes(group.group_id) ? selectedOptionRowClassName : ""}`}
                    >
                      <span className="flex items-center justify-between gap-3">
                        <span className="min-w-0">
                          <span
                            className="block truncate text-body-2"
                            title={group.group_name}
                          >
                            {group.group_name}
                          </span>
                          {group.group_description && (
                            <span
                              className="block truncate text-body-1 text-[var(--color-text-secondary)]"
                              title={group.group_description}
                            >
                              {group.group_description}
                            </span>
                          )}
                        </span>
                        {group.user_count != null && (
                          <span className="shrink-0 text-body-1 text-[var(--color-text-secondary)]">
                            {t("knowledgeBase.create.groupMembers", {
                              count: group.user_count,
                            })}
                          </span>
                        )}
                      </span>
                    </Checkbox>
                  ))}
                </Checkbox.Group>
              )}
            </div>
          )}
        </section>
      </Can>)}
    </>
  );
}
