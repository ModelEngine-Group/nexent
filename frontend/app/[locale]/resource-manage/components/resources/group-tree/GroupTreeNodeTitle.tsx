// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React from "react";
import { useTranslation } from "react-i18next";
import { Button, Tooltip, theme } from "antd";
import { useDraggable, useDroppable } from "@dnd-kit/core";
import {
  ArrowUpDown,
  Edit,
  GitBranchPlus,
  GripVertical,
  Trash2,
  Users,
} from "lucide-react";
import type { Group } from "@/services/groupService";
import { renderGroupNodeIcon } from "./groupNodeIcon";

interface GroupTreeNodeTitleProps {
  group: Group;
  selected: boolean;
  canManage: boolean;
  /** Whether the group has child groups; picks the organization/team glyph. */
  hasChildren: boolean;
  /**
   * Edit mode. Checkboxes, the drag handle and drop targets only exist while
   * this is on, so browsing the tree can never move or select a group by
   * accident.
   */
  editMode: boolean;
  keyword: string;
  dragActiveId: number | null;
  onCreateChild: (group: Group) => void;
  onEdit: (group: Group) => void;
  onMove: (group: Group) => void;
  onDelete: (group: Group) => void;
}

/** Render the name with the search keyword highlighted (theme primary). */
function HighlightedName({ name, keyword }: { name: string; keyword: string }) {
  const { token } = theme.useToken();
  const trimmed = keyword.trim();
  if (!trimmed) return <>{name}</>;
  const lower = name.toLowerCase();
  const target = trimmed.toLowerCase();
  const parts: React.ReactNode[] = [];
  let cursor = 0;
  let hit = lower.indexOf(target);
  while (hit !== -1) {
    if (hit > cursor) parts.push(name.slice(cursor, hit));
    parts.push(
      <span key={hit} style={{ color: token.colorPrimary }}>
        {name.slice(hit, hit + target.length)}
      </span>
    );
    cursor = hit + target.length;
    hit = lower.indexOf(target, cursor);
  }
  if (cursor < name.length) parts.push(name.slice(cursor));
  return <>{parts}</>;
}

/**
 * Tree node title: organization/team icon + name + deduplicated subtree
 * member count; hover/selection reveals the four management actions as icon
 * buttons (the icon-button plus tooltip pattern used by the user table).
 *
 * Drag and drop are edit-mode only, and even then the drag listeners live on a
 * dedicated grip handle rather than the whole row: pressing anywhere else on
 * the row keeps selecting the node, so a mis-click cannot reorder the
 * hierarchy. The row itself is the drop target (drop = move under this group).
 */
export default function GroupTreeNodeTitle({
  group,
  selected,
  canManage,
  hasChildren,
  editMode,
  keyword,
  dragActiveId,
  onCreateChild,
  onEdit,
  onMove,
  onDelete,
}: GroupTreeNodeTitleProps) {
  const { t } = useTranslation("common");
  const { token } = theme.useToken();
  const dragEnabled = canManage && editMode;
  const {
    attributes,
    listeners,
    setNodeRef: setDragRef,
    isDragging,
  } = useDraggable({ id: group.group_id, disabled: !dragEnabled });
  const { setNodeRef: setDropRef, isOver } = useDroppable({
    id: group.group_id,
    disabled: !dragEnabled,
  });

  const setRefs = (node: HTMLDivElement | null) => {
    setDragRef(node);
    setDropRef(node);
  };

  const dropHighlighted =
    dragEnabled && isOver && dragActiveId !== group.group_id;
  // The note rides on the name's hover tooltip so scanning the tree surfaces
  // it without opening the detail pane. Without a note the name stays bare
  // (no tooltip), keeping the browsing behavior unchanged. pre-wrap keeps
  // line breaks the author typed into the description textarea.
  const description = group.group_description?.trim();
  const name = (
    <span className="flex-1 truncate">
      <HighlightedName name={group.group_name} keyword={keyword} />
    </span>
  );
  const action = (
    label: string,
    icon: React.ReactNode,
    onClick: () => void,
    danger = false
  ) => (
    <Tooltip key={label} title={label}>
      <Button
        type="text"
        size="small"
        danger={danger}
        aria-label={label}
        icon={icon}
        className="!h-6 !w-6 !p-0"
        onClick={(event) => {
          event.stopPropagation();
          onClick();
        }}
      />
    </Tooltip>
  );

  return (
    <div
      ref={setRefs}
      className="group flex w-full items-center gap-2 rounded px-1 transition-colors"
      style={{
        // The DragOverlay chip follows the pointer; the source only dims.
        opacity: isDragging ? 0.4 : undefined,
        backgroundColor: dropHighlighted ? token.colorPrimaryBg : undefined,
        // Inset ring instead of a border so the drop hint never shifts layout.
        boxShadow: dropHighlighted
          ? `inset 0 0 0 1px ${token.colorPrimary}`
          : undefined,
      }}
    >
      {dragEnabled && (
        <Tooltip title={t("tenantResources.groups.dragHandle")}>
          <span
            {...attributes}
            {...listeners}
            aria-label={t("tenantResources.groups.dragHandle")}
            className="flex h-5 w-4 shrink-0 cursor-grab items-center justify-center rounded active:cursor-grabbing"
            style={{ color: token.colorTextTertiary }}
            onClick={(event) => event.stopPropagation()}
          >
            <GripVertical className="h-3.5 w-3.5" />
          </span>
        </Tooltip>
      )}
      {renderGroupNodeIcon(group, hasChildren, {
        color: selected ? token.colorPrimary : token.colorTextTertiary,
      })}
      {description ? (
        <Tooltip
          title={<span className="whitespace-pre-wrap">{description}</span>}
        >
          {name}
        </Tooltip>
      ) : (
        name
      )}
      <Tooltip title={t("tenantResources.groups.subtreeUserCountTooltip")}>
        <span
          className={`flex shrink-0 items-center gap-1 text-xs ${
            selected ? "hidden" : "group-hover:hidden"
          }`}
          style={{ color: token.colorTextTertiary }}
        >
          <Users className="h-3 w-3" />
          {/* Same scope as the member table: the whole subtree, deduplicated.
              Older backends without the roll-up fall back to the direct count. */}
          {group.subtree_user_count ?? group.user_count ?? 0}
        </span>
      </Tooltip>
      {canManage && (
        <span
          className={`shrink-0 items-center gap-0.5 ${
            selected ? "flex" : "hidden group-hover:flex"
          }`}
        >
          {action(
            t("tenantResources.groups.createChild"),
            // Growing a new branch under this node matches the organization
            // glyphs; a folder-plus would read as a file-tree action.
            <GitBranchPlus className="h-4 w-4" />,
            () => onCreateChild(group)
          )}
          {action(t("common.edit"), <Edit className="h-4 w-4" />, () =>
            onEdit(group)
          )}
          {action(
            t("tenantResources.groups.move"),
            // Moving changes the parent level, so the glyph reads up/down
            // rather than the previous left/right swap arrows.
            <ArrowUpDown className="h-4 w-4" />,
            () => onMove(group)
          )}
          {action(
            t("common.delete"),
            <Trash2 className="h-4 w-4" />,
            () => onDelete(group),
            true
          )}
        </span>
      )}
    </div>
  );
}
