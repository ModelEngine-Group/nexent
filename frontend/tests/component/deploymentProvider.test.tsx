// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { act, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useAuthenticationContext } from "@/components/providers/AuthenticationProvider";
import {
  DeploymentProvider,
  useDeployment,
} from "@/components/providers/deploymentProvider";
import { APP_VERSION } from "@/const/constants";
import { API_ENDPOINTS, fetchWithErrorHandling } from "@/services/api";

vi.mock("@/components/providers/AuthenticationProvider", () => ({
  useAuthenticationContext: vi.fn(),
}));
vi.mock("@/services/api", () => ({
  API_ENDPOINTS: {
    tenantConfig: {
      deploymentVersion: "/api/tenant_config/deployment_version",
    },
  },
  fetchWithErrorHandling: vi.fn(),
}));
vi.mock("@/lib/logger", () => ({ default: { error: vi.fn() } }));

const request = vi.mocked(fetchWithErrorHandling);

function setAuthenticated(isAuthenticated: boolean, isAuthChecking = false) {
  vi.mocked(useAuthenticationContext).mockReturnValue({
    isAuthenticated,
    isAuthChecking,
  } as ReturnType<typeof useAuthenticationContext>);
}

function deploymentResponse(overrides: Record<string, unknown> = {}) {
  return Response.json({
    app_version: "v-test",
    deployment_version: "full",
    enable_agent_workbench: true,
    ...overrides,
  });
}

function DeploymentStatus() {
  const {
    isDeploymentReady,
    appVersion,
    enableAgentWorkbench,
    aidpPocMode,
    enableInvitation,
    invitationState,
    hideHomePage,
  } = useDeployment();
  return (
    <div role="status" data-aidp-poc={aidpPocMode}>
      {isDeploymentReady
        ? `${appVersion} ${enableAgentWorkbench} ${enableInvitation} ${invitationState} ${hideHomePage}`
        : "Loading"}
    </div>
  );
}

function App() {
  return (
    <DeploymentProvider>
      <DeploymentStatus />
    </DeploymentProvider>
  );
}

describe("deployment configuration authentication", () => {
  beforeEach(() => {
    request.mockReset();
    setAuthenticated(false);
  });

  it("keeps guest registration hidden until the config arrives, then enables on a legacy response", async () => {
    setAuthenticated(false, true);
    request.mockResolvedValue(deploymentResponse());
    const { rerender } = render(<App />);

    expect(request).not.toHaveBeenCalled();
    expect(screen.getByRole("status")).toHaveTextContent("Loading");

    setAuthenticated(false);
    rerender(<App />);

    // Guests are released with defaults immediately; registration entries
    // stay hidden ("unknown") while the pre-login fetch is in flight.
    expect(screen.getByRole("status")).toHaveTextContent(
      `${APP_VERSION} false false unknown false`
    );
    expect(request).toHaveBeenCalledExactlyOnceWith(
      API_ENDPOINTS.tenantConfig.deploymentVersion,
      { signal: expect.any(AbortSignal) }
    );

    // A successful legacy response without the field keeps invitations
    // enabled (compatibility with backends that predate the flag).
    expect(
      await screen.findByText(`${APP_VERSION} false true enabled false`)
    ).toBeVisible();

    setAuthenticated(true);
    rerender(<App />);
    expect(
      await screen.findByText("v-test true true enabled false")
    ).toBeVisible();
    expect(screen.getByRole("status")).toHaveAttribute(
      "data-aidp-poc",
      "false"
    );
    expect(request).toHaveBeenCalledTimes(2);
  });

  it("keeps guest home behavior untouched and applies only enable_invitation", async () => {
    setAuthenticated(false);
    request.mockResolvedValue(
      deploymentResponse({
        hide_home_page: true,
        enable_agent_workbench: true,
        app_version: "v-backend",
        enable_invitation: true,
      })
    );
    render(<App />);

    // Anonymous visitors keep the guest defaults for every pre-existing
    // field (no /workbench redirect from hide_home_page) and consume only
    // the new invitation flag.
    expect(
      await screen.findByText(`${APP_VERSION} false true enabled false`)
    ).toBeVisible();
  });

  it("exposes the disabled state when the deployment turns invitations off", async () => {
    setAuthenticated(false);
    request.mockResolvedValue(deploymentResponse({ enable_invitation: false }));
    render(<App />);

    expect(
      await screen.findByText(`${APP_VERSION} false false disabled false`)
    ).toBeVisible();
  });

  it("keeps invitations unknown when the request fails for a restored session", async () => {
    setAuthenticated(true);
    request.mockRejectedValue(new Error("Deployment config unavailable"));
    render(<App />);

    expect(screen.getByRole("status")).toHaveTextContent("Loading");
    expect(
      await screen.findByText(`${APP_VERSION} false false unknown false`)
    ).toBeVisible();
    expect(request).toHaveBeenCalledTimes(1);
  });

  it("loads the deployment after session restoration completes", async () => {
    setAuthenticated(true, true);
    request.mockResolvedValue(
      deploymentResponse({ enable_aidp_knowledge: true, aidp_poc_mode: true })
    );
    const { rerender } = render(<App />);

    expect(request).not.toHaveBeenCalled();
    expect(screen.getByRole("status")).toHaveTextContent("Loading");

    setAuthenticated(true);
    rerender(<App />);

    expect(
      await screen.findByText("v-test true true enabled false")
    ).toBeVisible();
    expect(screen.getByRole("status")).toHaveAttribute("data-aidp-poc", "true");
    expect(request).toHaveBeenCalledTimes(1);
  });

  it("aborts an in-flight response across logout and refetches as a guest", async () => {
    setAuthenticated(true);
    let completeRequest!: (response: Response) => void;
    request.mockImplementationOnce(
      () => new Promise((resolve) => (completeRequest = resolve))
    );
    request.mockResolvedValueOnce(deploymentResponse());
    const { rerender } = render(<App />);
    const signal = request.mock.calls[0][1]?.signal;

    setAuthenticated(false);
    rerender(<App />);
    expect(signal?.aborted).toBe(true);
    // Logout re-runs the fetch as a guest so pre-login pages stay current.
    expect(request).toHaveBeenCalledTimes(2);
    await act(async () => completeRequest(deploymentResponse()));
    // The aborted response is discarded; the guest fetch result is used.
    expect(
      await screen.findByText(`${APP_VERSION} false true enabled false`)
    ).toBeVisible();

    setAuthenticated(true);
    rerender(<App />);
    expect(
      await screen.findByText("v-test true true enabled false")
    ).toBeVisible();
    expect(request).toHaveBeenCalledTimes(3);
  });
});
