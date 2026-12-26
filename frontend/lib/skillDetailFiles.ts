// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { SkillFileContent } from "../types/skill";

export interface SkillDetailFileNode {
  key: string;
  title: string;
  isLeaf: boolean;
  children?: SkillDetailFileNode[];
}

/** Preserve folder ancestry when filtering, using full paths as stable keys. */
export function buildSkillDetailTree(
  files: SkillFileContent[],
  search = "",
  folders: string[] = []
) {
  const roots: SkillDetailFileNode[] = [];
  const nodes = new Map<string, SkillDetailFileNode>();
  const query = search.trim().toLowerCase();
  function insert(path: string, folder: boolean) {
    if (query && !path.toLowerCase().includes(query)) return;
    const parts = path.split("/").filter(Boolean);
    let children = roots;
    parts.forEach((part, index) => {
      const key = parts.slice(0, index + 1).join("/");
      let node = nodes.get(key);
      if (!node) {
        const isLeaf = !folder && index === parts.length - 1;
        node = {
          key,
          title: part,
          isLeaf,
          ...(isLeaf ? {} : { children: [] }),
        };
        nodes.set(key, node);
        children.push(node);
      }
      children = node.children ?? [];
    });
  }
  for (const file of files) insert(file.path, false);
  for (const folder of folders) insert(folder, true);
  return roots;
}
