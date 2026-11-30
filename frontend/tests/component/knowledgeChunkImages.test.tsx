// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, render, screen } from "@testing-library/react";
import { App } from "antd";
import { expect, it, vi } from "vitest";
import DocumentChunk from "@/app/knowledges/components/document/DocumentChunk";
import { API_ENDPOINTS } from "@/services/api";
import knowledgeBaseService from "@/services/knowledgeBaseService";
import type { Document } from "@/types/knowledgeBase";

const translate = (key: string) => key;
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: translate }) }));
vi.mock("@/services/knowledgeBaseService", () => ({
  default: { previewChunksPaginated: vi.fn(), hybridSearch: vi.fn() },
}));

it("renders authenticated images in preview and groups image search hits under the source document", async () => {
  const path = "docs/report.docx";
  const document: Document = {
    id: path,
    file_id: "a".repeat(32),
    kb_id: "kb",
    name: "report.docx",
    type: "docx",
    size: 1,
    create_time: "2026-11-26T00:00:00Z",
    chunk_num: 2,
    token_num: 0,
    status: "COMPLETED",
    latest_task_id: "",
  };
  vi.mocked(knowledgeBaseService.previewChunksPaginated).mockResolvedValue({
    chunks: [
      { id: "preview", image_url: "/api/file/knowledge/content?ticket=nxki1.preview" },
      { id: "unsafe", content: "Text stays visible", image_url: "https://example.test/image.png" },
    ],
    total: 2,
    page: 1,
    pageSize: 10,
  });
  vi.mocked(knowledgeBaseService.hybridSearch).mockResolvedValue({
    results: [{
      id: "search",
      path_or_url: path,
      score: 0.9,
      metadata: { image_url: "/api/file/knowledge/content?ticket=nxki1.search" },
    }],
  });

  render(
    <App>
      <DocumentChunk
        knowledgeBaseName="KB"
        knowledgeBaseId="kb"
        documents={[document]}
        getFileIcon={() => ""}
        permission="READ_ONLY"
      />
    </App>
  );
  const imageName = "document.chunk.image";
  expect(await screen.findByRole("img", { name: imageName })).toHaveAttribute(
    "src", `${API_ENDPOINTS.storage.knowledgeContent}?ticket=nxki1.preview`
  );
  expect(screen.getByText("Text stays visible")).toBeVisible();

  const search = screen.getByPlaceholderText("document.chunk.search.placeholder");
  fireEvent.change(search, { target: { value: "illustration" } });
  fireEvent.keyDown(search, { key: "Enter", code: "Enter", keyCode: 13 });
  expect(await screen.findByRole("img", { name: imageName })).toHaveAttribute(
    "src", `${API_ENDPOINTS.storage.knowledgeContent}?ticket=nxki1.search`
  );
  expect(screen.queryByText("Text stays visible")).toBeNull();
});
