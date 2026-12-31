// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { render, screen } from "@testing-library/react";
import { App } from "antd";
import { expect, test, vi } from "vitest";

import { AgentSpace } from "@/app/resource-space/agent-space";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/hooks/permission/usePermission", () => ({
  usePermission: () => ({ can: () => true }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({
    user: { tenantId: "tenant", role: "ADMIN" },
  }),
}));
vi.mock("@/hooks/useRepositoryPresentation", () => ({
  useRepositoryPresentation: () => ({ layout: "cards" }),
}));
vi.mock("@/hooks/useRepositoryQueryState", () => ({
  useRepositoryQueryState: (_key: string, fallback: unknown) => [
    fallback,
    vi.fn(),
  ],
  useRepositoryPageSize: () => [12, vi.fn()],
}));
vi.mock("@/hooks/useRepositoryTagPredicates", () => ({
  useRepositoryTagPredicates: () => [[], vi.fn()],
}));
vi.mock("@/hooks/useTagManagement", () => ({
  useTagLibraries: () => ({ data: [] }),
  useTagDefinitions: () => ({ data: [] }),
}));
vi.mock("@/hooks/auth/useUserDisplayName", () => ({
  useUserDisplayName: () => (username: string, fallback: string) =>
    username || fallback,
}));
vi.mock("@/hooks/agentRepository/useAgentRepositoryListings", () => ({
  useAgentRepositoryListings: () => ({
    data: { items: [], pagination: { total: 0 } },
    isLoading: false,
    isError: false,
    isFetching: false,
    isPlaceholderData: false,
    refetch: vi.fn(),
  }),
  useUpdateAgentRepositoryStatus: () => ({
    isPending: false,
    mutateAsync: vi.fn(),
  }),
}));
vi.mock("@/hooks/agentRepository/useRepositoryAgentDetail", () => ({
  useRepositoryAgentDetail: () => ({
    detail: null,
    repositoryDetail: null,
    isLoading: false,
    isError: false,
    isFetching: false,
    retry: vi.fn(),
  }),
}));
vi.mock("@/app/resource-space/components/RepositorySearchBar", () => ({
  default: () => null,
}));
vi.mock("@/app/resource-space/components/RepositoryDisplayControls", () => ({
  default: () => null,
}));
vi.mock("@/components/tag/GroupedTagFilter", () => ({
  default: () => null,
}));
vi.mock("@/components/agent/agent-detail", () => ({
  AgentDetail: () => null,
}));
vi.mock(
  "@/app/resource-space/agent/components/AgentRepositoryCopyDialog",
  () => ({
    AgentRepositoryCopyDialog: () => null,
  })
);
vi.mock("@/components/resource/CreateResourceCard", () => ({
  default: () => <div data-testid="create-resource-card" />,
}));

test("agent repository no longer offers a create-agent entry in the card grid", () => {
  render(
    <App>
      <AgentSpace active />
    </App>
  );

  // Cards layout for an admin used to prepend a "create agent" card here.
  expect(screen.queryByTestId("create-resource-card")).not.toBeInTheDocument();
  expect(screen.queryByText("space.createAgent")).not.toBeInTheDocument();

  // Without the create card the empty repository falls back to its empty state.
  expect(screen.getByText("agentRepository.page.empty")).toBeInTheDocument();
});
