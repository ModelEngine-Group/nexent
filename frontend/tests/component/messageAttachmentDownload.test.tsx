// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { AssistantMessageAttachments } from "@/app/newchat/ui/attachment";
import { TooltipProvider } from "@/components/ui/tooltip";
import { useGlobalConfigStore } from "@/stores/global";
import type { CompleteAttachment } from "@assistant-ui/react";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

const previewDrawerMock = vi.hoisted(() => ({ open: vi.fn() }));
vi.mock("@/components/common/filePreviewDrawer", () => ({
  FilePreviewDrawer: (props: { open: boolean; fileName: string }) => {
    previewDrawerMock.open(props);
    return props.open ? (
      <div data-testid="file-preview-drawer">{props.fileName}</div>
    ) : null;
  },
}));

const storageServiceMock = vi.hoisted(() => ({
  downloadFile: vi.fn(),
  getPreviewUrl: vi.fn(() => "/api/storage/preview"),
}));
vi.mock("@/services/storageService", () => ({
  storageService: storageServiceMock,
  getLocalFilePreviewUrl: vi.fn(),
  extractObjectNameFromUrl: vi.fn(),
  fetchImageBlob: vi.fn(),
  isLocalStorageObjectUrl: vi.fn(() => false),
}));

vi.mock("@/lib/logger", () => ({
  default: { error: vi.fn(), warn: vi.fn(), log: vi.fn() },
}));

const attachment = (overrides: Record<string, unknown> = {}) =>
  ({
    id: "a1",
    status: { type: "complete" },
    type: "file",
    name: "report.docx",
    contentType:
      "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    object_name: "runs/a1/report.docx",
    size: 2048,
    ...overrides,
  }) as unknown as CompleteAttachment;

const renderAttachment = (value: CompleteAttachment) =>
  render(
    <TooltipProvider>
      <AssistantMessageAttachments attachments={[value]} />
    </TooltipProvider>
  );

const card = (name: string) => screen.getByRole("button", { name });

beforeEach(() => {
  useGlobalConfigStore.setState({ config: {} });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  useGlobalConfigStore.setState({ config: {} });
});

const enableSwitch = () =>
  useGlobalConfigStore.setState({
    config: { DISABLE_FILE_PREVIEW: "true" },
  });

test("a document card opens the preview when the switch is off", () => {
  renderAttachment(attachment());

  fireEvent.click(card("chat.attachments.preview"));

  expect(previewDrawerMock.open).toHaveBeenCalledWith(
    expect.objectContaining({ open: true, fileName: "report.docx" })
  );
  expect(screen.getByTestId("file-preview-drawer")).toBeTruthy();
  expect(storageServiceMock.downloadFile).not.toHaveBeenCalled();
});

test("a document card downloads instead of previewing when the switch is on", () => {
  enableSwitch();
  renderAttachment(attachment());

  fireEvent.click(card("filePreview.download"));

  expect(storageServiceMock.downloadFile).toHaveBeenCalledWith(
    "runs/a1/report.docx",
    "report.docx"
  );
  expect(previewDrawerMock.open).not.toHaveBeenCalled();
  expect(screen.queryByTestId("file-preview-drawer")).toBeNull();
});

test("an image card keeps its preview when the switch is on", () => {
  enableSwitch();
  renderAttachment(attachment({ name: "chart.png", contentType: "image/png" }));

  fireEvent.click(card("chat.attachments.preview"));

  expect(previewDrawerMock.open).toHaveBeenCalledWith(
    expect.objectContaining({ open: true, fileName: "chart.png" })
  );
  expect(storageServiceMock.downloadFile).not.toHaveBeenCalled();
});

test("a document card without any stored copy does nothing when the switch is on", () => {
  enableSwitch();
  renderAttachment(
    attachment({
      object_name: undefined,
      content: [],
    })
  );

  // No source means no action: the card is not presented as clickable.
  expect(
    screen.queryByRole("button", { name: "filePreview.download" })
  ).toBeNull();
  expect(screen.queryByTestId("file-preview-drawer")).toBeNull();
  expect(storageServiceMock.downloadFile).not.toHaveBeenCalled();
});

test("a document card with only a download address uses it when the switch is on", () => {
  enableSwitch();
  const clickSpy = vi
    .spyOn(HTMLAnchorElement.prototype, "click")
    .mockImplementation(() => {});
  renderAttachment(
    attachment({ object_name: undefined, download_url: "/api/dl/a1" })
  );

  fireEvent.click(card("filePreview.download"));

  expect(clickSpy).toHaveBeenCalledTimes(1);
  expect(
    screen.getByRole("button", { name: "filePreview.download" })
  ).toBeTruthy();
  clickSpy.mockRestore();
});
