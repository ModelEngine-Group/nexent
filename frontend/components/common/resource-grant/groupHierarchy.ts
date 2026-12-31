// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { Group } from "@/services/groupService";

export function groupHierarchy(groups: Group[]) {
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
}

export function groupAndDescendants(
  root: number,
  children: Map<number, Group[]>
) {
  const ids = [root];
  for (const id of ids) {
    ids.push(...(children.get(id) ?? []).map((group) => group.group_id));
  }
  return ids;
}
