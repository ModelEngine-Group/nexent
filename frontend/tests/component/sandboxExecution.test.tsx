// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { SandboxDetails } from "@/app/newchat/ui/tool-fallback";
import en from "../../public/locales/en/common.json";
import zh from "../../public/locales/zh/common.json";

let locale: Record<string, string>;
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => locale[key] }),
}));
vi.mock("@/hooks/agent/useToolDisplayNames", () => ({
  useToolDisplayNames: () => (name: string) => name,
}));

it.each([en, zh])(
  "renders only confirmed sandbox fields in each language",
  (messages) => {
    locale = messages as unknown as Record<string, string>;
    const { rerender } = render(
      <SandboxDetails
        receipt={{
          phase: "exited",
          status: "success",
          level: "docker",
          scope: "system",
          instance: "abcdef123456",
          elapsed_ms: 0,
          exit_code: 1,
          method: "native",
          command: "grep",
        }}
      />
    );
    expect(screen.getByText("Docker · SYSTEM · abcdef123456")).toBeTruthy();
    expect(
      screen.getByText(locale["chat.sandbox.native"] + " · grep")
    ).toBeTruthy();
    expect(screen.getByText("0 ms")).toBeTruthy();
    expect(screen.getByText("1")).toBeTruthy();
    rerender(
      <SandboxDetails receipt={{ phase: "not_dispatched", status: "denied" }} />
    );
    expect(screen.getByText(locale["chat.sandbox.denied"])).toBeTruthy();
    expect(screen.queryByText(locale["chat.sandbox.target"])).toBeNull();
    expect(screen.queryByText(locale["chat.sandbox.exit"])).toBeNull();
  }
);
