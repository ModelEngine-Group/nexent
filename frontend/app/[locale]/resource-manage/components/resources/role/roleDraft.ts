// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { RoleDraft } from "./roleConstants";
import {
  pageHasMenuPoint,
  pointAction,
  pointResource,
  tabIdForResource,
  tabResourceKeys,
  withDependencies,
  type CatalogIndex,
} from "./roleUtils";

/** A draft update plus the points it added that the caller did not request. */
export interface RoleDraftResult {
  draft: RoleDraft;
  added: string[];
  /**
   * Prerequisites the change needed but could not grant because their menu is
   * hidden. The change is refused as a whole when this is not empty.
   */
  blocked?: string[];
  /** Selected points the change cleared, beyond the ones it was asked to. */
  removed?: string[];
}

/** The page a point belongs to, when the catalog knows it. */
function pageOf(code: string, index: CatalogIndex) {
  return index.pageByResourceKey.get(pointResource(code));
}

/**
 * A ":use" point is a capability, not a navigation grant: it lets the role
 * pick the resource elsewhere and never opens the menu. Selecting it alone
 * therefore does not open a menu, but hiding the menu still clears it along
 * with the page's other points (dependents are cleared transitively).
 */
function isCapability(code: string): boolean {
  return pointAction(code) === "use";
}

/**
 * True when the point opens a menu the preview hid, or belongs to a resource
 * whose tab on its page is hidden.
 */
function isHidden(
  code: string,
  draft: RoleDraft,
  index: CatalogIndex
): boolean {
  const pageDef = pageOf(code, index);
  if (!pageDef) return false;
  if (draft.hiddenMenus.has(pageDef.route)) return true;
  const tabId = tabIdForResource(pageDef.key, pointResource(code));
  return !!tabId && draft.hiddenTabs.has(tabId);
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
    if (isCapability(item)) return;
    const pageDef = pageOf(item, index);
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
    const pageDef = pageOf(code, index);
    if (pageDef && !pageDef.fixed && !pageHasMenuPoint(pageDef, permissions)) {
      next.delete(pageDef.route);
    }
  });
  return next;
}

/** Prerequisites the selection newly needs that sit behind a hidden menu. */
function blockedDependencies(
  next: Set<string>,
  before: Set<string>,
  draft: RoleDraft,
  index: CatalogIndex
): string[] {
  return [...next].filter(
    (code) => !before.has(code) && isHidden(code, draft, index)
  );
}

/**
 * The listed points plus every selected point that needs one of them. A point
 * whose prerequisite is gone cannot work, so it has to go too: the only place
 * that offers the prerequisite is the page being hidden, and that page is
 * about to be locked.
 */
function pointsAndDependents(
  codes: string[],
  permissions: Set<string>,
  index: CatalogIndex
): Set<string> {
  const gone = new Set(codes);
  let changed = true;
  while (changed) {
    changed = false;
    [...permissions].forEach((code) => {
      if (gone.has(code)) return;
      const requires = index.pointByCode.get(code)?.requires ?? [];
      if (requires.some((dependency) => gone.has(dependency))) {
        gone.add(code);
        changed = true;
      }
    });
  }
  return gone;
}

/**
 * Selected points that genuinely need `code`. The 全部范围 toggle is a
 * select-all convenience, not a real operation, so it never counts as a
 * dependent: a row holding only view + full_scope must stay fully clickable
 * instead of locking view behind a toggle the user can simply clear.
 */
function realDependents(
  code: string,
  permissions: Set<string>,
  index: CatalogIndex
): string[] {
  return [...permissions].filter(
    (other) =>
      other !== code &&
      pointAction(other) !== "full_scope" &&
      (index.pointByCode.get(other)?.requires ?? []).includes(code)
  );
}

/** Check or uncheck one permission point. */
export function toggleDraftPermission(
  draft: RoleDraft,
  code: string,
  checked: boolean,
  index: CatalogIndex
): RoleDraftResult {
  // A hidden page keeps no permissions: its group is locked, so checking one
  // of its points here would only get wiped by the next menu toggle.
  if (isHidden(code, draft, index)) {
    return { draft, added: [] };
  }
  // 全部范围 is the resource's select-all toggle, a UI convenience rather than
  // a stored grant: on selects every real point of the resource, off clears
  // them. The toggle itself is never persisted, so it can never lock a
  // prerequisite nor leave a dangling "all scope without view" state.
  if (pointAction(code) === "full_scope") {
    const resourceKey = pointResource(code);
    const page = index.pageByResourceKey.get(resourceKey);
    const resource = page?.resources.find((item) => item.key === resourceKey);
    const codes = (resource ? resource.points.map((point) => point.code) : [])
      .filter((item) => pointAction(item) !== "full_scope");
    return setDraftPermissions(draft, codes, checked, index);
  }
  const before = draft.permissions;
  if (!checked) {
    // A point a real operation still needs is locked on: it cannot be
    // unchecked while its dependents stay selected. The 全部范围 toggle does
    // not count, so view + full_scope alone never locks the row.
    if (realDependents(code, before, index).length > 0) {
      return { draft, added: [] };
    }
    const next = new Set(before);
    next.delete(code);
    // Only the page of the unchecked point can lose its menu here; menus the
    // administrator enabled explicitly stay until that page is touched.
    const menus = new Set(draft.menus);
    const pageDef = pageOf(code, index);
    if (pageDef && !pageDef.fixed && !pageHasMenuPoint(pageDef, next)) {
      menus.delete(pageDef.route);
    }
    return { draft: { ...draft, permissions: next, menus }, added: [] };
  }
  const next = withDependencies([...before, code], index.pointByCode);
  // A prerequisite behind a hidden menu cannot be granted, so the point that
  // needs it cannot be granted either.
  const blocked = blockedDependencies(next, before, draft, index);
  if (blocked.length > 0) {
    return { draft, added: [], blocked };
  }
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
    // Clearing a batch cascades to whatever needs the cleared points, the
    // same rule a single uncheck follows.
    const gone = pointsAndDependents(codes, before, index);
    const next = new Set([...before].filter((item) => !gone.has(item)));
    const menus = pruneMenus(draft.menus, next, [...gone], index);
    const requested = new Set(codes);
    return {
      draft: { ...draft, permissions: next, menus },
      added: [],
      removed: [...gone].filter(
        (item) => !requested.has(item) && before.has(item)
      ),
    };
  }
  const next = withDependencies([...before, ...codes], index.pointByCode);
  const blocked = blockedDependencies(next, before, draft, index);
  if (blocked.length > 0) {
    return { draft, added: [], blocked };
  }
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

