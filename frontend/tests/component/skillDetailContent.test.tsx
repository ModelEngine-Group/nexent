// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Skill } from "@/types/agentConfig";
import SkillDetailModal from "@/components/skill/SkillDetailModal";

const api = vi.hoisted(() => ({
  fetchSkillById: vi.fn(),
  fetchSkillFiles: vi.fn(),
  fetchSkillFileContent: vi.fn(),
}));

vi.mock("@/services/agentConfigService", () => ({
  ...api,
  SkillFilesAccessDeniedError: class extends Error {},
}));
vi.mock("react-i18next", () => {
  const t = (key: string) => key;
  return { useTranslation: () => ({ t }) };
});
vi.mock("@/lib/logger", () => ({ default: { error: vi.fn() } }));
vi.mock("@/components/common/markdownRenderer", () => ({
  MarkdownRenderer: ({ content }: { content: string }) => <pre>{content}</pre>,
}));
vi.mock("@/components/skill/SkillCodePreview", () => ({
  SkillCodePreview: ({ code }: { code: string }) => <pre>{code}</pre>,
}));

const summary: Skill = {
  skill_id: 7,
  name: "metadata-only",
  description: "List metadata",
  source: "custom",
};

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

beforeEach(() => {
  Object.values(api).forEach((mock) => mock.mockReset());
  api.fetchSkillById.mockResolvedValue({
    success: true,
    data: { ...summary, content: "full detail body" },
  });
  api.fetchSkillFiles.mockResolvedValue([{ name: "SKILL.md", type: "file" }]);
  api.fetchSkillFileContent.mockResolvedValue({
    status: "readable",
    content: "canonical file body",
    encoding: "utf-8",
  });
});

