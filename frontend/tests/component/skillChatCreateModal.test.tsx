// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { App } from "antd";
import { beforeEach, expect, test, vi } from "vitest";
import SkillChatCreateModal from "@/components/skill/SkillChatCreateModal";
import type {
  SkillCreationEvent,
  SkillChatPayload,
} from "@/lib/skillChatDraft";

const chat = vi.hoisted(() => ({
  snapshot: {} as Record<string, unknown>,
  events: [] as SkillCreationEvent[],
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: "zh" } }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({ user: { id: "u", tenantId: "t" } }),
}));
vi.mock("@/lib/logger", () => ({ default: { error: vi.fn(), warn: vi.fn() } }));
vi.mock("@/app/newchat/assistant-ui/nl2skill-chat-panel", () => ({
  Nl2SkillChatPanel: ({
    onStreamEvent,
    getDraftSnapshot,
    onNewSession,
    onSkillFileSelect,
  }: {
    onStreamEvent: (event: SkillCreationEvent) => void;
    getDraftSnapshot: () => Record<string, unknown>;
    onNewSession: () => void;
    onSkillFileSelect: (path: string) => void;
  }) => (
    <div>
      <button onClick={onNewSession}>New conversation</button>
      <button onClick={() => chat.events.forEach(onStreamEvent)}>
        Stream events
      </button>
      <button
        onClick={() => {
          onStreamEvent({ type: "agent_new_run" });
          onStreamEvent({
            type: "skill_metadata",
            name: "generated-skill",
            description: "Generated instructions",
            tags: ["summary"],
          });
          onStreamEvent({ type: "skill_body", content: "# Body" });
          onStreamEvent({ type: "done" });
        }}
      >
        Generate skill
      </button>
      <button
        onClick={() => {
          chat.snapshot = getDraftSnapshot();
        }}
      >
        Read snapshot
      </button>
      <button onClick={() => onStreamEvent({ type: "agent_new_run" })}>
        Start generation
      </button>
      <button
        onClick={() => {
          onStreamEvent({ type: "skill_body", content: "broken" });
          onStreamEvent({ type: "error" });
        }}
      >
        Fail generation
      </button>
      <button onClick={() => onSkillFileSelect("references/guide.txt")}>
        Open reference
      </button>
    </div>
  ),
}));
vi.mock("@/components/skill/SkillChatEditor", () => ({
  default: ({
    payload,
    running,
    selectedPath,
    onDraftChange,
    onSaved,
    onBusyChange,
    onDraftHeaderChange,
  }: {
    payload: SkillChatPayload | null;
    running: boolean;
    selectedPath: string;
    onDraftChange: (payload: SkillChatPayload) => void;
    onSaved: (payload: SkillChatPayload) => void;
    onBusyChange: (value: boolean) => void;
    onDraftHeaderChange: (header: {
      name: string;
      savedAt: string;
      cacheError: boolean;
    }) => void;
  }) => (
    <div>
      <output aria-label="Generated name">{payload?.name ?? "empty"}</output>
      <output aria-label="Generated description">{payload?.description}</output>
      <output aria-label="Generated body">{payload?.content}</output>
      <output aria-label="Generated files">
        {JSON.stringify(payload?.files)}
      </output>
      <output aria-label="Selected file">{selectedPath}</output>
      <output aria-label="Run status">{String(running)}</output>
      <button
        disabled={!payload}
        onClick={() =>
          onDraftChange({
            ...payload!,
            name: payload!.name || "manual-skill",
            description: "Manual description",
            content: "Edited body",
          })
        }
      >
        Edit draft
      </button>
      <button disabled={!payload} onClick={() => onSaved(payload!)}>
        Save skill
      </button>
      <button onClick={() => onBusyChange(true)}>Start saving</button>
      <button
        onClick={() =>
          onDraftHeaderChange({
            name: "Named draft",
            savedAt: "2026-11-23T12:00:00.000Z",
            cacheError: false,
          })
        }
      >
        Show saved draft
      </button>
    </div>
  ),
}));
beforeEach(() => {
  sessionStorage.clear();
  chat.snapshot = {};
  chat.events = [];
});
function show() {
  const props = {
    open: true,
    onClose: vi.fn(),
    onSuccess: vi.fn(),
  };
  const result = render(
    <App>
      <SkillChatCreateModal {...props} />
    </App>
  );
  return { ...result, props };
}
test("shows the draft name and autosave status in the drawer title", () => {
  show();
  const title = screen.getByRole("heading", { name: "skillChat.untitled" });
  const drawerHeader = title.closest(".ant-drawer-header");
  expect(drawerHeader).toContainElement(
    screen.getByText("skillChat.localDraft")
  );

  fireEvent.click(screen.getByRole("button", { name: "Show saved draft" }));
  expect(drawerHeader).toContainElement(
    screen.getByRole("heading", { name: "Named draft" })
  );
  expect(drawerHeader).toContainElement(
    screen.getByText("skillChat.localSavedAt")
  );
});

