// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useState } from "react";
import { App } from "antd";
import { useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import log from "@/lib/logger";
import {
  addContainerMcpToolServiceStream,
  addMcpToolService,
  parseContainerMcpConfigJson,
} from "@/services/mcpToolsService";
import { getMcpAddErrorMessage } from "@/lib/mcpTools";
import { checkContainerPortAvailable } from "./useContainerPortAvailability";
import {
  McpDeploymentType,
  McpSource,
  MCP_TOOLS_QUERY_KEYS,
} from "@/const/mcpTools";
import { MCP_SERVERS_QUERY_KEY } from "@/hooks/mcp/useMcpServerList";
import type { LocalAddMcpDraft, McpServerListRecord } from "@/types/mcpTools";
import { refreshToolListWithToast } from "./useRefreshToolListWithToast";
import { getMcpServerList, uploadMcpImageStream } from "@/services/mcpService";
import { tagManagementApi } from "@/services/tagManagementService";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";

interface UseMcpAddLocalParams {
  onSuccess: (name: string, mcpId?: number) => void;
  onContainerStarted?: (containerId: string) => void;
  enableOnCreate?: boolean;
}

/**
 * Submission mutation for the "Add local MCP" form. The component owns the
 * draft; this hook only cares about the network call + cache invalidation.
 */
export function useMcpAddLocal({
  onSuccess,
  onContainerStarted,
  enableOnCreate,
}: UseMcpAddLocalParams) {
  const { message } = App.useApp();
  const { t } = useTranslation("common");
  const queryClient = useQueryClient();
  const { user } = useAuthorizationContext();
  const [submitting, setSubmitting] = useState(false);

  const submit = async (
    draft: LocalAddMcpDraft,
    tagValueIds: number[] = []
  ): Promise<boolean> => {
    const trimmedName = draft.name.trim();
    if (!trimmedName) {
      message.warning(t("mcpTools.add.validate.nameRequired"));
      return false;
    }

    const isContainer = draft.deploymentType === McpDeploymentType.CONTAINER;
    const isApi = draft.deploymentType === McpDeploymentType.API;
    const isLocalImage = draft.deploymentType === McpDeploymentType.LOCAL_IMAGE;
    if (isContainer || isLocalImage) {
      const available = await checkContainerPortAvailable(draft.containerPort);
      if (!available) {
        message.error(
          t("mcpTools.addModal.portOccupied", { port: draft.containerPort })
        );
        return false;
      }
    }

    // Parse custom headers JSON if provided
    let customHeaders: Record<string, string> | undefined;
    if (draft.customHeaders?.trim()) {
      try {
        customHeaders = JSON.parse(draft.customHeaders.trim());
      } catch {
        message.error(t("mcpConfig.message.invalidCustomHeadersJson"));
        return false;
      }
    }

    // Parse OpenAPI JSON for API type. A valid OpenAPI spec is required:
    // without it the backend cannot register any tools and the record is
    // treated as a plain remote MCP instead of an API-type service.
    let configJson: Record<string, unknown> | undefined;
    if (isApi) {
      const raw = (draft.openApiJson ?? "").trim();
      if (!raw) {
        message.error(t("mcpConfig.openApiToMcp.message.jsonRequired"));
        return false;
      }
      try {
        configJson = JSON.parse(raw);
      } catch {
        message.error(t("mcpConfig.openApiToMcp.message.invalidJsonFormat"));
        return false;
      }
      if (
        !configJson ||
        typeof configJson !== "object" ||
        Array.isArray(configJson) ||
        !("openapi" in configJson)
      ) {
        message.error(t("mcpConfig.openApiToMcp.message.invalidOpenApi"));
        return false;
      }
    }

    setSubmitting(true);
    try {
      let mcpId: number | undefined;
      let createdServiceName = trimmedName;
      let createdContainerId: string | undefined;
      // Embed creator identity so the "我的" card can display the developer
      const registryJson: Record<string, unknown> = {};
      if (user?.email) {
        registryJson["_authorDisplayName"] = user.email;
      }

      if (isLocalImage) {
        const file = draft.uploadImageFile;
        if (!file) {
          message.error(t("mcpConfig.message.uploadImageFileRequired"));
          return false;
        }
        if (!file.name.endsWith(".tar")) {
          message.error(t("mcpConfig.message.uploadImageInvalidFileType"));
          return false;
        }
        if (
          !draft.containerPort ||
          draft.containerPort < 1 ||
          draft.containerPort > 65535
        ) {
          message.error(t("mcpConfig.message.uploadImageValidPortRequired"));
          return false;
        }

        const envVars = draft.authorizationToken?.trim()
          ? JSON.stringify({
              authorization_token: draft.authorizationToken.trim(),
            })
          : undefined;

        const result = await uploadMcpImageStream(
          file,
          draft.containerPort,
          trimmedName,
          envVars,
          undefined,
          draft.groupIds?.join(","),
          draft.ingroupPermission,
          draft.sharedFields ? JSON.stringify(draft.sharedFields) : undefined,
          (containerId) => onContainerStarted?.(containerId)
        );
        if (!result.success) {
          throw new Error(
            result.message || t("mcpTools.add.error.imageUploadFailed")
          );
        }
        mcpId = result.data?.mcp_id;
        createdServiceName = result.data?.service_name ?? trimmedName;
        createdContainerId = result.data?.container_id;
      } else if (isContainer) {
        const mcpConfig = parseContainerMcpConfigJson(
          draft.containerConfigJson
        );
        if (!mcpConfig) {
          message.error(t("mcpTools.add.error.containerJsonInvalid"));
          return false;
        }

        const result = await addContainerMcpToolServiceStream(
          {
            name: trimmedName,
            description: draft.description ?? "",
            source: McpSource.LOCAL,
            authorization_token: draft.authorizationToken?.trim() || undefined,
            registry_json: registryJson,
            port: draft.containerPort as number,
            mcp_config: mcpConfig,
            group_ids: draft.groupIds?.join(",") ?? undefined,
            ingroup_permission: draft.ingroupPermission ?? undefined,
            shared_fields: draft.sharedFields ?? undefined,
          },
          (result) => {
            if (result.container_id) onContainerStarted?.(result.container_id);
          }
        );
        createdServiceName = result.service_name ?? trimmedName;
        createdContainerId = result.container_id;
        mcpId = result.mcp_id;
      } else {
        const result = await addMcpToolService({
          name: trimmedName,
          description: draft.description ?? "",
          source: McpSource.LOCAL,
          server_url: draft.serverUrl.trim(),
          authorization_token: draft.authorizationToken?.trim() || undefined,
          custom_headers: customHeaders,
          config_json: configJson,
          registry_json: registryJson,
          enabled: enableOnCreate,
          group_ids: draft.groupIds?.join(",") ?? undefined,
          ingroup_permission: draft.ingroupPermission ?? undefined,
          shared_fields: draft.sharedFields ?? undefined,
          ssl_verify: draft.sslVerify ?? true,
        });
        mcpId = result.mcpId;
      }

      message.success(t("mcpTools.add.success"));
      if (tagValueIds.length > 0) {
        try {
          // Some container streams only return a container ID. Prefer the
          // created service ID whenever the response includes one.
          if (!mcpId) {
            const servers = await getMcpServerList(user?.tenantId);
            const records: McpServerListRecord[] = servers.data;
            const matches = records.filter(
              (server) =>
                server.service_name === createdServiceName &&
                (isContainer || isLocalImage
                  ? Boolean(createdContainerId) &&
                    server.container_id === createdContainerId
                  : server.mcp_url === draft.serverUrl.trim())
            );
            if (
              !servers.success ||
              matches.length !== 1 ||
              !matches[0].mcp_id
            ) {
              throw new Error("Created MCP service could not be identified");
            }
            mcpId = matches[0].mcp_id;
          }
          await tagManagementApi.replaceAssignments(
            "mcp_service",
            String(mcpId),
            { value_ids: tagValueIds }
          );
        } catch (error) {
          log.error(
            "[useMcpAddLocal] Failed to assign tags to the created MCP service",
            { error }
          );
          message.warning(t("mcpTools.add.warning.tagAssignmentFailed"));
        }
      }
      queryClient.invalidateQueries({
        queryKey: MCP_TOOLS_QUERY_KEYS.services,
      });
      queryClient.invalidateQueries({ queryKey: MCP_SERVERS_QUERY_KEY });
      await refreshToolListWithToast({
        message,
        t,
        toastKey: "mcp-tools-refresh-tools-add-local",
      });
      onSuccess(trimmedName, mcpId);
      return true;
    } catch (error) {
      log.error("[useMcpAddLocal] Failed to add service", { error });
      message.error(getMcpAddErrorMessage(error, t));
      return false;
    } finally {
      setSubmitting(false);
    }
  };

  return { submit, submitting };
}
