// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useEffect, useMemo, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Button,
  Checkbox,
  ConfigProvider,
  Dropdown,
  Input,
  Select,
  Table,
  theme,
} from "antd";
import { ChevronDown, ChevronRight, Info, Search } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { Group } from "@/services/groupService";
import { listUsers } from "@/services/userService";
import type {
  GrantAction,
  GrantConfig,
  GrantDraft,
  GrantResourceType,
  GrantRow,
} from "@/types/resourceGrant";
import { groupAndDescendants, groupHierarchy } from "./groupHierarchy";
import { IncludeDescendantsButton } from "./IncludeDescendantsButton";

const GRANT_TABLE_THEME = {
  components: { Table: { cellPaddingBlockSM: 6, cellPaddingInlineSM: 10 } },
};

interface GrantGroupTableProps {
  resourceType: GrantResourceType;
  config: GrantConfig;
  groupList: Group[];
  saved: GrantDraft;
  draft: GrantDraft;
  disabled: boolean;
  readOnly?: boolean;
  compact?: boolean;
  allowedGroupIds?: number[];
  dialog?: boolean;
  scopePicker?: ReactNode;
  coverageTenantId?: string;
  onChange: (items: GrantRow[]) => void;
}

// The tenant user list counts distinct group members before pagination.
// Debounce checkbox changes and never show a count from an earlier selection.
function GroupCoverage({
  tenantId,
  groupIds,
}: {
  tenantId: string;
  groupIds: number[];
}) {
  const { t } = useTranslation("common");
  const ids = [...groupIds].sort((a, b) => a - b).join(",");
  const [settled, setSettled] = useState("");
  useEffect(() => {
    const timer = setTimeout(() => setSettled(ids), 250);
    return () => clearTimeout(timer);
  }, [ids]);
  const coverage = useQuery({
    queryKey: ["grant-coverage", tenantId, ids],
    queryFn: async () => (await listUsers(tenantId, 1, 1, { groupIds })).total,
    enabled: !!ids && settled === ids,
    retry: false,
  });
  return coverage.isSuccess ? (
    <> · {t("resourceGrant.coverage", { count: coverage.data })}</>
  ) : null;
}