describe("Skill detail without list content", () => {
  it("reads the latest release as a single package without mixing in disk files", async () => {
    api.fetchSkillById.mockResolvedValue({
      success: true,
      data: {
        ...summary,
        content: "published body",
        latest_release: { id: 11, files: [] },
      },
    });
    render(<SkillDetailModal skill={summary} open onClose={vi.fn()} />);
    expect(await screen.findByText("published body")).toBeTruthy();
    expect(api.fetchSkillFiles).not.toHaveBeenCalled();
    expect(api.fetchSkillFileContent).not.toHaveBeenCalled();
  });

  it("loads full files on demand when the list supplies metadata only", async () => {
    render(<SkillDetailModal skill={summary} open onClose={vi.fn()} />);
    expect(await screen.findByText("canonical file body")).toBeInTheDocument();
    expect(api.fetchSkillById).toHaveBeenCalledWith(7, undefined, true);
    expect(api.fetchSkillFileContent).toHaveBeenCalledWith(
      "metadata-only",
      "SKILL.md"
    );
  });

  it("keeps the fetched detail body if file enumeration fails", async () => {
    api.fetchSkillFiles.mockRejectedValue(new Error("file tree unavailable"));
    render(<SkillDetailModal skill={summary} open onClose={vi.fn()} />);
    expect(await screen.findByText("full detail body")).toBeInTheDocument();
    expect(
      await screen.findByText("skillManagement.detail.noFiles")
    ).toBeInTheDocument();
  });

  it("keeps the fetched detail body if the file tree is empty", async () => {
    api.fetchSkillFiles.mockResolvedValue([]);
    render(<SkillDetailModal skill={summary} open onClose={vi.fn()} />);
    expect(await screen.findByText("full detail body")).toBeInTheDocument();
  });

  it("can still load files when the metadata detail request fails", async () => {
    api.fetchSkillById.mockResolvedValue({ success: false, data: null });
    render(<SkillDetailModal skill={summary} open onClose={vi.fn()} />);
    expect(await screen.findByText("canonical file body")).toBeInTheDocument();
  });

  it("shows the existing error feedback when neither detail nor files load", async () => {
    api.fetchSkillById.mockResolvedValue({ success: false, data: null });
    api.fetchSkillFiles.mockRejectedValue(new Error("unavailable"));
    render(<SkillDetailModal skill={summary} open onClose={vi.fn()} />);
    expect(
      await screen.findByText("skillManagement.detail.noFiles")
    ).toBeInTheDocument();
    expect(screen.queryByText("canonical file body")).not.toBeInTheDocument();
    expect(screen.queryByText("full detail body")).not.toBeInTheDocument();
  });

  it("does not replace a different skill with a late detail response", async () => {
    const oldDetail = deferred<{
      success: boolean;
      data: Skill & { content: string };
    }>();
    api.fetchSkillById.mockReturnValueOnce(oldDetail.promise);
    api.fetchSkillFiles.mockRejectedValue(new Error("unavailable"));
    const { rerender } = render(
      <SkillDetailModal skill={summary} open onClose={vi.fn()} />
    );
    await waitFor(() => expect(api.fetchSkillById).toHaveBeenCalledTimes(1));
    const next = { ...summary, skill_id: 8, name: "next" };
    api.fetchSkillById.mockResolvedValueOnce({
      success: true,
      data: { ...next, content: "next detail body" },
    });
    rerender(<SkillDetailModal skill={next} open onClose={vi.fn()} />);
    expect(await screen.findByText("next detail body")).toBeInTheDocument();
    await act(async () => {
      oldDetail.resolve({
        success: true,
        data: { ...summary, content: "stale body" },
      });
    });
    expect(screen.queryByText("stale body")).not.toBeInTheDocument();
    expect(screen.getByText("next detail body")).toBeInTheDocument();
  });

  it("lists scripts before file content arrives and loads only the selected script", async () => {
    const guide = deferred<{ status: "readable"; content: string }>();
    const firstScript = deferred<{ status: "readable"; content: string }>();
    api.fetchSkillFiles.mockResolvedValue([
      { name: "SKILL.md", type: "file" },
      {
        name: "scripts",
        type: "directory",
        children: [
          { name: "report.py", type: "file" },
          { name: "summarize.py", type: "file" },
        ],
      },
      { name: "archive.zip", type: "file", preview_status: "unsupported" },
    ]);
    api.fetchSkillFileContent
      .mockReturnValueOnce(guide.promise)
      .mockReturnValueOnce(firstScript.promise)
      .mockResolvedValueOnce({ status: "readable", content: "summary script" });

    render(<SkillDetailModal skill={summary} open onClose={vi.fn()} />);
    const report = await screen.findByRole("button", { name: "report.py" });
    expect(api.fetchSkillFileContent.mock.calls).toEqual([
      ["metadata-only", "SKILL.md"],
    ]);

    fireEvent.click(screen.getByRole("button", { name: "archive.zip" }));
    expect(
      screen.getByText("skillManagement.detail.filePreviewUnsupported")
    ).toBeInTheDocument();
    expect(api.fetchSkillFileContent).toHaveBeenCalledTimes(1);

    fireEvent.click(report);
    expect(screen.getByRole("status")).toHaveTextContent("common.loading");
    expect(api.fetchSkillFileContent).toHaveBeenLastCalledWith(
      "metadata-only",
      "scripts/report.py"
    );
    const summarize = screen.getByRole("button", { name: "summarize.py" });
    fireEvent.keyDown(summarize, { key: "Enter" });
    expect(await screen.findByText("summary script")).toBeInTheDocument();
    fireEvent.click(report);
    expect(api.fetchSkillFileContent).toHaveBeenCalledTimes(3);
    fireEvent.click(summarize);

    await act(async () => {
      firstScript.resolve({ status: "readable", content: "report script" });
      guide.resolve({ status: "readable", content: "canonical file body" });
    });
    expect(screen.queryByText("report script")).not.toBeInTheDocument();
    expect(screen.getByText("summary script")).toBeInTheDocument();
    fireEvent.click(report);
    expect(screen.getByText("report script")).toBeInTheDocument();
    expect(api.fetchSkillFileContent).toHaveBeenCalledTimes(3);
  });

  it("waits for a selection when the file list has no SKILL.md", async () => {
    api.fetchSkillFiles.mockResolvedValue([
      { name: "report.py", type: "file" },
    ]);
    render(<SkillDetailModal skill={summary} open onClose={vi.fn()} />);
    const report = await screen.findByRole("button", { name: "report.py" });
    expect(api.fetchSkillFileContent).not.toHaveBeenCalled();
    expect(screen.getByText("full detail body")).toBeInTheDocument();
    fireEvent.click(report);
    expect(await screen.findByText("canonical file body")).toBeInTheDocument();
  });

  it("allows a failed file read to be retried without affecting the list", async () => {
    api.fetchSkillFiles.mockResolvedValue([
      { name: "report.py", type: "file" },
    ]);
    api.fetchSkillFileContent.mockRejectedValueOnce(new Error("unavailable"));
    render(<SkillDetailModal skill={summary} open onClose={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "report.py" }));
    expect(
      await screen.findByText("skillManagement.detail.fileReadFailed")
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "common.retry" }));
    expect(await screen.findByText("canonical file body")).toBeInTheDocument();
    expect(api.fetchSkillFileContent.mock.calls).toEqual([
      ["metadata-only", "report.py"],
      ["metadata-only", "report.py"],
    ]);
  });

  it("opens a fresh preview session when the same Skill is reopened", async () => {
    const oldFile = deferred<{ status: "readable"; content: string }>();
    api.fetchSkillFiles.mockResolvedValue([
      { name: "report.py", type: "file" },
    ]);
    api.fetchSkillFileContent
      .mockReturnValueOnce(oldFile.promise)
      .mockResolvedValueOnce({ status: "readable", content: "fresh report" });
    const onClose = vi.fn();
    const { rerender } = render(
      <SkillDetailModal skill={summary} open onClose={onClose} />
    );
    fireEvent.click(await screen.findByRole("button", { name: "report.py" }));
    rerender(
      <SkillDetailModal skill={summary} open={false} onClose={onClose} />
    );
    rerender(<SkillDetailModal skill={summary} open onClose={onClose} />);
    fireEvent.click(await screen.findByRole("button", { name: "report.py" }));
    expect(await screen.findByText("fresh report")).toBeInTheDocument();

    await act(async () => {
      oldFile.resolve({ status: "readable", content: "stale report" });
    });
    expect(screen.queryByText("stale report")).not.toBeInTheDocument();
    expect(screen.getByText("fresh report")).toBeInTheDocument();
    expect(api.fetchSkillFileContent).toHaveBeenCalledTimes(2);
  });
});
