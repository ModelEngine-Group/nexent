// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { App } from "antd";
import type { ReactNode } from "react";
import { expect, it, vi } from "vitest";
import { LongTermMemoryPanel } from "@/app/memory/LongTermMemoryPanel";
import * as memory from "@/services/memoryService";
import { ApiError } from "@/services/api";

vi.mock("react-i18next", () => {
  const t = (key: string) => key;
  return { useTranslation: () => ({ t, i18n: { resolvedLanguage: "en" } }) };
});
vi.mock("@/components/common/markdownRenderer", () => ({
  MarkdownRenderer: ({ content }: { content: string }) => <div>{content}</div>,
}));
vi.mock("@/components/permission/Can", () => ({ Can: ({ children }: { children: ReactNode }) => children }));
vi.mock("@/services/memoryService");

it("autosaves edits, reopens the saved draft and publishes the latest draft explicitly", async () => {
  let draft: memory.LongTermMemoryDraft | null = null;
  let version: memory.LongTermMemoryVersion | null = null;
  vi.mocked(memory.fetchLongTermActive).mockImplementation(async () => ({ empty: !version, version }));
  vi.mocked(memory.fetchLongTermVersions).mockImplementation(async () => ({
    count: version ? 1 : 0, items: version ? [version] : [],
  }));
  vi.mocked(memory.fetchLongTermDraft).mockImplementation(async () => draft);
  vi.mocked(memory.saveLongTermDraft).mockImplementation(async (_scope, content, revision) => {
    expect(revision).toBe(draft?.revision ?? null);
    draft = { content, revision: revision === null ? "r1" : "r2", parent_version_id: null };
    return draft;
  });
  vi.mocked(memory.publishLongTermDraft).mockImplementation(async (_scope, revision, expected) => {
    expect(revision).toBe(draft?.revision);
    expect(expected).toBe(null);
    version = {
      version_id: 1, version_no: 1,
      parent_version_id: null, is_active: true, content: draft?.content, source: "manual",
      author_user_id: "u", editor_user_id: "u", authored_at: "2026-12-21T00:00:00Z",
      dreaming_run_id: null, character_count: draft?.content.length ?? 0, fallback_details: {},
    };
    draft = null;
    return version;
  });

  const editor = () => screen.findByRole("textbox", { name: "memory.longTerm.editorLabel" });
  const first = render(<App><LongTermMemoryPanel scope="user" /></App>);
  await screen.findByText("memory.longTerm.empty");
  fireEvent.click(screen.getByRole("button", { name: "memory.longTerm.edit" }));
  fireEvent.change(await editor(), { target: { value: "My draft" } });
  await screen.findByText("memory.longTerm.draftSaved");
  expect(memory.publishLongTermDraft).not.toHaveBeenCalled();
  expect(version).toBeNull();
  first.unmount();

  render(<App><LongTermMemoryPanel scope="user" /></App>);
  expect(await editor()).toHaveValue("My draft");
  fireEvent.change(await editor(), { target: { value: "My updated draft" } });
  const publish = screen.getByRole("button", { name: "memory.longTerm.publish" });
  expect(publish).toBeDisabled();
  await waitFor(() => expect(publish).toBeEnabled());
  fireEvent.click(publish);
  expect(await screen.findByText("My updated draft", { selector: "div" })).toBeVisible();
  expect(memory.publishLongTermDraft).toHaveBeenCalledExactlyOnceWith("user", "r2", null);
  expect(draft).toBeNull();
});

it.each(["saveMyEdits", "useLatestDraft", "temporaryLock"] as const)(
  "recovers from a tenant draft 409 with %s",
  async (action) => {
    const loaded = { content: "Shared draft", revision: "r1", parent_version_id: null };
    const latest = { content: "Another admin’s edits", revision: "r2", parent_version_id: null };
    const remote = action === "temporaryLock" ? loaded : latest;
    vi.mocked(memory.fetchLongTermActive).mockResolvedValue({ empty: true, version: null });
    vi.mocked(memory.fetchLongTermVersions).mockResolvedValue({ count: 0, items: [] });
    vi.mocked(memory.fetchLongTermDraft).mockReset().mockResolvedValueOnce(loaded).mockResolvedValue(remote);
    const save = vi.mocked(memory.saveLongTermDraft).mockReset()
      .mockRejectedValueOnce(new ApiError(409, action === "temporaryLock" ? "scope is busy" : "draft changed"))
      .mockImplementation(async (_scope, content) => ({ ...remote, revision: "r3", content }));

    render(<App><LongTermMemoryPanel scope="tenant" /></App>);
    const editor = await screen.findByRole("textbox", { name: "memory.longTerm.editorLabel" });
    fireEvent.change(editor, { target: { value: "My unsaved edits" } });
    const review = await screen.findByRole("button", { name: "memory.longTerm.reviewDraftConflict" });
    expect(save).toHaveBeenNthCalledWith(1, "tenant", "My unsaved edits", "r1", null);
    fireEvent.click(review);
    if (action === "temporaryLock") {
      await waitFor(() => expect(save).toHaveBeenNthCalledWith(2, "tenant", "My unsaved edits", "r1", null));
      return;
    }

    let dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("textbox", { name: "memory.longTerm.latestDraft" })).toHaveValue(latest.content);
    fireEvent.click(within(dialog).getByRole("button", { name: "common.cancel" }));
    expect(editor).toHaveValue("My unsaved edits");
    expect(save).toHaveBeenCalledTimes(1);

    fireEvent.click(review);
    dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: `memory.longTerm.${action}` }));
    if (action === "saveMyEdits") {
      await waitFor(() => expect(save).toHaveBeenNthCalledWith(2, "tenant", "My unsaved edits", "r2", null));
    } else {
      expect(editor).toHaveValue(latest.content);
      expect(save).toHaveBeenCalledTimes(1);
    }
  }
);