export default function GrantGroupTable({
  resourceType,
  config,
  groupList,
  saved,
  draft,
  disabled,
  readOnly = false,
  compact = false,
  allowedGroupIds,
  dialog = false,
  scopePicker,
  coverageTenantId,
  onChange: update,
}: GrantGroupTableProps) {
  const { t, i18n } = useTranslation("common");
  const { token } = theme.useToken();
  const { actions, default_action } = config;
  const isModel = resourceType === "model";
  const everyone = draft.scope === "all";
  const locked = everyone || readOnly;
  const canSetAction = !locked && !isModel && actions.length > 1;
  const fixedAction = draft.action ?? default_action;
  const summary = readOnly && !dialog;
  const paginated = !dialog && !isModel && !everyone;
  const [search, setSearch] = useState("");
  const [collapsed, setCollapsed] = useState<Set<number>>(() => new Set());
  function toggleGroup(id: number) {
    setCollapsed((current) => {
      const next = new Set(current);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  }
  const { roots, children, paths, byId } = useMemo(
    () => groupHierarchy(groupList),
    [groupList]
  );
  const countTextSize =
    isModel || resourceType === "agent" || (resourceType === "kb" && !compact)
      ? "text-body-1"
      : "text-body-2";
  const language = i18n.language.startsWith("zh") ? "name_zh" : "name_en";
  const options = actions.map((action) => ({
    value: action.code,
    label: action[language],
  }));
  const selected = new Map(draft.items.map((row) => [row.group_id, row]));
  // Keep existing grants visible even if the tenant tree omits a group.
  const allowed = allowedGroupIds && new Set(allowedGroupIds);
  const groups = new Map<number, Group>();
  if (!summary) {
    for (const group of groupList) {
      if (!allowed || allowed.has(group.group_id))
        groups.set(group.group_id, group);
    }
  }
  for (const item of everyone ? [] : saved.items) {
    if (!groups.has(item.group_id)) groups.set(item.group_id, item);
  }
  const term = search.trim().toLocaleLowerCase();
  const pathOf = (group: Group) =>
    paths.get(group.group_id) ?? group.group_path ?? group.group_name;
  const hasSubgroups = !compact && !summary && children.size > 0;
  const hierarchical = hasSubgroups && !term;
  const rows: Group[] = [];
  const depths = new Map<number, number>();
  if (hierarchical) {
    // Flatten visible rows before pagination so select-all only affects this page.
    const visit = (group: Group, depth: number) => {
      const visible = groups.has(group.group_id);
      if (visible) {
        rows.push(group);
        depths.set(group.group_id, depth);
      }
      if (collapsed.has(group.group_id)) return;
      for (const child of children.get(group.group_id) ?? []) {
        visit(child, visible ? depth + 1 : depth);
      }
    };
    for (const root of roots) visit(root, 0);
    for (const item of everyone ? [] : saved.items) {
      if (!byId.has(item.group_id)) rows.push(item);
    }
  } else {
    for (const group of groups.values()) {
      if (pathOf(group).toLocaleLowerCase().includes(term)) rows.push(group);
    }
  }

  function select(ids: number[]) {
    const items: GrantRow[] = [];
    for (const id of new Set(ids)) {
      const group = groups.get(id);
      if (!group) continue;
      items.push(
        selected.get(id) ?? {
          group_id: id,
          group_name: group.group_name,
          group_path: paths.get(id) ?? group.group_path ?? group.group_name,
          action: default_action,
        }
      );
    }
    update(items);
  }

  function selectBranch(groupId: number) {
    select([...selected.keys(), ...groupAndDescendants(groupId, children)]);
  }

  function setGroupAction(action: GrantAction, groupId?: number) {
    update(
      draft.items.map((item) =>
        groupId === undefined || item.group_id === groupId
          ? { ...item, action }
          : item
      )
    );
  }

  const actionLabel = (action: GrantAction) =>
    options.find((option) => option.value === action)?.label ??
    t(`resourceGrant.actions.${action}`);
  const searchInput = (
    <Input
      allowClear
      prefix={<Search size={15} aria-hidden color={token.colorTextSecondary} />}
      placeholder={t("resourceGrant.search")}
      aria-label={t("resourceGrant.search")}
      className="max-w-56"
      value={search}
      onChange={(event) => setSearch(event.target.value)}
    />
  );
  const selectedCount = (
    <div className="flex flex-wrap items-center gap-3">
      <span className={`${countTextSize} text-[var(--color-text-secondary)]`}>
        {t("tenantResources.groups.selectedGroupCount", {
          count: selected.size,
        })}
        {coverageTenantId && selected.size > 0 && (
          <GroupCoverage
            tenantId={coverageTenantId}
            groupIds={[...selected.keys()]}
          />
        )}
      </span>
      {canSetAction && (
        <Dropdown
          trigger={["click"]}
          disabled={disabled || !selected.size}
          menu={{
            items: options.map(({ value, label }) => ({
              key: value,
              label,
              onClick: () => setGroupAction(value),
            })),
          }}
        >
          <Button size="small">
            {t("resourceGrant.batchPermission")}
            <ChevronDown size={14} />
          </Button>
        </Dropdown>
      )}
    </div>
  );
  const everyonePermission = (
    <span className="text-body-1 text-[var(--color-text-secondary)]">
      {t("resourceGrant.permission")}{" "}
      <span style={{ color: token.colorText }}>{actionLabel(fixedAction)}</span>
    </span>
  );
  const hint = hasSubgroups && !everyone && !readOnly && (
    <span>
      {t(
        isModel
          ? "resourceGrant.independentModelGroups"
          : "resourceGrant.independentGroups"
      )}
    </span>
  );
  function helpKey() {
    if (everyone) {
      if (fixedAction === "use") return "resourceGrant.everyoneHint";
      if (fixedAction === "edit") return "resourceGrant.allEdit";
      return "resourceGrant.tenantView";
    }
    if (isModel) return "resourceGrant.modelEmptyHelp";
    if (selected.size) return;
    if (config.scopes.some((scope) => scope.code === "all")) {
      return "resourceGrant.selectGroupsHint";
    }
    if (dialog) return "resourceGrant.empty";
    if (resourceType === "skill") return "resourceGrant.skillHelp";
    if (resourceType === "mcp") return "resourceGrant.mcpHelp";
    return "resourceGrant.selectGroupsHint";
  }
  const help = helpKey();
  const table = (
    <Table<Group>
      rowKey="group_id"
      dataSource={rows}
      locale={{ emptyText: t("resourceGrant.noGroups") }}
      tableLayout="fixed"
      size="small"
      classNames={{ section: "overflow-hidden rounded-lg border" }}
      styles={{
        section: { borderColor: token.colorBorderSecondary },
        header: everyone
          ? {
              cell: {
                background: token.colorBgContainer,
                color: token.colorTextTertiary,
              },
            }
          : undefined,
        body: everyone
          ? {
              cell: {
                background: token.colorBgContainer,
                color: token.colorTextSecondary,
              },
            }
          : undefined,
      }}
      scroll={
        summary || compact ? undefined : { x: 580, y: "min(340px, 42vh)" }
      }
      pagination={
        !paginated
          ? false
          : {
              pageSize: 10,
              simple: { readOnly: true },
              hideOnSinglePage: true,
              showSizeChanger: false,
            }
      }
      rowSelection={
        summary
          ? undefined
          : {
              columnWidth: 44,
              selectedRowKeys: everyone
                ? [...groups.keys()]
                : [...selected.keys()],
              preserveSelectedRowKeys: true,
              columnTitle: everyone ? (
                <Checkbox
                  checked={rows.length > 0}
                  disabled
                  aria-label={t("resourceGrant.tenantPublic")}
                />
              ) : undefined,
              getCheckboxProps: (group) => ({
                disabled: disabled || locked,
                "aria-label": group.group_name,
              }),
              onChange:
                disabled || locked
                  ? undefined
                  : (keys) => select(keys.map(Number)),
            }
      }
      columns={[
        {
          title: (
            <div className={hierarchical ? "ps-7" : undefined}>
              {t("tenantResources.knowledgeBase.groupNames")}
            </div>
          ),
          width: summary || compact ? undefined : "32%",
          render: (_, group) => (
            <div
              className="group/grant flex items-center gap-1 [overflow-wrap:anywhere]"
              style={
                hierarchical
                  ? {
                      paddingInlineStart:
                        (depths.get(group.group_id) ?? 0) * 20,
                    }
                  : undefined
              }
            >
              {hierarchical &&
                (children.has(group.group_id) ? (
                  <Button
                    type="text"
                    size="small"
                    className="shrink-0"
                    aria-expanded={!collapsed.has(group.group_id)}
                    aria-label={t(
                      collapsed.has(group.group_id)
                        ? "resourceGrant.expandGroup"
                        : "resourceGrant.collapseGroup",
                      { name: group.group_name }
                    )}
                    icon={
                      collapsed.has(group.group_id) ? (
                        <ChevronRight size={16} />
                      ) : (
                        <ChevronDown size={16} />
                      )
                    }
                    disabled={everyone}
                    onClick={() => toggleGroup(group.group_id)}
                  />
                ) : (
                  <span className="w-6 shrink-0" aria-hidden />
                ))}
              <span title={hierarchical ? pathOf(group) : undefined}>
                {hierarchical && depths.has(group.group_id)
                  ? group.group_name
                  : pathOf(group)}
              </span>
              {!locked && children.has(group.group_id) && (
                <IncludeDescendantsButton
                  disabled={disabled}
                  onSelect={() => selectBranch(group.group_id)}
                />
              )}
            </div>
          ),
        },
        {
          title: t("common.description"),
          hidden: summary || compact,
          dataIndex: "group_description",
          ellipsis: true,
          render: (description?: string) => description || "—",
        },
        {
          title: t(
            resourceType === "skill"
              ? "skillCreation.groupMembers"
              : "mcpTools.addModal.groupMemberCount"
          ),
          hidden: summary || compact,
          dataIndex: "user_count",
          width: 76,
          render: (count?: number) => count ?? "—",
        },
        {
          title: t("resourceGrant.permission"),
          width: canSetAction ? 142 : 110,
          render: (_, group) => {
            if (everyone) return actionLabel(fixedAction);
            const item = selected.get(group.group_id);
            if (!item) return "—";
            if (!canSetAction) return actionLabel(item.action);
            return (
              <Select
                className="w-full"
                aria-label={t("resourceGrant.permissionFor", {
                  name: group.group_name,
                })}
                value={item.action}
                options={options}
                disabled={disabled}
                onChange={(action) => setGroupAction(action, group.group_id)}
              />
            );
          },
        },
      ]}
    />
  );
  return (
    <div className="space-y-3">
      {everyone ? (
        <div className="flex flex-wrap items-center justify-between gap-2">
          {scopePicker}
          {everyonePermission}
        </div>
      ) : (
        <>
          {scopePicker}
          <div
            role="group"
            aria-label={t("resourceGrant.group")}
            className="flex flex-wrap items-center justify-between gap-2"
          >
            {searchInput}
            {selectedCount}
          </div>
        </>
      )}
      <ConfigProvider theme={GRANT_TABLE_THEME}>{table}</ConfigProvider>
      {(help || hint) && (
        <div className="flex items-start gap-1.5 text-body-1 text-[var(--color-text-secondary)]">
          <Info size={14} className="mt-0.5 shrink-0" aria-hidden />
          <div>
            {help && <span>{t(help)}</span>}
            {hint}
          </div>
        </div>
      )}
    </div>
  );
}
