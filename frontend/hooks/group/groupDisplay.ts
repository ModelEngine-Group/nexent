// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { Group } from "@/services/groupService";

/** A group row with its assembled children (siblings ordered by group_id asc). */
export interface GroupTreeNode extends Group {
  children: GroupTreeNode[];
}

/**
 * Assemble flat tree rows into a hierarchy by parent_group_id.
 * Siblings are ordered by group_id ascending (creation order); rows whose
 * parent is missing from the input are treated as top-level so a partial
 * payload never hides groups.
 */
export function buildGroupTree(flat: Group[]): GroupTreeNode[] {
  const nodes = new Map<number, GroupTreeNode>();
  for (const group of flat) {
    nodes.set(group.group_id, { ...group, children: [] });
  }
  const roots: GroupTreeNode[] = [];
  for (const node of nodes.values()) {
    const parent =
      node.parent_group_id != null
        ? nodes.get(node.parent_group_id)
        : undefined;
    if (parent && parent.group_id !== node.group_id) {
      parent.children.push(node);
    } else {
      roots.push(node);
    }
  }
  const byIdAsc = (a: GroupTreeNode, b: GroupTreeNode) =>
    a.group_id - b.group_id;
  const sortRecursive = (list: GroupTreeNode[]) => {
    list.sort(byIdAsc);
    for (const node of list) sortRecursive(node.children);
  };
  sortRecursive(roots);
  return roots;
}

/** Ancestor chain from the root down to the direct parent (cycle-safe). */
function ancestorChain(group: Group, byId: Map<number, Group>): Group[] {
  const chain: Group[] = [];
  const visited = new Set<number>([group.group_id]);
  let parentId = group.parent_group_id;
  while (parentId != null && !visited.has(parentId)) {
    const parent = byId.get(parentId);
    if (!parent) break;
    chain.unshift(parent);
    visited.add(parentId);
    parentId = parent.parent_group_id;
  }
  return chain;
}

/** Full name path such as "全院员工 / 内科" for the given group. */
export function getFullNamePath(
  group: Group,
  byId: Map<number, Group>
): string {
  return [
    ...ancestorChain(group, byId).map((g) => g.group_name),
    group.group_name,
  ].join(" / ");
}

/** 1-based level from group_path, falling back to the parent chain length. */
export function getGroupLevel(group: Group, byId: Map<number, Group>): number {
  const pathIds = (group.group_path || "").split("/").filter(Boolean);
  if (pathIds.length > 0) return pathIds.length;
  return ancestorChain(group, byId).length + 1;
}

/** All descendant IDs of a group (excluding itself), from flat rows. */
export function getDescendantIds(groupId: number, flat: Group[]): number[] {
  const childrenByParent = new Map<number, number[]>();
  for (const group of flat) {
    if (group.parent_group_id != null) {
      const list = childrenByParent.get(group.parent_group_id) ?? [];
      list.push(group.group_id);
      childrenByParent.set(group.parent_group_id, list);
    }
  }
  const result: number[] = [];
  const queue = [...(childrenByParent.get(groupId) ?? [])];
  const visited = new Set<number>([groupId]);
  while (queue.length > 0) {
    const id = queue.shift()!;
    if (visited.has(id)) continue;
    visited.add(id);
    result.push(id);
    queue.push(...(childrenByParent.get(id) ?? []));
  }
  return result;
}

/**
 * Disambiguated display names for the whole tenant tree.
 *
 * A tenant-unique name is shown as-is. For a duplicated name set, take the
 * smallest ancestor depth d (starting at 1) such that the labels
 * "nearest d ancestor names / name" are pairwise distinct inside the set;
 * top-level names are unique, so the search always terminates.
 */
export function buildDisplayNameMap(flat: Group[]): Map<number, string> {
  const byId = new Map(flat.map((g) => [g.group_id, g]));
  const byName = new Map<string, Group[]>();
  for (const group of flat) {
    const list = byName.get(group.group_name) ?? [];
    list.push(group);
    byName.set(group.group_name, list);
  }

  const result = new Map<number, string>();
  for (const [name, sameNameGroups] of byName) {
    if (sameNameGroups.length === 1) {
      result.set(sameNameGroups[0].group_id, name);
      continue;
    }
    const chains = new Map<number, Group[]>(
      sameNameGroups.map((g) => [g.group_id, ancestorChain(g, byId)])
    );
    const maxDepth = Math.max(
      ...sameNameGroups.map((g) => chains.get(g.group_id)!.length)
    );
    let labels = new Map<number, string>(
      sameNameGroups.map((g) => [g.group_id, name])
    );
    for (let depth = 1; depth <= maxDepth; depth += 1) {
      labels = new Map(
        sameNameGroups.map((g) => {
          const chain = chains.get(g.group_id)!;
          const nearest = chain.slice(-depth).map((a) => a.group_name);
          return [g.group_id, [...nearest, name].join(" / ")];
        })
      );
      if (new Set(labels.values()).size === sameNameGroups.length) break;
    }
    for (const [id, label] of labels) result.set(id, label);
  }
  return result;
}
