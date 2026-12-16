// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import HaotianKnowledgeSelectorModal from "@/components/tool-config/HaotianKnowledgeSelectorModal";
import KnowledgeSelectorDrawer from "@/components/tool-config/KnowledgeSelectorDrawer";
import AidpKnowledgeSelectorModal from "@/ext_components/aidp/features/knowledge-selector/AidpKnowledgeSelectorModal";
import knowledgeBaseService from "@/services/knowledgeBaseService";
import type { KnowledgeBase } from "@/types/knowledgeBase";
import { render } from "./resourceDrawerTestUtils";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, fallback?: unknown) =>
      typeof fallback === "string" ? fallback : key,
  }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({ user: null }),
}));
vi.mock("@/hooks/model/useModelList", () => ({ useModelList: () => ({}) }));

it("keeps saved datasets selected while loading and disables empty datasets", () => {
  const props = {
    isOpen: true,
    toolType: "dify_search" as const,
    selectedIds: ["kb"],
    onClose: vi.fn(),
    onConfirm: vi.fn(),
    onSync: vi.fn(),
  };
  const { rerender } = render(
    <KnowledgeSelectorDrawer {...props} isLoading knowledgeBases={[]} />
  );
  const entries = [
    { id: "kb", name: "Saved", source: "dify", documentCount: 2 },
    { id: "empty", name: "Empty", source: "dify", documentCount: 0 },
  ] as KnowledgeBase[];
  rerender(<KnowledgeSelectorDrawer {...props} knowledgeBases={entries} />);
  expect(screen.getByRole("option", { name: "Saved" })).toHaveAttribute(
    "aria-selected",
    "true"
  );
  expect(screen.getByRole("option", { name: "Empty" })).toBeDisabled();
});

it.each([
  ["knowledge_base_search", "nexent"],
  ["dify_search", "dify"],
  ["datamate_search", "datamate"],
  ["ragflow_search", "ragflow"],
] as const)(
  "%s uses shared list options and refresh",
  async (toolType, source) => {
    const refresh = vi.fn();
    const entries = [
      {
        id: "kb",
        name: "Catalog",
        source,
        documentCount: 4,
        chunkCount: 0,
        embeddingModel: "catalog-model",
      },
      {
        id: "other",
        name: "Other provider",
        source: "idata",
        documentCount: 5,
      },
    ] as KnowledgeBase[];
    render(
      <KnowledgeSelectorDrawer
        isOpen
        toolType={toolType}
        knowledgeBases={entries}
        selectedIds={[]}
        onClose={vi.fn()}
        onConfirm={vi.fn()}
        onSync={refresh}
      />
    );

    const list = within(screen.getByRole("listbox"));
    const catalog = list.getByRole("option", { name: "Catalog" });
    const modelFilter = screen.queryByRole("combobox", {
      name: "knowledgeBase.filter.model.placeholder",
    });
    if (source === "nexent") {
      expect(catalog).toHaveTextContent("catalog-model");
      expect(modelFilter).toBeVisible();
    } else {
      expect(catalog).not.toHaveTextContent("catalog-model");
      expect(modelFilter).toBeNull();
    }
    expect(list.queryByRole("option", { name: "Other provider" })).toBeNull();
    fireEvent.click(catalog);
    expect(catalog).toHaveAttribute("aria-selected", "true");
    fireEvent.click(
      screen.getByRole("button", { name: "resourcePicker.remove" })
    );
    expect(catalog).toHaveAttribute("aria-selected", "false");
    fireEvent.click(screen.getByRole("button", { name: "刷新" }));
    expect(refresh).toHaveBeenCalledOnce();
  }
);

it("keeps Haotian knowledge sets searchable and confirms original dataset IDs", () => {
  const confirm = vi.fn();
  render(
    <HaotianKnowledgeSelectorModal
      isOpen
      selectedDatasetIds={["kb-2"]}
      knowledgeSets={[
        {
          name: "Flight rules",
          knowledge_bases: [{ dify_dataset_id: "kb-1", name: "Handbook" }],
        },
        {
          name: "Airport rules",
          knowledge_bases: [
            { dify_dataset_id: "kb-2", name: "Airport manual" },
          ],
        },
      ]}
      onClose={vi.fn()}
      onConfirm={confirm}
    />
  );

  const list = within(screen.getByRole("listbox"));
  expect(list.getByRole("option", { name: "Airport manual" })).toHaveAttribute(
    "aria-selected",
    "true"
  );
  fireEvent.change(screen.getByRole("textbox"), {
    target: { value: "Flight" },
  });
  const group = within(list.getByRole("group", { name: "Flight rules" }));
  fireEvent.click(group.getByRole("option", { name: "Handbook" }));
  expect(list.queryByRole("group", { name: "Airport rules" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "确认" }));
  expect(confirm).toHaveBeenCalledWith({
    datasetIds: ["kb-2", "kb-1"],
    displayNames: ["Airport manual", "Handbook"],
  });
});

it.each(["managed", "independent"] as const)(
  "keeps %s AIDP server paging, selection limits and refresh",
  async (provider) => {
    const fetchPage = vi
      .spyOn(knowledgeBaseService, "getAidpKnowledgeBases")
      .mockImplementation(async (page) => ({
        value: [{ kds_id: `id-${page}`, kds_name: `Manual ${page}` }],
        total_count: 20,
      }));
    const independentFetch = vi.fn((page: number, size: number) =>
      fetchPage(page, size)
    );
    const sync = vi.fn();
    const confirm = vi.fn();
    try {
      render(
        <AidpKnowledgeSelectorModal
          isOpen
          maxSelect={1}
          selectedDatasetIds={[]}
          onClose={vi.fn()}
          onConfirm={confirm}
          itemsProvider={
            provider === "independent" ? independentFetch : undefined
          }
          onSync={provider === "independent" ? sync : undefined}
        />
      );

      const confirmButton = screen.getByRole("button", { name: "确认" });
      expect(confirmButton).toBeDisabled();
      fireEvent.click(await screen.findByRole("option", { name: "Manual 1" }));
      fireEvent.click(screen.getByRole("button", { name: "2" }));
      const second = await screen.findByRole("option", { name: "Manual 2" });
      expect(second).toBeDisabled();
      expect(fetchPage).toHaveBeenLastCalledWith(2, 10);
      fireEvent.click(screen.getByRole("button", { name: "刷新" }));
      await waitFor(() => expect(fetchPage).toHaveBeenCalledTimes(3));
      expect(sync).toHaveBeenCalledTimes(provider === "independent" ? 1 : 0);
      expect(independentFetch).toHaveBeenCalledTimes(
        provider === "independent" ? 3 : 0
      );
      fireEvent.change(
        screen.getByPlaceholderText(
          "toolConfig.aidp.selector.searchPlaceholder"
        ),
        { target: { value: "Manual 11" } }
      );
      await waitFor(() =>
        expect(
          provider === "independent" ? independentFetch : fetchPage
        ).toHaveBeenLastCalledWith(1, 10, "Manual 11")
      );
      fireEvent.click(confirmButton);
      expect(confirm).toHaveBeenCalledWith({
        datasetIds: ["id-1"],
        displayNames: ["Manual 1"],
      });
    } finally {
      fetchPage.mockRestore();
    }
  }
);
