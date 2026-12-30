// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { message } from "antd";
import ProjectConfigTab from "@/components/system-config/ProjectConfigTab";
import {
  useGlobalConfigStore,
  useGlobalConfigStoreAllLanguage,
} from "@/stores/global";
import zh from "@/public/locales/zh/common.json";
import en from "@/public/locales/en/common.json";

const translations = vi.hoisted(() => ({ locale: "zh" }));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, options?: Record<string, unknown>) => {
      const messages = translations.locale === "en" ? en : zh;
      const value = (messages as unknown as Record<string, string>)[key] || key;
      return Object.entries(options || {}).reduce(
        (text, [name, replacement]) =>
          text.replaceAll(`{{${name}}}`, String(replacement)),
        value
      );
    },
  }),
}));
vi.mock("@/components/quota/PlatformQuotaPanel", () => ({
  PlatformQuotaPanel: () => null,
}));
vi.mock("@/lib/logger", () => ({ default: { error: vi.fn() } }));

beforeEach(() => {
  translations.locale = "zh";
  useGlobalConfigStore.getState().setConfig({
    productName: "System",
    homeLogo: "home-logo.png?v=abc",
  });
  const custom = {
    productName: "System",
    pageSubtitle: "Subtitle",
    pageDescription: "Description",
    homeTitle: "",
  };
  useGlobalConfigStoreAllLanguage
    .getState()
    .setAllConfig({ zh: { custom }, en: { custom: { ...custom } } });
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true }));
  vi.spyOn(message, "success").mockImplementation(() => (() => {}) as never);
  vi.spyOn(message, "error").mockImplementation(() => (() => {}) as never);
  vi.stubGlobal(
    "URL",
    Object.assign(URL, {
      createObjectURL: vi.fn(() => "blob:home-preview"),
      revokeObjectURL: vi.fn(),
    })
  );
});

it.each(["zh", "en"])(
  "defaults external links to hidden in %s and saves enabling and disabling for both locales",
  async (locale) => {
    translations.locale = locale;
    const messages = locale === "en" ? en : zh;
    render(<ProjectConfigTab />);
    const hide = screen.getByRole("radio", {
      name: messages["project.config.about.us.close"],
    });
    const show = screen.getByRole("radio", {
      name: messages["project.config.about.us.open"],
    });
    expect(hide).toBeChecked();
    expect(show).not.toBeChecked();
    for (const [index, value] of ["close", "open", "close"].entries()) {
      fireEvent.click(value === "open" ? show : hide);
      expect(value === "open" ? show : hide).toBeChecked();
      fireEvent.click(
        screen.getByRole("button", {
          name: locale === "zh" ? /保\s*存/ : messages["common.save"],
        })
      );
      await waitFor(() => expect(fetch).toHaveBeenCalledTimes(index + 1));
      const [url, request] = vi.mocked(fetch).mock.calls[index];
      expect(url).toBe("/api/config/project-config");
      expect(request?.method).toBe("POST");
      const body = request!.body as FormData;
      for (const field of ["configZh", "configEn"]) {
        expect(JSON.parse(body.get(field) as string)).toMatchObject({
          aboutConfig: value,
        });
      }
      await waitFor(() =>
        expect(message.success).toHaveBeenCalledTimes(index + 1)
      );
    }
  }
);

it("preserves an explicitly enabled external-link setting", () => {
  useGlobalConfigStore.getState().setConfig({ aboutConfig: "open" });
  render(<ProjectConfigTab />);
  expect(
    screen.getByRole("radio", { name: zh["project.config.about.us.open"] })
  ).toBeChecked();
});

it.each([
  ["zh", zh],
  ["en", en],
])("shows each display location on hover in %s", async (locale, messages) => {
  translations.locale = locale;
  render(<ProjectConfigTab />);
  expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  expect(
    screen.getByRole("textbox", {
      name: messages["project.config.title"],
    })
  ).toBeVisible();
  const placements = [
    [
      messages["project.config.title"],
      messages["project.config.title.placement"],
    ],
    [
      `${messages["project.config.title"]}-English`,
      messages["project.config.title.placement"],
    ],
    [
      messages["project.config.home.title"],
      messages["project.config.home.title.placement"],
    ],
    [
      `${messages["project.config.home.title"]}-English`,
      messages["project.config.home.title.placement"],
    ],
    [
      messages["project.config.page.simple.log"],
      messages["project.config.page.simple.log.placement"],
    ],
    [
      messages["project.config.home.logo"],
      messages["project.config.home.logo.placement"],
    ],
  ];
  for (const [label, location] of placements) {
    const button = screen.getByRole("button", {
      name: messages["project.config.field.hint"].replace("{{label}}", label),
    });
    fireEvent.mouseEnter(button);
    await waitFor(() =>
      expect(screen.getByRole("tooltip")).toHaveTextContent(location)
    );
    fireEvent.mouseLeave(button);
    await waitFor(() =>
      expect(screen.queryByRole("tooltip")).not.toBeInTheDocument()
    );
  }
  expect(fetch).not.toHaveBeenCalled();
});

