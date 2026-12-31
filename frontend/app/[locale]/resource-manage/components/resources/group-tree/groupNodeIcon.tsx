// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { CSSProperties } from "react";
import { Building2, Network, UsersRound } from "lucide-react";
import type { Group } from "@/services/groupService";

/**
 * Node glyph of the organization tree, shared by the node title and the drag
 * overlay so a dragged group keeps the icon it had in the tree.
 *
 * A group with children reads as an organization: a building at the top
 * level, a network (department hub) once nested. A leaf group holds people
 * directly and reads as a team.
 *
 * Returns static JSX per branch rather than a locally selected component
 * variable: a component picked during render would reset its state on every
 * render (react-hooks/static-components). The icons are decorative, so no
 * aria-label is added; the group name beside them carries the meaning.
 */
export function renderGroupNodeIcon(
  group: Group,
  hasChildren: boolean,
  style?: CSSProperties
) {
  const className = "h-4 w-4 shrink-0";
  if (!hasChildren) return <UsersRound className={className} style={style} />;
  if (group.parent_group_id == null) {
    return <Building2 className={className} style={style} />;
  }
  return <Network className={className} style={style} />;
}
