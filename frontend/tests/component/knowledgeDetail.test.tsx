// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { App } from "antd";
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import DocumentList from "@/app/knowledges/components/document/DocumentList";
import knowledgeBaseService from "@/services/knowledgeBaseService";
import { tagManagementApi } from "@/services/tagManagementService";
import type { Document, KnowledgeBase } from "@/types/knowledgeBase";

const groups = vi.hoisted(() => [
  { group_id: 1, group_name: "Default Group" },
  { group_id: 2, group_name: "Engineering" },
]);
const groupAccess = vi.hoisted(() => ({
  getAccessibleGroupIds: () => [1, 2],
  getTenantDefaultGroupId: vi.fn().mockResolvedValue(1),
}));
const documentLoading = vi.hoisted(() => ({ kbIds: new Set<string>() }));

vi.mock("react-i18next", () => {
  const t = (key: string) => key;
  return {
    initReactI18next: { type: "3rdParty", init: () => undefined },
    useTranslation: () => ({ t }),
  };
});
vi.mock("@/components/permission/Can", () => ({
  Can: ({ children }: { children: React.ReactNode }) => children,
}));
vi.mock("@/hooks/useConfig", () => ({
  useConfig: () => ({ modelConfig: null }),
}));
vi.mock("@/hooks/model/useInferenceFieldSpecs", () => ({
  useInferenceFieldSpecs: () => ({ specs: [] }),
}));
vi.mock("@/hooks/group/useGroupList", () => ({
  useGroupList: () => ({ data: { groups } }),
  useGroupDetails: () => ({ groups }),
}));
vi.mock("@/services/groupService", () => ({
  getTenantDefaultGroupId: groupAccess.getTenantDefaultGroupId,
}));
vi.mock("@/hooks/permission/usePermission", () => ({
  usePermission: () => ({ can: () => true }),
}));
vi.mock("@/services/knowledgeBasePollingService", () => ({
  default: { triggerKnowledgeBaseListUpdate: vi.fn() },
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({
    user: { tenantId: "tenant" },
    getAccessibleGroupIds: groupAccess.getAccessibleGroupIds,
  }),
}));
vi.mock("@/app/knowledges/contexts/DocumentContext", () => ({
  useDocumentContext: () => ({
    state: { isLoadingDocuments: false, loadingKbIds: documentLoading.kbIds },
  }),
}));
vi.mock("@/hooks/useTagManagement", () => ({
  useTagLibraries: () => ({ data: [], loading: false }),
  useTagDefinitions: () => ({ data: [], loading: false }),
}));
vi.mock("@/services/tagManagementService", () => ({
  tagManagementApi: { getDocumentBatchStatus: vi.fn().mockResolvedValue([]) },
}));
vi.mock("@/services/modelService", () => ({
  modelService: {
    getLLMModels: vi
      .fn()
      .mockResolvedValue([
        { id: 4, displayName: "Test model", connect_status: "available" },
      ]),
  },
}));
vi.mock("@/services/knowledgeBaseService", () => ({
  default: {
    getSummary: vi.fn().mockResolvedValue("Existing summary"),
    summaryIndex: vi.fn(),
    changeSummary: vi.fn(),
    checkKnowledgeBaseName: vi.fn(),
    updateKnowledgeBase: vi.fn(),
    fetchSummaryFrequencyOptions: vi
      .fn()
      .mockResolvedValue([{ value: "disabled", label: "Off" }]),
  },
}));
vi.mock("@/app/knowledges/components/document/DocumentChunk", () => ({
  default: ({ initialDocumentId }: { initialDocumentId: string }) => (
    <div>{initialDocumentId}</div>
  ),
}));
vi.mock("@/app/knowledges/components/document/DocumentStatus", () => ({
  default: () => null,
}));
vi.mock("@/components/tag/ResourceTagChips", () => ({
  default: () => null,
}));
vi.mock("@/components/tag/ResourceTagAssignmentModal", () => ({
  default: ({
    open,
    canEdit,
    resourceId,
    panelHeading,
  }: {
    open: boolean;
    canEdit: boolean;
    resourceId: string;
    panelHeading?: { title: string };
  }) =>
    open ? (
      <div
        role="dialog"
        aria-label={panelHeading?.title}
        data-testid="tag-assignment"
        data-resource-id={resourceId}
      >
        {String(canEdit)}
      </div>
    ) : null,
}));
vi.mock("@/components/tag/TagDefinitionManagementModal", () => ({
  default: () => null,
}));
vi.mock("@/components/common/markdownRenderer", () => ({
  MarkdownRenderer: ({ content }: { content: string }) => <p>{content}</p>,
}));
vi.mock("@/components/common/filePreviewDrawer", () => ({
  FilePreviewDrawer: () => null,
}));

