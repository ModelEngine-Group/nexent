// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import { KnowledgeDeletionProgress } from "@/components/knowledge-base/KnowledgeDeletionProgress";
import type { KnowledgeBaseDeletionProgress } from "@/types/knowledgeBase";

const { query, emitQuotaUsageChanged } = vi.hoisted(() => ({
  query: vi.fn(),
  emitQuotaUsageChanged: vi.fn(),
}));

vi.mock("@/lib/quotaEvents", () => ({ emitQuotaUsageChanged }));

vi.mock("@tanstack/react-query", () => ({ useQuery: query }));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({ user: { tenantId: "tenant", id: "editor" } }),
}));
vi.mock("antd", () => ({
  Alert: ({ title, description }: { title: string; description: string }) => (
    <div>{title} {description}</div>
  ),
}));

it("shows a persisted blocked deletion on initial render and refreshes once it leaves the active list", () => {
  const blocked: KnowledgeBaseDeletionProgress = {
    knowledge_id: 91,
    index_name: "index",
    display_name: "Knowledge 91",
    status: "blocked",
    phase: "files",
    reason: "reconciliation",
  };
  query.mockReturnValue({ data: [blocked] });
  const onCompleted = vi.fn();
  const { rerender } = render(<KnowledgeDeletionProgress onCompleted={onCompleted} />);
  expect(screen.getByText(/Knowledge 91 knowledgeBase.deletion.reason.reconciliation/)).toBeInTheDocument();
  expect(query.mock.calls[0][0].queryKey).toEqual(["knowledge-base-deletions", "tenant", "editor"]);
  expect(onCompleted).not.toHaveBeenCalled();
  expect(emitQuotaUsageChanged).not.toHaveBeenCalled();

  query.mockReturnValue({ data: [] });
  rerender(<KnowledgeDeletionProgress onCompleted={onCompleted} />);
  expect(screen.queryByText(/Knowledge 91/)).not.toBeInTheDocument();
  expect(onCompleted).toHaveBeenCalledOnce();
  expect(emitQuotaUsageChanged).toHaveBeenCalledOnce();
});
