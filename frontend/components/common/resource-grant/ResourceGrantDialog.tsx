// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useMemo, useState, type Key } from "react";
import {
  Button,
  Empty,
  Flex,
  Input,
  Modal,
  Radio,
  Select,
  Table,
  Tree,
} from "antd";
import type { TreeDataNode } from "antd";
import { useTranslation } from "react-i18next";
import type { Group } from "@/services/groupService";
import type {
  GrantAction,
  GrantConfig,
  GrantDraft,
  GrantRow,
  GrantScope,
} from "@/types/resourceGrant";

interface ResourceGrantDialogProps {
  config: GrantConfig;
  groups: Group[];
  initial: GrantDraft;
  readOnly: boolean;
  onCancel: () => void;
  onConfirm: (draft: GrantDraft) => void;
}

export function ResourceGrantDialog({
  config,
  groups,
  initial,
  readOnly,
  onCancel,
  onConfirm,
}: ResourceGrantDialogProps) {
  const { t, i18n } = useTranslation("common");
  const name = (option: { name_zh: string; name_en: string }) =>
    i18n.language.startsWith("zh") ? option.name_zh : option.name_en;
  const [scope, setScope] = useState<GrantScope>(initial.scope);
  const [items, setItems] = useState(initial.items);
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState<Key[]>([]);
  const [bulkAction, setBulkAction] = useState<GrantAction>();
  // A stored tenant-wide grant can be narrowed to groups even when the options
  // of the resource no longer offer the tenant-wide scope. It is offered only
  // while the draft still is tenant-wide, so the change cannot be undone here.
  const narrowable =
    initial.scope === "all" &&
    !config.scopes.some((item) => item.code === "all");
  const scopeOptions = [
    ...(narrowable && scope === "all" ? [{ code: "all" as const }] : []),
    ...config.scopes,
  ].map((item) => ({
    value: item.code,
    label: item.code === "all" ? t("resourceGrant.everyone") : name(item),
  }));
  const everyoneAction =
    initial.scope === "all"
      ? (initial.action ?? config.default_action)
      : config.default_action;
  const { byId, roots, children, paths } = useMemo(() => {
    const byId = new Map(groups.map((group) => [group.group_id, group]));
    const children = new Map<number, Group[]>();
    const roots: Group[] = [];
    const paths = new Map<number, string>();
    for (const group of groups) {
      const ancestors = new Set([group.group_id]);
      const path = [group.group_name];
      let parent = byId.get(group.parent_group_id ?? -1);
      while (parent && !ancestors.has(parent.group_id)) {
        ancestors.add(parent.group_id);
        path.unshift(parent.group_name);
        parent = byId.get(parent.parent_group_id ?? -1);
      }
      paths.set(group.group_id, path.join(" / "));
      if (
        parent ||
        group.parent_group_id == null ||
        !byId.has(group.parent_group_id)
      ) {
        roots.push(group);
      } else {
        children.set(group.parent_group_id, [
          ...(children.get(group.parent_group_id) ?? []),
          group,
        ]);
      }
    }
    return { byId, roots, children, paths };
  }, [groups]);
  const [expanded, setExpanded] = useState<Key[]>(() => {
    const ids = new Set(roots.map((group) => group.group_id));
    for (const item of initial.items) {
      let group = byId.get(item.group_id);
      const visited = new Set<number>();
      while (group?.parent_group_id != null && !visited.has(group.group_id)) {
        visited.add(group.group_id);
        ids.add(group.parent_group_id);
        group = byId.get(group.parent_group_id);
      }
    }
    return [...ids];
  });
  const actions = config.actions.map((action) => ({
    value: action.code,
    label: name(action),
  }));
  const actionLabel = (action: GrantAction) =>
    actions.find((item) => item.value === action)?.label ?? action;
  const showActions = actions.length > 1;

  function addGroups(groupIds: number[]) {
    setItems((current) => {
      const existing = new Set(current.map((item) => item.group_id));
      const additions = groupIds.flatMap((id) => {
        const group = byId.get(id);
        if (!group || existing.has(id)) return [];
        return [
          {
            group_id: id,
            group_name: group.group_name,
            group_path: paths.get(id) ?? group.group_name,
            action: config.default_action,
          },
        ];
      });
      return [...current, ...additions];
    });
  }

  function remove(groupId: number) {
    setItems((current) => current.filter((item) => item.group_id !== groupId));
    setSelected((current) => current.filter((id) => id !== groupId));
  }

  function apply(action: GrantAction, ids: Key[]) {
    const selectedIds = new Set(ids);
    setItems((current) =>
      current.map((item) =>
        selectedIds.has(item.group_id) ? { ...item, action } : item
      )
    );
  }

  function addDescendants(root: number) {
    const ids = [root];
    for (const id of ids) {
      ids.push(...(children.get(id) ?? []).map((group) => group.group_id));
    }
    addGroups(ids);
  }

  const matchingParents: Key[] = [];
  const term = search.trim().toLocaleLowerCase();
  function makeTree(nodes: Group[]): TreeDataNode[] {
    return nodes.flatMap((node) => {
      const allChildren = children.get(node.group_id) ?? [];
      const visibleChildren = makeTree(allChildren);
      if (
        term &&
        !visibleChildren.length &&
        !node.group_name.toLocaleLowerCase().includes(term)
      )
        return [];
      if (term && visibleChildren.length) matchingParents.push(node.group_id);
      return [
        {
          key: node.group_id,
          children: visibleChildren,
          title: (
            <Flex align="center" wrap>
              <span>{node.group_name}</span>
              {!readOnly && allChildren.length > 0 && (
                <Button
                  type="link"
                  size="small"
                  onClick={(event) => {
                    event.stopPropagation();
                    addDescendants(node.group_id);
                  }}
                >
                  {t("resourceGrant.includeDescendants")}
                </Button>
              )}
            </Flex>
          ),
        },
      ];
    });
  }
  const tree = makeTree(roots);
  const columns = [
    {
      title: t("resourceGrant.group"),
      render: (_: unknown, item: GrantRow) => (
        <div>
          <div>{item.group_name}</div>
          {(paths.get(item.group_id) ?? item.group_path) !==
            item.group_name && (
            <div className="text-xs opacity-70">
              {paths.get(item.group_id) ?? item.group_path}
            </div>
          )}
        </div>
      ),
    },
    ...(showActions
      ? [
          {
            title: t("resourceGrant.permission"),
            render: (_: unknown, item: GrantRow) =>
              readOnly ? (
                actionLabel(item.action)
              ) : (
                <Select
                  aria-label={t("resourceGrant.permissionFor", {
                    name: item.group_name,
                  })}
                  options={actions}
                  value={item.action}
                  onChange={(action) => apply(action, [item.group_id])}
                />
              ),
          },
        ]
      : []),
    ...(!readOnly
      ? [
          {
            title: t("common.actions"),
            render: (_: unknown, item: GrantRow) => (
              <Button
                type="link"
                style={{ paddingInline: 0, borderInlineWidth: 0 }}
                onClick={() => remove(item.group_id)}
              >
                {t("resourceGrant.remove")}
              </Button>
            ),
          },
        ]
      : []),
  ];

  return (
    <Modal
      open
      centered
      width="min(960px, calc(100vw - 24px))"
      title={t(readOnly ? "resourceGrant.view" : "resourceGrant.edit")}
      onCancel={onCancel}
      onOk={() =>
        onConfirm({
          scope,
          items: scope === "groups" ? items : [],
          // A tenant-wide grant keeps the action it was loaded with.
          ...(scope === "all" && initial.scope === "all" && initial.action
            ? { action: initial.action }
            : {}),
        })
      }
      okText={t("common.confirm")}
      cancelText={t("common.cancel")}
      footer={
        readOnly ? (
          <Button onClick={onCancel}>{t("common.close")}</Button>
        ) : undefined
      }
    >
      {scopeOptions.length > 1 && (
        <Flex gap="middle" align="center" className="mb-4">
          <span>{t("resourceGrant.scope")}</span>
          <Radio.Group
            disabled={readOnly}
            options={scopeOptions}
            value={scope}
            onChange={(event) => setScope(event.target.value)}
          />
        </Flex>
      )}
      {scope === "all" ? (
        <p>
          {t(
            everyoneAction === "use"
              ? "resourceGrant.allUse"
              : "resourceGrant.allEdit"
          )}
        </p>
      ) : (
        <div className="grid gap-4 md:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
          <div className="flex min-w-0 flex-col gap-4">
            <Input.Search
              aria-label={t("resourceGrant.search")}
              placeholder={t("resourceGrant.search")}
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              allowClear
            />
            {tree.length ? (
              <div className="max-h-72 overflow-auto">
                <Tree
                  className={
                    tree.some((node) => node.children?.length)
                      ? undefined
                      : "[&_.ant-tree-switcher-noop]:hidden"
                  }
                  checkable
                  checkStrictly
                  selectable={false}
                  disabled={readOnly}
                  treeData={tree}
                  expandedKeys={
                    term
                      ? [...new Set([...expanded, ...matchingParents])]
                      : expanded
                  }
                  onExpand={setExpanded}
                  checkedKeys={items.map((item) => item.group_id)}
                  onCheck={(_, info) => {
                    const id = Number(info.node.key);
                    if (info.checked) addGroups([id]);
                    else remove(id);
                  }}
                />
              </div>
            ) : (
              <Empty
                image={Empty.PRESENTED_IMAGE_SIMPLE}
                description={t("resourceGrant.noGroups")}
              />
            )}
          </div>
          <div className="flex min-w-0 flex-col gap-4">
            <Flex wrap align="center" gap="small">
              <strong>
                {t("resourceGrant.grantedGroups", { count: items.length })}
              </strong>
              {!readOnly && showActions && (
                <>
                  <Select
                    aria-label={t("resourceGrant.batchPermission")}
                    placeholder={t("resourceGrant.batchPermission")}
                    options={actions}
                    value={bulkAction}
                    onChange={setBulkAction}
                  />
                  <Button
                    disabled={!selected.length || !bulkAction}
                    onClick={() => bulkAction && apply(bulkAction, selected)}
                  >
                    {t("resourceGrant.apply")}
                  </Button>
                </>
              )}
            </Flex>
            <Table<GrantRow>
              rowKey="group_id"
              size="small"
              columns={columns}
              pagination={false}
              dataSource={items}
              scroll={{ y: 256 }}
              virtual={false}
              rowSelection={
                !readOnly && showActions
                  ? { selectedRowKeys: selected, onChange: setSelected }
                  : undefined
              }
              locale={{ emptyText: t("resourceGrant.empty") }}
            />
          </div>
        </div>
      )}
    </Modal>
  );
}
