// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useCallback, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  Button,
  Empty,
  Input,
  Spin,
  Tabs,
  Tag,
  Tree,
  message,
  theme,
} from "antd";
import type { DataNode } from "antd/es/tree";
import {
  DndContext,
  DragOverlay,
  PointerSensor,
  pointerWithin,
  useDroppable,
  useSensor,
  useSensors,
  type CollisionDetection,
  type DragEndEvent,
  type DragStartEvent,
} from "@dnd-kit/core";
import { Plus } from "lucide-react";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { hasRole } from "@/lib/roles";
import { useGroupTree } from "@/hooks/group/useGroupTree";
import {
  getFullNamePath,
  getGroupLevel,
  type GroupTreeNode,
} from "@/hooks/group/groupDisplay";
import { moveGroup, type Group } from "@/services/groupService";
import GroupTreeNodeTitle from "./group-tree/GroupTreeNodeTitle";
import GroupCreateDrawer from "./group-tree/GroupCreateDrawer";
import GroupEditModal from "./group-tree/GroupEditModal";
import GroupMoveModal from "./group-tree/GroupMoveModal";
import GroupDeleteModal from "./group-tree/GroupDeleteModal";
import GroupMembersPanel from "./group-tree/GroupMembersPanel";

/** Droppable id of the tree container blank area: drop here = top level. */
const ROOT_DROP_ID = "group-tree-root";

/**
 * Tree container rendered inside DndContext so its root droppable (blank area
 * = move to top level) registers with the drag context.
 */
function GroupTreeBox({
  canManage,
  dragActiveId,
  isLoading,
  isEmpty,
  children,
}: {
  canManage: boolean;
  dragActiveId: number | null;
  isLoading: boolean;
  isEmpty: boolean;
  children: React.ReactNode;
}) {
  const { t } = useTranslation("common");
  const { token } = theme.useToken();
  const { setNodeRef, isOver } = useDroppable({
    id: ROOT_DROP_ID,
    disabled: !canManage,
  });
  return (
    <div
      ref={setNodeRef}
      className="w-100 shrink-0 overflow-auto rounded-lg border p-2"
      style={{
        borderColor: token.colorBorderSecondary,
        backgroundColor:
          isOver && dragActiveId != null ? token.colorPrimaryBg : undefined,
      }}
    >
      {isLoading ? (
        <div className="flex h-40 items-center justify-center">
          <Spin />
        </div>
      ) : isEmpty ? (
        <Empty description={t("tenantResources.groups.noGroups")} />
      ) : (
        children
      )}
    </div>
  );
}

/**
 * Group tab: organization tree on the left, selected group detail on the
 * right. Data comes from POST /groups/tree; management actions are limited to
 * ADMIN/SU (readOnly prop kept for the OPS-only host compatibility).
 */
