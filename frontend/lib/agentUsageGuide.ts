// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { BASE_PATH } from "../base-path.mjs";

export function buildAgentUsageGuidePath(
  locale: string,
  agentId: number
): string {
  return `/${locale}/agent-space?tab=mine&agent_id=${agentId}&onboarding=usage-menu`;
}

export function getAgentPublishCompletion({
  success,
}: {
  success: boolean;
  data?: unknown;
}): "complete" | "stay" {
  return success ? "complete" : "stay";
}

export function clearAgentUsageGuidePath(
  locale: string,
  agentId: number
): string {
  return `/${locale}/agent-space?tab=mine&agent_id=${agentId}`;
}

export function parseAgentUsageGuideParams(
  searchParams: Pick<URLSearchParams, "get">
): { agentId: number } | null {
  if (searchParams.get("onboarding") !== "usage-menu") {
    return null;
  }

  return parseAgentUsageGuideTargetParams(searchParams);
}

export function parseAgentUsageGuideTargetParams(
  searchParams: Pick<URLSearchParams, "get">
): { agentId: number } | null {
  const agentId = Number(searchParams.get("agent_id"));
  return Number.isSafeInteger(agentId) && agentId > 0 ? { agentId } : null;
}

export type AgentUsageGuideTargetState<T> =
  | { state: "loading" }
  | { state: "missing" }
  | { state: "found"; agent: T };

export function resolveAgentUsageGuideTarget<T>({
  agentId,
  agents,
  fallbackAgent,
  isListLoading,
  isFallbackLoading,
  isActive,
  getAgentId,
}: {
  agentId: number;
  agents: readonly T[];
  fallbackAgent: T | null;
  isListLoading: boolean;
  isFallbackLoading: boolean;
  isActive?: boolean;
  getAgentId: (agent: T) => number | null;
}): AgentUsageGuideTargetState<T> {
  if (isActive === false) {
    return { state: "loading" };
  }
  const agentFromList = agents.find((agent) => getAgentId(agent) === agentId);
  if (agentFromList) {
    return { state: "found", agent: agentFromList };
  }
  if (fallbackAgent && getAgentId(fallbackAgent) === agentId) {
    return { state: "found", agent: fallbackAgent };
  }
  if (isListLoading || isFallbackLoading) {
    return { state: "loading" };
  }
  return { state: "missing" };
}

export function getAgentUsageGuideOpenAction<T>({
  agentId,
  consumedAgentId,
  target,
}: {
  agentId: number;
  consumedAgentId: number | null;
  target: AgentUsageGuideTargetState<T>;
}):
  | { action: "ignore" }
  | { action: "wait" }
  | { action: "missing" }
  | { action: "open"; agent: T } {
  if (consumedAgentId === agentId) {
    return { action: "ignore" };
  }
  if (target.state === "loading") {
    return { action: "wait" };
  }
  if (target.state === "missing") {
    return { action: "missing" };
  }
  return { action: "open", agent: target.agent };
}

export type AgentDeepLinkAction<T> =
  | { action: "ignore" }
  | { action: "wait" }
  | { action: "select"; agent: T }
  | { action: "dismiss" };

export function resolveAgentDeepLinkAction<T>({
  agentId,
  agents,
  consumed,
  isLoading,
  getAgentId,
}: {
  agentId: number | null;
  agents: readonly T[];
  consumed: boolean;
  isLoading: boolean;
  getAgentId: (agent: T) => number | null;
}): AgentDeepLinkAction<T> {
  if (agentId == null || consumed) {
    return { action: "ignore" };
  }
  if (isLoading) {
    return { action: "wait" };
  }
  const agent = agents.find((candidate) => getAgentId(candidate) === agentId);
  return agent ? { action: "select", agent } : { action: "dismiss" };
}

export function getAgentUsageGuideAccess({
  currentVersionNo,
  permission,
}: {
  currentVersionNo?: number | null;
  permission?: string | null;
}): { canOpen: boolean; canManageShare: boolean } {
  return {
    canOpen: (currentVersionNo ?? 0) > 0,
    canManageShare: permission !== "READ_ONLY",
  };
}

export function reduceAgentShareGuideState<T>(
  currentShare: T | null,
  event: { type: "saved"; share: T } | { type: "revoked" }
): T | null {
  if (event.type === "saved") {
    return event.share;
  }
  return null;
}

export function buildAgentShareUrl(
  origin: string,
  locale: string,
  agentId: number,
  basePath: string = BASE_PATH
): string {
  const path = `/${locale}/newchat`;
  const prefixedPath = basePath ? `${basePath}${path}` : path;
  return `${origin.replace(/\/+$/, "")}${prefixedPath}?agent_id=${encodeURIComponent(agentId)}`;
}

export function buildDefaultAgentVersionName(
  agentDisplayName: string | null | undefined,
  now: Date = new Date()
): string {
  const trimmedName = (agentDisplayName || "").trim();
  const timestamp = [
    String(now.getFullYear()).slice(-2),
    String(now.getMonth() + 1).padStart(2, "0"),
    String(now.getDate()).padStart(2, "0"),
    String(now.getHours()).padStart(2, "0"),
    String(now.getMinutes()).padStart(2, "0"),
  ].join("");
  return trimmedName ? `${trimmedName}-${timestamp}` : timestamp;
}

export function buildAuthenticationReturnPath(
  pathname: string,
  search: string
): string {
  const query = search.replace(/^\?/, "");
  return query ? `${pathname}?${query}` : pathname;
}

export function buildCopyAriaLabel(
  copyLabel: string,
  fieldLabel: string
): string {
  return `${copyLabel} ${fieldLabel}`;
}

export function isAnonymousConversationSharePath(pathname: string): boolean {
  return pathname.startsWith("/share/");
}

function webNorthboundBase(origin: string, basePath: string): string {
  return `${origin}${basePath}/api/nb`;
}

export function buildNorthboundRunUrl(
  origin: string,
  basePath = BASE_PATH
): string {
  return `${webNorthboundBase(origin, basePath)}/v1/chat/run`;
}

export function buildA2AUrls(
  origin: string,
  endpointId: string,
  basePath = BASE_PATH
) {
  const agent = `${webNorthboundBase(origin, basePath)}/a2a/${encodeURIComponent(endpointId)}`;
  return {
    agentCard: `${agent}/.well-known/agent-card.json`,
    send: `${agent}/message:send`,
    stream: `${agent}/message:stream`,
    task: `${agent}/tasks/{task_id}`,
    rpc: `${agent}/v1`,
  };
}

export function buildUserApiKeyPath(locale: string): string {
  return `/${locale}/users`;
}

export function buildNorthboundDocsUrl(locale: string): string {
  return `https://modelengine-group.github.io/nexent/${locale}/integration/integration-out/northbound-api.html`;
}

export function getA2AGuideState({
  isLoading,
  isError,
  isEnabled,
}: {
  isLoading: boolean;
  isError: boolean;
  isEnabled: boolean;
}): "loading" | "error" | "enabled" | "disabled" {
  if (isLoading) return "loading";
  if (isError) return "error";
  return isEnabled ? "enabled" : "disabled";
}

export function buildNorthboundCurl(agentName: string, runUrl: string): string {
  const payload = JSON.stringify({
    agent_name: agentName,
    query: "Hello",
  }).replaceAll("'", "'\\''");
  return [
    `curl -N -X POST '${runUrl}'`,
    "  -H 'Authorization: Bearer <YOUR_API_KEY>'",
    "  -H 'Content-Type: application/json'",
    `  -d '${payload}'`,
  ].join(" \\\n");
}
