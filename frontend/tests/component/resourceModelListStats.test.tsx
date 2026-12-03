// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { App } from "antd";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import ModelList from "@/app/resource-manage/components/resources/ModelList";
import { useManageTenantModels } from "@/hooks/model/useManageTenantModels";
import { modelService } from "@/services/modelService";
import type { ModelOption } from "@/types/modelConfig";

// Keep a fetchModels spy so any reintroduced monitoring-stats request fails
// the suite even if it goes through the service instead of raw fetch.
const mocks = vi.hoisted(() => ({ fetchModels: vi.fn() }));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/hooks/model/useManageTenantModels", () => ({
  useManageTenantModels: vi.fn(),
}));
vi.mock("@/hooks/model/useCapacityCoverage", () => ({
  useCapacityCoverage: () => ({ bareModelIds: new Set<number>() }),
}));
vi.mock("@/hooks/useConfirmModal", () => ({
  useConfirmModal: () => ({ confirm: vi.fn() }),
}));
vi.mock("@/services/modelService", () => ({
  modelService: {
    getManageTenantModels: vi.fn(),
    deleteManageTenantModel: vi.fn(),
    checkManageTenantModelConnectivity: vi.fn(),
    getCapacityCoverage: vi.fn(),
  },
}));
vi.mock("@/services/monitoringService", () => ({
  monitoringService: { fetchStatus: vi.fn(), fetchModels: mocks.fetchModels },
}));
vi.mock("../../app/[locale]/models/components/model/ModelAddDialog", () => ({
  ModelAddDialog: () => null,
}));
vi.mock("../../app/[locale]/models/components/model/ModelEditDialog", () => ({
  ModelEditDialog: () => null,
}));
vi.mock(
  "../../app/[locale]/resource-manage/components/resources/ModelCapacityCoverageWidget",
  () => ({ default: () => <div>capacity-coverage-widget</div> })
);

const model = {
  id: 1,
  name: "qwen-max",
  displayName: "Qwen Max",
  type: "llm",
  source: "custom",
  connect_status: "available",
  maxTokens: 4096,
  apiKey: "key",
  apiUrl: "https://example.com/v1",
} as ModelOption;

const STAT_COLUMN_KEYS = [
  "monitoring.table.requests",
  "monitoring.table.errorRate",
  "monitoring.table.avgDuration",
  "monitoring.table.avgTTFT",
  "monitoring.table.tokens",
  "monitoring.table.tokenGenerationRate",
];

const refetch = vi.fn(async () => {});

function renderList(readOnly = false) {
  vi.mocked(useManageTenantModels).mockReturnValue({
    models: [model],
    total: 1,
    isLoading: false,
    refetch,
  } as never);
  return render(
    <App>
      <ModelList tenantId="t1" readOnly={readOnly} />
    </App>
  );
}

function getRow(): HTMLElement {
  const row = screen.getByText("Qwen Max").closest("tr");
  expect(row).not.toBeNull();
  return row as HTMLElement;
}

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn());
  vi.mocked(modelService.checkManageTenantModelConnectivity).mockResolvedValue(
    true as never
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("ModelList without legacy monitoring stats", () => {
  it("renders management columns and never requests /monitoring/models", async () => {
    const view = renderList();

    // Management columns and row content stay. The scroll-y antd table
    // renders its header twice (fixed + measure), so match all copies.
    for (const key of ["common.name", "common.type", "common.status", "common.source"]) {
      expect(screen.getAllByText(key).length).toBeGreaterThan(0);
    }
    expect(screen.getByText("Qwen Max")).toBeVisible();
    expect(screen.getByText("model.type.llm")).toBeVisible();
    expect(
      screen.getByText("tenantResources.models.status.available")
    ).toBeVisible();
    expect(screen.getByText("custom")).toBeVisible();
    expect(view.container.querySelector(".ant-pagination")).not.toBeNull();

    // Stats columns, time-range switch and stats refresh button are gone.
    for (const key of STAT_COLUMN_KEYS) {
      expect(screen.queryByText(key)).toBeNull();
    }
    expect(screen.queryByText("monitoring.dashboard.timeRange.24h")).toBeNull();
    expect(screen.queryByText("monitoring.dashboard.timeRange.7d")).toBeNull();
    expect(screen.queryByText("monitoring.dashboard.timeRange.30d")).toBeNull();
    expect(screen.queryByText("monitoring.dashboard.refresh")).toBeNull();

    // Capacity coverage alert and the add button are unrelated to stats.
    expect(screen.getByText("capacity-coverage-widget")).toBeVisible();
    expect(
      screen.getByRole("button", {
        name: "+ modelConfig.button.addCustomModel",
      })
    ).toBeVisible();

    // No monitoring stats request through the service or raw fetch.
    expect(mocks.fetchModels).not.toHaveBeenCalled();
    const fetchCalls = vi.mocked(fetch).mock.calls.map(([url]) => String(url));
    expect(fetchCalls.filter((url) => url.includes("/monitoring/models"))).toEqual(
      []
    );

    // Connectivity / edit / delete actions remain in manage mode.
    const buttons = getRow().querySelectorAll("button");
    expect(buttons).toHaveLength(3);
    fireEvent.click(buttons[0]);
    await waitFor(() =>
      expect(modelService.checkManageTenantModelConnectivity).toHaveBeenCalledWith(
        "t1",
        "Qwen Max",
        "llm"
      )
    );
    await waitFor(() => expect(refetch).toHaveBeenCalled());
  });

  it("keeps the list and connectivity check in readOnly mode without manage actions", () => {
    renderList(true);

    for (const key of ["common.name", "common.type", "common.status", "common.source"]) {
      expect(screen.getAllByText(key).length).toBeGreaterThan(0);
    }
    for (const key of STAT_COLUMN_KEYS) {
      expect(screen.queryByText(key)).toBeNull();
    }
    expect(screen.getByText("capacity-coverage-widget")).toBeVisible();
    expect(
      screen.queryByRole("button", {
        name: "+ modelConfig.button.addCustomModel",
      })
    ).toBeNull();
    // Only the connectivity check button remains per row.
    expect(getRow().querySelectorAll("button")).toHaveLength(1);
    expect(mocks.fetchModels).not.toHaveBeenCalled();
  });
});
