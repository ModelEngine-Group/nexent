// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  Button,
  ConfigProvider,
  Empty,
  Input,
  Spin,
  Tabs,
  Tag,
  Tooltip,
  Tree,
  Typography,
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
import {
  ArrowUpDown,
  Building2,
  Check,
  ListChecks,
  Pencil,
  Plus,
  RefreshCw,
  Trash2,
  X,
} from "lucide-react";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import {
  GroupGrantCount,
  GroupResourceGrants,
} from "@/components/common/resource-grant/GroupResourceGrants";
import { hasRole } from "@/lib/roles";
import { useGroupTree } from "@/hooks/group/useGroupTree";
import {
  getFullNamePath,
  getGroupLevel,
  type GroupTreeNode,
} from "@/hooks/group/groupDisplay";
import { moveGroup, type Group } from "@/services/groupService";
import GroupTreeNodeTitle from "./group-tree/GroupTreeNodeTitle";
import { renderGroupNodeIcon } from "./group-tree/groupNodeIcon";
import GroupCreateDrawer from "./group-tree/GroupCreateDrawer";
import GroupEditModal from "./group-tree/GroupEditModal";
import GroupMoveModal from "./group-tree/GroupMoveModal";
import GroupDeleteModal from "./group-tree/GroupDeleteModal";
import GroupBatchMoveModal from "./group-tree/GroupBatchMoveModal";
import GroupBatchDeleteModal from "./group-tree/GroupBatchDeleteModal";
import SelectionActionBar from "./group-tree/SelectionActionBar";
import GroupMembersPanel from "./group-tree/GroupMembersPanel";

const { Paragraph, Text, Title } = Typography;

/** Droppable id of the tree container blank area: drop here = top level. */
const ROOT_DROP_ID = "group-tree-root";

/** Card surface shared with the tenant resource panels of this page. */
const CARD_SURFACE =
  "bg-white dark:bg-gray-800 border border-gray-200 dark:border-gray-700 rounded-md shadow-sm";

/**
 * Height budget of the master-detail row, measured against the viewport.
 *
 * The organization tree must scroll inside its own card, so the row needs a
 * definite height. antd 6 ships no height on `.ant-tabs-body` or
 * `.ant-tabs-content`, so the `h-full` chain down to this row collapses to
 * auto and the card would grow with the tree instead of scrolling. Capping the
 * row with a viewport value keeps the scroll area independent of the tab
 * internals, matching how the sibling panels on this page size their tables
 * (`scroll={{ y: "calc(100vh - ...)" }}`) and how TenantList caps its list.
 */
const ROW_MAX_HEIGHT = "max(360px, calc(100vh - 360px))";
const TREE_THEME = { components: { Tree: { titleHeight: 34 } } };

/**
 * Control height shared by the toolbar search box and the create button.
 *
 * The brand theme sets Input to 28px while Button inherits the 32px global
 * control height, so a search box next to a button ends up 4px shorter and the
 * button looks pushed up. Both sides are raised to the same value here so the
 * row aligns without touching the tokens used by the rest of the product.
 *
 * The value is deliberately above the bare 32px minimum: antd derives
 * `paddingBlock = (controlHeight - lineHeight) / 2`, so at 32px only ~5px is
 * left above and below the 14px text and the box still reads as cramped. 36px
 * gives the placeholder room to breathe.
 */
const TOOLBAR_CONTROL_HEIGHT = 36;

/**
 * Theme override for the toolbar row.
 *
 * Both Input and Button are raised together; overriding only Input would
 * re-introduce the height mismatch this constant exists to remove.
 */
const TOOLBAR_THEME = {
  components: {
    Input: { controlHeight: TOOLBAR_CONTROL_HEIGHT },
    Button: { controlHeight: TOOLBAR_CONTROL_HEIGHT },
  },
};

