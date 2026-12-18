// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { RoleDraft } from "./roleConstants";
import {
  pageHasMenuPoint,
  pointAction,
  pointResource,
  withDependencies,
  type CatalogIndex,
} from "./roleUtils";

/** A draft update plus the points it added that the caller did not request. */
export interface RoleDraftResult {
  draft: RoleDraft;
  added: string[];
}

/**
 * Menus follow only the points the administrator explicitly picked.
 * Auto-added dependencies (model:use, cross-resource view) are capabilities,
 * not navigation grants, so they never open a menu. A page loses its menu
 * once no selected point can open it. The preview can independently hide a
 * page or any of its tabs.
 */
function openMenusFor(
  menus: Set<string>,
  requested: string[],
  index: CatalogIndex
): Set<string> {
  const next = new Set(menus);
  requested.forEach((item) => {
    if (item.endsWith(":use")) return;
    const pageDef = index.pageByResourceKey.get(pointResource(item));
    if (pageDef && !pageDef.fixed) {
      next.add(pageDef.route);
    }
  });
  return next;
}

function pruneMenus(
  menus: Set<string>,
  permissions: Set<string>,
  codes: string[],
  index: CatalogIndex
): Set<string> {
  const next = new Set(menus);
  codes.forEach((code) => {
    const pageDef = index.pageByResourceKey.get(pointResource(code));
    if (pageDef && !pageDef.fixed && !pageHasMenuPoint(pageDef, permissions)) {
      next.delete(pageDef.route);
    }
  });
  return next;
}

/** Check or uncheck one permission point. */
export function toggleDraftPermission(
  draft: RoleDraft,
  code: string,
  checked: boolean,
  index: CatalogIndex
): RoleDraftResult {
  // 全部范围 is the resource's select-all: on selects every point of the
  // resource, off clears them.
  if (pointAction(code) === "full_scope") {
    const resourceKey = pointResource(code);
    const page = index.pageByResourceKey.get(resourceKey);
    const resource = page?.resources.find((item) => item.key === resourceKey);
    const codes = resource
      ? resource.points.map((point) => point.code)
      : [code];
    return setDraftPermissions(draft, codes, checked, index);
  }
  const before = draft.permissions;
  if (!checked) {
    // A point still required by another selected point cannot be removed.
    const dependents = [...before].filter((other) =>
      (index.pointByCode.get(other)?.requires ?? []).includes(code)
    );
    if (dependents.length > 0) {
      return { draft, added: [] };
    }
    const next = new Set(before);
    next.delete(code);
    // Only the page of the unchecked point can lose its menu here; menus the
    // administrator enabled explicitly stay until that page is touched.
    const menus = new Set(draft.menus);
    const pageDef = index.pageByResourceKey.get(pointResource(code));
    if (pageDef && !pageDef.fixed && !pageHasMenuPoint(pageDef, next)) {
      menus.delete(pageDef.route);
    }
    return { draft: { ...draft, permissions: next, menus }, added: [] };
  }
  const next = withDependencies([...before, code], index.pointByCode);
  const added = [...next].filter((item) => !before.has(item));
  return {
    draft: {
      ...draft,
      permissions: next,
      menus: openMenusFor(draft.menus, [code], index),
    },
    added,
  };
}

/** Check or uncheck every listed point at once. */
export function setDraftPermissions(
  draft: RoleDraft,
  codes: string[],
  checked: boolean,
  index: CatalogIndex
): RoleDraftResult {
  const before = draft.permissions;
  if (!checked) {
    const next = new Set(before);
    codes.forEach((code) => next.delete(code));
    // Only the pages of the cleared points can lose their menus here; menus
    // the administrator enabled explicitly stay until their page is touched.
    const menus = pruneMenus(draft.menus, next, codes, index);
    return { draft: { ...draft, permissions: next, menus }, added: [] };
  }
  const next = withDependencies([...before, ...codes], index.pointByCode);
  const added = [...next].filter((item) => !before.has(item));
  return {
    draft: {
      ...draft,
      permissions: next,
      menus: openMenusFor(draft.menus, codes, index),
    },
    added,
  };
}

/** Show or hide a whole menu in the preview without touching permissions. */
export function toggleDraftMenu(
  draft: RoleDraft,
  route: string,
  checked: boolean
): RoleDraft {
  const menus = new Set(draft.menus);
  if (checked) menus.add(route);
  else menus.delete(route);
  return { ...draft, menus };
}

/** Hide or restore one tab ("<page key>.<tab key>") of a visible menu. */
export function setDraftTabHidden(
  draft: RoleDraft,
  id: string,
  hidden: boolean
): RoleDraft {
  const hiddenTabs = new Set(draft.hiddenTabs);
  if (hidden) hiddenTabs.add(id);
  else hiddenTabs.delete(id);
  return { ...draft, hiddenTabs };
}

/** Restore every hidden tab of one menu. */
export function restoreDraftTabs(draft: RoleDraft, ids: string[]): RoleDraft {
  const hiddenTabs = new Set(draft.hiddenTabs);
  ids.forEach((id) => hiddenTabs.delete(id));
  return { ...draft, hiddenTabs };
}

/**
 * Required dependencies the user removed after they were auto-added. Saving
 * such a role is allowed but the drawer warns first.
 */
export function missingDependencies(
  permissions: Set<string>,
  index: CatalogIndex
): string[] {
  return [
    ...new Set(
      [...permissions].flatMap((code) =>
        (index.pointByCode.get(code)?.requires ?? []).filter(
          (dependency) =>
            index.pointByCode.has(dependency) && !permissions.has(dependency)
        )
      )
    ),
  ];
}
