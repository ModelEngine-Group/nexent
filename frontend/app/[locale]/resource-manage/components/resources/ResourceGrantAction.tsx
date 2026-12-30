// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useLayoutEffect, useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { App, Button, Tooltip } from "antd";
import { ShieldCheck } from "lucide-react";
import { useTranslation } from "react-i18next";
import { ResourceGrantDialog } from "@/components/common/resource-grant/ResourceGrantDialog";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { hasRole } from "@/lib/roles";
import { fetchGroupTree } from "@/services/groupService";
import {
  getGrantConfig,
  getResourceGrants,
  grantQueryKeys,
  toGrantPayload,
} from "@/services/resourceGrantService";
import type {
  GrantDraft,
  GrantPayload,
  GrantResourceType,
} from "@/types/resourceGrant";

interface Props {
  tenantId: string | null;
  resourceType: Exclude<GrantResourceType, "aidp_kb">;
  resourceId: string;
  name: string;
  disabled?: boolean;
  isOfficialSkill?: boolean;
  confirmSave?: (
    draft: GrantDraft,
    previous: GrantDraft
  ) => Promise<boolean> | null;
  onSave: (grant: GrantPayload) => Promise<unknown>;
  onSaved: () => unknown;
}

export function ResourceGrantAction(props: Props) {
  const { user, hasPermission } = useAuthorizationContext();
  const { tenantId, resourceType, resourceId } = props;
  // Only model grants support an explicit target tenant on both read and write.
  if (
    !tenantId ||
    !resourceId ||
    (resourceType !== "model" && tenantId !== user?.tenantId) ||
    (resourceType === "kb" && !hasPermission("kb:edit")) ||
    (resourceType === "model" && !hasPermission("model:edit"))
  ) {
    return null;
  }
  return (
    <GrantButton
      key={JSON.stringify([tenantId, resourceType, resourceId])}
      {...props}
      tenantId={tenantId}
      showCoverage={hasRole(user, "ADMIN", "SU", "OPS")}
    />
  );
}

function GrantButton({
  tenantId,
  showCoverage,
  resourceType,
  resourceId,
  name,
  disabled,
  isOfficialSkill,
  confirmSave,
  onSave,
  onSaved,
}: Props & { tenantId: string; showCoverage: boolean }) {
  const { t } = useTranslation("common");
  const { message } = App.useApp();
  const client = useQueryClient();
  const [open, setOpen] = useState(false);
  const pendingConfirmation = useRef<Promise<boolean> | null>(null);
  useLayoutEffect(() => {
    return () => {
      pendingConfirmation.current = null;
    };
  }, [open]);
  const load = useMutation({
    mutationFn: async () => {
      const [config, groups, initial] = await Promise.all([
        getGrantConfig(resourceType),
        fetchGroupTree(tenantId),
        resourceType === "model"
          ? getResourceGrants(resourceType, resourceId, tenantId)
          : getResourceGrants(resourceType, resourceId),
      ]);
      if (
        !config?.actions?.length ||
        !config.scopes?.length ||
        !initial?.scope ||
        !Array.isArray(initial.items) ||
        !Array.isArray(groups)
      ) {
        throw new Error("Invalid grant response");
      }
      // Official skills have implicit tenant-wide view access even without grant rows.
      const implicitView =
        resourceType === "skill" &&
        isOfficialSkill &&
        initial.scope === "groups" &&
        initial.items.length === 0 &&
        config.scopes.some(({ code }) => code === "all");
      const displayed: GrantDraft = implicitView
        ? { ...initial, scope: "all", action: "view" }
        : initial;
      return { config, groups, initial, displayed, implicitView };
    },
    onSuccess: () => setOpen(true),
    onError: () => {
      void message.error(t("resourceGrant.loadFailed"));
    },
  });
  const save = useMutation({
    mutationFn: onSave,
    onSuccess: () => {
      setOpen(false);
      void message.success(t("resourceGrant.saveSuccess"));
      void client.invalidateQueries({
        queryKey: grantQueryKeys.resource(resourceType, resourceId),
      });
      void client.invalidateQueries({
        queryKey: ["grants-by-group", tenantId],
      });
      void onSaved();
    },
    onError: () => {
      void message.error(t("resourceGrant.saveFailed"));
    },
  });

  return (
    <>
      <Tooltip title={t("resourceGrant.edit")} trigger={["hover", "focus"]}>
        <Button
          type="text"
          size="small"
          icon={<ShieldCheck className="h-4 w-4" />}
          aria-label={t("resourceGrant.edit")}
          disabled={disabled}
          loading={load.isPending}
          onClick={() => load.mutate()}
        />
      </Tooltip>
      {open && load.data && (
        <ResourceGrantDialog
          config={load.data.config}
          groups={load.data.groups}
          initial={load.data.displayed}
          resourceType={resourceType}
          coverageTenantId={showCoverage ? tenantId : undefined}
          resourceName={name}
          saving={save.isPending}
          readOnly={
            resourceType === "skill" &&
            load.data.initial.can_manage_grants !== true
          }
          onCancel={() => setOpen(false)}
          onConfirm={async (draft) => {
            if (save.isPending || pendingConfirmation.current) return;
            const payload = toGrantPayload(draft);
            if (
              (load.data.implicitView && draft.scope === "all") ||
              JSON.stringify(payload) ===
              JSON.stringify(toGrantPayload(load.data.initial))
            ) {
              setOpen(false);
              return;
            }
            const confirmation = confirmSave?.(draft, load.data.initial);
            if (confirmation) {
              pendingConfirmation.current = confirmation;
              const confirmed = await confirmation;
              if (pendingConfirmation.current !== confirmation) return;
              pendingConfirmation.current = null;
              if (!confirmed) return;
            }
            save.mutate(payload);
          }}
        />
      )}
    </>
  );
}
