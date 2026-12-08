// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React from "react";
import { useTranslation } from "react-i18next";
import { Button, theme } from "antd";
import { useDraggable, useDroppable } from "@dnd-kit/core";
import type { Group } from "@/services/groupService";

interface GroupTreeNodeTitleProps {
  group: Group;
  selected: boolean;
  canManage: boolean;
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
 * Tree node title: name + direct member count; hover/selection reveals the
 * four management actions. Each node is both a drag source and a drop target
 * (drop = move under this group); management is hidden for non-managers.
 */
export default function GroupTreeNodeTitle({
  group,
  selected,
  canManage,
  keyword,
  dragActiveId,
  onCreateChild,
  onEdit,
  onMove,
  onDelete,
}: GroupTreeNodeTitleProps) {
  const { t } = useTranslation("common");
  const { token } = theme.useToken();
  const {
    attributes,
    listeners,
    setNodeRef: setDragRef,
    isDragging,
  } = useDraggable({ id: group.group_id, disabled: !canManage });
  const { setNodeRef: setDropRef, isOver } = useDroppable({
    id: group.group_id,
    disabled: !canManage,
  });

  const setRefs = (node: HTMLDivElement | null) => {
    setDragRef(node);
    setDropRef(node);
  };

  const dropHighlighted = isOver && dragActiveId !== group.group_id;
  const action = (label: string, onClick: () => void, danger = false) => (
    <Button
      type="link"
      size="small"
      danger={danger}
      style={{ padding: 0 }}
      onClick={(event) => {
        event.stopPropagation();
        onClick();
      }}
    >
      {label}
    </Button>
  );

  return (
    <div
      ref={setRefs}
      {...attributes}
      {...listeners}
      className="group flex w-full items-center gap-2 rounded px-1"
      style={{
        // The DragOverlay chip follows the pointer; the source only dims.
        opacity: isDragging ? 0.4 : undefined,
        backgroundColor: dropHighlighted ? token.colorPrimaryBg : undefined,
        cursor: canManage ? "grab" : undefined,
      }}
    >
      <span className="flex-1 truncate">
        <HighlightedName name={group.group_name} keyword={keyword} />
      </span>
      <span
        className={`text-xs ${selected ? "hidden" : "group-hover:hidden"}`}
        style={{ color: token.colorTextTertiary }}
      >
        {group.user_count ?? 0}
      </span>
      {canManage && (
        <span
          className={`items-center gap-2 ${selected ? "flex" : "hidden group-hover:flex"}`}
        >
          {action(t("tenantResources.groups.createChild"), () =>
            onCreateChild(group)
          )}
          {action(t("common.edit"), () => onEdit(group))}
          {action(t("tenantResources.groups.move"), () => onMove(group))}
          {action(t("common.delete"), () => onDelete(group), true)}
        </span>
      )}
    </div>
  );
}
