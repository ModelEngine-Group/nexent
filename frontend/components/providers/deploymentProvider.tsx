// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"use client";

import {
  createContext,
  useContext,
  useState,
  useEffect,
  type ReactNode,
} from "react";
import { API_ENDPOINTS, fetchWithErrorHandling } from "@/services/api";
import { APP_VERSION } from "@/const/constants";
import log from "@/lib/logger";
import { useAuthenticationContext } from "./AuthenticationProvider";

type InvitationState = "unknown" | "enabled" | "disabled";

interface DeploymentContextType {
  agentCore: "smolagents" | "jiuwen";
  supportsPlanning: boolean;
  isSpeedMode: boolean;
  isDeploymentReady: boolean;
  appVersion: string;
  deploymentVersion: string;
  enableAidpKnowledge: boolean;
  aidpPocMode: boolean;
  enableAgentWorkbench: boolean;
  enableInvitation: boolean;
  invitationState: InvitationState;
  hideHomePage: boolean;
  aidpEnabled: boolean;
}

const DeploymentContext = createContext<DeploymentContextType>({
  agentCore: "smolagents",
  supportsPlanning: false,
  isSpeedMode: false,
  isDeploymentReady: false,
  appVersion: APP_VERSION,
  deploymentVersion: "",
  enableAidpKnowledge: false,
  aidpPocMode: false,
  enableAgentWorkbench: false,
  enableInvitation: false,
  invitationState: "unknown",
  hideHomePage: false,
  aidpEnabled: false,
});

interface DeploymentVersionResponse {
  agent_core?: "smolagents" | "jiuwen";
  deployment_version: string;
  app_version: string;
  enable_aidp_knowledge?: boolean;
  enable_agent_workbench?: boolean;
  enable_invitation?: boolean;
  hide_home_page?: boolean;
  status: string;
}

/**
 * Resolve invitation registration to a tri-state so consumers can tell
 * "unknown" apart from "disabled": registration entries stay hidden while
 * the config is loading or the request failed, and a successful response
 * without the field (older backend) keeps invitations enabled for
 * compatibility with frontends deployed ahead of their backend.
 */
function resolveInvitationState(
  deployment: DeploymentVersionResponse | null | undefined
): InvitationState {
  if (deployment === undefined || deployment === null) return "unknown";
  return (deployment.enable_invitation ?? true) ? "enabled" : "disabled";
}

export function DeploymentProvider({ children }: { children: ReactNode }) {
  const { isAuthenticated, isAuthChecking } = useAuthenticationContext();
  const [deployment, setDeployment] =
    useState<DeploymentVersionResponse | null>();

  useEffect(() => {
    // Fetch in both authenticated and anonymous states: pre-login pages
    // (login modal, register modal) read flags such as enableInvitation.
    if (isAuthChecking) return;

    const controller = new AbortController();
    const fetchDeploymentInfo = async () => {
      try {
        const response = await fetchWithErrorHandling(
          API_ENDPOINTS.tenantConfig.deploymentVersion,
          { signal: controller.signal }
        );
        const data: DeploymentVersionResponse = await response.json();
        if (!controller.signal.aborted) {
          setDeployment(data);
        }
      } catch (error) {
        if (!controller.signal.aborted) {
          log.error("Failed to fetch deployment info:", error);
          setDeployment(null);
        }
      }
    };

    void fetchDeploymentInfo();
    return () => controller.abort();
  }, [isAuthChecking, isAuthenticated]);

  const isDeploymentReady =
    !isAuthChecking && (!isAuthenticated || deployment !== undefined);
  // Guests use the app version and invitation state from the public response.
  // Other deployment settings keep their guest defaults.
  const authenticatedDeployment = isAuthenticated ? deployment : undefined;
  const enableAidpKnowledge =
    authenticatedDeployment?.enable_aidp_knowledge ?? false;
  const invitationState = resolveInvitationState(deployment);

  return (
    <DeploymentContext.Provider
      value={{
        agentCore: authenticatedDeployment?.agent_core ?? "smolagents",
        supportsPlanning:
          authenticatedDeployment?.agent_core === "smolagents" ||
          authenticatedDeployment?.agent_core === "jiuwen",
        isSpeedMode: false,
        isDeploymentReady,
        appVersion: deployment?.app_version || APP_VERSION,
        deploymentVersion: authenticatedDeployment?.deployment_version ?? "",
        enableAidpKnowledge,
        // Keep POC features hidden until AIDP exposes its version API.
        aidpPocMode: false,
        enableAgentWorkbench:
          authenticatedDeployment?.enable_agent_workbench ?? false,
        enableInvitation: invitationState === "enabled",
        invitationState,
        hideHomePage: authenticatedDeployment?.hide_home_page ?? false,
        aidpEnabled: enableAidpKnowledge,
      }}
    >
      {children}
    </DeploymentContext.Provider>
  );
}

export const useDeployment = () => useContext(DeploymentContext);
