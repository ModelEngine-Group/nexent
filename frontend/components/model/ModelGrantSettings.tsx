// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Alert, Button, Radio, Spin } from "antd";
import { useTranslation } from "react-i18next";

import ResourceGrantTable from "@/components/common/resource-grant/ResourceGrantTable";
import {
  getResourceGrants,
  grantQueryKeys,
} from "@/services/resourceGrantService";
import type { GrantDraft } from "@/types/resourceGrant";

const EVERYONE: GrantDraft = { scope: "all", items: [] };
const NO_GROUPS: GrantDraft = { scope: "groups", items: [] };

interface ModelGrantSettingsProps {
  tenantId?: string | null;
  resourceId?: string;
  value?: GrantDraft;
  disabled: boolean;
  onChange: (grant: GrantDraft | undefined) => void;
}

export function ModelGrantSettings({
  tenantId,
  resourceId,
  value,
  disabled,
  onChange,
}: ModelGrantSettingsProps) {
  const { t } = useTranslation("common");
  const [previousGroups, setPreviousGroups] = useState<GrantDraft>();
  const existing = useQuery({
    queryKey: [...grantQueryKeys.resource("model", resourceId), tenantId],
    queryFn: () =>
      getResourceGrants("model", resourceId!, tenantId ?? undefined),
    enabled: !!resourceId && !!tenantId,
    retry: false,
  });
  const saved = resourceId ? existing.data : EVERYONE;
  if (!tenantId || (existing.isError && !saved)) {
    return (
      <Alert
        type="error"
        showIcon
        title={t("resourceGrant.loadFailed")}
        action={
          tenantId && (
            <Button onClick={() => void existing.refetch()}>
              {t("resourceGrant.retry")}
            </Button>
          )
        }
      />
    );
  }
  if (!saved) return <Spin />;

  const draft = value ?? saved;
  const changeScope = (scope: GrantDraft["scope"]) => {
    if (scope === "all") {
      setPreviousGroups(draft);
      onChange(saved.scope === "all" ? undefined : EVERYONE);
    } else {
      // Returning to the persisted choice should leave the model patch untouched.
      const groups =
        previousGroups ?? (saved.scope === "groups" ? saved : NO_GROUPS);
      onChange(groups === saved ? undefined : groups);
    }
  };

  return (
    <section
      className="min-w-0 space-y-3"
      aria-label={t("resourceGrant.scope")}
    >
      <ResourceGrantTable
        resourceType="model"
        scopePicker={
          <div className="flex flex-wrap items-center gap-4">
            <span className="text-sm font-medium">
              {t("resourceGrant.scope")}
            </span>
            <Radio.Group
              aria-label={t("resourceGrant.scope")}
              className="!flex flex-wrap gap-2"
              disabled={disabled}
              value={draft.scope}
              onChange={(event) => changeScope(event.target.value)}
            >
              <Radio value="all">{t("resourceGrant.tenantPublic")}</Radio>
              <Radio value="groups">{t("resourceGrant.specificGroups")}</Radio>
            </Radio.Group>
          </div>
        }
        tenantId={tenantId}
        savedGrant={saved}
        value={draft}
        disabled={disabled}
        readOnly={false}
        onChange={(next) => onChange(next ?? undefined)}
      />
    </section>
  );
}
