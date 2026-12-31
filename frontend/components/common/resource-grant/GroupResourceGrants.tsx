// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Alert, Button, Input, Table, theme } from "antd";
import {
  ArrowRight,
  BookOpen,
  Bot,
  ChevronDown,
  ChevronRight,
  Cpu,
  Database,
  Plug,
  Search,
  Sparkles,
  type LucideIcon,
} from "lucide-react";
import { useTranslation } from "react-i18next";
import {
  getGroupGrants,
  grantQueryKeys,
} from "@/services/resourceGrantService";
import type {
  GrantResourceType,
  GroupGrantResource,
} from "@/types/resourceGrant";

const PAGE_SIZES = [10, 20, 50];
const PREVIEW_SIZE = 5;
const TYPE_ICONS = {
  agent: Bot,
  skill: Sparkles,
  model: Cpu,
  mcp: Plug,
  kb: BookOpen,
  aidp_kb: Database,
} satisfies Record<GrantResourceType, LucideIcon>;
const TYPE_ORDER = Object.keys(TYPE_ICONS) as GrantResourceType[];
type Filter = "all" | GrantResourceType;
type ResourceRow =
  | GroupGrantResource
  | {
      kind: "section" | "more";
      resource_type: GrantResourceType;
      count: number;
    };

interface GroupGrantProps {
  tenantId: string;
  groupId: number;
}

function useGroupGrants(
  { tenantId, groupId }: GroupGrantProps,
  enabled = true
) {
  return useQuery({
    queryKey: grantQueryKeys.group(tenantId, groupId),
    queryFn: () => getGroupGrants(tenantId, groupId),
    enabled,
    retry: false,
  });
}

export function GroupGrantCount(props: GroupGrantProps) {
  const { t } = useTranslation("common");
  // The label observes the same query without loading the resource tab early.
  const grants = useGroupGrants(props, false);
  return grants.isSuccess
    ? t("tenantResources.groups.tabCount", { count: grants.data.length })
    : null;
}

export function GroupResourceGrants(props: GroupGrantProps) {
  const { t } = useTranslation("common");
  const [pageSize, setPageSize] = useState(PAGE_SIZES[0]);
  const query = useGroupGrants(props);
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
    <GrantedResourceTable
      key={`${props.tenantId}:${props.groupId}`}
      resources={query.data ?? []}
      loading={query.isPending}
      pageSize={pageSize}
      onPageSizeChange={setPageSize}
    />
  );
}