const documents = [
  { id: "document-a", name: "Alpha.pdf", chunk_num: 2 },
  { id: "document-b", name: "Beta.pdf", chunk_num: 5 },
].map((doc) => ({
  ...doc,
  type: "pdf",
  size: 200,
  status: "done",
  create_time: "2026-11-26T03:00:00Z",
})) as Document[];

function renderDetail(
  permission = "EDIT",
  onUpload?: (files: File[]) => Promise<void>,
  onCatalogRefresh?: () => void,
  documentRows = documents
) {
  function Detail() {
    const [knowledgeBase, setKnowledgeBase] = useState({
      id: "test-kb",
      name: "Test knowledge base",
      chunkCount: 7,
      ingroup_permission: "READ_ONLY",
      group_ids: [1],
      preserve_source_file: false,
    } as KnowledgeBase);
    return (
      <DocumentList
        documents={documentRows}
        onDelete={vi.fn()}
        onDeleteKnowledgeBase={vi.fn()}
        onCatalogKnowledgeBaseChange={setKnowledgeBase}
        onCatalogRefresh={onCatalogRefresh}
        onFileSelect={vi.fn()}
        onUpload={onUpload}
        knowledgeBaseId="test-kb"
        knowledgeBaseName={knowledgeBase.name}
        catalogKnowledgeBase={knowledgeBase}
        permission={permission}
      />
    );
  }
  return render(
    <App>
      <Detail />
    </App>
  );
}

it("keeps cached document rows visible while refreshing them", () => {
  documentLoading.kbIds.add("test-kb");
  try {
    renderDetail();
    expect(screen.getByText("Alpha.pdf")).toBeVisible();
    expect(screen.queryByText("document.status.loadingList")).toBeNull();
  } finally {
    documentLoading.kbIds.clear();
  }
});

function CreateFields({
  onQuotaChange,
  onCopyChange,
  onEditEmbeddingModel,
}: {
  onQuotaChange: (bytes: number | null) => void;
  onCopyChange?: (preserve: boolean) => void;
  onEditEmbeddingModel?: (
    model: import("@/types/modelConfig").ModelOption
  ) => void;
}) {
  const [copy, setCopy] = useState(true);
  const [permission, setPermission] = useState("READ_ONLY");
  const [groupIds, setGroupIds] = useState<number[]>([]);
  const [quota, setQuota] = useState<number | null>(null);

  return (
    <App>
      <DocumentList
        isCreatingMode
        documents={[]}
        onDelete={vi.fn()}
        onFileSelect={vi.fn()}
        knowledgeBaseId=""
        knowledgeBaseName="Test knowledge base"
        selectedEmbeddingModel="Test model::embedding"
        availableEmbeddingModels={[
          {
            id: 4,
            type: "embedding",
            displayName: "Test model",
            maxTokens: 768,
            expectedChunkSize: 256,
            connect_status: "available",
          } as import("@/types/modelConfig").ModelOption,
        ]}
        onEmbeddingModelChange={vi.fn()}
        onEditEmbeddingModel={onEditEmbeddingModel}
        ingroupPermission={permission}
        onIngroupPermissionChange={setPermission}
        selectedGroupIds={groupIds}
        onSelectedGroupIdsChange={setGroupIds}
        preserveSourceFile={copy}
        onPreserveSourceFileChange={(preserve) => {
          setCopy(preserve);
          onCopyChange?.(preserve);
        }}
        quotaLimitBytes={quota}
        onQuotaLimitBytesChange={(bytes) => {
          setQuota(bytes);
          onQuotaChange(bytes);
        }}
      />
    </App>
  );
}

it("passes the selected embedding model to the editor", () => {
  const onEditEmbeddingModel = vi.fn();
  render(
    <CreateFields
      onQuotaChange={vi.fn()}
      onEditEmbeddingModel={onEditEmbeddingModel}
    />
  );
  fireEvent.click(
    screen.getByRole("button", { name: "knowledgeBase.create.modelParameters" })
  );
  expect(onEditEmbeddingModel).toHaveBeenCalledExactlyOnceWith(
    expect.objectContaining({
      id: 4,
      type: "embedding",
      expectedChunkSize: 256,
    })
  );
});

