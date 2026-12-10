// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useQuery } from "@tanstack/react-query";
import { Alert, Button, Table } from "antd";
import { useTranslation } from "react-i18next";
import {
  getGroupGrants,
  grantQueryKeys,
} from "@/services/resourceGrantService";
import type { GroupGrantResource } from "@/types/resourceGrant";

export function GroupResourceGrants({
  tenantId,
  groupId,
}: {
  tenantId: string;
  groupId: number;
}) {
  const { t } = useTranslation("common");
  const query = useQuery({
    queryKey: grantQueryKeys.group(tenantId, groupId),
    queryFn: () => getGroupGrants(tenantId, groupId),
    retry: false,
  });
  if (query.isError) {
    return (
      <Alert
        type="error"
        showIcon
        title={t("resourceGrant.loadFailed")}
        action={
          <Button onClick={() => void query.refetch()}>
            {t("resourceGrant.retry")}
          </Button>
        }
      />
    );
  }
  return (
    <Table<GroupGrantResource>
      size="small"
      loading={query.isPending}
      rowKey={(row) => `${row.resource_type}:${row.resource_id}`}
      dataSource={query.data ?? []}
      pagination={false}
      locale={{ emptyText: t("resourceGrant.noGrantedResources") }}
      columns={[
        {
          title: t("resourceGrant.resourceType"),
          render: (_, row) => t(`resourceGrant.types.${row.resource_type}`),
        },
        { title: t("common.name"), dataIndex: "resource_name" },
        {
          title: t("resourceGrant.permission"),
          render: (_, row) => t(`resourceGrant.actions.${row.action}`),
        },
      ]}
    />
  );
}
