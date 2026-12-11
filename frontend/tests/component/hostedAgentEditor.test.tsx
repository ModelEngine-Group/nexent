// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { App } from "antd";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { beforeEach, afterEach, describe, expect, it, vi } from "vitest";
import HostedAgentEditor from "../../app/[locale]/agents/[agentId]/components/hosted/HostedAgentEditor";
import HostedTestOutput from "../../app/[locale]/agents/[agentId]/components/hosted/HostedTestOutput";
import * as service from "@/services/hostedAgentService";
import type { HostedConfig, HostedArtifact } from "@/types/hostedAgent";
import type { Agent } from "@/types/agentConfig";

vi.mock("@/services/hostedAgentService", () => ({
  getHostedConfig: vi.fn(),
  getHostedDeployments: vi.fn(),
  submitHostedOperation: vi.fn(),
  reserveHostedImage: vi.fn(),
  uploadHostedImage: vi.fn(),
  saveHostedConfig: vi.fn(),
  stopHostedTest: vi.fn(),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({
    user: { id: "u", tenantId: "t" },
    getAccessibleGroupIds: () => [],
  }),
}));
vi.mock("@/hooks/group/useGroupList", () => ({
  useGroupList: () => ({ data: { groups: [] } }),
}));
vi.mock("@/hooks/model/useModelList", () => ({
  useModelList: () => ({ availableLlmModels: [] }),
}));

const config: HostedConfig = {
  agent_id: 8,
  name: "Test Agent",
  description: "",
  artifact: null,
  artifact_id: null,
  workspace_policy: "private",
  model_id: null,
  resource_profile: "small",
  group_ids: [],
  ingroup_permission: "PRIVATE",
  draft_revision: 1,
  current_version_no: 0,
};
const artifact: HostedArtifact = {
  artifact_id: "a".repeat(32),
  filename: "v1.tar",
  image_id: "sha256:valid",
  architecture: "arm64",
  archive_sha256: "hash",
  declared_contract_version: "v1",
};
function mount(permission: "EDIT" | "READ_ONLY" = "EDIT") {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const onChat = vi.fn();
  render(
    <QueryClientProvider client={client}>
      <App>
        <HostedAgentEditor
          agent={
            {
              execution_mode: "hosted",
              id: "8",
              name: "Test Agent",
              permission,
              current_version_no: 1,
            } as Agent
          }
          onBack={vi.fn()}
          onChat={onChat}
        />
      </App>
    </QueryClientProvider>
  );
  return { onChat };
}
beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(service.getHostedConfig).mockResolvedValue(config);
  vi.mocked(service.getHostedDeployments).mockResolvedValue({
    items: [],
    operations: [],
  });
});
afterEach(() => vi.unstubAllGlobals());

describe("hosted agent editor", () => {
  it("keeps read-only chat independent of private deployment and artifact APIs", async () => {
    const { onChat } = mount("READ_ONLY");
    fireEvent.click(screen.getByRole("button", { name: "hostedAgent.chat" }));
    expect(onChat).toHaveBeenCalledOnce();
    expect(service.getHostedConfig).not.toHaveBeenCalled();
    expect(service.getHostedDeployments).not.toHaveBeenCalled();
    expect(
      screen.queryByRole("button", { name: "hostedAgent.upload" })
    ).not.toBeInTheDocument();
  });
  it("restarts a failed transfer using its reservation and only enables publish after the save succeeds", async () => {
    const file = new File(["test archive"], "v1.tar");
    vi.mocked(service.reserveHostedImage).mockResolvedValue({
      upload_id: "receipt",
      expires_at: "2099-01-01T00:00:00Z",
    });
    vi.mocked(service.uploadHostedImage)
      .mockRejectedValueOnce(new Error("connection lost"))
      .mockResolvedValueOnce(artifact);
    const saved = {
      ...config,
      artifact_id: artifact.artifact_id,
      artifact,
      draft_revision: 2,
    };
    vi.mocked(service.saveHostedConfig).mockResolvedValue(saved);
    mount();
    const input = await screen.findByLabelText("hostedAgent.upload", {
      selector: "input",
    });
    fireEvent.change(input, {
      target: { files: [new File(["invalid"], "wrong.zip")] },
    });
    expect(await screen.findByText("hostedAgent.invalidArchive")).toBeVisible();
    expect(service.reserveHostedImage).not.toHaveBeenCalled();
    fireEvent.change(input, { target: { files: [file] } });
    const retry = await screen.findByRole("button", {
      name: "hostedAgent.retryUpload",
    });
    fireEvent.click(retry);
    await screen.findByText(artifact.image_id);
    expect(service.reserveHostedImage).toHaveBeenCalledOnce();
    expect(
      vi.mocked(service.uploadHostedImage).mock.calls.map((args) => args.at(-1))
    ).toEqual(["receipt", "receipt"]);
    const publish = screen.getByRole("button", {
      name: "hostedAgent.action.publish",
    });
    expect(publish).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "common.save" }));
    await waitFor(() => expect(publish).toBeEnabled());
    expect(service.saveHostedConfig).toHaveBeenCalledWith(
      8,
      expect.objectContaining({
        draft_revision: 1,
        artifact_id: artifact.artifact_id,
      })
    );
  });
  it("settles test output after a terminal and ignores duplicate event IDs", async () => {
    class FakeSource {
      static latest: FakeSource;
      close = vi.fn();
      onmessage: ((e: { data: string }) => void) | null = null;
      constructor() {
        FakeSource.latest = this;
      }
      emit(seq: number, type: string, content: string) {
        this.onmessage?.({ data: JSON.stringify({ seq, type, content }) });
      }
    }
    vi.stubGlobal("EventSource", FakeSource);
    render(<HostedTestOutput agentId={8} runId="abc" active />);
    const source = FakeSource.latest;
    act(() => {
      source.emit(1, "text", "answer");
      source.emit(1, "text", "duplicate");
      source.emit(2, "terminal", "succeeded");
    });
    expect(screen.getByRole("log")).toHaveTextContent("answer");
    expect(screen.getByRole("log")).not.toHaveTextContent("duplicate");
    expect(source.close).toHaveBeenCalledOnce();
    expect(
      screen.queryByRole("button", { name: "hostedAgent.stopTest" })
    ).not.toBeInTheDocument();
  });
});
