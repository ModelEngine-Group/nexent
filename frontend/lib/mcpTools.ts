// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { TFunction } from "i18next";
import type { McpServer } from "@/types/agentConfig";
import type {
  CommunityMcpCard,
  McpServiceItem,
  RegistryMcpCard,
  RegistryPackageArgumentInput,
  RegistryQuickAddOption,
  RegistryRemoteVariable,
} from "@/types/mcpTools";
import { ErrorCode } from "@/const/errorCode";
import {
  FILTER_ALL,
  MCP_PORT_RANGE,
  McpContainerStatus,
  McpDeploymentType,
  McpHealthStatus,
  McpSource,
  McpTransportType,
} from "@/const/mcpTools";

// ---------------------------------------------------------------------------
// Label resolvers (used by cards / detail modals)
// ---------------------------------------------------------------------------

/** i18n key for the label shown next to a service's `transportType` enum. */
export const getTransportLabelKey = (
  transportType: McpTransportType | string
): string => {
  if (transportType === McpTransportType.HTTP)
    return "mcpTools.serverType.http";
  if (transportType === McpTransportType.SSE)
    return "mcpTools.serverType.sse";
  if (transportType === McpTransportType.CONTAINER)
    return "mcpTools.serverType.container";
  return "mcpTools.serverType.url";
};

export const getDeploymentTypeLabelKey = (
  deploymentType: McpDeploymentType | string
): string => {
  if (deploymentType === McpDeploymentType.CONTAINER)
    return "mcpTools.deploymentType.container";
  if (deploymentType === McpDeploymentType.API)
    return "mcpTools.deploymentType.api";
  if (deploymentType === McpDeploymentType.LOCAL_IMAGE)
    return "mcpTools.deploymentType.localImage";
  return "mcpTools.deploymentType.remoteLink";
};

export const resolveDeploymentType = (item: {
  transportType: McpTransportType;
  deploymentType?: McpDeploymentType;
  configJson?: Record<string, unknown>;
  serverUrl?: string;
  source?: McpSource;
}): McpDeploymentType => {
  if (item.deploymentType) return item.deploymentType;
  if (item.configJson && typeof item.configJson === "object" && "openapi" in item.configJson) {
    return McpDeploymentType.API;
  }
  // An empty configJson (e.g. `{}`) is not a container configuration, so it
  // should not force a container classification (same rule as the backend).
  const hasContainerConfig =
    !!item.configJson &&
    typeof item.configJson === "object" &&
    Object.keys(item.configJson).length > 0;
  if (item.transportType === McpTransportType.CONTAINER || hasContainerConfig) {
    // Local image uploads have container_id/container_port but no configJson.
    // Community URL-fallback records have source=community and should stay as CONTAINER.
    if (
      item.transportType === McpTransportType.CONTAINER &&
      !hasContainerConfig &&
      item.source === McpSource.LOCAL
    ) {
      return McpDeploymentType.LOCAL_IMAGE;
    }
    return McpDeploymentType.CONTAINER;
  }
  return McpDeploymentType.REMOTE_LINK;
};

/**
 * Match an installed MCP to a repository publication.
 *
 * Publication IDs distinguish same-named MCPs across tenants. Name matching
 * is retained only for legacy records that have no publication ID at all.
 */
export const isCommunityMcpInstalled = (
  service: CommunityMcpCard,
  localServices: readonly McpServiceItem[]
): boolean => {
  const publicationId = service.communityId ?? service.marketId;
  return localServices.some((localService) => {
    if (localService.permission !== "EDIT") return false;
    const localPublicationId =
      localService.communityId ?? localService.marketId;
    if (publicationId != null) {
      return localPublicationId === publicationId;
    }
    return localPublicationId == null && localService.name === service.name;
  });
};

const stringifyErrorValue = (value: unknown): string => {
  if (typeof value === "string") return value.trim();
  if (Array.isArray(value) || (value && typeof value === "object")) {
    try {
      return JSON.stringify(value);
    } catch {
      return String(value);
    }
  }
  return value == null ? "" : String(value);
};

export const extractMcpErrorMessage = (error: unknown): string => {
  const raw =
    error instanceof Error ? error.message : stringifyErrorValue(error);
  const text = raw.trim();
  if (!text) return "";

  try {
    const parsed = JSON.parse(text) as {
      detail?: unknown;
      message?: unknown;
      error?: unknown;
    };
    return (
      stringifyErrorValue(parsed.detail) ||
      stringifyErrorValue(parsed.message) ||
      stringifyErrorValue(parsed.error) ||
      text
    );
  } catch {
    return text;
  }
};

