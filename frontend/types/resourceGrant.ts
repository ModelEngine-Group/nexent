// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

export type GrantResourceType =
  "kb" | "aidp_kb" | "agent" | "mcp" | "skill" | "model";
export type GrantScope = "groups" | "all";
export type GrantAction = "view" | "edit" | "use";

export interface GrantItem {
  group_id: number;
  action: GrantAction;
}

export interface GrantPayload {
  scope: GrantScope;
  items: GrantItem[];
}

export interface GrantRow extends GrantItem {
  group_name: string;
  group_path: string;
}

export interface GrantDraft {
  scope: GrantScope;
  items: GrantRow[];
  /** UI only: an unfinished group selection must not be submitted as Private. */
  pendingGroupSelection?: true;
  can_manage_grants?: boolean;
  /**
   * The action of a stored tenant-wide grant. Group grants and a draft that was
   * never loaded leave it out.
   */
  action?: GrantAction;
}

interface GrantOption<T> {
  code: T;
  name_zh: string;
  name_en: string;
}

export interface GrantConfig {
  resource_type?: GrantResourceType;
  scopes: GrantOption<GrantScope>[];
  actions: (GrantOption<GrantAction> & { description_zh: string })[];
  default_scope: GrantScope;
  default_action: GrantAction;
}

export interface GroupGrantResource {
  resource_type: GrantResourceType;
  resource_id: string;
  resource_name: string;
  action: GrantAction;
}
