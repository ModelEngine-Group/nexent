// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useTranslation } from "react-i18next";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { useConfirmModal } from "@/hooks/useConfirmModal";
import { hasRole } from "@/lib/roles";
import type { GrantDraft } from "@/types/resourceGrant";

export function useKnowledgeGrantConfirmation(can: (key: string) => boolean) {
  const { t } = useTranslation("common");
  const { user, groupIds = [] } = useAuthorizationContext();
  const { confirm } = useConfirmModal();

  // A null result means the caller keeps edit access and can save directly.
  return (permission: string, draft: GrantDraft, previous: GrantDraft) => {
    if (permission !== "EDIT") return null;

    const isPrivate = draft.scope === "groups" && !draft.items.length;
    const hasGroupEdit = (grant: GrantDraft) =>
      grant.items.some(
        (row) => row.action === "edit" && groupIds.includes(row.group_id)
      );
    // Private knowledge bases are creator-only, even for full-scope editors.
    if (
      !isPrivate &&
      (hasRole(user, "ADMIN", "SU", "ASSET_OWNER") ||
        can("kb:full_scope") ||
        !hasGroupEdit(previous) ||
        hasGroupEdit(draft))
    ) {
      return null;
    }

    const keepsView =
      draft.scope === "all" ||
      draft.items.some((row) => groupIds.includes(row.group_id));
    return Promise.resolve(
      confirm({
        title: t(
          isPrivate
            ? "resourceGrant.knowledgePrivateTitle"
            : "resourceGrant.knowledgeConfirmTitle"
        ),
        content: t(
          isPrivate
            ? "resourceGrant.knowledgePrivateWarning"
            : keepsView
              ? "resourceGrant.knowledgeEditWarning"
              : "resourceGrant.knowledgeRevokeWarning"
        ),
        okText: t(
          isPrivate ? "resourceGrant.knowledgeMakePrivate" : "common.confirm"
        ),
        danger: true,
      })
    );
  };
}
