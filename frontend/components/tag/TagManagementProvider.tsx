// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { TagManagementContext } from "@/hooks/tagManagementContext";
import { tagManagementApi } from "@/services/tagManagementService";
import type { TagBucketKey } from "@/types/tagManagement";
import TagDefinitionManagementModal from "./TagDefinitionManagementModal";

// Keep the drawer alive when its originating popover is destroyed.
export default function TagManagementProvider({
  children,
}: {
  children: ReactNode;
}) {
  const { user, hasPermission } = useAuthorizationContext();
  const queryClient = useQueryClient();
  const [key, setKey] = useState<TagBucketKey | null>(null);
  const [revisions, setRevisions] = useState<Record<number, number>>({});
  const canManage = hasPermission("tag_library:edit");
  const canCreate = hasPermission("tag_library:create");
  const canDelete = hasPermission("tag_library:delete");
  const allowed = canManage || canCreate || canDelete;
  const libraries = useQuery({
    queryKey: ["tagLibraries", user?.tenantId],
    queryFn: () => tagManagementApi.listLibraries(),
    enabled: allowed && !!key,
  });
  const library = libraries.data?.find((item) => item.bucket_key === key);

  function close() {
    setKey(null);
    if (!library) return;
    const id = library.bucket_id;
    setRevisions((prev) => ({ ...prev, [id]: (prev[id] ?? 0) + 1 }));
    if (key === "default_resource") {
      void queryClient.invalidateQueries({
        queryKey: ["resourceTagDefinitions"],
      });
      void queryClient.invalidateQueries({ queryKey: ["resourceTagMatches"] });
    }
  }

  return (
    <TagManagementContext.Provider
      value={{ open: allowed ? setKey : undefined, revisions }}
    >
      {children}
      {allowed && key && (
        <TagDefinitionManagementModal
          open
          onClose={close}
          bucketId={library?.bucket_id ?? 0}
          capacity={library?.definition_capacity}
          canManage={canManage}
          canCreate={canCreate}
          canDelete={canDelete}
          documentTags={key === "knowledge_content"}
          onRetry={
            !library && !libraries.isPending
              ? () => void libraries.refetch()
              : undefined
          }
          error={libraries.error?.message}
        />
      )}
    </TagManagementContext.Provider>
  );
}
