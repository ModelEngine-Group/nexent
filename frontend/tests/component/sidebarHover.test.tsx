// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { SideNavigation } from "@/components/navigation/SideNavigation";
import { useGlobalConfigStore } from "@/stores/global";
import { resolveAccessibleRoutes } from "@/lib/navigationPages";

const state = vi.hoisted(() => ({
  speed: true,
  push: vi.fn(),
  routes: ["/agents", "/models"],
  user: null as { role: string; roles?: string[] } | null,
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("next/navigation", () => ({
  useParams: () => ({ locale: "zh" }),
  usePathname: () => "/zh/agents",
  useRouter: () => ({ push: state.push }),
}));
vi.mock("next/link", () => ({
  default: ({
    children,
    ...props
  }: React.AnchorHTMLAttributes<HTMLAnchorElement>) => (
    <a {...props}>{children}</a>
  ),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({
    accessibleRoutes: state.routes,
    user: state.user,
    canAccessRoute: (route: string) => {
      if (!state.routes.includes(route)) return false;
      if (route !== "/ops/configuration") return true;
      return state.user?.roles
        ? state.user.roles.includes("SU")
        : state.user?.role === "SU";
    },
  }),
}));
vi.mock("@/components/providers/AuthenticationProvider", () => ({
  useAuthenticationContext: () => ({
    isAuthenticated: true,
    openAuthPromptModal: vi.fn(),
  }),
}));
vi.mock("@/components/providers/deploymentProvider", () => ({
  useDeployment: () => ({
    isSpeedMode: state.speed,
    enableAgentWorkbench: false,
  }),
}));
vi.mock("@/hooks/useNotifications", () => ({
  useNotifications: () => ({ unreadCount: 0, items: [], isLoading: false }),
  useMarkNotificationRead: () => ({ mutateAsync: vi.fn() }),
  useMarkAllNotificationsRead: () => ({
    mutateAsync: vi.fn(),
    isPending: false,
  }),
}));
vi.mock("@/lib/auth", () => ({
  getEffectiveRoutePath: (path: string) =>
    path.replace(/^\/(zh|en)(?=\/|$)/, "") || "/",
}));
vi.mock("@/lib/authEvents", () => ({ authEvents: { on: () => () => {} } }));
vi.mock("@/components/auth/avatarDropdown", () => ({
  AvatarDropdown: ({
    onOpenChange,
  }: {
    onOpenChange: (open: boolean) => void;
  }) => (
    <>
      <button onClick={() => onOpenChange(true)}>open account</button>
      <button onClick={() => onOpenChange(false)}>close account</button>
    </>
  ),
}));
vi.mock("@/components/navigation/NotificationBell", () => ({
  NotificationBell: ({
    onOpenChange,
  }: {
    onOpenChange: (open: boolean) => void;
  }) => (
    <>
      <button onClick={() => onOpenChange(true)}>open notifications</button>
      <button onClick={() => onOpenChange(false)}>close notifications</button>
    </>
  ),
}));

beforeEach(() => {
  vi.useFakeTimers();
  state.speed = true;
  state.routes = ["/agents", "/models"];
  state.user = null;
  useGlobalConfigStore.getState().setConfig({});
});

test("Ops identifiers render menus that navigate to the existing URLs", () => {
  state.user = { role: "SU", roles: ["SU"] };
  state.routes = resolveAccessibleRoutes([
    "ops-dashboard",
    "ops-configuration",
  ]);
  render(<SideNavigation />);
  fireEvent.click(screen.getByRole("button", { name: "ops.dashboard" }));
  expect(state.push).toHaveBeenLastCalledWith("/zh/ops/dashboard");
  fireEvent.click(screen.getByRole("button", { name: "ops.configuration" }));
  expect(state.push).toHaveBeenLastCalledWith("/zh/ops/configuration");
});

test.each([undefined, "", "   "])(
  "keeps a blank-title logo large and clips it when collapsed (%j)",
  (homeTitle) => {
    useGlobalConfigStore.getState().setConfig({
      productName: "System brand",
      ...(homeTitle === undefined ? {} : { homeTitle }),
    });
    const { rail } = setup();
    const home = screen.getByRole("link", { name: "sidebar.homePage" });
    const logo = home.querySelector("img")!;
    expect(home).not.toHaveTextContent("Nexent");
    expect(home).not.toHaveTextContent("System brand");
    const logoFrame = logo.parentElement!;
    const imageClasses = logo.className;
    const frameClasses = logoFrame.className;
    expect(home).toHaveClass("overflow-hidden");
    expect(logoFrame).toHaveClass("w-40", "shrink-0");
    expect(logo).toHaveClass("w-full", "h-10", "object-contain", "object-left");
    fireEvent.mouseEnter(rail);
    expect(logo.className).toBe(imageClasses);
    expect(logoFrame.className).toBe(frameClasses);
    expect(home).toHaveTextContent("");
    fireEvent.mouseLeave(rail);
    act(() => vi.advanceTimersByTime(160));
    expect(logo.className).toBe(imageClasses);
    expect(logoFrame.className).toBe(frameClasses);
    expect(home).toHaveClass("overflow-hidden");
  }
);
afterEach(() => {
  vi.useRealTimers();
});

test("uses homepage title and logo instead of system branding", () => {
  useGlobalConfigStore.getState().setConfig({
    productName: "System brand",
    homeTitle: "Homepage",
    homeLogo: "home-logo.png?v=abc",
  });
  const { rail } = setup();
  fireEvent.mouseEnter(rail);
  const home = screen.getByRole("link", { name: "sidebar.homePage" });
  expect(home).toHaveTextContent("Homepage");
  expect(home).not.toHaveTextContent("System brand");
  expect(home.querySelector("img")).toHaveAttribute(
    "src",
    "/api/web_branding/assets/home-logo.png?v=abc"
  );
  expect(home.querySelector("img")).toHaveClass("w-10", "h-10");
});

test("reads legacy homepage values but explicit empty settings clear them", () => {
  const legacy = {
    productName: "System brand",
    tabTitle: "Legacy home",
    tabLogo: "browser-tab-logo.png?v=abc",
  };
  useGlobalConfigStore.getState().setConfig(legacy);
  const { rail } = setup();
  fireEvent.mouseEnter(rail);
  const home = screen.getByRole("link", { name: "sidebar.homePage" });
  expect(home).toHaveTextContent("Legacy home");
  expect(home.querySelector("img")).toHaveAttribute(
    "src",
    "/api/web_branding/assets/browser-tab-logo.png?v=abc"
  );
  act(() =>
    useGlobalConfigStore
      .getState()
      .setConfig({ ...legacy, homeTitle: "", homeLogo: "" })
  );
  expect(home).toHaveTextContent("");
  expect(home.querySelector("img")).toHaveAttribute(
    "src",
    "/api/web_branding/assets/modelengine-logo.png"
  );
});

test("falls back to the system image when a homepage logo fails to load", () => {
  useGlobalConfigStore
    .getState()
    .setConfig({ homeLogo: "home-logo.jpg?v=abc" });
  setup();
  const logo = screen
    .getByRole("link", { name: "sidebar.homePage" })
    .querySelector("img")!;
  fireEvent.error(logo);
  expect(logo).toHaveAttribute("src", "/api/web_branding/assets/modelengine-logo.png");
});
function setup(onPinnedChange?: (pinned: boolean) => void) {
  const result = render(<SideNavigation onPinnedChange={onPinnedChange} />);
  const rail = result.container.querySelector("[data-sidebar-expanded]")!;
  return { ...result, rail };
}
test("collapsed icons retain accessible names and hover displays inline labels", () => {
  const { rail } = setup();
  const item = screen.getByRole("button", { name: "sidebar.agentConfig" });
  expect(item).toHaveTextContent("");
  expect(rail).toHaveAttribute("data-sidebar-expanded", "false");
  expect(rail.querySelector("[data-sidebar-divider]")).not.toBeNull();
  fireEvent.mouseEnter(rail);
  expect(rail).toHaveAttribute("data-sidebar-expanded", "true");
  expect(rail.querySelector("[data-sidebar-divider]")).not.toBeNull();
  expect(item).toHaveTextContent("sidebar.agentConfig");
  fireEvent.click(item);
  expect(state.push).toHaveBeenCalledWith("/zh/agents");
});
test("exit is delayed and pointer re-entry cancels pending collapse", () => {
  const { rail } = setup();
  fireEvent.mouseEnter(rail);
  fireEvent.mouseLeave(rail);
  act(() => vi.advanceTimersByTime(159));
  expect(rail).toHaveAttribute("data-sidebar-expanded", "true");
  fireEvent.mouseEnter(rail);
  act(() => vi.advanceTimersByTime(500));
  expect(rail).toHaveAttribute("data-sidebar-expanded", "true");
  fireEvent.mouseLeave(rail);
  act(() => vi.advanceTimersByTime(160));
  expect(rail).toHaveAttribute("data-sidebar-expanded", "false");
  expect(rail.querySelector("[data-sidebar-divider]")).not.toBeNull();
});
test.each(["account", "notifications"])(
  "open %s popup holds expansion outside the rail",
  (popup) => {
    state.speed = false;
    const { rail } = setup();
    fireEvent.mouseEnter(rail);
    fireEvent.click(screen.getByText(`open ${popup}`));
    fireEvent.mouseLeave(rail);
    act(() => vi.advanceTimersByTime(500));
    expect(rail).toHaveAttribute("data-sidebar-expanded", "true");
    fireEvent.click(screen.getByText(`close ${popup}`));
    act(() => vi.advanceTimersByTime(160));
    expect(rail).toHaveAttribute("data-sidebar-expanded", "false");
  }
);
test("keyboard focus expands and leaving the rail closes it", () => {
  const { rail } = setup();
  const item = screen.getByRole("button", { name: "sidebar.agentConfig" });
  fireEvent.focus(item);
  expect(rail).toHaveAttribute("data-sidebar-expanded", "true");
  fireEvent.blur(item, { relatedTarget: document.body });
  act(() => vi.advanceTimersByTime(160));
  expect(rail).toHaveAttribute("data-sidebar-expanded", "false");
});
test("unmount clears the pending collapse timer", () => {
  const { rail, unmount } = setup();
  fireEvent.mouseEnter(rail);
  fireEvent.mouseLeave(rail);
  unmount();
  expect(vi.getTimerCount()).toBe(0);
});

test("pin control is expanded-only, cancels collapse and holds layout until explicitly unpinned", () => {
  const onPinnedChange = vi.fn();
  const { rail } = setup(onPinnedChange);
  expect(screen.queryByRole("button", { name: "sidebar.pin" })).toBeNull();
  fireEvent.mouseEnter(rail);
  fireEvent.mouseLeave(rail);
  fireEvent.click(screen.getByRole("button", { name: "sidebar.pin" }));
  act(() => vi.advanceTimersByTime(500));
  expect(rail).toHaveAttribute("data-sidebar-pinned", "true");
  expect(rail.querySelector("[data-sidebar-divider]")).not.toBeNull();
  expect(rail).toHaveAttribute("data-sidebar-expanded", "true");
  expect(onPinnedChange).toHaveBeenLastCalledWith(true);
  const unpin = screen.getByRole("button", { name: "sidebar.unpin" });
  expect(unpin).toHaveAttribute("aria-pressed", "true");
  fireEvent.focus(unpin);
  fireEvent.blur(unpin, { relatedTarget: document.body });
  act(() => vi.advanceTimersByTime(500));
  expect(rail).toHaveAttribute("data-sidebar-expanded", "true");
  fireEvent.mouseEnter(rail);
  fireEvent.click(unpin);
  expect(rail).toHaveAttribute("data-sidebar-expanded", "false");
  expect(onPinnedChange.mock.calls).toEqual([[true], [false]]);
  fireEvent.focus(screen.getByRole("button", { name: "sidebar.agentConfig" }));
  act(() => vi.advanceTimersByTime(500));
  expect(rail).toHaveAttribute("data-sidebar-expanded", "false");
  fireEvent.mouseLeave(rail);
  fireEvent.mouseEnter(rail);
  expect(rail).toHaveAttribute("data-sidebar-expanded", "true");
  expect(rail).toHaveAttribute("data-sidebar-pinned", "false");
});

test("unmount releases the pinned layout reservation for standalone pages", () => {
  const onPinnedChange = vi.fn();
  const { rail, unmount } = setup(onPinnedChange);
  fireEvent.mouseEnter(rail);
  fireEvent.click(screen.getByRole("button", { name: "sidebar.pin" }));
  expect(onPinnedChange).toHaveBeenLastCalledWith(true);
  unmount();
  expect(onPinnedChange).toHaveBeenLastCalledWith(false);
});

test("shows only the unified repository even when legacy routes are authorized", () => {
  state.routes = [
    "/resource-space",
    "/agent-space",
    "/mcp-space",
    "/skill-space",
  ];
  setup();
  expect(
    screen.getByRole("button", { name: "sidebar.resourceSpace" })
  ).toBeInTheDocument();
  for (const name of [
    "sidebar.agentSpace",
    "sidebar.mcpSpace",
    "sidebar.skillSpace",
  ]) {
    expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
  }
});

test.each([
  ["OPS", undefined, true],
  ["SU", undefined, true],
  ["ADMIN", ["ADMIN", "OPS"], true],
  ["DEV", ["DEV", "OPS"], true],
  ["ADMIN", undefined, false],
  ["DEV", undefined, false],
  ["USER", undefined, false],
  ["SU", [], false],
  ["ADMIN", ["ADMIN"], false],
  ["SU", ["SU", "OPS"], false],
])(
  "gates the trajectory menu by effective roles (%s, %j)",
  (role, roles, allowed) => {
    state.user = { role, roles };
    state.routes = ["/observability"];
    render(<SideNavigation />);
    const link = screen.queryByRole("button", {
      name: "sidebar.observability",
    });
    if (allowed) expect(link).toBeInTheDocument();
    else expect(link).not.toBeInTheDocument();
  }
);

test.each([
  ["OPS", ["OPS"], false],
  ["SU", ["SU"], true],
])("gates system configuration for %s", (role, roles, allowed) => {
  state.user = { role, roles };
  state.routes = ["/ops/configuration"];
  render(<SideNavigation />);
  const item = screen.queryByRole("button", { name: "ops.configuration" });
  if (allowed) expect(item).toBeInTheDocument();
  else expect(item).not.toBeInTheDocument();
});