it("opens anchored tag editors for the knowledge base and the selected document", async () => {
  renderDetail();
  const addTags = screen.getByRole("button", {
    name: "tagManagement.action.addTags",
  });
  fireEvent.click(addTags);
  expect(addTags).toHaveAttribute("aria-expanded", "true");
  expect(
    await screen.findByRole("dialog", {
      name: "tagManagement.assignmentPanel.knowledgeBase",
    })
  ).toHaveAttribute("data-resource-id", "test-kb");
  fireEvent.click(addTags);

  const row = screen.getByRole("row", { name: /Beta.pdf/ });
  const documentTags = within(row).getByRole("button", {
    name: "document.action.assignTags",
  });
  fireEvent.click(documentTags);
  expect(documentTags).toHaveAttribute("aria-expanded", "true");
  expect(
    await screen.findByRole("dialog", {
      name: "tagManagement.assignmentPanel.document",
    })
  ).toHaveAttribute("data-resource-id", "document-b");
});

it("applies the copy setting and restores selected groups after switching back from private", async () => {
  const onCopyChange = vi.fn();
  render(<CreateFields onQuotaChange={vi.fn()} onCopyChange={onCopyChange} />);

  expect(
    screen.getByRole("heading", { name: "knowledgeBase.create.basicInfo" })
  ).toBeInTheDocument();
  expect(screen.getByText("768")).toBeInTheDocument();
  const copySelect = screen.getByRole("combobox", {
    name: /knowledgeBase.create.field.preserve/,
  });
  fireEvent.mouseDown(copySelect);
  fireEvent.click(await screen.findByText("knowledgeBase.create.chunksOnly"));
  expect(onCopyChange).toHaveBeenLastCalledWith(false);

  const defaultGroup = screen.getByRole("checkbox", { name: "Default Group" });
  await waitFor(() => expect(defaultGroup).toBeChecked());
  const engineering = screen.getByRole("checkbox", { name: "Engineering" });
  expect(engineering).not.toBeChecked();
  fireEvent.click(screen.getByRole("button", { name: "common.selectAll" }));
  expect(engineering).toBeChecked();
  fireEvent.click(
    screen.getByRole("radio", { name: /knowledgeBase.create.access.PRIVATE/ })
  );
  expect(engineering).not.toBeInTheDocument();
  fireEvent.click(
    screen.getByRole("radio", { name: /knowledgeBase.create.access.EDIT/ })
  );
  expect(
    screen.getByRole("checkbox", { name: "Engineering" })
  ).toBeChecked();
  expect(
    screen.getByRole("checkbox", { name: "Default Group" })
  ).toBeChecked();
});

it("highlights selected access options and user groups with the lighter blue row", () => {
  render(<CreateFields onQuotaChange={vi.fn()} />);

  const privateRadio = screen.getByRole("radio", {
    name: /knowledgeBase.create.access.PRIVATE/,
  });
  const privateRow = privateRadio.closest("label");
  const editRow = screen
    .getByRole("radio", { name: /knowledgeBase.create.access.EDIT/ })
    .closest("label");
  fireEvent.click(
    screen.getByRole("radio", { name: /knowledgeBase.create.access.EDIT/ })
  );
  expect(editRow).toHaveClass("bg-[#f2f8fe]");
  expect(privateRow).not.toHaveClass("bg-[#f2f8fe]");

  fireEvent.click(privateRadio);
  expect(privateRow).toHaveClass("bg-[#f2f8fe]");
  expect(editRow).not.toHaveClass("bg-[#f2f8fe]");

  // Selected user groups share the same lighter blue row background.
  fireEvent.click(
    screen.getByRole("radio", { name: /knowledgeBase.create.access.EDIT/ })
  );
  fireEvent.click(screen.getByRole("button", { name: "common.selectAll" }));
  for (const name of ["Default Group", "Engineering"]) {
    expect(screen.getByRole("checkbox", { name }).closest("label")).toHaveClass(
      "bg-[#f2f8fe]"
    );
  }
  fireEvent.click(screen.getByRole("button", { name: "common.deselectAll" }));
  for (const name of ["Default Group", "Engineering"]) {
    expect(
      screen.getByRole("checkbox", { name }).closest("label")
    ).not.toHaveClass("bg-[#f2f8fe]");
  }
});

