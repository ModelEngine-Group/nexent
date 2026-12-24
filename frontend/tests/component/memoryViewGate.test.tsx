// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const granted = new Set<string>();

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string) => key,
    i18n: { language: "zh" },
  }),
}));
vi.mock("@/hooks/permission/usePermission", () => ({
  usePermission: () => ({
    isReady: true,
    can: (permission: string) => granted.has(permission),
  }),
}));
vi.mock("@/hooks/memory/useTenantMemorySettings", () => ({
  useTenantMemorySettings: () => ({ data: { enabled: true }, isError: false }),
  tenantMemorySettingsKey: "tenant-memory-settings",
}));
vi.mock("@/services/memoryService", () => ({
  loadMemoryConfig: vi.fn().mockResolvedValue({}),
  setExternalProviderTopK: vi.fn(),
  setMemorySwitch: vi.fn(),
  subscribeMemorySwitch: vi.fn(),
}));
vi.mock("@/services/memoryRecordService", () => ({
  createMemoryRecord: vi.fn(),
  deleteMemoryRecord: vi.fn(),
  listMemoryRecords: vi.fn().mockResolvedValue([]),
  synchronizeMemoryRecordStatuses: vi.fn().mockResolvedValue({ records: [], failedCount: 0 }),
  updateMemoryRecord: vi.fn(),
}));
vi.mock("@/components/permission/Can", () => ({
  Can: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));
vi.mock("@/app/memory/DreamingConfigCards", () => ({
  DreamingConfigCards: () => <div data-testid="dreaming" />,
}));
vi.mock("@/app/memory/LongTermMemoryPanel", () => ({
  LongTermMemoryPanel: () => <div data-testid="long-term" />,
}));
vi.mock("@/app/memory/ProviderConfigCard", () => ({
  ProviderConfigCard: () => <div data-testid="provider" />,
}));

import { MemoryManager } from "@/app/memory/MemoryManager";
import { listMemoryRecords } from "@/services/memoryRecordService";

describe("MemoryManager view gate", () => {
  it("shows the no-access state and fetches nothing without mem.tenant:view", () => {
    granted.clear();
    render(<MemoryManager />);
    expect(screen.getByText("memory.manager.noAccess")).toBeInTheDocument();
    expect(listMemoryRecords).not.toHaveBeenCalled();
  });

  it("renders the manager and loads records with mem.tenant:view", () => {
    granted.clear();
    granted.add("mem.tenant:view");
    render(<MemoryManager />);
    expect(screen.queryByText("memory.manager.noAccess")).toBeNull();
    expect(listMemoryRecords).toHaveBeenCalled();
  });
});