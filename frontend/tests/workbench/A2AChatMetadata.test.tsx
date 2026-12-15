// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import A2AChatModal from "@/app/agents/[agentId]/components/a2a/A2AChatModal";

vi.mock("react-i18next", async (importOriginal) => ({
  ...(await importOriginal<typeof import("react-i18next")>()),
  useTranslation: () => ({ t: (key: string) => key }),
}));

afterEach(() => vi.unstubAllGlobals());

function openChat() {
  const fetch = vi
    .fn<typeof globalThis.fetch>()
    .mockImplementation(async () =>
      Response.json({
        status: "success",
        data: { message: { parts: [{ text: "ok" }] } },
      })
    );
  vi.stubGlobal("fetch", fetch);
  render(
    <A2AChatModal
      open
      onClose={() => {}}
      agent={{
        id: 3,
        name: "demo",
        agent_url: "https://agent.test",
        source_type: "url",
        is_available: true,
      }}
    />
  );
  return fetch;
}

async function send(message: string) {
  fireEvent.change(screen.getByPlaceholderText("a2a.chat.placeholder"), {
    target: { value: message },
  });
  fireEvent.click(screen.getByRole("button", { name: "a2a.chat.send" }));
  await waitFor(() =>
    expect(screen.getByPlaceholderText("a2a.chat.placeholder")).toBeEnabled()
  );
}

function saveMetadata(value: Record<string, unknown>) {
  fireEvent.click(
    screen.getByRole("button", { name: /chat.runtimeMetadata.title/ })
  );
  const editor = within(
    screen.getByRole("dialog", { name: "chat.runtimeMetadata.title" })
  );
  fireEvent.change(editor.getByRole("textbox"), {
    target: { value: JSON.stringify(value) },
  });
  fireEvent.click(editor.getByRole("button", { name: "common.confirm" }));
}

it("omits metadata when sending an ordinary A2A chat message", async () => {
  const fetch = openChat();
  await send("hello");
  expect(JSON.parse(String(fetch.mock.lastCall?.[1]?.body))).toEqual({
    message: "hello",
  });
});

it("sends configured metadata and omits it after the editor is cleared", async () => {
  const fetch = openChat();
  const metadata = { account: { priority: 0 }, active: false };
  saveMetadata(metadata);
  await send("with context");
  expect(JSON.parse(String(fetch.mock.lastCall?.[1]?.body))).toEqual({
    message: "with context",
    metadata,
  });

  saveMetadata({});
  await send("without context");
  expect(JSON.parse(String(fetch.mock.lastCall?.[1]?.body))).toEqual({
    message: "without context",
  });
});
