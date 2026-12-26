// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"use client";

import { useState } from "react";
import { Alert, Empty, Spin, Button } from "antd";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";

import { Boxes, FileText } from "lucide-react";
import TagDefinitionManagementPanel from "@/components/tag/TagDefinitionManagementPanel";
import { tagManagementApi } from "@/services/tagManagementService";

interface TagListProps {
  tenantId: string;
}

export default function TagList({ tenantId }: TagListProps) {
  const { t } = useTranslation("common");
  const { user, hasPermission } = useAuthorizationContext();

  // Tag APIs resolve the tenant from authentication, not a request parameter.
  if (!user?.tenantId || user.tenantId !== tenantId) {
    return (
      <Alert
        type="info"
        showIcon
        title={t("tagManagement.currentTenantOnly")}
      />
    );
  }

  const canManage = hasPermission("tag_library:edit");

  return (
    <TenantTagList
      key={tenantId}
      tenantId={tenantId}
      canManage={canManage}
      canCreate={hasPermission("tag_library:create")}
      canDelete={hasPermission("tag_library:delete")}
    />
  );
}

function TenantTagList({
  tenantId,
  canManage,
  canCreate,
  canDelete,
}: TagListProps & {
  canManage: boolean;
  canCreate: boolean;
  canDelete: boolean;
}) {
  const { t } = useTranslation("common");
  const [selectedLibraryId, setSelectedLibraryId] = useState<number | null>(
    null
  );
  const {
    data: libraries,
    isPending,
    error,
    refetch,
  } = useQuery({
    queryKey: ["tagLibraries", tenantId],
    queryFn: () => tagManagementApi.listLibraries(),
  });
  const library =
    libraries?.find((item) => item.bucket_id === selectedLibraryId) ??
    libraries?.find((item) => item.bucket_key === "default_resource") ??
    libraries?.[0];

  if (isPending) {
    return (
      <div className="flex min-h-40 items-center justify-center">
        <Spin />
      </div>
    );
  }
  if (error) {
    return (
      <Alert
        type="error"
        showIcon
        title={error.message}
        action={
          <Button onClick={() => void refetch()}>{t("common.retry")}</Button>
        }
      />
    );
  }
  if (!library)
    return <Empty description={t("tagManagement.empty.noLibraries")} />;

  return (
    <div className="h-full min-h-0 overflow-auto pb-4 [scrollbar-gutter:stable]">
      <div className="grid items-start gap-4 md:grid-cols-[14rem_minmax(0,1fr)]">
        <nav
          aria-label={t("tagManagement.library")}
          className="rounded-xl border border-[var(--color-border-separator)] bg-background p-2 md:sticky md:top-0"
        >
          <div className="px-2 pb-2 pt-1 text-xs text-[var(--color-text-secondary)]">
            {t("tagManagement.library")}
          </div>
          <div className="flex flex-wrap gap-1 md:flex-col">
            {libraries?.map((item) => {
              const active = library.bucket_id === item.bucket_id;
              const Icon =
                item.bucket_key === "knowledge_content" ? FileText : Boxes;
              return (
                <button
                  key={item.bucket_id}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setSelectedLibraryId(item.bucket_id)}
                  className={`flex min-h-9 items-center gap-2 rounded-lg px-2 text-left text-sm transition-colors ${active ? "bg-primary/10 text-primary" : "hover:bg-muted"}`}
                >
                  <Icon size={16} aria-hidden className="shrink-0" />
                  {t(`tagManagement.libraries.${item.bucket_key}`, {
                    defaultValue: item.bucket_name,
                  })}
                  <span
                    aria-hidden
                    className="ml-auto text-xs tabular-nums text-[var(--color-text-secondary)]"
                  >
                    {item.definition_count}
                  </span>
                </button>
              );
            })}
          </div>
        </nav>
        <div className="min-w-0 rounded-xl border border-[var(--color-border-separator)] bg-background">
          <TagDefinitionManagementPanel
            key={library.bucket_id}
            bucketId={library.bucket_id}
            library={library.bucket_key}
            capacity={library.definition_capacity}
            onDefinitionCountChange={() => void refetch()}
            canManage={canManage}
            canCreate={canCreate}
            canDelete={canDelete}
          />
        </div>
      </div>
    </div>
  );
}