function GrantedResourceTable({
  resources,
  loading,
  pageSize,
  onPageSizeChange,
}: {
  resources: GroupGrantResource[];
  loading: boolean;
  pageSize: number;
  onPageSizeChange: (size: number) => void;
}) {
  const { t } = useTranslation("common");
  const { token } = theme.useToken();
  const toolbar = useRef<HTMLDivElement>(null);
  const [filter, setFilter] = useState<Filter>("all");
  const [collapsed, setCollapsed] = useState<GrantResourceType[]>([]);
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const term = search.trim().toLowerCase();
  const byType = useMemo(() => {
    const groups = new Map<GrantResourceType, GroupGrantResource[]>();
    for (const resource of resources) {
      const type = resource.resource_type;
      // Keep the filter available even when the current search has no matches.
      if (!groups.has(type)) groups.set(type, []);
      if (!term || resource.resource_name.toLowerCase().includes(term)) {
        groups.get(type)!.push(resource);
      }
    }
    return groups;
  }, [resources, term]);
  const types = TYPE_ORDER.filter((type) => byType.has(type));
  const active = filter !== "all" && byType.has(filter) ? filter : "all";
  const total = types.reduce((sum, type) => sum + byType.get(type)!.length, 0);
  const selectFilter = (type: Filter) => {
    setFilter(type);
    setPage(1);
  };

  const rows: ResourceRow[] = [];
  if (active === "all") {
    for (const type of types) {
      const items = byType.get(type)!;
      if (!items.length) continue;
      const summary = { resource_type: type, count: items.length };
      rows.push({ kind: "section", ...summary });
      if (collapsed.includes(type)) continue;
      rows.push(...items.slice(0, PREVIEW_SIZE));
      if (items.length > PREVIEW_SIZE) rows.push({ kind: "more", ...summary });
    }
  } else {
    rows.push(...byType.get(active)!);
  }

  function renderName(row: ResourceRow) {
    if (!("kind" in row)) {
      return (
        <div className={active === "all" ? "pl-5 break-words" : "break-words"}>
          {row.resource_name}
        </div>
      );
    }
    const type = row.resource_type;
    const name = t(`resourceGrant.types.${type}`);
    if (row.kind === "more") {
      return (
        <Button
          type="link"
          className="!ml-9 !px-0"
          icon={<ArrowRight size={14} aria-hidden />}
          iconPlacement="end"
          onClick={() => {
            selectFilter(type);
            toolbar.current?.scrollIntoView?.({ block: "nearest" });
          }}
        >
          {t("resourceGrant.viewAllOfType", { type: name, count: row.count })}
        </Button>
      );
    }
    const expanded = !collapsed.includes(type);
    const Chevron = expanded ? ChevronDown : ChevronRight;
    const Icon = TYPE_ICONS[type];
    return (
      <button
        type="button"
        className="flex w-full cursor-pointer items-center gap-2 px-2 py-2 text-left"
        aria-expanded={expanded}
        onClick={() =>
          setCollapsed((previous) =>
            expanded
              ? [...previous, type]
              : previous.filter((item) => item !== type)
          )
        }
      >
        <Chevron size={16} color={token.colorTextSecondary} aria-hidden />
        <span
          className="flex size-6 items-center justify-center rounded-md"
          style={{
            backgroundColor: token.colorPrimaryBg,
            color: token.colorPrimary,
          }}
        >
          <Icon size={14} aria-hidden />
        </span>
        <span className="font-semibold">{name}</span>
        <span
          className="rounded-full px-2 text-xs"
          style={{
            backgroundColor: token.colorFillTertiary,
            color: token.colorTextSecondary,
          }}
        >
          {row.count}
        </span>
      </button>
    );
  }

  const filters: Filter[] = ["all", ...types];
  return (
    <div className="space-y-3">
      <div ref={toolbar} className="flex flex-wrap items-center gap-2">
        <Input
          className="max-w-64 flex-[1_1_180px]"
          prefix={
            <Search size={16} aria-hidden color={token.colorTextSecondary} />
          }
          allowClear
          placeholder={t("resourceGrant.searchResourceName")}
          aria-label={t("resourceGrant.searchResourceName")}
          value={search}
          onChange={(event) => {
            setSearch(event.target.value);
            setPage(1);
            setCollapsed([]);
          }}
        />
        {types.length > 0 && (
          <div className="flex flex-wrap gap-2">
            {filters.map((type) => (
              <Button
                key={type}
                shape="round"
                color={type === active ? "primary" : "default"}
                variant="outlined"
                className="!h-7 !gap-1 !px-3 !text-xs !shadow-none"
                style={
                  type === active
                    ? { backgroundColor: token.colorPrimaryBg }
                    : undefined
                }
                aria-pressed={type === active}
                onClick={() => selectFilter(type)}
              >
                {type === "all"
                  ? t("resourceGrant.allTypes")
                  : t(`resourceGrant.types.${type}`)}
                <span>{type === "all" ? total : byType.get(type)!.length}</span>
              </Button>
            ))}
          </div>
        )}
      </div>
      <Table<ResourceRow>
        size="small"
        tableLayout="fixed"
        classNames={{ section: "overflow-hidden rounded-lg border" }}
        styles={{ section: { borderColor: token.colorBorderSecondary } }}
        loading={loading}
        rowKey={(row) =>
          "kind" in row
            ? `${row.kind}:${row.resource_type}`
            : `${row.resource_type}:${row.resource_id}`
        }
        dataSource={rows}
        pagination={
          active === "all" || rows.length <= PAGE_SIZES[0]
            ? false
            : {
                current: Math.min(page, Math.ceil(rows.length / pageSize)),
                pageSize,
                pageSizeOptions: PAGE_SIZES,
                showSizeChanger: true,
                showTotal: (total) => t("common.pagination.total", { total }),
                onChange: (current, size) => {
                  setPage(size === pageSize ? current : 1);
                  onPageSizeChange(size);
                  toolbar.current?.scrollIntoView?.({ block: "nearest" });
                },
              }
        }
        locale={{
          emptyText: term
            ? t("resourceGrant.noMatchingResources")
            : t("resourceGrant.noGrantedResources"),
        }}
        columns={[
          {
            title: t("common.name"),
            onCell: (row) =>
              "kind" in row ? { colSpan: 2, style: { padding: 0 } } : {},
            render: (_, row) => renderName(row),
          },
          {
            title: t("resourceGrant.permission"),
            width: "16%",
            onCell: (row) => ("kind" in row ? { colSpan: 0 } : {}),
            render: (_, row) =>
              "kind" in row ? null : t(`resourceGrant.actions.${row.action}`),
          },
        ]}
      />
    </div>
  );
}