/**
 * Tree container rendered inside DndContext so its root droppable (blank area
 * = move to top level) registers with the drag context. It doubles as the
 * fixed-width organization card of the master-detail layout.
 *
 * The card owns three stacked regions: a title row, the scrolling tree, and a
 * selection footer that only exists in edit mode. Keeping the batch actions in
 * this footer rather than in the page toolbar means entering a selection never
 * shifts the search box or the create button.
 *
 * The edit-mode switch lives in this card's title row instead of the page
 * toolbar: it governs exactly this tree, so the control sits on the object it
 * controls. Turning it on tints the title row and rings the card in the brand
 * color, so "the tree is editable right now" is visible at a glance rather
 * than inferred from the presence of checkboxes.
 */
function GroupTreeBox({
  title,
  count,
  editMode,
  canManage,
  onToggleEditMode,
  hint,
  emptyText,
  footer,
  dragActiveId,
  isLoading,
  isEmpty,
  children,
}: {
  title: string;
  count: number;
  editMode: boolean;
  canManage: boolean;
  onToggleEditMode: () => void;
  hint: string;
  emptyText: string;
  footer: React.ReactNode;
  dragActiveId: number | null;
  isLoading: boolean;
  isEmpty: boolean;
  children: React.ReactNode;
}) {
  const { token } = theme.useToken();
  const { t } = useTranslation("common");
  const { setNodeRef, isOver } = useDroppable({
    id: ROOT_DROP_ID,
    disabled: !editMode,
  });
  const rootHighlighted = editMode && isOver && dragActiveId != null;
  return (
    <div
      className={`${CARD_SURFACE} flex min-h-0 w-[400px] shrink-0 flex-col overflow-hidden transition-colors`}
      style={{
        maxHeight: ROW_MAX_HEIGHT,
        // The ring has to wrap the whole card, header and selection footer
        // included. An inset box-shadow sits below any child that paints its
        // own background, and both the header (colorPrimaryBg) and the footer
        // (colorErrorBg) do — so the ring used to disappear for those two
        // bands and read as a broken edge. An outline is painted above the
        // children, and outline-offset -1px keeps it on top of the card's own
        // gray border instead of adding a second line outside it.
        //
        // An active drop target must win over the passive edit-mode ring.
        outline: rootHighlighted
          ? `1px solid ${token.colorPrimary}`
          : editMode
            ? `1px solid ${token.colorPrimaryBorder}`
            : undefined,
        outlineOffset: "-1px",
      }}
    >
      <div
        className="flex shrink-0 items-center justify-between gap-2 px-3 py-2 transition-colors"
        style={{
          borderBottom: `1px solid ${
            editMode ? token.colorPrimaryBorder : token.colorSplit
          }`,
          backgroundColor: editMode ? token.colorPrimaryBg : undefined,
        }}
      >
        <div className="flex min-w-0 items-center gap-2">
          <span className="truncate text-sm font-medium text-gray-600 dark:text-gray-300">
            {title}
          </span>
          <Text type="secondary" className="shrink-0 text-xs">
            {count}
          </Text>
        </div>
        {canManage && (
          <Button
            size="small"
            type={editMode ? "primary" : "text"}
            icon={
              editMode ? (
                <Check className="h-3.5 w-3.5" />
              ) : (
                <ListChecks className="h-3.5 w-3.5" />
              )
            }
            onClick={onToggleEditMode}
          >
            {editMode
              ? t("tenantResources.groups.exitEditMode")
              : t("tenantResources.groups.enterEditMode")}
          </Button>
        )}
      </div>
      {editMode && (
        <div
          className="flex shrink-0 items-start gap-1.5 px-3 py-2 text-xs leading-relaxed"
          style={{
            backgroundColor: token.colorFillQuaternary,
            color: token.colorTextSecondary,
          }}
        >
          <ListChecks
            className="mt-0.5 h-3.5 w-3.5 shrink-0"
            style={{ color: token.colorTextTertiary }}
          />
          <span>{hint}</span>
        </div>
      )}
      <div ref={setNodeRef} className="min-h-0 flex-1 overflow-auto p-3">
        {isLoading ? (
          <div className="flex h-40 items-center justify-center">
            <Spin />
          </div>
        ) : isEmpty ? (
          <Empty description={emptyText} />
        ) : (
          <ConfigProvider theme={TREE_THEME}>{children}</ConfigProvider>
        )}
      </div>
      {footer}
    </div>
  );
}