it("supports keyboard help without submitting or changing configuration", async () => {
  render(<ProjectConfigTab />);
  const button = screen.getByRole("button", { name: "导航栏 Logo说明" });
  fireEvent.focus(button);
  await waitFor(() =>
    expect(screen.getByRole("tooltip")).toHaveTextContent(
      zh["project.config.home.logo.placement"]
    )
  );
  fireEvent.click(button);
  expect(fetch).not.toHaveBeenCalled();
  expect(screen.getByRole("textbox", { name: "导航栏标题" })).toHaveValue("");
  fireEvent.blur(button);
  await waitFor(() =>
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument()
  );
});

it("saves optional localized homepage titles and explicit empty system names", async () => {
  render(<ProjectConfigTab />);
  fireEvent.change(screen.getByRole("textbox", { name: "应用名称" }), {
    target: { value: "" },
  });
  fireEvent.change(screen.getByRole("textbox", { name: "导航栏标题" }), {
    target: { value: "独立首页" },
  });
  fireEvent.change(
    screen.getByRole("textbox", { name: "导航栏标题-English" }),
    {
      target: { value: "Separate homepage" },
    }
  );
  fireEvent.click(screen.getByRole("button", { name: /保\s*存/ }));
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(1));
  const [url, request] = vi.mocked(fetch).mock.calls[0];
  expect(url).toBe("/api/config/project-config");
  expect(request?.method).toBe("POST");
  expect(new Headers(request?.headers).has("If-Match")).toBe(false);
  const body = request!.body as FormData;
  expect(JSON.parse(body.get("configZh") as string)).toMatchObject({
    productName: "",
    homeTitle: "独立首页",
  });
  expect(JSON.parse(body.get("configEn") as string)).toMatchObject({
    productName: "System",
    homeTitle: "Separate homepage",
  });
  expect(body.get("removeHomeLogo")).toBe("false");
});

it("explicitly resets an existing homepage logo without uploading the system logo", async () => {
  render(<ProjectConfigTab />);
  fireEvent.click(screen.getByRole("button", { name: "使用应用 Logo" }));
  expect(screen.getByRole("img", { name: "导航栏 Logo" })).toHaveAttribute(
    "src",
    "/api/web_branding/assets/modelengine-logo.png"
  );
  fireEvent.click(screen.getByRole("button", { name: /保\s*存/ }));
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(1));
  const body = vi.mocked(fetch).mock.calls[0][1]!.body as FormData;
  expect(body.get("removeHomeLogo")).toBe("true");
  expect(body.has("homeLogo")).toBe(false);
  expect(body.has("logo2")).toBe(false);
});

it("keeps an empty homepage title instead of substituting the system name", async () => {
  render(<ProjectConfigTab />);
  expect(screen.getByRole("textbox", { name: "导航栏标题" })).toHaveValue("");
  expect(screen.getByRole("textbox", { name: "应用名称" })).toHaveValue(
    "System"
  );
  fireEvent.click(screen.getByRole("button", { name: /保\s*存/ }));
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(1));
  const body = vi.mocked(fetch).mock.calls[0][1]!.body as FormData;
  expect(JSON.parse(body.get("configZh") as string)).toMatchObject({
    productName: "System",
    homeTitle: "",
  });
});

it("uploads a separate image and keeps errors recoverable", async () => {
  const view = render(<ProjectConfigTab />);
  const file = new File(["png fixture"], "home.png", { type: "image/png" });
  fireEvent.change(view.container.querySelectorAll("input[type=file]")[1], {
    target: { files: [file] },
  });
  await waitFor(() =>
    expect(screen.getByRole("img", { name: "导航栏 Logo" })).toHaveAttribute(
      "src",
      "blob:home-preview"
    )
  );
  vi.mocked(fetch).mockResolvedValueOnce(
    Response.json({ message: "invalid image" }, { status: 400 })
  );
  fireEvent.click(screen.getByRole("button", { name: /保\s*存/ }));
  await waitFor(() =>
    expect(message.error).toHaveBeenCalledWith(zh["errorCode.990202"])
  );
  const body = vi.mocked(fetch).mock.calls[0][1]!.body as FormData;
  expect(body.get("homeLogo")).toBe(file);
  expect(screen.getByRole("button", { name: /保\s*存/ })).toBeEnabled();
  fireEvent.click(screen.getByRole("button", { name: /保\s*存/ }));
  await waitFor(() =>
    expect(message.success).toHaveBeenCalledWith(
      zh["project.config.update.success"]
    )
  );
  const retry = vi.mocked(fetch).mock.calls[1][1]!.body as FormData;
  expect(retry.get("homeLogo")).toBe(file);
});

it("rejects unsupported and oversized images without sending them", async () => {
  const view = render(<ProjectConfigTab />);
  const input = view.container.querySelectorAll("input[type=file]")[1];
  fireEvent.change(input, {
    target: {
      files: [new File(["svg"], "bad.svg", { type: "image/svg+xml" })],
    },
  });
  await waitFor(() =>
    expect(message.error).toHaveBeenCalledWith(zh["project.config.logo.format"])
  );
  fireEvent.change(view.container.querySelectorAll("input[type=file]")[1], {
    target: {
      files: [
        new File([new Uint8Array(200 * 1024 + 1)], "big.png", {
          type: "image/png",
        }),
      ],
    },
  });
  await waitFor(() =>
    expect(message.error).toHaveBeenCalledWith(zh["project.config.logo.size"])
  );
  expect(fetch).not.toHaveBeenCalled();
});