/**
 * Show or hide a whole menu. Hiding one clears every permission that opens
 * the menu and locks the group, so a menu nobody can reach never keeps access.
 * Showing it again only unlocks the group: the permissions stay cleared until
 * they are picked again.
 */
export function toggleDraftMenu(
  draft: RoleDraft,
  route: string,
  checked: boolean,
  index: CatalogIndex
): RoleDraftResult {
  const pageDef = index.pageByRoute.get(route);
  if (!pageDef) return { draft, added: [] };

  const menus = new Set(draft.menus);
  const hiddenMenus = new Set(draft.hiddenMenus);
  if (checked) {
    menus.add(route);
    hiddenMenus.delete(route);
    return { draft: { ...draft, menus, hiddenMenus }, added: [] };
  }

  menus.delete(route);
  hiddenMenus.add(route);
  const own = pageDef.resources
    .flatMap((resource) => resource.points.map((point) => point.code));
  const gone = pointsAndDependents(own, draft.permissions, index);
  const permissions = new Set(
    [...draft.permissions].filter((code) => !gone.has(code))
  );
  // A page that only kept its menu through a cleared point loses it too.
  const pruned = pruneMenus(menus, permissions, [...gone], index);
  // Tabs of a hidden menu cannot be reached, so forgetting them keeps
  // "show again" one step instead of a tab-by-tab cleanup afterwards.
  const hiddenTabs = new Set(
    [...draft.hiddenTabs].filter((id) => !id.startsWith(`${pageDef.key}.`))
  );
  return {
    draft: { ...draft, permissions, menus: pruned, hiddenMenus, hiddenTabs },
    added: [],
    // Report only what the draft really lost: a page can list points the role
    // never had, and warning about those would be a lie.
    removed: [...gone].filter((code) => draft.permissions.has(code)),
  };
}

/**
 * Hide or restore one tab ("<page key>.<tab key>") of a visible menu. Hiding
 * the last tab that exposes a resource clears that resource's permissions and
 * locks its row, the same rule as hiding a whole menu; restoring only unlocks.
 */
export function setDraftTabHidden(
  draft: RoleDraft,
  id: string,
  hidden: boolean,
  index: CatalogIndex
): RoleDraftResult {
  const hiddenTabs = new Set(draft.hiddenTabs);
  if (!hidden) {
    hiddenTabs.delete(id);
    return { draft: { ...draft, hiddenTabs }, added: [] };
  }
  hiddenTabs.add(id);
  const dot = id.indexOf(".");
  const pageKey = id.slice(0, dot);
  const tabKey = id.slice(dot + 1);
  const pageDef = [...index.pageByRoute.values()].find(
    (page) => page.key === pageKey
  );
  if (!pageDef) return { draft: { ...draft, hiddenTabs }, added: [] };
  const affected = tabResourceKeys(pageKey, tabKey);
  const own = pageDef.resources
    .filter((resource) => affected.includes(resource.key))
    .flatMap((resource) => resource.points.map((point) => point.code));
  if (own.length === 0) {
    return { draft: { ...draft, hiddenTabs }, added: [] };
  }
  const gone = pointsAndDependents(own, draft.permissions, index);
  const permissions = new Set(
    [...draft.permissions].filter((code) => !gone.has(code))
  );
  const pruned = pruneMenus(draft.menus, permissions, [...gone], index);
  return {
    draft: { ...draft, permissions, menus: pruned, hiddenTabs },
    added: [],
    removed: [...gone].filter((code) => draft.permissions.has(code)),
  };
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

/**
 * Expand the select-all toggle into a persisted grant on save: when every
 * real point of a resource is selected, the backend full_scope point must
 * accompany them, otherwise check() downgrades the role to SCOPED and
 * "edit all in tenant" affordances stay off despite the UI showing 全选.
 * The toggle itself never enters the draft, so this is the only place the
 * stored grant is derived.
 */
export function permissionsForSave(
  permissions: Set<string>,
  index: CatalogIndex
): string[] {
  const result = new Set(permissions);
  const byResource = new Map<string, { real: string[]; scope?: string }>();
  for (const point of index.pointByCode.values()) {
    const resourceKey = pointResource(point.code);
    const entry = byResource.get(resourceKey) ?? { real: [] };
    if (pointAction(point.code) === "full_scope") entry.scope = point.code;
    else entry.real.push(point.code);
    byResource.set(resourceKey, entry);
  }
  for (const { real, scope } of byResource.values()) {
    if (!scope) continue;
    // Derive from scratch: a draft loaded from a saved full-scope role (or a
    // page-level bulk select) may still carry the scope point after one real
    // permission was unchecked. Strip it first, then re-add only when every
    // real point of the resource is selected.
    result.delete(scope);
    if (real.length > 0 && real.every((code) => permissions.has(code))) {
      result.add(scope);
    }
  }
  return [...result];
}