/**
 * Group tab: organization tree on the left, selected group detail on the
 * right. Data comes from POST /groups/tree; management actions are limited to
 * ADMIN/SU (readOnly prop kept for the OPS-only host compatibility).
 *
 * Selection and drag-to-move are gated behind an explicit edit mode. Outside
 * it the tree is a pure browser: no checkboxes, no drag handles, no drop
 * targets, so a stray click or drag can never reorder or batch-delete
 * anything. The per-node actions (create child, edit, move, delete) stay
 * available in both modes because they are deliberate, single-target clicks.
 *
 * The Users tab changes memberships and therefore the member counts shown
 * here without going through this component. The owner therefore raises
 * `refreshKey` every time the Groups tab is activated, and the refresh button
 * asks for the same data; both re-read the tree and every member list.
 */
export default function GroupList({
  tenantId,
  readOnly = false,
  refreshKey,
}: {
  tenantId: string | null;
  readOnly?: boolean;
  /** Changes whenever the owner wants the tree and the member lists re-read. */
  refreshKey?: number;
}) {
  const { t } = useTranslation("common");
  const { token } = theme.useToken();
  const { user } = useAuthorizationContext();
  const queryClient = useQueryClient();
  const canManage = !readOnly && hasRole(user, "ADMIN", "SU");

  const { flat, tree, byId, isLoading, refetch } = useGroupTree(tenantId);

  const refreshGroups = useCallback(() => {
    refetch();
    // Member lists are one query per group and are not derived from the tree.
    queryClient.invalidateQueries({ queryKey: ["group-members"] });
    queryClient.invalidateQueries({ queryKey: ["groups"] });
    queryClient.invalidateQueries({ queryKey: ["grants-by-group", tenantId] });
  }, [refetch, queryClient, tenantId]);

  // Re-read when the owner activates this tab or when the tenant changes
  // under a standing refresh request.
  useEffect(() => {
    if (refreshKey && tenantId) refreshGroups();
  }, [refreshKey, tenantId, refreshGroups]);

  // Distinct members of the selected group and its child groups, as counted
  // by the member panel. The panel counts them only once it has loaded, so
  // the value is kept with the group it belongs to and shown for that group
  // alone; otherwise a freshly selected group would display the previous
  // group's number for a moment.
  const [subtreeMembers, setSubtreeMembers] = useState<{
    groupId: number;
    total: number | null;
    direct: number | null;
  } | null>(null);
  const reportSubtreeMembers = useCallback(
    (groupId: number, total: number | null, direct: number | null) =>
      setSubtreeMembers({ groupId, total, direct }),
    []
  );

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
  // Batch selection of tree nodes. Kept as the checked roots only: the batch
  // endpoints cascade into subtrees themselves, so sending the full checked
  // set would only repeat ids that are already implied.
  const [checkedIds, setCheckedIds] = useState<number[]>([]);
  const [batchDeleteOpen, setBatchDeleteOpen] = useState(false);
  const [batchMoveOpen, setBatchMoveOpen] = useState(false);
  // Checkboxes and drag handles exist only while this is on.
  const [editMode, setEditMode] = useState(false);

  const invalidateGroupData = useCallback(() => {
    // Group changes affect tree counts, flat lists and user memberships.
    queryClient.invalidateQueries({ queryKey: ["group-tree"] });
    queryClient.invalidateQueries({ queryKey: ["groups"] });
    queryClient.invalidateQueries({ queryKey: ["users"] });
  }, [queryClient]);

  // Drop checked ids that no longer exist so the bulk bar never offers a
  // batch against a group another action already removed.
  const effectiveCheckedIds = useMemo(
    () => checkedIds.filter((id) => byId.has(id)),
    [checkedIds, byId]
  );

  const exitEditMode = useCallback(() => {
    setEditMode(false);
    setCheckedIds([]);
  }, []);

  // Reset view state when the tenant changes (SU tenant switch), using the
  // render-phase previous-value adjustment pattern instead of an effect.
  const [prevTenantId, setPrevTenantId] = useState(tenantId);
  if (prevTenantId !== tenantId) {
    setPrevTenantId(tenantId);
    setKeyword("");
    setSelectedId(null);
    setExpandedKeys(null);
    setDetailTab("members");
    setCheckedIds([]);
    setEditMode(false);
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
            hasChildren={node.children.length > 0}
            editMode={editMode}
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
    editMode,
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
    if (!editMode) return;
    const { active, over } = event;
    if (!over || active.id === over.id) return;
    const parentGroupId = over.id === ROOT_DROP_ID ? null : Number(over.id);
    moveMutation.mutate({ groupId: Number(active.id), parentGroupId });
  };

  const selectedGroup =
    effectiveSelectedId != null ? byId.get(effectiveSelectedId) : undefined;
  // Whitespace-only notes read as empty: the block disappears entirely
  // instead of showing a "no description" placeholder.
  const selectedDescription = selectedGroup?.group_description?.trim() ?? "";
  const childCount = useMemo(
    () =>
      effectiveSelectedId != null
        ? flat.filter((g) => g.parent_group_id === effectiveSelectedId).length
        : 0,
    [flat, effectiveSelectedId]
  );

  const counts =
    subtreeMembers?.groupId === effectiveSelectedId ? subtreeMembers : null;
  const direct = counts?.direct ?? selectedGroup?.user_count ?? 0;
  const total = childCount === 0 ? direct : counts?.total;
  const memberCount = (count: number | null | undefined) =>
    count == null ? "—" : t("tenantResources.groups.memberCount", { count });

  const detailPane = selectedGroup ? (
    <div className="flex min-h-0 flex-1 flex-col">
      <Text type="secondary" className="mb-1 break-words !text-xs">
        {t("tenantResources.groups.locationLabel")}:{" "}
        <span>{getFullNamePath(selectedGroup, byId)}</span>
      </Text>
      <div className="flex items-center gap-2">
        <Title level={5} className="!m-0 min-w-0 break-words">
          {selectedGroup.group_name}
        </Title>
        <Tag color="geekblue">
          {t("tenantResources.groups.levelTag", {
            level: getGroupLevel(selectedGroup, byId),
          })}
        </Tag>
      </div>
      {/* The note sits between the name and the location/member meta row:
          secondary 12px text keeps the name dominant, two clamped lines cap
          the header height, and the ellipsis tooltip carries the full text.
          Managers can edit it in the existing modal (pencil when a note
          exists, a lightweight add entry when it does not); viewers see the
          note only, and nothing at all when it is absent. */}
      {selectedDescription ? (
        <div className="mt-1 flex items-start gap-1">
          <Paragraph
            type="secondary"
            className="!mb-0 min-w-0 flex-1 text-xs"
            ellipsis={{ rows: 2, tooltip: selectedDescription }}
          >
            {selectedDescription}
          </Paragraph>
          {canManage && (
            <Tooltip title={t("tenantResources.groups.editDescription")}>
              <Button
                type="text"
                size="small"
                aria-label={t("tenantResources.groups.editDescription")}
                className="!h-6 !w-6 shrink-0 !p-0"
                icon={<Pencil className="h-3.5 w-3.5" />}
                onClick={() => setEditGroup(selectedGroup)}
              />
            </Tooltip>
          )}
        </div>
      ) : (
        canManage && (
          <Button
            type="link"
            size="small"
            className="mt-1 !h-auto self-start !px-0 text-xs"
            icon={<Pencil className="h-3 w-3" />}
            onClick={() => setEditGroup(selectedGroup)}
          >
            {t("tenantResources.groups.addDescription")}
          </Button>
        )
      )}
      <div className="mt-2 mb-3 flex flex-wrap items-center gap-x-5 gap-y-1">
        <Text type="secondary">
          {t("tenantResources.groups.subtreeMembersLabel")}{" "}
          <Text strong>{memberCount(total)}</Text>
        </Text>
        <Text type="secondary">
          {t("tenantResources.groups.directMembersLabel")}{" "}
          <Text>{memberCount(direct)}</Text>
        </Text>
        <Text type="secondary">
          {t("tenantResources.groups.descendantMembersLabel")}{" "}
          <Text>{memberCount(total == null ? null : total - direct)}</Text>
        </Text>
        <Text type="secondary">
          {t("tenantResources.groups.childGroupsLabel")}{" "}
          <Text>
            {t("tenantResources.groups.childCount", { count: childCount })}
          </Text>
        </Text>
      </div>
      <Tabs
        activeKey={detailTab}
        onChange={setDetailTab}
        items={[
          {
            key: "members",
            label:
              t("tenantResources.groups.memberTab") +
              (total == null
                ? ""
                : t("tenantResources.groups.tabCount", { count: total })),
            children: (
              <GroupMembersPanel
                group={selectedGroup}
                tenantId={tenantId}
                canManage={canManage}
                flatGroups={flat}
                onSelectGroup={setSelectedId}
                onChanged={invalidateGroupData}
                onSubtreeMemberCount={reportSubtreeMembers}
              />
            ),
          },
          {
            key: "grants",
            label: (
              <>
                {t("tenantResources.groups.grantTab")}
                {tenantId && (
                  <GroupGrantCount
                    tenantId={tenantId}
                    groupId={selectedGroup.group_id}
                  />
                )}
              </>
            ),
            children: tenantId && (
              <GroupResourceGrants
                tenantId={tenantId}
                groupId={selectedGroup.group_id}
              />
            ),
          },
        ]}
      />
    </div>
  ) : (
    <Empty description={t("tenantResources.groups.noGroups")} />
  );

  // Selection footer of the tree card. Rendered only in edit mode so the card
  // keeps its full height for the tree while browsing.
  //
  // With nothing ticked it is a single guidance line rather than "0 selected"
  // plus two dead buttons: the bar then teaches the next step instead of
  // announcing a state the user has not entered yet. The actions only appear
  // once there is something to act on.
  const checkedCount = effectiveCheckedIds.length;
  const selectionFooter = canManage && editMode && (
    <div
      className="shrink-0 px-3 py-2"
      style={{ borderTop: `1px solid ${token.colorSplit}` }}
    >
      <SelectionActionBar
        active={checkedCount > 0}
        status={
          checkedCount === 0
            ? t("tenantResources.groups.selectGroupsFirst")
            : t("tenantResources.groups.selectedGroupCount", {
                count: checkedCount,
              })
        }
        actions={
          checkedCount > 0 && (
            <>
              <Button
                size="small"
                icon={<ArrowUpDown className="h-3.5 w-3.5" />}
                onClick={() => setBatchMoveOpen(true)}
              >
                {t("tenantResources.groups.move")}
              </Button>
              <Button
                size="small"
                danger
                icon={<Trash2 className="h-3.5 w-3.5" />}
                onClick={() => setBatchDeleteOpen(true)}
              >
                {t("common.delete")}
              </Button>
            </>
          )
        }
        extra={
          checkedCount > 0 ? (
            <Tooltip title={t("tenantResources.groups.clearSelection")}>
              <Button
                size="small"
                type="text"
                aria-label={t("tenantResources.groups.clearSelection")}
                icon={<X className="h-3.5 w-3.5" />}
                onClick={() => setCheckedIds([])}
              />
            </Tooltip>
          ) : null
        }
      />
    </div>
  );

  // The drag chip keeps the node's own organization/team glyph so the group
  // reads the same in the overlay as it did in the tree.
  const dragGroup = dragActiveId != null ? byId.get(dragActiveId) : undefined;

  return (
    <div className="flex w-full flex-col">
      <div className="mb-4 flex flex-shrink-0 items-center justify-between gap-3">
        <ConfigProvider theme={TOOLBAR_THEME}>
          <Input.Search
            allowClear
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
            placeholder={t("tenantResources.groups.searchPlaceholder")}
          />
          <div className="flex items-center gap-2">
            <Button
              icon={<RefreshCw className="h-4 w-4" />}
              onClick={refreshGroups}
            >
              {t("tenantResources.groups.refresh")}
            </Button>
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
        </ConfigProvider>
      </div>

      <div
        className="flex min-h-0 flex-1 gap-6"
        style={{ maxHeight: ROW_MAX_HEIGHT }}
      >
        <DndContext
          sensors={sensors}
          collisionDetection={collisionDetection}
          onDragStart={handleDragStart}
          onDragEnd={handleDragEnd}
        >
          <GroupTreeBox
            title={t("tenantResources.groups.treeTitle")}
            count={flat.length}
            editMode={canManage && editMode}
            canManage={canManage}
            onToggleEditMode={() =>
              editMode ? exitEditMode() : setEditMode(true)
            }
            hint={t("tenantResources.groups.editModeHint")}
            emptyText={t("tenantResources.groups.noGroups")}
            footer={selectionFooter}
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
              // Checkboxes drive the batch actions and only exist in edit
              // mode. checkStrictly keeps parent and child independent, so
              // checking a parent does not silently select the subtree it
              // would cascade-delete.
              checkable={canManage && editMode}
              checkStrictly
              checkedKeys={effectiveCheckedIds}
              onCheck={(keys) => {
                const list = Array.isArray(keys) ? keys : keys.checked;
                setCheckedIds(list.map(Number));
              }}
            />
          </GroupTreeBox>
          <DragOverlay>
            {dragActiveId != null && (
              <div
                className="flex max-w-[280px] items-center gap-2 rounded-md border border-gray-200 bg-white px-3 py-1.5 text-sm shadow-lg dark:border-gray-700 dark:bg-gray-800"
                style={{ borderColor: token.colorPrimaryBorder }}
              >
                {dragGroup ? (
                  renderGroupNodeIcon(
                    dragGroup,
                    flat.some((g) => g.parent_group_id === dragGroup.group_id),
                    { color: token.colorPrimary }
                  )
                ) : (
                  <Building2
                    className="h-4 w-4 shrink-0"
                    style={{ color: token.colorPrimary }}
                  />
                )}
                <span className="truncate">
                  {byId.get(dragActiveId)?.group_name}
                </span>
              </div>
            )}
          </DragOverlay>
        </DndContext>

        <div
          className={`${CARD_SURFACE} flex min-h-0 min-w-0 flex-1 flex-col overflow-auto p-4`}
          style={{ maxHeight: ROW_MAX_HEIGHT }}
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
        groups={flat}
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
      <GroupBatchDeleteModal
        key={batchDeleteOpen ? "batch-delete-open" : "batch-delete-closed"}
        open={batchDeleteOpen}
        groupIds={effectiveCheckedIds}
        groups={flat}
        onClose={() => setBatchDeleteOpen(false)}
        onDeleted={() => {
          setBatchDeleteOpen(false);
          setCheckedIds([]);
          // The detail pane may have been showing a group that just went away;
          // the effective selection falls back to the first remaining root.
          setSelectedId(null);
          invalidateGroupData();
        }}
      />
      <GroupBatchMoveModal
        key={batchMoveOpen ? "batch-move-open" : "batch-move-closed"}
        open={batchMoveOpen}
        groupIds={effectiveCheckedIds}
        groups={flat}
        onClose={() => {
          setBatchMoveOpen(false);
          setCheckedIds([]);
        }}
        onChanged={invalidateGroupData}
      />
    </div>
  );
}