export default function GroupList({
  tenantId,
  readOnly = false,
}: {
  tenantId: string | null;
  readOnly?: boolean;
}) {
  const { t } = useTranslation("common");
  const { token } = theme.useToken();
  const { user } = useAuthorizationContext();
  const queryClient = useQueryClient();
  const canManage = !readOnly && hasRole(user, "ADMIN", "SU");

  const { flat, tree, byId, isLoading, refetch } = useGroupTree(tenantId);

  const [keyword, setKeyword] = useState("");
  const [selectedId, setSelectedId] = useState<number | null>(null);
  // null means "default: fully expanded"; an array is user-controlled state.
  const [expandedKeys, setExpandedKeys] = useState<React.Key[] | null>(null);
  const [detailTab, setDetailTab] = useState("members");
  const [createState, setCreateState] = useState<{
    open: boolean;
    parentId: number | null;
  }>({ open: false, parentId: null });
  const [editGroup, setEditGroup] = useState<Group | null>(null);
  const [moveTarget, setMoveTarget] = useState<Group | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<Group | null>(null);
  const [dragActiveId, setDragActiveId] = useState<number | null>(null);

  const invalidateGroupData = useCallback(() => {
    // Group changes affect tree counts, flat lists and user memberships.
    queryClient.invalidateQueries({ queryKey: ["group-tree"] });
    queryClient.invalidateQueries({ queryKey: ["groups"] });
    queryClient.invalidateQueries({ queryKey: ["users"] });
  }, [queryClient]);

  // Reset view state when the tenant changes (SU tenant switch), using the
  // render-phase previous-value adjustment pattern instead of an effect.
  const [prevTenantId, setPrevTenantId] = useState(tenantId);
  if (prevTenantId !== tenantId) {
    setPrevTenantId(tenantId);
    setKeyword("");
    setSelectedId(null);
    setExpandedKeys(null);
    setDetailTab("members");
  }

  // Default selection: first top-level group; keep any still-existing selection.
  const effectiveSelectedId =
    selectedId != null && byId.has(selectedId)
      ? selectedId
      : (tree[0]?.group_id ?? null);

  // Search hits auto-expand all their ancestors (derived, no effect needed).
  const allKeys = useMemo(() => flat.map((g) => g.group_id), [flat]);
  const searchAncestorKeys = useMemo(() => {
    const trimmed = keyword.trim().toLowerCase();
    if (!trimmed) return [];
    const ancestorKeys = new Set<React.Key>();
    for (const group of flat) {
      if (!group.group_name.toLowerCase().includes(trimmed)) continue;
      const guard = new Set<number>();
      let parentId = group.parent_group_id;
      while (parentId != null && !guard.has(parentId)) {
        guard.add(parentId);
        ancestorKeys.add(parentId);
        parentId = byId.get(parentId)?.parent_group_id ?? null;
      }
    }
    return Array.from(ancestorKeys);
  }, [keyword, flat, byId]);
  const effectiveExpandedKeys = useMemo(() => {
    const base = expandedKeys ?? allKeys;
    if (searchAncestorKeys.length === 0) return base;
    return Array.from(new Set([...base, ...searchAncestorKeys]));
  }, [expandedKeys, allKeys, searchAncestorKeys]);

  const openCreateChild = useCallback((group: Group) => {
    setCreateState({ open: true, parentId: group.group_id });
  }, []);

  const treeData = useMemo(() => {
    const convert = (nodes: GroupTreeNode[]): DataNode[] =>
      nodes.map((node) => ({
        key: node.group_id,
        title: (
          <GroupTreeNodeTitle
            group={node}
            selected={node.group_id === effectiveSelectedId}
            canManage={canManage}
            keyword={keyword}
            dragActiveId={dragActiveId}
            onCreateChild={openCreateChild}
            onEdit={setEditGroup}
            onMove={setMoveTarget}
            onDelete={setDeleteTarget}
          />
        ),
        children: convert(node.children),
        isLeaf: node.children.length === 0,
      }));
    return convert(tree);
  }, [
    tree,
    effectiveSelectedId,
    canManage,
    keyword,
    dragActiveId,
    openCreateChild,
  ]);

  // Drag to move: nodes are drop targets; the container blank area is the
  // root drop target (top level). Node hits win over the container.
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } })
  );
  const collisionDetection: CollisionDetection = (args) => {
    const hits = pointerWithin(args);
    const nodeHits = hits.filter((hit) => hit.id !== ROOT_DROP_ID);
    return nodeHits.length > 0 ? nodeHits : hits;
  };
  const moveMutation = useMutation({
    mutationFn: ({
      groupId,
      parentGroupId,
    }: {
      groupId: number;
      parentGroupId: number | null;
    }) => moveGroup(groupId, parentGroupId),
    onSuccess: (_data, variables) => {
      message.success(t("tenantResources.groups.moved"));
      // Keep the moved node selected after the move.
      setSelectedId(variables.groupId);
      invalidateGroupData();
    },
    onError: (error) => {
      message.error(
        error instanceof Error
          ? error.message
          : t("tenantResources.groups.moveFailed")
      );
      // Refetch restores the original position after a rejected move.
      refetch();
    },
  });

  const handleDragStart = (event: DragStartEvent) => {
    setDragActiveId(Number(event.active.id));
  };
  const handleDragEnd = (event: DragEndEvent) => {
    setDragActiveId(null);
    const { active, over } = event;
    if (!over || active.id === over.id) return;
    const parentGroupId = over.id === ROOT_DROP_ID ? null : Number(over.id);
    moveMutation.mutate({ groupId: Number(active.id), parentGroupId });
  };

  const selectedGroup =
    effectiveSelectedId != null ? byId.get(effectiveSelectedId) : undefined;
  const childCount = useMemo(
    () =>
      effectiveSelectedId != null
        ? flat.filter((g) => g.parent_group_id === effectiveSelectedId).length
        : 0,
    [flat, effectiveSelectedId]
  );

  const detailPane = selectedGroup ? (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex items-center gap-3">
        <h3 className="m-0 text-lg font-semibold">
          {selectedGroup.group_name}
        </h3>
        <Tag>
          {t("tenantResources.groups.levelTag", {
            level: getGroupLevel(selectedGroup, byId),
          })}
        </Tag>
      </div>
      <div
        className="mt-2 mb-3 flex flex-wrap gap-x-6 gap-y-1 text-xs"
        style={{ color: "var(--color-text-secondary)" }}
      >
        <span>
          {t("tenantResources.groups.locationLabel")}:{" "}
          <b className="font-normal" style={{ color: token.colorText }}>
            {getFullNamePath(selectedGroup, byId)}
          </b>
        </span>
        <span>
          {t("tenantResources.groups.directMembersLabel")}:{" "}
          <b className="font-normal" style={{ color: token.colorText }}>
            {t("tenantResources.groups.memberCount", {
              count: selectedGroup.user_count ?? 0,
            })}
          </b>
        </span>
        <span>
          {t("tenantResources.groups.childGroupsLabel")}:{" "}
          <b className="font-normal" style={{ color: token.colorText }}>
            {t("tenantResources.groups.childCount", { count: childCount })}
          </b>
        </span>
      </div>
      <Tabs
        activeKey={detailTab}
        onChange={setDetailTab}
        items={[
          {
            key: "members",
            label: t("tenantResources.groups.memberTab"),
            children: (
              <GroupMembersPanel
                group={selectedGroup}
                tenantId={tenantId}
                canManage={canManage}
                onChanged={invalidateGroupData}
              />
            ),
          },
          {
            key: "grants",
            label: t("tenantResources.groups.grantTab"),
            // Placeholder only: the grant list belongs to the resource-grant
            // block and must not issue any request here.
            children: (
              <Empty
                description={t("tenantResources.groups.grantPlaceholder")}
              />
            ),
          },
        ]}
      />
    </div>
  ) : (
    <Empty description={t("tenantResources.groups.noGroups")} />
  );

  return (
    <div className="flex h-full w-full flex-col overflow-hidden">
      <div className="mb-4 flex flex-shrink-0 items-center gap-3">
        <Input.Search
          allowClear
          value={keyword}
          onChange={(event) => setKeyword(event.target.value)}
          placeholder={t("tenantResources.groups.searchPlaceholder")}
          className="flex-1"
        />
        {canManage && (
          <Button
            type="primary"
            icon={<Plus className="h-4 w-4" />}
            onClick={() => setCreateState({ open: true, parentId: null })}
          >
            {t("tenantResources.groups.createNew")}
          </Button>
        )}
      </div>

      <div className="flex min-h-0 flex-1 gap-6">
        <DndContext
          sensors={sensors}
          collisionDetection={collisionDetection}
          onDragStart={handleDragStart}
          onDragEnd={handleDragEnd}
        >
          <GroupTreeBox
            canManage={canManage}
            dragActiveId={dragActiveId}
            isLoading={isLoading}
            isEmpty={tree.length === 0}
          >
            <Tree
              blockNode
              treeData={treeData}
              selectedKeys={
                effectiveSelectedId != null ? [effectiveSelectedId] : []
              }
              expandedKeys={effectiveExpandedKeys}
              onExpand={(keys) => setExpandedKeys(keys as React.Key[])}
              onSelect={(keys) => {
                if (keys.length > 0) setSelectedId(Number(keys[0]));
              }}
            />
          </GroupTreeBox>
          <DragOverlay>
            {dragActiveId != null && (
              <div
                className="rounded px-3 py-1 text-sm shadow"
                style={{ backgroundColor: token.colorBgElevated }}
              >
                {byId.get(dragActiveId)?.group_name}
              </div>
            )}
          </DragOverlay>
        </DndContext>

        <div
          className="flex min-h-0 min-w-0 flex-1 flex-col overflow-auto rounded-lg border p-5"
          style={{ borderColor: token.colorBorderSecondary }}
        >
          {isLoading ? (
            <div className="flex h-40 items-center justify-center">
              <Spin />
            </div>
          ) : (
            detailPane
          )}
        </div>
      </div>

      <GroupCreateDrawer
        key={
          createState.open
            ? `create-${createState.parentId ?? "root"}`
            : "create-closed"
        }
        open={createState.open}
        tenantId={tenantId}
        parentGroupId={createState.parentId}
        groups={flat}
        onClose={() => setCreateState({ open: false, parentId: null })}
        onCreated={(created) => {
          invalidateGroupData();
          setSelectedId(created.group_id);
        }}
      />
      <GroupEditModal
        group={editGroup}
        onClose={() => setEditGroup(null)}
        onUpdated={invalidateGroupData}
      />
      <GroupMoveModal
        key={`move-${moveTarget?.group_id ?? "closed"}`}
        group={moveTarget}
        groups={flat}
        onClose={() => setMoveTarget(null)}
        onMoved={(groupId) => {
          setSelectedId(groupId);
          invalidateGroupData();
        }}
      />
      <GroupDeleteModal
        key={`delete-${deleteTarget?.group_id ?? "closed"}`}
        group={deleteTarget}
        onClose={() => setDeleteTarget(null)}
        onDeleted={(parentId) => {
          // Select the deleted group's parent, else the first remaining
          // top-level group (exclude the deleted one from the stale tree).
          const fallback =
            tree.find((node) => node.group_id !== deleteTarget?.group_id)
              ?.group_id ?? null;
          setSelectedId(parentId ?? fallback);
          invalidateGroupData();
        }}
      />
    </div>
  );
}
