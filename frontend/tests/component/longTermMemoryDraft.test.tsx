// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { App } from "antd";
import { expect, it, vi } from "vitest";
import { LongTermMemoryPanel } from "@/app/memory/LongTermMemoryPanel";
import * as memory from "@/services/memoryService";

vi.mock("react-i18next", () => {
  const t = (key: string) => key;
  return { useTranslation: () => ({ t, i18n: { resolvedLanguage: "en" } }) };
});
vi.mock("@/components/common/markdownRenderer", () => ({
  MarkdownRenderer: ({ content }: { content: string }) => <div>{content}</div>,
}));
vi.mock("@/components/permission/Can", () => ({ Can: () => null }));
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
