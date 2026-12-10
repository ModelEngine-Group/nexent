// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useMemo } from "react";
import { TreeSelect, Typography } from "antd";
import type { Group } from "@/services/groupService";
import { useGroupTree } from "@/hooks/group/useGroupTree";
import {
  buildDisplayNameMap,
  buildGroupTree,
  type GroupTreeNode,
} from "@/hooks/group/groupDisplay";

const { Text } = Typography;

interface GroupTreeDataNode {
  key: number;
  value: number;
  title: string;
  name: string;
  displayName: string;
  disabled: boolean;
  disabledLabel?: string;
  children: GroupTreeDataNode[];
}

export interface GroupTreeSelectProps {
  /** Tenant used to fetch the tree when `groups` is not supplied. */
  tenantId?: string | null;
  /** Caller-supplied flat rows; skips the internal fetch when provided. */
  groups?: Group[];
  value?: number | number[] | null;
  onChange?: (value: number | number[] | null) => void;
  /** Checkbox multi-select; parent/child checks stay independent (direct membership). */
  multiple?: boolean;
  /** Nodes that cannot be selected (e.g. the moving group and its subtree). */
  disabledIds?: number[];
  /** Optional reason text shown on disabled nodes. */
  disabledLabels?: Record<number, string>;
  placeholder?: string;
  allowClear?: boolean;
  disabled?: boolean;
  className?: string;
  style?: React.CSSProperties;
}

function toDataNodes(
  nodes: GroupTreeNode[],
  displayNames: Map<number, string>,
  disabledIds: Set<number>,
  disabledLabels: Record<number, string>
): GroupTreeDataNode[] {
  return nodes.map((node) => ({
    key: node.group_id,
    value: node.group_id,
    title: node.group_name,
    name: node.group_name,
    displayName: displayNames.get(node.group_id) ?? node.group_name,
    disabled: disabledIds.has(node.group_id),
    disabledLabel: disabledLabels[node.group_id],
    children: toDataNodes(
      node.children,
      displayNames,
      disabledIds,
      disabledLabels
    ),
  }));
}

/**
 * Shared group tree dropdown (antd TreeSelect).
 *
 * Options render as a plain indented tree: the hierarchy already conveys where
 * a group sits, so the full name path is not repeated under each option nor in
 * the selected value. A disabled option still shows its reason text, and
 * multi-select tags keep the tenant-wide disambiguated display name so
 * same-named groups stay distinguishable once flattened into tags.
 * The component only reads data; business writes stay with the caller.
 */
export default function GroupTreeSelect({
  tenantId = null,
  groups,
  value,
  onChange,
  multiple = false,
  disabledIds,
  disabledLabels,
  placeholder,
  allowClear = true,
  disabled = false,
  className,
  style,
}: GroupTreeSelectProps) {
  const internal = useGroupTree(groups === undefined ? tenantId : null, {
    enabled: groups === undefined,
  });
  const flat = groups ?? internal.flat;

  const treeData = useMemo(() => {
    const displayNames = buildDisplayNameMap(flat);
    return toDataNodes(
      buildGroupTree(flat),
      displayNames,
      new Set(disabledIds ?? []),
      disabledLabels ?? {}
    );
  }, [flat, disabledIds, disabledLabels]);

  // IDs the picker cannot resolve to a live group. A resource may still carry
  // IDs of groups that were deleted after the grant was written, and those
  // groups are absent from `flat`. They must be dropped rather than rendered
  // as a raw-number tag: a stray tag would be submitted back as if it were a
  // real selection, and the backend rejects the whole save on an unknown group
  // (invitation update raises 403, membership removal raises 404).
  const knownIds = useMemo(
    () => new Set(flat.map((group) => group.group_id)),
    [flat]
  );

  // With treeCheckStrictly the checkable value is {value,label}[]; keep the
  // external contract as plain number[] so callers stay ID-driven.
  const selectValue = multiple
    ? (Array.isArray(value) ? value : [])
        .filter((id) => knownIds.has(id))
        .map((id) => ({
          value: id,
          label: flat.find((g) => g.group_id === id)?.group_name ?? String(id),
        }))
    : ((value as number | null | undefined) ?? undefined);

  const handleChange = (next: unknown) => {
    if (!onChange) return;
    if (multiple) {
      const items = Array.isArray(next) ? next : [];
      onChange(
        items.map((item) =>
          typeof item === "object" && item !== null && "value" in item
            ? (item as { value: number }).value
            : (item as number)
        )
      );
    } else {
      onChange((next as number | null | undefined) ?? null);
    }
  };

  return (
    <TreeSelect
      className={className}
      style={{ width: "100%", ...style }}
      value={selectValue}
      onChange={handleChange}
      treeData={treeData}
      treeCheckable={multiple}
      treeCheckStrictly={multiple}
      treeDefaultExpandAll
      showSearch={{ treeNodeFilterProp: "name" }}
      treeNodeLabelProp="displayName"
      treeTitleRender={(node) => {
        const data = node as unknown as GroupTreeDataNode;
        // Disabled options carry the reason; enabled ones stay single-line.
        if (!data.disabledLabel) return <span>{data.name}</span>;
        return (
          <div className="flex flex-col py-0.5">
            <span>{data.name}</span>
            <Text type="secondary" className="text-xs">
              {data.disabledLabel}
            </Text>
          </div>
        );
      }}
      placeholder={placeholder}
      allowClear={allowClear}
      disabled={disabled}
      loading={groups === undefined && internal.isLoading}
    />
  );
}