const getErrorCode = (error: unknown): string => {
  if (!error || typeof error !== "object" || !("code" in error)) return "";
  return String((error as { code?: unknown }).code ?? "");
};

const TENANT_RESOURCE_EXCEEDED_CODE = ErrorCode.TENANT_RESOURCE_EXCEEDED;

const getErrorDetails = (error: unknown): Record<string, unknown> => {
  if (!error || typeof error !== "object" || !("details" in error)) return {};
  const details = (error as { details?: unknown }).details;
  return details && typeof details === "object" && !Array.isArray(details)
    ? (details as Record<string, unknown>)
    : {};
};

const isTechnicalErrorMessage = (message: string): boolean => {
  if (message.length > 180) return true;
  return /traceback|exceptiongroup|stack trace|fastmcp|httpx|httpcore|pydantic|baseexception|\[errno|connecterror|readerror|timeouterror/i.test(
    message
  );
};

const addErrorText = (
  t: TFunction,
  key: string,
  fallback: string
): string => {
  const translated = t(key, { defaultValue: fallback });
  return translated === key ? fallback : translated;
};

export const getMcpAddErrorMessage = (
  error: unknown,
  t: TFunction
): string => {
  const msg = extractMcpErrorMessage(error);
  const normalized = msg.toLowerCase();
  const errorCode = getErrorCode(error);
  const errorDetails = getErrorDetails(error);

  if (
    errorCode === TENANT_RESOURCE_EXCEEDED_CODE ||
    (errorCode === "429" && errorDetails.resource === "mcp_services")
  ) {
    const rawLimit = errorDetails.limit;
    const limit =
      typeof rawLimit === "number" || typeof rawLimit === "string"
        ? String(rawLimit)
        : "1000";
    const fallback = `This tenant has reached the MCP service limit (maximum ${limit} services).`;
    const translated = t("mcpTools.add.error.tenantLimit", {
      defaultValue: fallback,
      limit,
    });
    return translated === "mcpTools.add.error.tenantLimit" ? fallback : translated;
  }

  if (/already exists|name conflict|name already used/.test(normalized)) {
    return addErrorText(t, "mcpTools.add.error.nameExists", "An MCP service with this name already exists. Please use a different name.");
  }
  if (
    /port.*(already|in use|occupied|conflict|unavailable)|address already in use/.test(
      normalized
    )
  ) {
    return addErrorText(t, "mcpTools.add.error.portUnavailable", "The port is unavailable or already in use. Choose another port and try again.");
  }
  if (/docker|container runtime|daemon/.test(normalized)) {
    return addErrorText(t, "mcpTools.add.error.dockerUnavailable", "Docker is unavailable. Make sure Docker is running and try again.");
  }
  if (
    /unauthorized|forbidden|authentication|authorization|invalid token|bearer|401|403/.test(
      normalized
    )
  ) {
    return addErrorText(t, "mcpTools.add.error.authenticationFailed", "MCP service authentication failed. Check the Bearer token or custom headers.");
  }
  if (/timeout|timed out|etimedout/.test(normalized)) {
    return addErrorText(t, "mcpTools.add.error.connectionTimeout", "Timed out while connecting to the MCP service. Check network connectivity and service responsiveness.");
  }
  if (
    /econnrefused|connection refused|actively refused|no connection could be made/.test(
      normalized
    )
  ) {
    return addErrorText(t, "mcpTools.add.error.connectionRefused", "The MCP service port refused the connection. Confirm the service is running and the port is correct.");
  }
  if (
    /does not support mcp|mcp protocol|protocol|invalid sse|404|not found|wrong path|endpoint/.test(
      normalized
    )
  ) {
    return addErrorText(t, "mcpTools.add.error.protocolOrPathInvalid", "The MCP protocol or path does not match. Confirm the URL ends with the correct endpoint, such as /sse or /mcp.");
  }
  if (
    /enotfound|eai_again|getaddrinfo|dns|network unreachable|ehostunreach|unreachable/.test(
      normalized
    )
  ) {
    return addErrorText(t, "mcpTools.add.error.connectionUnreachable", "Cannot reach the MCP service address. Check the domain, network, or host address.");
  }
  if (
    /connection|connecterror|disconnected|closed|reset|failed to fetch|networkerror/.test(
      normalized
    ) ||
    errorCode === "503"
  ) {
    return addErrorText(t, "mcpTools.add.error.connectionFailed", "Failed to connect to the MCP service. Verify the service URL, authentication settings, and service status.");
  }

  if (msg && !isTechnicalErrorMessage(msg)) {
    return msg;
  }

  return addErrorText(t, "mcpTools.add.failed", "Failed to add MCP service");
};

export const filterServiceCards = (
  services: McpServiceItem[],
  searchValue: string
): McpServiceItem[] => {
  const keyword = searchValue.trim().toLowerCase();
  if (!keyword) {
    return services;
  }

  return services.filter((item) => {
    return (
      item.name.toLowerCase().includes(keyword) ||
      (item.description ?? "").toLowerCase().includes(keyword) ||
      item.tags.some((tag) => tag.toLowerCase().includes(keyword))
    );
  });
};

export const matchesNameOrTag = (
  item: { name?: string; tags?: string[] },
  searchValue: string
): boolean => {
  const keyword = searchValue.trim().toLowerCase();
  if (!keyword) return true;
  return (
    (item.name || "").toLowerCase().includes(keyword) ||
    (item.tags || []).some((tag) => tag.toLowerCase().includes(keyword))
  );
};

export const filterByDeploymentType = <T extends {
  transportType: McpTransportType;
  deploymentType?: McpDeploymentType;
  configJson?: Record<string, unknown>;
  serverUrl?: string;
}>(items: T[], deploymentType: McpDeploymentType | typeof FILTER_ALL): T[] => {
  if (deploymentType === FILTER_ALL) return items;
  return items.filter((item) => resolveDeploymentType(item) === deploymentType);
};

export const paginateItems = <T>(items: T[], page: number, pageSize: number): T[] => {
  const safePage = Math.max(1, page);
  return items.slice((safePage - 1) * pageSize, safePage * pageSize);
};

// ---------------------------------------------------------------------------
// Registry/community formatters
// ---------------------------------------------------------------------------

export const formatRegistryDate = (value: string): string => {
  if (!value) return "-";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return `${date.getFullYear()}/${date.getMonth() + 1}/${date.getDate()}`;
};

export const extractRegistryLinks = (
  registryJson?: Record<string, unknown>
) => {
  if (!registryJson || typeof registryJson !== "object") {
    return { websiteUrl: "", repositoryUrl: "" };
  }

  const websiteUrlRaw = registryJson.websiteUrl;
  const websiteUrl = typeof websiteUrlRaw === "string" ? websiteUrlRaw : "";

  const repositoryRaw = registryJson.repository;
  let repositoryUrl = "";
  if (repositoryRaw && typeof repositoryRaw === "object") {
    const repositoryUrlRaw = (repositoryRaw as Record<string, unknown>).url;
    repositoryUrl =
      typeof repositoryUrlRaw === "string" ? repositoryUrlRaw : "";
  }

  return { websiteUrl, repositoryUrl };
};

export const toPrettyRegistryJson = (
  registryJson?: Record<string, unknown>
) => {
  return JSON.stringify(registryJson || {}, null, 2);
};

// ---------------------------------------------------------------------------
// Generic validators
// ---------------------------------------------------------------------------

export const isHttpUrl = (value: string): boolean => {
  try {
    const parsed = new URL(value);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
};

export const isSameStringArray = (
  left: string[] = [],
  right: string[] = []
) => {
  if (left.length !== right.length) return false;
  return left.every((item, index) => item === right[index]);
};

// ---------------------------------------------------------------------------
// Registry quick-add builders
// ---------------------------------------------------------------------------

const toStringOrUndefined = (value: unknown): string | undefined => {
  if (value === null || value === undefined) return undefined;
  return String(value);
};

const extractKeyValueInputs = (
  inputs: unknown,
  formPrefix: string,
  fallbackLabel: string
): RegistryRemoteVariable[] => {
  if (!Array.isArray(inputs)) return [];

  return inputs
    .filter(
      (item): item is Record<string, unknown> =>
        Boolean(item) && typeof item === "object"
    )
    .map((item, index) => {
      const name =
        toStringOrUndefined(item.name)?.trim() ||
        `${fallbackLabel}_${index + 1}`;
      return {
        key: name,
        formKey: `${formPrefix}:${name}`,
        label: name,
        description: toStringOrUndefined(item.description),
        format: toStringOrUndefined(item.format),
        default: toStringOrUndefined(item.default),
        value: toStringOrUndefined(item.value),
        placeholder: toStringOrUndefined(item.placeholder),
        isRequired:
          typeof item.isRequired === "boolean" ? item.isRequired : undefined,
        isSecret:
          typeof item.isSecret === "boolean" ? item.isSecret : undefined,
        choices: Array.isArray(item.choices)
          ? item.choices.filter(
              (choice): choice is string => typeof choice === "string"
            )
          : undefined,
        variables:
          item.variables && typeof item.variables === "object"
            ? (item.variables as Record<string, unknown>)
            : undefined,
      };
    });
};

const extractVariableMapInputs = (
  variables: unknown,
  formPrefix: string
): RegistryRemoteVariable[] => {
  if (!variables || typeof variables !== "object") return [];

  return Object.entries(variables as Record<string, unknown>)
    .filter(([, value]) => Boolean(value) && typeof value === "object")
    .map(([key, value]) => {
      const item = value as Record<string, unknown>;
      return {
        key,
        formKey: `${formPrefix}:${key}`,
        label: key,
        description: toStringOrUndefined(item.description),
        format: toStringOrUndefined(item.format),
        default: toStringOrUndefined(item.default),
        value: toStringOrUndefined(item.value),
        placeholder: toStringOrUndefined(item.placeholder),
        isRequired:
          typeof item.isRequired === "boolean" ? item.isRequired : undefined,
        isSecret:
          typeof item.isSecret === "boolean" ? item.isSecret : undefined,
        choices: Array.isArray(item.choices)
          ? item.choices.filter(
              (choice): choice is string => typeof choice === "string"
            )
          : undefined,
        variables:
          item.variables && typeof item.variables === "object"
            ? (item.variables as Record<string, unknown>)
            : undefined,
      };
    });
};

const extractRuntimeArguments = (
  runtimeArguments: unknown,
  formPrefix: string
): RegistryPackageArgumentInput[] => {
  if (!Array.isArray(runtimeArguments)) return [];

  return runtimeArguments
    .filter(
      (item): item is Record<string, unknown> =>
        Boolean(item) && typeof item === "object"
    )
    .map((item, index) => {
      const argType =
        String(item.type || "").toLowerCase() === "named"
          ? "named"
          : "positional";
      const name = toStringOrUndefined(item.name)?.trim();
      const valueHint = toStringOrUndefined(item.valueHint)?.trim();
      const keyBase =
        argType === "named"
          ? name || `named_${index + 1}`
          : valueHint || `arg_${index + 1}`;
      return {
        key: keyBase,
        formKey: `${formPrefix}:${keyBase}:${index}`,
        label:
          argType === "named"
            ? name || `--arg-${index + 1}`
            : valueHint || `arg-${index + 1}`,
        type: argType,
        name,
        valueHint,
        description: toStringOrUndefined(item.description),
        format: toStringOrUndefined(item.format),
        default: toStringOrUndefined(item.default),
        value: toStringOrUndefined(item.value),
        isRequired:
          typeof item.isRequired === "boolean" ? item.isRequired : undefined,
        isSecret:
          typeof item.isSecret === "boolean" ? item.isSecret : undefined,
        isRepeated:
          typeof item.isRepeated === "boolean" ? item.isRepeated : undefined,
      };
    });
};

const resolveQuickAddTarget = (
  type?: string | null,
  url?: string | null
): { transportType: "http" | "sse"; serverUrl: string } | null => {
  const serverUrl = String(url || "").trim();
  if (!serverUrl) return null;

  const normalizedType = String(type || "")
    .trim()
    .toLowerCase();
  if (normalizedType === "sse") {
    return { transportType: McpTransportType.SSE, serverUrl };
  }
  if (normalizedType === "streamable-http" || normalizedType === "http") {
    return { transportType: McpTransportType.HTTP, serverUrl };
  }
  if (/^https?:\/\//i.test(serverUrl)) {
    return { transportType: McpTransportType.HTTP, serverUrl };
  }

  return null;
};

const findMatchedRemote = (
  service: RegistryMcpCard,
  remoteType?: string,
  remoteUrl?: string
): Record<string, unknown> | null => {
  const rawRemotes = service.server?.remotes;
  if (!Array.isArray(rawRemotes)) return null;

  const matched = rawRemotes.find((entry) => {
    if (!entry || typeof entry !== "object") return false;
    const candidate = entry as { type?: unknown; url?: unknown };
    const candidateType =
      typeof candidate.type === "string" ? candidate.type.toLowerCase() : "";
    const candidateUrl = typeof candidate.url === "string" ? candidate.url : "";
    return (
      candidateType === String(remoteType || "").toLowerCase() &&
      candidateUrl === String(remoteUrl || "")
    );
  }) as Record<string, unknown> | undefined;

  return matched || null;
};

const extractPackageEnvTemplate = (
  service: RegistryMcpCard,
  pkgIdentifier?: string
): Record<string, string> => {
  if (!pkgIdentifier) return {};
  const rawPackages = service.server?.packages;
  if (!Array.isArray(rawPackages)) return {};

  const targetPackage = rawPackages.find((entry) => {
    if (!entry || typeof entry !== "object") return false;
    const identifier = String(
      (entry as { identifier?: unknown }).identifier || ""
    ).trim();
    return identifier === pkgIdentifier;
  }) as
    | { environmentVariables?: Array<{ name?: string; default?: string }> }
    | undefined;

  const environmentVariables = targetPackage?.environmentVariables;
  if (!Array.isArray(environmentVariables)) return {};

  return environmentVariables.reduce<Record<string, string>>((acc, item) => {
    const envName = String(item?.name || "").trim();
    if (!envName) return acc;
    acc[envName] = String(item?.default || "");
    return acc;
  }, {});
};

const normalizeHeaderKey = (value: string | undefined): string =>
  String(value || "")
    .trim()
    .toLowerCase();

const isAuthorizationHeader = (field: RegistryRemoteVariable): boolean => {
  const key = normalizeHeaderKey(field.key);
  const label = normalizeHeaderKey(field.label);
  return key === "authorization" || label === "authorization";
};

const pickSupportedAuthorizationHeaders = (
  headers: RegistryRemoteVariable[] | undefined
): RegistryRemoteVariable[] => (headers || []).filter(isAuthorizationHeader);

const collectUnsupportedRequiredHeaderNames = (
  headers: RegistryRemoteVariable[] | undefined
): string[] => {
  return (headers || [])
    .filter((header) => header.isRequired && !isAuthorizationHeader(header))
    .map((header) => (header.label || header.key || "header").trim())
    .filter((name, index, arr) => Boolean(name) && arr.indexOf(name) === index);
};

const inferContainerRuntimeArgs = (
  registryType?: string,
  identifier?: string
): string[] => {
  const packageId = (identifier || "").trim();
  const normalized = (registryType || "").trim().toLowerCase();
  if (!packageId) return [];
  if (normalized === "npm") return ["-y", packageId];
  return [packageId];
};

const applyUrlTemplateVariables = (
  template: string,
  values: Record<string, string>
): string => {
  return template.replace(/\{([^{}]+)\}/g, (_match, variableName) => {
    const key = String(variableName || "").trim();
    return Object.prototype.hasOwnProperty.call(values, key)
      ? values[key]
      : _match;
  });
};

const getValueByFormKey = (
  values: Record<string, string>,
  formKey?: string
): string => {
  if (!formKey) return "";
  return String(values[formKey] || "").trim();
};

export const hasUnresolvedUrlTemplate = (url: string): boolean =>
  /\{[^{}]+\}/.test(url);

export const findMissingRequiredField = (
  fields: Array<{
    formKey?: string;
    isRequired?: boolean;
    label?: string;
    key: string;
  }>,
  values: Record<string, string>
): { key: string } | null => {
  for (const field of fields) {
    if (!field.isRequired) continue;
    const value = getValueByFormKey(values, field.formKey);
    if (!value) {
      return {
        key:
          typeof field.label === "string" && field.label.trim()
            ? field.label
            : field.key,
      };
    }
  }
  return null;
};

export const isValidPort = (port: number | undefined): port is number => {
  return typeof port === "number" && Number.isInteger(port) && port >= MCP_PORT_RANGE.MIN && port <= MCP_PORT_RANGE.MAX;
};