it("preserves the storage limit when changing units and clears it when the field is empty", () => {
  const onQuotaChange = vi.fn();
  render(<CreateFields onQuotaChange={onQuotaChange} />);
  const quota = screen.getByRole("spinbutton", {
    name: /knowledgeBase.create.field.quota/,
  });
  fireEvent.change(quota, { target: { value: "1" } });
  expect(onQuotaChange).toHaveBeenLastCalledWith(1024 ** 3);

  fireEvent.click(screen.getByRole("radio", { name: "MB" }));
  expect(quota).toHaveValue("1024");
  expect(onQuotaChange).toHaveBeenCalledTimes(1);

  fireEvent.change(quota, { target: { value: "" } });
  expect(onQuotaChange).toHaveBeenLastCalledWith(null);
});

describe("knowledge base detail", () => {
  it("filters by an assigned document tag missing from the active definitions", async () => {
    const predicates = [{ definition_id: 7, value_ids: [11] }];
    const getStatus = vi.mocked(tagManagementApi.getDocumentBatchStatus);
    getStatus.mockClear().mockImplementation(async (_, filters) =>
      filters?.length
        ? [{ document_id: "document-a", assignment_count: 1, projection_status: null }]
        : []
    );
    try {
      renderDetail("EDIT", undefined, undefined, [
        {
          ...documents[0],
          tags: [{
            definition_id: 7,
            definition_key: "file",
            definition_name: "文件",
            selection_mode: "no_value",
            value_id: 11,
            display_value: "文件",
            value_status: "disabled",
          }],
        },
        documents[1],
      ]);
      expect(screen.getByText("Alpha.pdf")).toBeVisible();
      expect(screen.getByText("Beta.pdf")).toBeVisible();
      fireEvent.click(screen.getByRole("button", { name: "document.tagFilter.placeholder" }));
      const search = await screen.findByRole("textbox", { name: "tagManagement.groupedFilter.search" });
      fireEvent.change(search, { target: { value: "文件" } });
      fireEvent.click(screen.getByRole("checkbox", { name: "文件" }));
      await waitFor(() => expect(getStatus).toHaveBeenLastCalledWith(
        { provider: "local", knowledgeBaseId: "test-kb", documentIds: ["document-a", "document-b"] },
        predicates
      ));
      await screen.findByText("Alpha.pdf");
      expect(screen.queryByText("Beta.pdf")).not.toBeInTheDocument();
    } finally {
      getStatus.mockReset().mockResolvedValue([]);
    }
  });

  it("edits the title in place and saves only the name on Enter", async () => {
    const checkName = vi.mocked(knowledgeBaseService.checkKnowledgeBaseName);
    const update = vi.mocked(knowledgeBaseService.updateKnowledgeBase);
    checkName.mockClear().mockResolvedValueOnce({ status: "available" });
    update.mockClear().mockResolvedValueOnce(undefined);
    renderDetail();
    fireEvent.click(
      screen.getByRole("button", { name: "tenantResources.knowledgeBase.edit" })
    );
    const name = screen.getByRole("textbox", { name: "common.name" });
    expect(name).toHaveFocus();
    expect(name).toHaveValue("Test knowledge base");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    fireEvent.change(name, { target: { value: "  Renamed knowledge base  " } });
    fireEvent.keyDown(name, { key: "Enter" });
    fireEvent.blur(name);
    await screen.findByRole("heading", { name: "Renamed knowledge base" });
    expect(checkName).toHaveBeenCalledExactlyOnceWith("Renamed knowledge base");
    expect(update).toHaveBeenCalledExactlyOnceWith("test-kb", {
      knowledge_name: "Renamed knowledge base",
    });
  });

  it("keeps an invalid name editable and cancels the draft on Escape", async () => {
    const checkName = vi.mocked(knowledgeBaseService.checkKnowledgeBaseName);
    const update = vi.mocked(knowledgeBaseService.updateKnowledgeBase);
    checkName.mockClear().mockResolvedValueOnce({ status: "exists_in_tenant" });
    update.mockClear();
    renderDetail();
    fireEvent.click(
      screen.getByRole("button", { name: "tenantResources.knowledgeBase.edit" })
    );
    const name = screen.getByRole("textbox", { name: "common.name" });
    fireEvent.change(name, { target: { value: "Already taken" } });
    fireEvent.blur(name);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "tenantResources.knowledgeBase.nameExists"
    );
    expect(name).toHaveValue("Already taken");
    fireEvent.keyDown(name, { key: "Escape" });
    expect(screen.getByRole("heading", { name: "Test knowledge base" })).toBeVisible();
    expect(update).not.toHaveBeenCalled();
  });
  it("keeps the menu open for multiple group changes and saves once on close", async () => {
    const update = vi.mocked(knowledgeBaseService.updateKnowledgeBase);
    update.mockClear().mockResolvedValueOnce(undefined);
    renderDetail();
    await screen.findByDisplayValue("Existing summary");
    const groups = screen.getByRole("combobox", {
      name: "knowledgeBase.create.field.groups",
    });
    const selection = within(groups.closest(".ant-select") as HTMLElement);
    expect(selection.getByText("Default Group")).toBeVisible();
    expect(screen.queryByText("Engineering")).not.toBeInTheDocument();
    fireEvent.mouseDown(groups);
    fireEvent.click(
      await screen.findByText("Engineering", {
        selector: ".ant-select-item-option-content",
      })
    );
    expect(selection.getByText("Engineering")).toBeVisible();
    expect(groups).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(
      await screen.findByText("Default Group", {
        selector: ".ant-select-item-option-content",
      })
    );
    expect(selection.queryByText("Default Group")).not.toBeInTheDocument();
    expect(groups).toHaveAttribute("aria-expanded", "true");
    expect(update).not.toHaveBeenCalled();
    fireEvent.mouseDown(document.body);
    await waitFor(() =>
      expect(update).toHaveBeenCalledExactlyOnceWith("test-kb", {
        group_ids: [2],
      })
    );
    expect(
      screen.queryByRole("button", { name: "common.save" })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "common.cancel" })
    ).not.toBeInTheDocument();
    await waitFor(() => expect(groups).toBeEnabled());
    expect(selection.queryByText("Default Group")).not.toBeInTheDocument();
    expect(
      screen.getByRole("checkbox", { name: "knowledgeBase.detail.preserveSource" })
    ).not.toBeChecked();
  });

  it("saves source retention independently and restores it if saving fails", async () => {
    const update = vi.mocked(knowledgeBaseService.updateKnowledgeBase);
    update
      .mockClear()
      .mockResolvedValueOnce(undefined)
      .mockRejectedValueOnce(new Error("Could not save source retention"))
      .mockResolvedValueOnce(undefined);
    renderDetail();
    const sourceCopy = await screen.findByRole("checkbox", {
      name: "knowledgeBase.detail.preserveSource",
    });
    expect(sourceCopy).toBeEnabled();
    expect(sourceCopy).not.toBeChecked();
    fireEvent.click(sourceCopy);
    expect(update).toHaveBeenNthCalledWith(1, "test-kb", {
      preserve_source_file: true,
    });
    await waitFor(() => expect(sourceCopy).toBeEnabled());
    expect(sourceCopy).toBeChecked();

    fireEvent.click(sourceCopy);
    expect(update).toHaveBeenNthCalledWith(2, "test-kb", {
      preserve_source_file: false,
    });
    await screen.findByText("tenantResources.knowledgeBase.updateFailed");
    expect(sourceCopy).toBeChecked();
    fireEvent.click(sourceCopy);
    expect(update).toHaveBeenNthCalledWith(3, "test-kb", {
      preserve_source_file: false,
    });
    await waitFor(() => expect(sourceCopy).toBeEnabled());
    expect(sourceCopy).not.toBeChecked();
  });

  it("clears assigned groups when private access is selected", async () => {
    const update = vi.mocked(knowledgeBaseService.updateKnowledgeBase);
    update.mockClear().mockResolvedValueOnce(undefined);
    renderDetail();
    await screen.findByDisplayValue("Existing summary");
    fireEvent.mouseDown(
      screen.getByRole("combobox", {
        name: "knowledgeBase.create.field.permission",
      })
    );
    fireEvent.click(
      await screen.findByText("knowledgeBase.ingroup.permission.PRIVATE")
    );
    expect(
      screen.queryByRole("combobox", {
        name: "knowledgeBase.create.field.groups",
      })
    ).not.toBeInTheDocument();
    expect(update).toHaveBeenCalledExactlyOnceWith("test-kb", {
      ingroup_permission: "PRIVATE",
      group_ids: [],
    });
    await waitFor(() => {
      expect(
        screen.getByRole("combobox", {
          name: "knowledgeBase.create.field.permission",
        })
      ).toBeEnabled();
      expect(
        screen.queryByRole("combobox", {
          name: "knowledgeBase.create.field.groups",
        })
      ).not.toBeInTheDocument();
    });
  });

  it("restores the last saved group selection and reports a failed automatic save", async () => {
    const update = vi.mocked(knowledgeBaseService.updateKnowledgeBase);
    update
      .mockClear()
      .mockRejectedValueOnce(new Error("Access update rejected"));
    renderDetail();
    await screen.findByDisplayValue("Existing summary");

    const groups = screen.getByRole("combobox", {
      name: "knowledgeBase.create.field.groups",
    });
    const selection = within(groups.closest(".ant-select") as HTMLElement);
    fireEvent.mouseDown(groups);
    fireEvent.click(
      await screen.findByText("Default Group", {
        selector: ".ant-select-item-option-content",
      })
    );
    expect(groups).toBeEnabled();
    expect(selection.queryByText("Default Group")).not.toBeInTheDocument();
    expect(update).not.toHaveBeenCalled();
    fireEvent.keyDown(groups, { key: "Escape", keyCode: 27, which: 27 });
    await waitFor(() => expect(update).toHaveBeenCalledOnce());
    expect(groups).toHaveAttribute("aria-expanded", "false");

    expect(
      await screen.findByText("tenantResources.knowledgeBase.updateFailed")
    ).toBeInTheDocument();
    expect(groups).toBeEnabled();
    expect(selection.getByText("Default Group")).toBeVisible();
  });
  it("saves a generated summary automatically and refreshes the catalog", async () => {
    const refreshCatalog = vi.fn();
    vi.mocked(knowledgeBaseService.getSummary).mockResolvedValueOnce(
      "<p>Stored summary</p>\n\n<p>Second paragraph</p>"
    );
    vi.mocked(knowledgeBaseService.summaryIndex).mockResolvedValueOnce(
      "<p>Generated summary</p>"
    );
    vi.mocked(knowledgeBaseService.changeSummary).mockResolvedValueOnce(
      undefined
    );
    renderDetail("EDIT", undefined, refreshCatalog);

    const editor = await screen.findByRole("textbox", {
      name: "document.summary.title",
    });
    expect(editor).toHaveValue("Stored summary\n\nSecond paragraph");
    expect(screen.queryByRole("button", { name: "common.save" })).toBeNull();
    expect(screen.getByText("document.summary.retrievalHint")).toBeVisible();

    const generate = screen.getByRole("button", {
      name: "document.button.autoSummary",
    });
    await waitFor(() => expect(generate).toBeEnabled());
    fireEvent.click(generate);
    expect(await screen.findByDisplayValue("Generated summary")).toBeVisible();
    expect(knowledgeBaseService.changeSummary).toHaveBeenCalledWith(
      "test-kb",
      "Generated summary"
    );
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "common.save" })).toBeNull()
    );
    expect(refreshCatalog).toHaveBeenCalledOnce();
  });

  it("warns before leaving with an unsaved summary", async () => {
    renderDetail();
    const editor = await screen.findByRole("textbox", {
      name: "document.summary.title",
    });
    expect(window.dispatchEvent(new Event("beforeunload", { cancelable: true })))
      .toBe(true);
    fireEvent.change(editor, { target: { value: "Unsaved draft" } });
    expect(window.dispatchEvent(new Event("beforeunload", { cancelable: true })))
      .toBe(false);
  });

  it("keeps a generated draft available for manual retry if autosave fails", async () => {
    const refreshCatalog = vi.fn();
    vi.mocked(knowledgeBaseService.summaryIndex).mockResolvedValueOnce(
      "New draft"
    );
    vi.mocked(knowledgeBaseService.changeSummary).mockRejectedValueOnce(
      new Error("Save failed")
    );
    vi.mocked(knowledgeBaseService.changeSummary).mockResolvedValueOnce(
      undefined
    );
    renderDetail("EDIT", undefined, refreshCatalog);
    await screen.findByDisplayValue("Existing summary");
    const generate = screen.getByRole("button", {
      name: "document.button.autoSummary",
    });
    await waitFor(() => expect(generate).toBeEnabled());
    fireEvent.click(generate);

    expect(await screen.findByDisplayValue("New draft")).toBeVisible();
    expect(screen.queryByRole("button", { name: "common.save" })).toBeNull();
    const retry = screen.getByRole("button", {
      name: "repository.common.retry",
    });
    expect(retry).toBeEnabled();
    expect(refreshCatalog).not.toHaveBeenCalled();
    fireEvent.click(retry);
    await waitFor(() => expect(refreshCatalog).toHaveBeenCalledOnce());
  });

  it("saves manual edits on blur without a Save button", async () => {
    const changeSummary = vi.mocked(knowledgeBaseService.changeSummary);
    changeSummary.mockClear().mockResolvedValueOnce(undefined);
    const refreshCatalog = vi.fn();
    renderDetail("EDIT", undefined, refreshCatalog);
    const editor = await screen.findByDisplayValue("Existing summary");

    fireEvent.change(editor, { target: { value: "Edited summary" } });
    expect(changeSummary).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "common.save" })).toBeNull();
    fireEvent.blur(editor);
    await waitFor(() => expect(refreshCatalog).toHaveBeenCalledOnce());
    expect(changeSummary).toHaveBeenCalledExactlyOnceWith(
      "test-kb",
      "Edited summary"
    );
    fireEvent.blur(editor);
    expect(changeSummary).toHaveBeenCalledTimes(1);
  });

  it("restores the draft when summary generation returns an error as a paragraph", async () => {
    vi.mocked(knowledgeBaseService.changeSummary).mockClear();
    vi.mocked(knowledgeBaseService.summaryIndex).mockResolvedValueOnce(
      "<p>Failed to generate summary: Runtime service is unavailable</p>"
    );
    renderDetail();
    const editor = await screen.findByDisplayValue("Existing summary");
    fireEvent.change(editor, { target: { value: "Unsaved draft" } });
    const generate = screen.getByRole("button", {
      name: "document.button.autoSummary",
    });
    await waitFor(() => expect(generate).toBeEnabled());
    fireEvent.blur(editor, { relatedTarget: generate });
    fireEvent.click(generate);
    expect(await screen.findByDisplayValue("Unsaved draft")).toBeVisible();
    expect(await screen.findByText("document.summary.error")).toBeVisible();
    expect(knowledgeBaseService.changeSummary).not.toHaveBeenCalled();
  });

  it("filters names and opens the selected document's chunks while keeping the summary", async () => {
    renderDetail();
    expect(await screen.findByDisplayValue("Existing summary")).toBeVisible();
    expect(screen.getByText("knowledgeBase.detail.access")).toBeVisible();
    expect(
      screen.getByRole("checkbox", { name: "knowledgeBase.detail.preserveSource" })
    ).not.toBeChecked();
    const search = screen.getByRole("textbox", {
      name: "knowledgeBase.detail.documentSearch",
    });
    fireEvent.change(search, { target: { value: "missing" } });
    expect(
      screen.getByText("knowledgeBase.detail.noMatchingDocuments")
    ).toBeVisible();
    fireEvent.change(search, { target: { value: " BETA " } });
    expect(screen.getByText("Beta.pdf")).toBeVisible();
    expect(screen.queryByText("Alpha.pdf")).not.toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("button", { name: "knowledgeBase.detail.viewChunks" })
    );
    expect(screen.getByText("document-b")).toBeVisible();
    expect(screen.getByDisplayValue("Existing summary")).toBeVisible();
  });

  it("uploads from the header and opens format help separately", async () => {
    const onUpload = vi
      .fn<(files: File[]) => Promise<void>>()
      .mockResolvedValue(undefined);
    const { container } = renderDetail("EDIT", onUpload);
    const button = screen.getByRole("button", {
      name: "knowledgeBase.detail.upload",
    });
    await waitFor(() => expect(button).toBeEnabled());
    const input =
      container.querySelector<HTMLInputElement>('input[type="file"]')!;
    const click = vi.spyOn(input, "click");
    const formats = screen.getByRole("button", {
      name: "knowledgeBase.upload.formats.title",
    });
    fireEvent.click(formats);
    expect(formats).toHaveAttribute("aria-expanded", "true");
    expect(await screen.findByText(".ppt .pptx")).toBeInTheDocument();
    expect(screen.getByText(".xlsx .xls")).toBeInTheDocument();
    expect(input.accept.split(",")).toContain(".xls");
    expect(
      screen.getByText("knowledgeBase.upload.formats.scannedPdf")
    ).toBeInTheDocument();
    expect(input.accept.split(",")).toContain(".ppt");
    expect(click).not.toHaveBeenCalled();
    fireEvent.keyDown(formats, { key: "Escape" });
    expect(formats).toHaveAttribute("aria-expanded", "false");

    fireEvent.click(button);
    expect(click).toHaveBeenCalledOnce();

    const slides = new File(["slides"], "slides.PPT");
    fireEvent.change(input, { target: { files: [slides] } });
    await waitFor(() => expect(onUpload).toHaveBeenCalledWith([slides]));
  });

  it("highlights the document list only during a file drag and uploads valid dropped files", async () => {
    const onUpload = vi
      .fn<(files: File[]) => Promise<void>>()
      .mockResolvedValue(undefined);
    renderDetail("EDIT", onUpload);
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "knowledgeBase.detail.upload" })
      ).toBeEnabled()
    );
    const table = screen.getByRole("table");
    const heading = screen.getByRole("columnheader", {
      name: "document.table.header.name",
    });
    const dropHint = "knowledgeBase.upload.dropToUpload";
    expect(
      screen.queryByText("knowledgeBase.upload.dragHint")
    ).not.toBeInTheDocument();
    expect(screen.queryByText(dropHint)).not.toBeInTheDocument();

    fireEvent.dragOver(table, { dataTransfer: { types: ["text/plain"] } });
    expect(screen.queryByText(dropHint)).not.toBeInTheDocument();

    const document = new File(["notes"], "notes.txt", { type: "text/plain" });
    const unsupported = new File(["binary"], "unsupported.exe", {
      type: "application/octet-stream",
    });
    const dataTransfer = { types: ["Files"], files: [document, unsupported] };
    fireEvent.dragEnter(table, { dataTransfer });
    expect(screen.getByText(dropHint)).toBeVisible();

    const leaveForChild = new MouseEvent("dragleave", {
      bubbles: true,
      relatedTarget: heading,
    });
    fireEvent(table, leaveForChild);
    expect(screen.getByText(dropHint)).toBeVisible();

    fireEvent.dragLeave(table);
    expect(screen.queryByText(dropHint)).not.toBeInTheDocument();
    expect(onUpload).not.toHaveBeenCalled();

    fireEvent.dragOver(heading, { dataTransfer });
    expect(screen.getByText(dropHint)).toBeVisible();
    fireEvent.drop(heading, { dataTransfer });
    expect(screen.queryByText(dropHint)).not.toBeInTheDocument();
    await waitFor(() =>
      expect(onUpload).toHaveBeenCalledExactlyOnceWith([document])
    );
  });

  it("keeps the summary readable without exposing upload, delete or edit for read-only access", async () => {
    const onUpload = vi.fn<(files: File[]) => Promise<void>>();
    renderDetail("READ_ONLY", onUpload);
    expect(await screen.findByText("Existing summary")).toBeVisible();
    const sourceCopy = screen.getByRole("checkbox", {
      name: "knowledgeBase.detail.preserveSource",
    });
    expect(sourceCopy).toBeDisabled();
    expect(sourceCopy).not.toBeChecked();
    expect(
      screen.queryByRole("button", {
        name: "tenantResources.knowledgeBase.edit",
      })
    ).toBeNull();
    fireEvent.click(
      screen.getByRole("button", { name: "knowledgeBase.action.viewTags" })
    );
    expect(await screen.findByTestId("tag-assignment")).toHaveTextContent("false");
    expect(
      screen.queryByRole("combobox", {
        name: "knowledgeBase.create.field.permission",
      })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("combobox", {
        name: "knowledgeBase.create.field.groups",
      })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "knowledgeBase.detail.upload" })
    ).not.toBeInTheDocument();
    const table = screen.getByRole("table");
    const dataTransfer = {
      types: ["Files"],
      files: [new File(["notes"], "notes.txt")],
    };
    fireEvent.dragOver(table, { dataTransfer });
    fireEvent.drop(table, { dataTransfer });
    expect(
      screen.queryByText("knowledgeBase.upload.dropToUpload")
    ).not.toBeInTheDocument();
    expect(onUpload).not.toHaveBeenCalled();
    expect(
      screen.queryByRole("button", { name: "knowledgeBase.detail.delete" })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("textbox", { name: "document.summary.title" })
    ).not.toBeInTheDocument();
  });
});
