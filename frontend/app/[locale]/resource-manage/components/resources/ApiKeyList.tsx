// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { UserIdentity } from "@/components/auth/UserIdentity";
import { UserIdentityLabel } from "@/components/auth/UserIdentityLabel";

import React, { useMemo, useState } from "react";
import { App, Button, Table, Tag } from "antd";
import type { ColumnsType } from "antd/es/table";
import { RefreshCw, Trash2 } from "lucide-react";
import { useTranslation } from "react-i18next";

import { useApiKeyList } from "@/hooks/user/useApiKeyList";
import { useTablePageSize } from "@/hooks/useTablePageSize";
import { PAGE_SIZE_OPTIONS, PAGE_SIZE_SELECT_PROPS } from "@/lib/pagination";
import {
  refreshTenantApiKey,
  revokeTenantApiKeys,
  type TenantApiKey,
} from "@/services/apiKeyService";

function formatTime(value?: string | null): string {
  if (!value) return "-";
  return new Date(value).toLocaleString();
}

export default function ApiKeyList({
  tenantId,
  readOnly = false,
}: {
  tenantId: string | null;
  readOnly?: boolean;
}) {
  const { t } = useTranslation("common");
  const { message, modal } = App.useApp();
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useTablePageSize("resource-manage.api-keys");
  const [pendingUserId, setPendingUserId] = useState<string | null>(null);
  const { data, isLoading, refetch } = useApiKeyList(tenantId, page, pageSize);

  const refreshKey = async (record: TenantApiKey) => {
    setPendingUserId(record.user_id);
    try {
      const result = await refreshTenantApiKey(record.user_id);
      await refetch();
      modal.success({
        title: t("tenantResources.apiKeys.refreshSuccess"),
        content: <code className="block break-all mt-3">{result.api_key}</code>,
      });
    } catch (error: any) {
      message.error(
        error?.message || t("tenantResources.apiKeys.refreshFailed")
      );
    } finally {
      setPendingUserId(null);
    }
  };

  const revokeKey = async (record: TenantApiKey) => {
    setPendingUserId(record.user_id);
    try {
      await revokeTenantApiKeys(record.user_id);
      message.success(t("tenantResources.apiKeys.revokeSuccess"));
      await refetch();
    } catch (error: any) {
      message.error(
        error?.message || t("tenantResources.apiKeys.revokeFailed")
      );
    } finally {
      setPendingUserId(null);
    }
  };

  const columns: ColumnsType<TenantApiKey> = useMemo(
    () => [
      {
        title: t("tenantResources.apiKeys.key"),
        dataIndex: "access_key",
        key: "access_key",
        width: 320,
        render: (key: string) => (
          <code className="whitespace-nowrap">{readOnly ? "—" : key}</code>
        ),
      },
      {
        title: (
          <UserIdentityLabel
            emailLabelKey="tenantResources.apiKeys.ownerEmail"
            usernameLabelKey="tenantResources.apiKeys.ownerUsername"
          />
        ),
        dataIndex: "owner_email",
        key: "owner_email",
        render: (value: string | null | undefined, record: TenantApiKey) =>
          value ? (
            <UserIdentity
              casUsername={record.owner_cas_username}
              fallback={value || t("tenantResources.apiKeys.virtualApiAccount")}
            />
          ) : (
            <span className="text-gray-400">
              <UserIdentity
                casUsername={record.owner_cas_username}
                fallback={t("tenantResources.apiKeys.virtualApiAccount")}
              />
            </span>
          ),
      },
      {
        title: t("tenantResources.apiKeys.ownerRole"),
        dataIndex: "owner_role",
        key: "owner_role",
        width: 120,
        render: (role?: string | null, record?: { owner_role_name?: string | null }) => {
          if (!role) return "-";
          const normalizedRole = role === "SU" ? "SUPER_ADMIN" : role;
          const roleLabels: Record<string, string> = {
            SUPER_ADMIN: t("user.role.superAdmin"),
            ADMIN: t("user.role.admin"),
            DEV: t("user.role.dev"),
            USER: t("user.role.user"),
            ASSET_OWNER: t("user.role.assetOwner"),
          };
          const color =
            normalizedRole === "SUPER_ADMIN"
              ? "magenta"
              : normalizedRole === "ADMIN"
                ? "purple"
                : normalizedRole === "DEV"
                  ? "cyan"
                  : normalizedRole === "USER"
                    ? "blue"
                    : normalizedRole === "ASSET_OWNER"
                      ? "gold"
                      : "gray";
          const display = roleLabels[normalizedRole] || record?.owner_role_name || role;
          const finalColor = roleLabels[normalizedRole] ? color : "blue";
          return <Tag color={finalColor}>{display}</Tag>;
        },
      },
      {
        title: (
          <UserIdentityLabel
            emailLabelKey="tenantResources.apiKeys.creatorEmail"
            usernameLabelKey="tenantResources.apiKeys.creatorUsername"
          />
        ),
        dataIndex: "creator_email",
        key: "creator_email",
        render: (value: string | null | undefined, record: TenantApiKey) => (
          <UserIdentity
            casUsername={record.creator_cas_username}
            fallback={value || "-"}
          />
        ),
      },
      {
        title: t("tenantResources.apiKeys.createdAt"),
        dataIndex: "create_time",
        key: "create_time",
        width: 160,
        render: formatTime,
      },
      {
        title: t("tenantResources.apiKeys.lastUsedAt"),
        dataIndex: "last_used_time",
        key: "last_used_time",
        width: 160,
        render: (value?: string | null) =>
          value ? (
            formatTime(value)
          ) : (
            <span className="text-gray-400">
              {t("tenantResources.apiKeys.neverUsed")}
            </span>
          ),
      },
      {
        title: (
          <span className="whitespace-nowrap">
            {t("tenantResources.apiKeys.usageCount")}
          </span>
        ),
        dataIndex: "total_usage_count",
        key: "total_usage_count",
        width: 130,
      },
      {
        title: t("common.actions"),
        key: "actions",
        width: 100,
        render: (_, record) => (
          <div className="flex items-center gap-1">
            <Button
              type="text"
              size="small"
              loading={pendingUserId === record.user_id}
              icon={<RefreshCw className="h-4 w-4" />}
              onClick={() =>
                modal.confirm({
                  title: t("tenantResources.apiKeys.confirmRefresh"),
                  content: t("tenantResources.apiKeys.affectsAll"),
                  centered: true,
                  okText: t("common.confirm"),
                  cancelText: t("common.cancel"),
                  onOk: () => refreshKey(record),
                })
              }
            />
            <Button
              type="text"
              danger
              size="small"
              disabled={pendingUserId === record.user_id}
              icon={<Trash2 className="h-4 w-4" />}
              onClick={() =>
                modal.confirm({
                  title: t("tenantResources.apiKeys.confirmRevoke"),
                  content: t("tenantResources.apiKeys.affectsAll"),
                  centered: true,
                  okText: t("common.confirm"),
                  cancelText: t("common.cancel"),
                  okButtonProps: { danger: true },
                  onOk: () => revokeKey(record),
                })
              }
            />
          </div>
        ),
      },
    ],
    [pendingUserId, readOnly, t]
  );
  const visibleColumns = readOnly
    ? columns.filter((column) => column.key !== "actions")
    : columns;

  return (
    <Table
      dataSource={data?.items ?? []}
      columns={visibleColumns}
      rowKey="token_id"
      loading={isLoading}
      pagination={{
        current: page,
        pageSize,
        total: data?.total ?? 0,
        showSizeChanger: PAGE_SIZE_SELECT_PROPS,
        pageSizeOptions: PAGE_SIZE_OPTIONS,
        onChange: (nextPage, nextPageSize) => {
          // A new page size restarts from page 1.
          if (nextPageSize !== pageSize) {
            setPageSize(nextPageSize);
            setPage(1);
          } else {
            setPage(nextPage);
          }
        },
      }}
      scroll={{ x: 1450, y: "calc(100vh - 480px)" }}
    />
  );
}