test("opens an independent dialog and feeds generated content to its editor", async () => {
  const { props } = show();
  await waitFor(() => expect(screen.getByRole("dialog")).toBeVisible());
  expect(document.querySelector(".ant-drawer-right")).not.toBeNull();
  expect(document.querySelector(".ant-modal")).toBeNull();
  expect(screen.getByLabelText("Generated name")).toBeEmptyDOMElement();
  fireEvent.click(screen.getByText("Generate skill"));
  expect(screen.getByLabelText("Generated name")).toHaveTextContent(
    "generated-skill"
  );
  expect(screen.getByLabelText("Generated description")).toHaveTextContent(
    "Generated instructions"
  );
  expect(screen.getByLabelText("Generated body")).toHaveTextContent("# Body");
  fireEvent.click(screen.getByText("Read snapshot"));
  expect(chat.snapshot.tags).toEqual(["summary"]);
  expect(screen.queryByText("skillChat.summary")).not.toBeInTheDocument();
  fireEvent.click(screen.getByText("Open reference"));
  expect(screen.getByLabelText("Selected file")).toHaveTextContent(
    "references/guide.txt"
  );
  expect(props.onClose).not.toHaveBeenCalled();
});
test("applies a targeted script edit to the editor and next turn without losing other files", () => {
  show();
  const path = "scripts/weather.py";
  const guide = { path: "references/guide.md", content: "Guide" };
  const metadata = {
    type: "skill_metadata",
    name: "weather-test",
    description: "Weather",
    tags: [],
  };
  const stream = (...events: SkillCreationEvent[]) => {
    chat.events = [...events, { type: "stream_closed" }];
    fireEvent.click(screen.getByText("Stream events"));
  };
  stream(
    { type: "agent_new_run" },
    metadata,
    { type: "skill_body", content: "Instructions" },
    { type: "file_content", path, content: "return 'sunny'" },
    { type: "file_content", ...guide },
    { type: "done" }
  );
  stream(
    { type: "target_files", paths: [path] },
    { type: "agent_new_run" },
    metadata,
    { type: "file_content", path, content: "return " },
    { type: "file_content", path, content: "'rainy'" },
    { type: "done" }
  );
  const script = { path, content: "return 'rainy'" };
  expect(screen.getByLabelText("Generated body")).toHaveTextContent(
    "Instructions"
  );
  expect(
    JSON.parse(screen.getByLabelText("Generated files").textContent!)
  ).toEqual(expect.arrayContaining([script, guide]));
  fireEvent.click(screen.getByText("Read snapshot"));
  expect(chat.snapshot.files).toEqual(
    expect.arrayContaining([
      { path: "SKILL.md", content: "Instructions" },
      script,
      guide,
    ])
  );

  stream(
    { type: "target_files", paths: [path] },
    { type: "agent_new_run" },
    { type: "file_content", path, content: "broken" },
    { type: "error" }
  );
  expect(screen.getByLabelText("Generated files")).toHaveTextContent("rainy");
  fireEvent.click(screen.getByText("Generate skill"));
  expect(screen.getByLabelText("Generated body")).toHaveTextContent(/^# Body$/);
  expect(screen.getByLabelText("Generated files")).toHaveTextContent("[]");
});

test("passes manual edits back to the next conversation draft snapshot", () => {
  show();
  fireEvent.click(screen.getByText("Generate skill"));
  fireEvent.click(screen.getByText("Edit draft"));
  fireEvent.click(screen.getByText("Read snapshot"));
  expect(chat.snapshot).toMatchObject({
    name: "generated-skill",
    description: "Manual description",
    content: "Edited body",
  });
  expect(chat.snapshot.files).toEqual([
    {
      path: "SKILL.md",
      content: expect.stringContaining("Manual description"),
    },
  ]);
});
test("closes and refreshes Mine after saving without rendering a summary", async () => {
  const { props } = show();
  fireEvent.click(screen.getByText("Generate skill"));
  fireEvent.click(screen.getByText("Save skill"));
  expect(props.onClose).toHaveBeenCalledTimes(1);
  expect(screen.queryByText("skillChat.discardTitle")).not.toBeInTheDocument();
  await waitFor(() => expect(props.onSuccess).toHaveBeenCalledTimes(1));
  expect(screen.queryByText("skillChat.summary")).not.toBeInTheDocument();
});

test("closes after saving even when refreshing the repository fails", async () => {
  const { props } = show();
  props.onSuccess.mockRejectedValueOnce(new Error("Refresh failed"));
  fireEvent.click(screen.getByText("Edit draft"));
  fireEvent.click(screen.getByText("Save skill"));
  expect(props.onClose).toHaveBeenCalledTimes(1);
  await waitFor(() => expect(props.onSuccess).toHaveBeenCalledTimes(1));
  expect(screen.queryByText("skillChat.discardTitle")).not.toBeInTheDocument();
});
test("closing an empty dialog returns directly to the repository", async () => {
  const { props } = show();
  fireEvent.click(screen.getByRole("button", { name: "common.close" }));
  await waitFor(() => expect(props.onClose).toHaveBeenCalledTimes(1));
});
test("starts a fresh chat and draft only after confirming discard", async () => {
  const { props } = show();
  const chat = screen.getByText("Generate skill");
  const editor = screen.getByLabelText("Generated name");
  fireEvent.click(chat);
  fireEvent.click(screen.getByText("New conversation"));
  fireEvent.click(await screen.findByRole("button", { name: "common.cancel" }));
  expect(screen.getByText("Generate skill")).toBe(chat);
  expect(screen.getByLabelText("Generated name")).toBe(editor);
  expect(editor).toHaveTextContent("generated-skill");
  await waitFor(() =>
    expect(screen.queryByText("skillChat.discardTitle")).toBeNull()
  );
  fireEvent.click(screen.getByText("New conversation"));
  fireEvent.click(
    await screen.findByRole("button", { name: "common.confirm" })
  );
  await waitFor(() =>
    expect(screen.getByLabelText("Generated name")).toBeEmptyDOMElement()
  );
  expect(screen.getByText("Generate skill")).not.toBe(chat);
  expect(screen.getByLabelText("Generated name")).not.toBe(editor);
  expect(props.onClose).not.toHaveBeenCalled();
});

test("the top-right close button cancels only the draft prompt", async () => {
  const { props } = show();
  fireEvent.click(screen.getByText("Generate skill"));
  fireEvent.click(screen.getByRole("button", { name: "common.close" }));
  const keep = await screen.findByRole("button", { name: "skillDraft.keep" });
  const dialog = keep.closest<HTMLElement>('[role="dialog"]')!;
  const prompt = within(dialog);
  expect(prompt.queryByRole("button", { name: "common.cancel" })).toBeNull();
  await waitFor(() => expect(keep).toBeVisible());
  expect(
    prompt.getByRole("button", { name: "skillDraft.discard" })
  ).toBeVisible();
  fireEvent.click(prompt.getByRole("button", { name: "common.close" }));
  await waitFor(() => expect(dialog).not.toBeInTheDocument());
  expect(props.onClose).not.toHaveBeenCalled();
  expect(screen.getByLabelText("Generated name")).toHaveTextContent(
    "generated-skill"
  );
});

test("requires explicit confirmation before discarding generated edits", async () => {
  const { props } = show();
  fireEvent.click(screen.getByText("Generate skill"));
  fireEvent.click(screen.getByRole("button", { name: "common.close" }));
  expect(props.onClose).not.toHaveBeenCalled();
  fireEvent.click(
    await screen.findByRole("button", { name: "skillDraft.discard" })
  );
  await waitFor(() => expect(props.onClose).toHaveBeenCalledTimes(1));
});
test("prevents closing while generation or saving is active", () => {
  const { props } = show();
  fireEvent.click(screen.getByText("Start generation"));
  fireEvent.click(screen.getByRole("button", { name: "common.close" }));
  expect(props.onClose).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Fail generation"));
  fireEvent.click(screen.getByText("Start saving"));
  fireEvent.click(screen.getByRole("button", { name: "common.close" }));
  expect(props.onClose).not.toHaveBeenCalled();
});
test("rolls back a failed continuation to the last usable draft", () => {
  show();
  fireEvent.click(screen.getByText("Generate skill"));
  fireEvent.click(screen.getByText("Edit draft"));
  fireEvent.click(screen.getByText("Start generation"));
  fireEvent.click(screen.getByText("Fail generation"));
  fireEvent.click(screen.getByText("Read snapshot"));
  expect(chat.snapshot).toMatchObject({
    description: "Manual description",
    content: "Edited body",
  });
  expect(screen.getByLabelText("Run status")).toHaveTextContent("false");
});

test("accepts manual edits without requiring a generated response", () => {
  show();
  expect(screen.getByRole("button", { name: "Edit draft" })).toBeEnabled();
  fireEvent.click(screen.getByRole("button", { name: "Edit draft" }));
  fireEvent.click(screen.getByRole("button", { name: "Read snapshot" }));
  expect(chat.snapshot).toEqual(
    expect.objectContaining({
      description: "Manual description",
      content: "Edited body",
    })
  );
});
