// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { App } from "antd";
import { useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import log from "@/lib/logger";
import {
  deleteMcpToolService,
  healthcheckMcpToolService,
  listMcpRuntimeTools,
  refreshMcpToolCount,
  parseContainerMcpConfigJson,
  publishCommunityMcpTool,
  updateMcpToolService,
} from "@/services/mcpToolsService";
import { refreshToolListWithToast } from "./useRefreshToolListWithToast";
import { isHttpUrl, isSameStringArray } from "@/lib/mcpTools";
import {
  grantQueryKeys,
  toGrantPayload,
} from "@/services/resourceGrantService";
import { McpHealthStatus, McpTransportType } from "@/const/mcpTools";
import type { McpServiceItem } from "@/types/mcpTools";
import type { McpTool } from "@/types/agentConfig";
import type { GrantDraft } from "@/types/resourceGrant";
import { MCP_TOOLS_QUERY_KEYS } from "@/const/mcpTools";
import { MCP_SERVERS_QUERY_KEY } from "@/hooks/mcp/useMcpServerList";

interface ToolsModalState {
  visible: boolean;
  tools: McpTool[];
}

interface UseMcpServiceDetailParams {
  selectedService: McpServiceItem | null;
  onClose: () => void;
}

/**
 * Encapsulates all state and side effects required by the service detail modal.
 * The modal becomes a presentation component that just renders what this hook
 * returns.
 */
export function useMcpServiceDetail({
  selectedService,
  onClose,
}: UseMcpServiceDetailParams) {
  const { message } = App.useApp();
  const { t } = useTranslation("common");
  const queryClient = useQueryClient();

  const [draft, setDraft] = useState<McpServiceItem | null>(null);
  const draftRef = useRef<McpServiceItem | null>(null);
  const [healthChecking, setHealthChecking] = useState(false);
  const [toolsState, setToolsState] = useState<ToolsModalState>({
    visible: false,
    tools: [],
  });
  const [loadingTools, setLoadingTools] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [tagSaving, setTagSaving] = useState(false);
  // The grants confirmed in the editor. ``null`` means they were not changed,
  // and an update that does not carry them leaves the stored grants as they are.
  const [grant, setGrant] = useState<GrantDraft | null>(null);

  /* eslint-disable react-hooks/set-state-in-effect -- Reset the draft when a different saved service is selected. */
  useEffect(() => {
    setGrant(null);
    if (selectedService) {
      const newDraft = { ...selectedService };
      setDraft(newDraft);
      draftRef.current = newDraft;
    } else {
      setDraft(null);
      draftRef.current = null;
    }
  }, [selectedService]);
  /* eslint-enable react-hooks/set-state-in-effect */

  const invalidateServices = useCallback(() => {
    queryClient.invalidateQueries({ queryKey: MCP_TOOLS_QUERY_KEYS.services });
    queryClient.invalidateQueries({ queryKey: MCP_SERVERS_QUERY_KEY });
  }, [queryClient]);

  const updateTagsToServer = useCallback(
    async (newTags: string[]) => {
      const currentDraft = draftRef.current;
      if (!currentDraft) return;
      setTagSaving(true);
      try {
        await updateMcpToolService({
          mcp_id: currentDraft.mcpId,
          name: currentDraft.name.trim(),
          description: currentDraft.description,
          server_url: (currentDraft.serverUrl || "").trim(),
          tags: newTags,
          version: currentDraft.version,
          authorization_token:
            (currentDraft.authorizationToken ?? "").trim() || undefined,
          custom_headers: currentDraft.customHeaders,
        });
        // Update local state
        setDraft((prev) => {
          const updated = prev ? { ...prev, tags: newTags } : prev;
          draftRef.current = updated;
          return updated;
        });
        invalidateServices();
      } catch (error) {
        log.error("[useMcpServiceDetail] Update tags failed", { error });
        message.error(t("mcpTools.service.saveFailed"));
        // Revert local state on error
        setDraft((prev) => {
          const reverted = prev ? { ...prev, tags: currentDraft.tags } : prev;
          draftRef.current = reverted;
          return reverted;
        });
      } finally {
        setTagSaving(false);
      }
    },
    [invalidateServices, message, t]
  );

  const addTag = useCallback(
    (tag: string) => {
      const next = tag.trim();
      if (!next) return;
      const currentDraft = draftRef.current;
      if (!currentDraft) return;
      if (currentDraft.tags.includes(next)) return;
      updateTagsToServer([...currentDraft.tags, next]);
    },
    [updateTagsToServer]
  );

  const removeTag = useCallback(
    (index: number) => {
      const currentDraft = draftRef.current;
      if (!currentDraft) return;
      const newTags = currentDraft.tags.filter((_, i) => i !== index);
      updateTagsToServer(newTags);
    },
    [updateTagsToServer]
  );

  const runHealthCheck = useCallback(async () => {
    if (!draft || draft.mcpId < 0) return false;
    setHealthChecking(true);
    try {
      const result = await healthcheckMcpToolService({ mcp_id: draft.mcpId });
      const nextStatus =
        result.data?.health_status ?? McpHealthStatus.UNCHECKED;
      setDraft((prev) => (prev ? { ...prev, healthStatus: nextStatus } : prev));
      const healthy = nextStatus === McpHealthStatus.HEALTHY;
      if (healthy) message.success(t("mcpTools.service.healthOk"));
      else message.error(t("mcpTools.service.healthFailed"));
      invalidateServices();
      return healthy;
    } catch (error) {
      log.error("[useMcpServiceDetail] Health check failed", { error });
      message.error(t("mcpTools.service.healthFailed"));
      setDraft((prev) =>
        prev ? { ...prev, healthStatus: McpHealthStatus.UNHEALTHY } : prev
      );
      return false;
    } finally {
      setHealthChecking(false);
    }
  }, [draft, invalidateServices, message, t]);

  const selectedMcpId = selectedService?.mcpId;
  const loadTools = useCallback(async () => {
    if (selectedMcpId == null || selectedMcpId < 0) return;
    setLoadingTools(true);
    try {
      const result = await listMcpRuntimeTools(selectedMcpId);
      setToolsState({ visible: true, tools: result.data || [] });
    } catch (error) {
      log.error("[useMcpServiceDetail] Failed to load tools", { error });
      message.error(t("mcpTools.tools.loadFailed"));
    } finally {
      setLoadingTools(false);
    }
  }, [selectedMcpId, message, t]);

  const refreshTools = useCallback(async () => {
    if (!draft || draft.mcpId < 0) return;
    setLoadingTools(true);
    setToolsState((prev) => ({ ...prev, visible: true }));
    try {
      await refreshMcpToolCount(draft.mcpId);
      const result = await listMcpRuntimeTools(draft.mcpId);
      setToolsState({ visible: true, tools: result.data || [] });
      invalidateServices();
      queryClient.invalidateQueries({
        queryKey: MCP_TOOLS_QUERY_KEYS.myCommunity,
      });
      queryClient.invalidateQueries({
        queryKey: MCP_TOOLS_QUERY_KEYS.communityList,
      });
    } catch (error) {
      log.error("[useMcpServiceDetail] Failed to refresh tools", { error });
      message.error(t("mcpTools.tools.loadFailed"));
    } finally {
      setLoadingTools(false);
    }
  }, [draft, invalidateServices, message, queryClient, t]);

  const closeToolsModal = useCallback(() => {
    setToolsState({ visible: false, tools: [] });
  }, []);

  const hasUnsavedChanges = useMemo(() => {
    if (!draft || !selectedService) return false;
    return (
      grant !== null ||
      draft.name.trim() !== selectedService.name ||
      draft.description !== selectedService.description ||
      draft.serverUrl.trim() !== selectedService.serverUrl ||
      !isSameStringArray(draft.tags, selectedService.tags) ||
      (draft.authorizationToken ?? "") !==
        (selectedService.authorizationToken ?? "") ||
      (draft.version ?? "") !== (selectedService.version ?? "") ||
      (draft.sslVerify ?? true) !== (selectedService.sslVerify ?? true)
    );
  }, [draft, grant, selectedService]);

  const save = useCallback(
    async (draftOverride?: McpServiceItem | null): Promise<boolean> => {
      const currentDraft = draftOverride ?? draftRef.current;
      const currentSelected = selectedService;
      if (!currentDraft || !currentSelected) return false;
      const nextName = currentDraft.name.trim();
      const nextUrl = (currentDraft.serverUrl || "").trim();
      const nextToken = (currentDraft.authorizationToken ?? "").trim();
      const nextTags = currentDraft.tags;

      if (!nextName) {
        message.warning(t("mcpTools.add.validate.nameRequired"));
        return false;
      }
      if (
        currentDraft.transportType === McpTransportType.URL &&
        !isHttpUrl(nextUrl)
      ) {
        message.warning(t("mcpTools.add.validate.httpUrlFormat"));
        return false;
      }

      setSaving(true);
      try {
        await updateMcpToolService({
          mcp_id: currentDraft.mcpId,
          name: nextName,
          description: currentDraft.description,
          server_url: nextUrl,
          tags: nextTags,
          version: currentDraft.version,
          authorization_token: nextToken || undefined,
          custom_headers: currentDraft.customHeaders,
          config_json: currentDraft.configJson,
          // The stored grants change only when the editor confirmed a new grant.
          ...(grant ? { grant: toGrantPayload(grant) } : {}),
          shared_fields: currentDraft.sharedFields ?? undefined,
          ssl_verify: currentDraft.sslVerify,
        });
        message.success(t("mcpTools.service.saveSuccess"));
        invalidateServices();
        queryClient.invalidateQueries({
          queryKey: grantQueryKeys.resource("mcp", String(currentDraft.mcpId)),
        });
        return true;
      } catch (error) {
        log.error("[useMcpServiceDetail] Failed to save service", { error });
        // Show user-friendly message for known errors
        const msg = error instanceof Error ? error.message : "";
        if (msg.includes("MCP name already exists")) {
          message.error(t("mcpTools.add.error.nameExists"));
        } else {
          message.error(msg || t("mcpTools.service.saveFailed"));
        }
        return false;
      } finally {
        setSaving(false);
      }
    },
    [grant, invalidateServices, message, queryClient, selectedService, t]
  );

  const remove = useCallback(async () => {
    if (!selectedService || selectedService.mcpId < 0) return;
    setDeleting(true);
    try {
      await deleteMcpToolService(selectedService.mcpId);
      message.success(t("mcpTools.service.deleted"));
      invalidateServices();
      await refreshToolListWithToast({
        message,
        t,
        toastKey: "mcp-tools-refresh-tools-delete",
      });
      onClose();
    } catch (error) {
      log.error("[useMcpServiceDetail] Failed to delete service", { error });
      message.error(t("mcpTools.service.deleteFailed"));
    } finally {
      setDeleting(false);
    }
  }, [invalidateServices, message, onClose, selectedService, t]);

  /**
   * Publishes the current service to the community. Optional modal fields
   * override the snapshot stored on the new community row; the original MCP row
   * is never mutated.
   */
  const publish = useCallback(
    async (override?: {
      name?: string;
      description?: string;
      version?: string;
      tags?: string[];
      serverUrl?: string;
      containerConfigJson?: string;
      groupIds?: number[];
      ingroupPermission?: string;
      sharedFields?: Record<string, boolean>;
    }) => {
      if (!selectedService || selectedService.mcpId < 0) return false;
      setPublishing(true);
      try {
        const isContainer =
          selectedService.transportType === McpTransportType.CONTAINER;
        const editedConfigText = isContainer
          ? (override?.containerConfigJson ?? "").trim()
          : "";
        const parsedConfig = isContainer
          ? parseContainerMcpConfigJson(editedConfigText)
          : null;
        if (isContainer && !parsedConfig) {
          message.error(t("mcpTools.add.error.containerJsonInvalid"));
          return false;
        }

        const sourceName = (selectedService.name || "").trim();
        const sourceDesc = selectedService.description || "";
        const sourceVersion = (selectedService.version ?? "").trim();
        const editedName = (override?.name ?? sourceName).trim();
        const editedDesc = override?.description ?? sourceDesc;
        const editedVersion = (override?.version ?? sourceVersion).trim();
        const editedTags = override?.tags ?? selectedService.tags ?? [];
        const editedServerUrl = (
          override?.serverUrl ??
          selectedService.serverUrl ??
          ""
        ).trim();

        await publishCommunityMcpTool({
          mcp_id: selectedService.mcpId,
          name: editedName,
          description: editedDesc,
          version: editedVersion,
          tags: editedTags,
          ...(!isContainer ? { mcp_server: editedServerUrl } : {}),
          ...(parsedConfig ? { config_json: parsedConfig } : {}),
          ...(override?.groupIds !== undefined
            ? { group_ids: override.groupIds }
            : {}),
          ...(override?.ingroupPermission !== undefined
            ? { ingroup_permission: override.ingroupPermission }
            : {}),
          ...(override?.sharedFields !== undefined
            ? { shared_fields: override.sharedFields }
            : {}),
        });

        message.success(t("mcpTools.community.publishSuccess"));
        queryClient.invalidateQueries({
          queryKey: MCP_TOOLS_QUERY_KEYS.myCommunity,
        });
        return true;
      } catch (error) {
        log.error("[useMcpServiceDetail] Publish failed", { error });
        message.error(t("mcpTools.community.publishFailed"));
        return false;
      } finally {
        setPublishing(false);
      }
    },
    [message, queryClient, selectedService, t]
  );

  return {
    draft,
    setDraft: ((updater: React.SetStateAction<McpServiceItem | null>) => {
      setDraft((prev) => {
        const next =
          typeof updater === "function"
            ? (
                updater as (
                  prev: McpServiceItem | null
                ) => McpServiceItem | null
              )(prev)
            : updater;
        draftRef.current = next;
        return next;
      });
    }) as typeof setDraft,
    addTag,
    removeTag,
    tagSaving,
    hasUnsavedChanges,
    healthChecking,
    runHealthCheck,
    toolsState,
    loadingTools,
    loadTools,
    refreshTools,
    closeToolsModal,
    publishing,
    publish,
    saving,
    save,
    grant,
    setGrant,
    deleting,
    remove,
  };
}
