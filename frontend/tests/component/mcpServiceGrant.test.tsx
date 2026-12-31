// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { createInstance } from "i18next";
import type { ReactElement, ReactNode } from "react";
import { App } from "antd";
import { I18nextProvider, initReactI18next } from "react-i18next";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import zh from "@/public/locales/zh/common.json";
import AddMcpServiceLocalSection from "@/app/resource-space/mcp/components/add/local/AddMcpServiceLocalSection";
import McpServiceDetailModal from "@/app/resource-space/mcp/components/McpServiceDetailModal";
import { useMcpAddLocal } from "@/hooks/mcpTools/useMcpAddLocal";
import { useMcpServiceDetail } from "@/hooks/mcpTools/useMcpServiceDetail";
import {
  McpDeploymentType,
  McpHealthStatus,
  McpServiceStatus,
  McpSource,
  McpTransportType,
} from "@/const/mcpTools";
import type {
  LocalAddMcpDraft,
  McpServiceItem,
  UpdateMcpServicePayload,
} from "@/types/mcpTools";
import type {
  GrantConfig,
  GrantDraft,
  GrantPayload,
} from "@/types/resourceGrant";

const mocks = vi.hoisted(() => ({
  addMcpToolService: vi.fn(),
  addContainerMcpToolServiceStream: vi.fn(),
  parseContainerMcpConfigJson: vi.fn(),
  updateMcpToolService: vi.fn(),
  deleteMcpToolService: vi.fn(),
  refreshToolListWithToast: vi.fn(),
  checkContainerPortAvailable: vi.fn(),
  uploadMcpImageStream: vi.fn(),
  getGrantConfig: vi.fn(),
  getResourceGrants: vi.fn(),
  roles: ["USER"],
  fetchGroupTree: vi.fn(),
}));

// The forms, the hook that builds the requests and the grant field stay real;
// only the network calls and the unrelated parts of the detail modal are replaced.
vi.mock("@/services/mcpToolsService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/mcpToolsService")>()),
  addMcpToolService: mocks.addMcpToolService,
  addContainerMcpToolServiceStream: mocks.addContainerMcpToolServiceStream,
  parseContainerMcpConfigJson: mocks.parseContainerMcpConfigJson,
  updateMcpToolService: mocks.updateMcpToolService,
  deleteMcpToolService: mocks.deleteMcpToolService,
}));
vi.mock("@/services/mcpService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/mcpService")>()),
  uploadMcpImageStream: mocks.uploadMcpImageStream,
}));
vi.mock("@/services/resourceGrantService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/resourceGrantService")>()),
  getGrantConfig: mocks.getGrantConfig,
  getResourceGrants: mocks.getResourceGrants,
}));
vi.mock("@/services/groupService", () => ({
  fetchGroupTree: mocks.fetchGroupTree,
}));
vi.mock("@/hooks/permission/usePermission", () => ({
  usePermission: () => ({ isReady: true, can: () => true }),
}));
vi.mock("@/lib/logger", () => ({
  default: { error: vi.fn(), warn: vi.fn(), info: vi.fn(), debug: vi.fn() },
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({
    user: {
      tenantId: "tenant-1",
      email: "creator@example.com",
      roles: mocks.roles,
    },
  }),
}));
vi.mock("@/hooks/mcpTools/useRefreshToolListWithToast", () => ({
  refreshToolListWithToast: mocks.refreshToolListWithToast,
}));
vi.mock("@/hooks/mcpTools/useContainerPortAvailability", () => ({
  checkContainerPortAvailable: mocks.checkContainerPortAvailable,
}));
vi.mock("@/components/mcp/McpContainerLogsModal", () => ({
  default: () => null,
}));
vi.mock("@/components/mcp/McpToolListModal", () => ({
  default: () => null,
}));
vi.mock("@/components/tag/ResourceTagPicker", () => ({ default: () => null }));
vi.mock("@/hooks/useTagManagement", () => ({
  useTagDefinitions: () => ({ data: [] }),
  useTagLibraries: () => ({ data: [] }),
}));
vi.mock(
  "@/app/resource-space/mcp/components/shared/ContainerPortField",
  () => ({
    default: () => null,
  })
);
vi.mock("@/app/resource-space/mcp/components/shared/JsonPreviewModal", () => ({
  default: () => null,
}));
vi.mock("@/app/resource-space/mcp/components/PublishConfirmModal", () => ({
  default: () => null,
}));

const i18n = createInstance();
const t = (key: string) => i18n.t(key);

beforeAll(async () => {
  await i18n.use(initReactI18next).init({
    lng: "zh",
    fallbackLng: "en",
    defaultNS: "common",
    resources: { zh: { common: zh } },
    interpolation: { escapeValue: false },
  });
});

// The options the service returns for an MCP service: groups only, "view" by default.
const MCP_CONFIG: GrantConfig = {
  scopes: [
    { code: "groups", name_zh: "指定的用户组", name_en: "Selected groups" },
  ],
  actions: [
    { code: "view", name_zh: "可查看", name_en: "View", description_zh: "" },
    { code: "edit", name_zh: "可编辑", name_en: "Edit", description_zh: "" },
  ],
  default_scope: "groups",
  default_action: "view",
};
const TENANT_CONFIG = {
  ...MCP_CONFIG,
  scopes: [
    ...MCP_CONFIG.scopes,
    { code: "all", name_zh: "租户内公开", name_en: "Everyone" },
  ],
};
const GROUPS = [
  { group_id: 1, group_name: "医务科" },
  { group_id: 2, group_name: "内科" },
  { group_id: 3, group_name: "心血管内科", parent_group_id: 2 },
];
const GRANT: GrantDraft = {
  scope: "groups",
  items: [
    {
      group_id: 3,
      action: "edit",
      group_name: "心血管内科",
      group_path: "内科 / 心血管内科",
    },
  ],
};
const GRANT_PAYLOAD: GrantPayload = {
  scope: "groups",
  items: [{ group_id: 3, action: "edit" }],
};
// The legacy request fields. The service still converts them into grants, so a
// form that sends them back unchanged would rewrite the stored grants.
const LEGACY_FIELDS = ["group_ids", "ingroup_permission"];

beforeEach(() => {
  mocks.roles = ["USER"];
  mocks.getGrantConfig.mockResolvedValue(MCP_CONFIG);
  mocks.getResourceGrants.mockReset();
  mocks.fetchGroupTree.mockResolvedValue(GROUPS);
  mocks.refreshToolListWithToast.mockResolvedValue(undefined);
  mocks.addMcpToolService.mockResolvedValue({ success: true, mcpId: 9 });
  mocks.addContainerMcpToolServiceStream.mockResolvedValue({ mcp_id: 11 });
  mocks.updateMcpToolService.mockResolvedValue({ success: true, data: null });
  mocks.uploadMcpImageStream.mockResolvedValue({
    success: true,
    data: { mcp_id: 12 },
  });
});

function client() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } });
}

function show(ui: ReactElement) {
  return render(
    <I18nextProvider i18n={i18n}>
      <QueryClientProvider client={client()}>
        <App>{ui}</App>
      </QueryClientProvider>
    </I18nextProvider>
  );
}

function setupHook<Result, Props>(
  hook: (props: Props) => Result,
  props: Props
) {
  return renderHook(hook, {
    initialProps: props,
    wrapper: ({ children }: { children: ReactNode }) => (
      <I18nextProvider i18n={i18n}>
        <QueryClientProvider client={client()}>
          <App>{children}</App>
        </QueryClientProvider>
      </I18nextProvider>
    ),
  });
}

// antd may print a space between the two characters of a short Chinese button label.
function label(text: string) {
  return new RegExp(text.split("").join("\\s*"));
}

// The grant button stays disabled until the grant options of the resource are
// loaded, so a test has to wait for them before it opens the dialog. The
// dialog is found by its title: inside the service modal both antd modals
// share one ``aria-labelledby`` id in jsdom, so the dialog has no usable
// accessible name. A draft that is tenant-wide shows no group tree until the
// group scope is picked.
async function openGrantEditor(name: string) {
  await goToGrantStep();
  const button = screen.getByRole("button", { name });
  await waitFor(() => expect(button).toBeEnabled());
  fireEvent.click(button);
  return waitFor(() => {
    const dialog = screen
      .getAllByRole("dialog")
      .find(
        (node) => node.querySelector(".ant-modal-title")?.textContent === name
      );
    if (!dialog) throw new Error(`The grant dialog "${name}" is not open`);
    return within(dialog);
  });
}

function sentPayload(mock: { mock: { calls: unknown[][] } }) {
  return mock.mock.calls[0][0] as Record<string, unknown>;
}

// An absent key and an omitted ``undefined`` value both mean that no grant is
// sent. The legacy fields must be gone from the request altogether.
function expectNoGrant(payload: Record<string, unknown>) {
  expect(payload.grant).toBeUndefined();
  for (const field of LEGACY_FIELDS) expect(payload).not.toHaveProperty(field);
}

function fillRemoteLinkForm() {
  fireEvent.change(
    screen.getByPlaceholderText(t("mcpTools.addModal.namePlaceholder")),
    { target: { value: "granted-svc" } }
  );
  fireEvent.change(
    screen.getByPlaceholderText(t("mcpConfig.addServer.urlPlaceholder")),
    { target: { value: "https://remote.example/mcp" } }
  );
}

const BASE_DRAFT: LocalAddMcpDraft = {
  name: "svc",
  transportType: McpTransportType.URL,
  serverUrl: "https://remote.example/mcp",
  containerConfigJson: "{}",
  tags: [],
};

describe("adding an MCP service", () => {
  it("preserves the draft and grant when OpenAPI registration fails, then retries with the corrected JSON", async () => {
    const { addMcpToolService } = await vi.importActual<
      typeof import("@/services/mcpToolsService")
    >("@/services/mcpToolsService");
    mocks.addMcpToolService.mockImplementation(addMcpToolService);
    const request = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(
        Response.json(
          { message: "OpenAPI service registration failed" },
          { status: 400 }
        )
      )
      .mockResolvedValueOnce(Response.json({ status: "success", mcp_id: 9 }));
    vi.stubGlobal("fetch", request);
    try {
      const onAdded = vi.fn();
      const onClose = vi.fn();
      show(
        <AddMcpServiceLocalSection active onClose={onClose} onAdded={onAdded} />
      );
      fireEvent.click(screen.getByText(t("mcpTools.addModal.mode.api")));
      const input = (key: string) => screen.getByPlaceholderText(t(key));
      const json = input("mcpConfig.openApiToMcp.jsonPlaceholder");
      const invalid = '{"openapi":"3.0.3","foo":"bar"}';
      fireEvent.change(input("mcpTools.addModal.namePlaceholder"), {
        target: { value: "api-svc" },
      });
      fireEvent.change(
        input("mcpConfig.openapiService.form.serverUrlPlaceholder"),
        {
          target: { value: "https://api.example.com" },
        }
      );
      fireEvent.change(json, { target: { value: invalid } });
      await goToGrantStep();
      const group = () => screen.findByRole("checkbox", { name: "内科" });
      const confirm = () =>
        fireEvent.click(
          screen.getByRole("button", { name: t("common.confirm") })
        );
      fireEvent.click(await group());
      confirm();

      expect(
        await screen.findByText(
          "OpenAPI 服务注册失败，请检查 OpenAPI JSON 配置后重试"
        )
      ).toBeVisible();
      expect(request).toHaveBeenCalledExactlyOnceWith(
        "/api/mcp/add",
        expect.objectContaining({ method: "POST" })
      );
      const payload = (index: number) =>
        JSON.parse(String(request.mock.calls[index][1]?.body));
      expect(payload(0)).toMatchObject({
        config_json: JSON.parse(invalid),
        grant: { scope: "groups", items: [{ group_id: 2, action: "view" }] },
      });
      expect(onClose).not.toHaveBeenCalled();
      expect(onAdded).not.toHaveBeenCalled();
      expect(mocks.refreshToolListWithToast).not.toHaveBeenCalled();
      expect(screen.queryByText(t("mcpTools.add.success"))).toBeNull();

      fireEvent.click(
        screen.getByRole("button", { name: label(t("common.back")) })
      );
      expect(json).toHaveValue(invalid);
      const corrected = {
        openapi: "3.0.3",
        info: { title: "API", version: "1" },
        paths: {
          "/ping": {
            get: {
              operationId: "ping",
              responses: { "200": { description: "OK" } },
            },
          },
        },
      };
      fireEvent.change(json, { target: { value: JSON.stringify(corrected) } });
      await goToGrantStep();
      expect(await group()).toBeChecked();
      confirm();
      await waitFor(() =>
        expect(onAdded).toHaveBeenCalledExactlyOnceWith("api-svc", 9)
      );
      expect(payload(1).config_json).toEqual(corrected);
      expect(payload(1).grant).toEqual(payload(0).grant);
      expect(mocks.refreshToolListWithToast).toHaveBeenCalledOnce();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("keeps an unfinished group selection across steps until a group is checked", async () => {
    mocks.getGrantConfig.mockResolvedValue(TENANT_CONFIG);
    show(
      <AddMcpServiceLocalSection active onClose={vi.fn()} onAdded={vi.fn()} />
    );
    fillRemoteLinkForm();
    await goToGrantStep();
    const confirm = () =>
      screen.getByRole("button", { name: t("common.confirm") });
    fireEvent.click(
      await screen.findByRole("radio", {
        name: t("resourceGrant.specificGroups"),
      })
    );
    expect(confirm()).toBeDisabled();
    fireEvent.click(
      screen.getByRole("button", { name: label(t("common.back")) })
    );
    await goToGrantStep();
    expect(
      await screen.findByRole("radio", {
        name: t("resourceGrant.specificGroups"),
      })
    ).toBeChecked();
    expect(confirm()).toBeDisabled();
    expect(mocks.addMcpToolService).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("checkbox", { name: "内科" }));
    expect(confirm()).toBeEnabled();
  });

  it("shows the group table directly in step two without loading a saved grant", async () => {
    show(
      <AddMcpServiceLocalSection active onClose={vi.fn()} onAdded={vi.fn()} />
    );
    fillRemoteLinkForm();
    expect(mocks.fetchGroupTree).not.toHaveBeenCalled();
    await goToGrantStep();

    expect(
      await screen.findByRole("checkbox", { name: "内科" })
    ).not.toBeChecked();
    expect(
      screen.getByPlaceholderText(t("resourceGrant.search"))
    ).toBeVisible();
    expect(screen.getByText(t("resourceGrant.mcpHelp"))).toBeVisible();
    expect(
      screen.queryByRole("button", { name: t("resourceGrant.edit") })
    ).toBeNull();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByRole("button", { name: "批量设置" })).toBeDisabled();
    expect(mocks.getResourceGrants).not.toHaveBeenCalled();
  });

  it("allows retry after a failed group request and omits a cleared selection", async () => {
    mocks.fetchGroupTree.mockRejectedValueOnce(new Error("unavailable"));
    show(
      <AddMcpServiceLocalSection active onClose={vi.fn()} onAdded={vi.fn()} />
    );
    fillRemoteLinkForm();
    await goToGrantStep();
    fireEvent.click(
      await screen.findByRole("button", {
        name: label(t("resourceGrant.retry")),
      })
    );
    const group = await screen.findByRole("checkbox", { name: "内科" });
    fireEvent.click(group);
    expect(group).toBeChecked();
    fireEvent.click(group);
    expect(group).not.toBeChecked();
    const child = screen.getByRole("checkbox", { name: "心血管内科" });
    expect(child).not.toBeChecked();
    fireEvent.click(screen.getByRole("button", { name: t("common.confirm") }));
    await waitFor(() =>
      expect(mocks.addMcpToolService).toHaveBeenCalledTimes(1)
    );
    expectNoGrant(sentPayload(mocks.addMcpToolService));
  });

  it("sends no grant and no legacy group fields when none was set", async () => {
    show(
      <AddMcpServiceLocalSection active onClose={vi.fn()} onAdded={vi.fn()} />
    );
    fillRemoteLinkForm();
    await goToGrantStep();
    fireEvent.click(screen.getByRole("button", { name: t("common.confirm") }));

    await waitFor(() =>
      expect(mocks.addMcpToolService).toHaveBeenCalledTimes(1)
    );
    const payload = sentPayload(mocks.addMcpToolService);
    expect(payload.server_url).toBe("https://remote.example/mcp");
    expectNoGrant(payload);
  });

  it("preserves per-group actions across steps and sends them only on creation", async () => {
    show(
      <AddMcpServiceLocalSection active onClose={vi.fn()} onAdded={vi.fn()} />
    );
    fillRemoteLinkForm();
    await goToGrantStep();
    fireEvent.click(await screen.findByRole("checkbox", { name: "内科" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "医务科" }));
    fireEvent.mouseDown(screen.getByRole("combobox", { name: "医务科的权限" }));
    fireEvent.click(await screen.findByText("可编辑"));
    fireEvent.click(
      screen.getByRole("button", { name: label(t("common.back")) })
    );
    await goToGrantStep();
    expect((await screen.findByText("医务科")).closest("tr")).toHaveTextContent(
      "可编辑"
    );
    expect(screen.getByText("内科").closest("tr")).toHaveTextContent("可查看");
    expect(mocks.addMcpToolService).not.toHaveBeenCalled();
    expect(mocks.getResourceGrants).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: t("common.confirm") }));
    await waitFor(() =>
      expect(mocks.addMcpToolService).toHaveBeenCalledTimes(1)
    );
    const payload = sentPayload(mocks.addMcpToolService);
    expect(payload.grant).toEqual({
      scope: "groups",
      items: [
        { group_id: 2, action: "view" },
        { group_id: 1, action: "edit" },
      ],
    });
    for (const field of LEGACY_FIELDS)
      expect(payload).not.toHaveProperty(field);
  });

  it("sends the grant of a container service in the request body", async () => {
    mocks.checkContainerPortAvailable.mockResolvedValue(true);
    mocks.parseContainerMcpConfigJson.mockReturnValue({
      mcpServers: { tools: { command: "run", args: [] } },
    });
    const { result } = setupHook(useMcpAddLocal, { onSuccess: vi.fn() });

    await act(async () => {
      await result.current.submit({
        ...BASE_DRAFT,
        deploymentType: McpDeploymentType.CONTAINER,
        containerPort: 8080,
        grant: GRANT,
      });
    });

    expect(mocks.addContainerMcpToolServiceStream).toHaveBeenCalledTimes(1);
    const payload = sentPayload(mocks.addContainerMcpToolServiceStream);
    expect(payload.grant).toEqual(GRANT_PAYLOAD);
    for (const field of LEGACY_FIELDS)
      expect(payload).not.toHaveProperty(field);
  });

  it("hands the grant of an uploaded image to the upload as a payload", async () => {
    const { result } = setupHook(useMcpAddLocal, { onSuccess: vi.fn() });
    const file = new File(["image"], "tools.tar", {
      type: "application/x-tar",
    });

    await act(async () => {
      await result.current.submit({
        ...BASE_DRAFT,
        deploymentType: McpDeploymentType.LOCAL_IMAGE,
        uploadImageFile: file,
        containerPort: 8080,
        grant: GRANT,
      });
    });

    expect(mocks.uploadMcpImageStream).toHaveBeenCalledWith(
      file,
      8080,
      "svc",
      undefined,
      undefined,
      GRANT_PAYLOAD,
      undefined,
      expect.any(Function)
    );
  });

  it("carries the grant of an uploaded image as one JSON form field", async () => {
    const service = await vi.importActual<
      typeof import("@/services/mcpService")
    >("@/services/mcpService");
    const bodies: FormData[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_url: string, init: RequestInit) => {
        bodies.push(init.body as FormData);
        return new Response(
          'data: {"status":"success","data":{"mcp_id":12}}\n\n',
          { status: 200 }
        );
      })
    );
    try {
      const result = await service.uploadMcpImageStream(
        new File(["image"], "tools.tar"),
        8080,
        "svc",
        undefined,
        undefined,
        GRANT_PAYLOAD,
        undefined,
        vi.fn()
      );

      expect(result).toEqual({ success: true, data: { mcp_id: 12 } });
      const [body] = bodies;
      expect(JSON.parse(body.get("grant") as string)).toEqual(GRANT_PAYLOAD);
      for (const field of LEGACY_FIELDS) expect(body.has(field)).toBe(false);
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

const SERVICE: McpServiceItem = {
  mcpId: 7,
  name: "tools",
  description: "A service",
  source: McpSource.LOCAL,
  enabled: McpServiceStatus.ENABLED,
  updatedAt: "",
  createTime: "",
  tags: ["medical"],
  transportType: McpTransportType.URL,
  serverUrl: "https://mcp.example.test/mcp",
  tools: [],
  healthStatus: McpHealthStatus.UNCHECKED,
  permission: "EDIT",
  // The list still returns the summary of the groups that were granted before.
  groupIds: "1,3",
  ingroupPermission: "READ_ONLY",
};
const TENANT_WIDE: GrantDraft = { scope: "all", items: [], action: "edit" };

async function goToGrantStep() {
  const next = screen.queryByRole("button", {
    name: t("mcpTools.addModal.next"),
  });
  if (!next) return;
  fireEvent.click(next);
  await waitFor(() =>
    expect(
      screen.queryByRole("button", { name: t("mcpTools.addModal.next") })
    ).not.toBeInTheDocument()
  );
}

async function saveService() {
  await goToGrantStep();
  fireEvent.click(
    screen.getByRole("button", { name: t("mcpTools.detail.save") })
  );
  await waitFor(() =>
    expect(mocks.updateMcpToolService).toHaveBeenCalledTimes(1)
  );
  return sentPayload(
    mocks.updateMcpToolService
  ) as unknown as UpdateMcpServicePayload;
}

describe("editing an MCP service", () => {
  it("keeps an API edit open on registration failure and allows a corrected retry", async () => {
    const { updateMcpToolService } = await vi.importActual<
      typeof import("@/services/mcpToolsService")
    >("@/services/mcpToolsService");
    mocks.updateMcpToolService.mockImplementation(updateMcpToolService);
    mocks.getResourceGrants.mockResolvedValue(TENANT_WIDE);
    const request = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(
        Response.json(
          { message: "OpenAPI service registration failed" },
          { status: 400 }
        )
      )
      .mockResolvedValueOnce(Response.json({ status: "success" }));
    vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
      if (url === "/api/mcp/list") {
        return Response.json({ remote_mcp_server_list: [] });
      }
      if (url === "/api/mcp/tools?mcp_id=7") {
        return Response.json({ status: "success", data: [] });
      }
      return request(url, init);
    });
    try {
      const onClose = vi.fn();
      const selected = {
        ...SERVICE,
        configJson: {
          openapi: "3.0.3",
          info: { title: "Demo", version: "1" },
          paths: {},
        },
      };
      show(
        <McpServiceDetailModal selectedService={selected} onClose={onClose} />
      );
      const json = await screen.findByPlaceholderText("请输入OpenAPI JSON配置");
      const invalid = '{"openapi":"3.0.3","foo":"bar"}';
      fireEvent.change(json, { target: { value: invalid } });
      await saveService();
      expect(
        JSON.parse(String(request.mock.calls[0][1]?.body)).config_json
      ).toEqual(JSON.parse(invalid));
      expect(
        await screen.findByText(
          "OpenAPI 服务注册失败，请检查 OpenAPI JSON 配置后重试",
          {},
          { timeout: 4000 }
        )
      ).toBeVisible();
      expect(onClose).not.toHaveBeenCalled();
      expect(request).toHaveBeenCalledWith(
        "/api/mcp/update",
        expect.objectContaining({ method: "PUT" })
      );
      fireEvent.click(
        screen.getByRole("button", { name: label(t("common.back")) })
      );
      expect(json).toHaveValue(invalid);
      const corrected = {
        ...selected.configJson,
        info: { title: "Updated", version: "2" },
      };
      fireEvent.change(json, { target: { value: JSON.stringify(corrected) } });
      await goToGrantStep();
      fireEvent.click(
        screen.getByRole("button", { name: t("mcpTools.detail.save") })
      );
      await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
      expect(
        JSON.parse(String(request.mock.calls[1][1]?.body)).config_json
      ).toEqual(corrected);
    } finally {
      vi.unstubAllGlobals();
    }
  }, 30000);

  it("blocks empty groups after tenant access until Private is explicitly chosen", async () => {
    mocks.getGrantConfig.mockResolvedValue(TENANT_CONFIG);
    mocks.getResourceGrants.mockResolvedValue(TENANT_WIDE);
    show(<McpServiceDetailModal selectedService={SERVICE} onClose={vi.fn()} />);
    await goToGrantStep();
    fireEvent.click(
      await screen.findByRole("radio", {
        name: t("resourceGrant.specificGroups"),
      })
    );
    const save = screen.getByRole("button", {
      name: t("mcpTools.detail.save"),
    });
    expect(save).toBeDisabled();
    expect(screen.getByText(t("resourceGrant.selectGroupsHint"))).toBeVisible();
    fireEvent.click(save);
    expect(mocks.updateMcpToolService).not.toHaveBeenCalled();
    fireEvent.click(
      screen.getByRole("radio", {
        name: t("knowledgeBase.create.access.PRIVATE"),
      })
    );
    expect(save).toBeEnabled();
    expect((await saveService()).grant).toEqual({ scope: "groups", items: [] });
  });

  it("saves the service without any grant information when the grants were not touched", async () => {
    mocks.getResourceGrants.mockResolvedValue({
      scope: "groups",
      items: [
        {
          group_id: 1,
          action: "edit",
          group_name: "医务科",
          group_path: "医务科",
        },
        {
          group_id: 3,
          action: "view",
          group_name: "心血管内科",
          group_path: "内科 / 心血管内科",
        },
      ],
    });
    show(<McpServiceDetailModal selectedService={SERVICE} onClose={vi.fn()} />);
    await goToGrantStep();
    expect(
      await screen.findByRole("checkbox", { name: "医务科" })
    ).toBeChecked();
    expect(screen.getByRole("checkbox", { name: "心血管内科" })).toBeChecked();
    expect(screen.getByText("心血管内科").closest("tr")).toHaveTextContent(
      "可查看"
    );
    fireEvent.click(screen.getByRole("button", { name: "收起 内科" }));
    expect(screen.queryByText("心血管内科")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "展开 内科" }));
    expect(screen.getByRole("checkbox", { name: "心血管内科" })).toBeChecked();
    expect(screen.getByText("医务科").closest("tr")).toHaveTextContent(
      "可编辑"
    );
    expect(
      screen.queryByRole("button", { name: t("resourceGrant.edit") })
    ).toBeNull();

    const payload = await saveService();

    // The list item carries the group summary. Sending it back would turn the
    // "view" grant of one group into "edit" or the other way round.
    expect(payload.mcp_id).toBe(7);
    expect(payload).not.toHaveProperty("grant");
    for (const field of LEGACY_FIELDS)
      expect(payload).not.toHaveProperty(field);
  });

  it("edits rows inline and preserves other grants across search and back", async () => {
    mocks.getResourceGrants.mockResolvedValue(GRANT);
    show(<McpServiceDetailModal selectedService={SERVICE} onClose={vi.fn()} />);
    await goToGrantStep();
    fireEvent.change(await screen.findByPlaceholderText("搜索用户组"), {
      target: { value: "医务" },
    });
    expect(screen.queryByRole("checkbox", { name: "心血管内科" })).toBeNull();
    fireEvent.click(screen.getByRole("checkbox", { name: "医务科" }));
    fireEvent.mouseDown(screen.getByRole("combobox", { name: "医务科的权限" }));
    fireEvent.click(await screen.findByText("可编辑"));
    fireEvent.click(
      screen.getByRole("button", { name: label(t("common.back")) })
    );
    await goToGrantStep();
    expect((await screen.findByText("医务科")).closest("tr")).toHaveTextContent(
      "可编辑"
    );
    expect(screen.getByRole("checkbox", { name: "心血管内科" })).toBeChecked();
    fireEvent.click(screen.getByRole("checkbox", { name: "内科" }));
    expect(mocks.updateMcpToolService).not.toHaveBeenCalled();
    const payload = await saveService();
    expect(payload.grant?.items).toHaveLength(3);
    expect(payload.grant?.items).toEqual(
      expect.arrayContaining([
        { group_id: 1, action: "edit" },
        { group_id: 2, action: "view" },
        { group_id: 3, action: "edit" },
      ])
    );
  });

  it("allows retry after a failed tree request and discards changes on close", async () => {
    mocks.getResourceGrants.mockResolvedValue(GRANT);
    mocks.fetchGroupTree.mockRejectedValueOnce(new Error("unavailable"));
    const close = vi.fn();
    show(<McpServiceDetailModal selectedService={SERVICE} onClose={close} />);
    await goToGrantStep();
    expect(
      await screen.findByText(t("resourceGrant.loadFailed"))
    ).toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("button", { name: label(t("resourceGrant.retry")) })
    );
    fireEvent.click(
      await screen.findByRole("checkbox", { name: "心血管内科" })
    );
    expect(screen.getByText(t("resourceGrant.mcpHelp"))).toBeInTheDocument();
    fireEvent.click(screen.getByText(label(t("common.close"))));
    expect(close).toHaveBeenCalledOnce();
    expect(mocks.updateMcpToolService).not.toHaveBeenCalled();
  });

  it("preserves child grants and lets the user edit the parent independently", async () => {
    mocks.getResourceGrants.mockResolvedValue(GRANT);
    show(<McpServiceDetailModal selectedService={SERVICE} onClose={vi.fn()} />);
    await goToGrantStep();
    const shortcut = await screen.findByRole("button", {
      name: t("resourceGrant.includeDescendants"),
    });
    expect(shortcut.textContent).toBe("");
    fireEvent.click(shortcut);
    const parent = screen.getByRole("checkbox", { name: "内科" });
    expect(parent).toBeChecked();
    expect(parent.closest("tr")).toHaveTextContent("可查看");
    expect(screen.getByText("心血管内科").closest("tr")).toHaveTextContent(
      "可编辑"
    );
    expect(screen.getByRole("button", { name: "批量设置" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: label("应用") })).toBeNull();
    fireEvent.mouseDown(screen.getByRole("combobox", { name: "内科的权限" }));
    fireEvent.click(
      await screen.findByText("可编辑", {
        selector: ".ant-select-item-option-content",
      })
    );
    const payload = await saveService();
    expect(payload.grant?.items).toEqual([
      { group_id: 3, action: "edit" },
      { group_id: 2, action: "edit" },
    ]);
  });

  it("keeps other grants unchanged when editing a filtered group", async () => {
    mocks.getResourceGrants.mockResolvedValue({
      ...GRANT,
      items: [{ ...GRANT.items[0], action: "view" }],
    });
    show(<McpServiceDetailModal selectedService={SERVICE} onClose={vi.fn()} />);
    await goToGrantStep();
    const checkGroup = (name: string) => screen.getByRole("checkbox", { name });
    fireEvent.click(await screen.findByRole("checkbox", { name: "内科" }));
    fireEvent.click(checkGroup("医务科"));
    const search = screen.getByPlaceholderText("搜索用户组");
    fireEvent.change(search, { target: { value: "内科" } });
    expect(screen.queryByRole("checkbox", { name: "医务科" })).toBeNull();
    expect(checkGroup("内科")).toBeChecked();
    fireEvent.mouseDown(
      screen.getByRole("combobox", { name: "心血管内科的权限" })
    );
    fireEvent.click(
      await screen.findByText("可编辑", {
        selector: ".ant-select-item-option-content",
      })
    );
    fireEvent.change(search, { target: { value: "" } });
    expect(checkGroup("医务科")).toBeChecked();
    expect(mocks.updateMcpToolService).not.toHaveBeenCalled();
    const payload = await saveService();
    expect(payload.grant?.items).toEqual([
      { group_id: 3, action: "edit" },
      { group_id: 2, action: "view" },
      { group_id: 1, action: "view" },
    ]);
  });

  it("narrows a tenant-wide grant to selected groups on save", async () => {
    mocks.getResourceGrants.mockResolvedValue(TENANT_WIDE);
    show(<McpServiceDetailModal selectedService={SERVICE} onClose={vi.fn()} />);
    await goToGrantStep();
    expect(
      await screen.findByRole("radio", {
        name: t("resourceGrant.tenantPublic"),
      })
    ).toBeChecked();
    fireEvent.click(screen.getByRole("radio", { name: "指定的用户组" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "内科" }));
    expect(
      screen.getByRole("checkbox", { name: "心血管内科" })
    ).not.toBeChecked();

    const payload = await saveService();

    expect(payload.grant).toEqual({
      scope: "groups",
      items: [{ group_id: 2, action: "view" }],
    });
  });

  it("can restore the original tenant-wide grant before saving", async () => {
    mocks.getResourceGrants.mockResolvedValue(TENANT_WIDE);
    show(<McpServiceDetailModal selectedService={SERVICE} onClose={vi.fn()} />);
    await goToGrantStep();
    await screen.findByText(t("resourceGrant.allEdit"));
    fireEvent.click(screen.getByRole("radio", { name: "指定的用户组" }));
    fireEvent.click(
      screen.getByRole("radio", { name: t("resourceGrant.tenantPublic") })
    );
    const payload = await saveService();

    // The service no longer accepts a tenant-wide grant, so an unchanged one is
    // not sent at all.
    expect(payload).not.toHaveProperty("grant");
    for (const field of LEGACY_FIELDS)
      expect(payload).not.toHaveProperty(field);
  });

  it("omits grant information and requests for an ordinary read-only user", async () => {
    show(
      <McpServiceDetailModal
        selectedService={{ ...SERVICE, permission: "READ_ONLY" }}
        onClose={vi.fn()}
      />
    );

    expect(
      await screen.findByRole("button", {
        name: t("mcpTools.detail.noEditPermission"),
      })
    ).toBeDisabled();
    expect(screen.queryByText(t("resourceGrant.title"))).toBeNull();
    expect(screen.queryByText(t("resourceGrant.mcpHelp"))).toBeNull();
    expect(screen.queryByText(t("resourceGrant.view"))).toBeNull();
    expect(mocks.getResourceGrants).not.toHaveBeenCalled();
  });

  it("keeps read-only grant inspection for a developer with multiple roles", async () => {
    mocks.roles = ["USER", "DEV"];
    mocks.getResourceGrants.mockResolvedValue(TENANT_WIDE);
    show(
      <McpServiceDetailModal
        selectedService={{ ...SERVICE, permission: "READ_ONLY" }}
        onClose={vi.fn()}
      />
    );

    await openGrantEditor(t("resourceGrant.view"));
    expect(
      await screen.findByRole("radio", {
        name: t("resourceGrant.specificGroups"),
      })
    ).toBeDisabled();
    // A viewer of the service cannot save anything, whatever the dialog shows.
    expect(
      screen.getByRole("button", {
        name: t("mcpTools.detail.noEditPermission"),
      })
    ).toBeDisabled();
    expect(mocks.updateMcpToolService).not.toHaveBeenCalled();
  });

  it("changes the tags without sending any grant information", async () => {
    const { result } = setupHook(useMcpServiceDetail, {
      selectedService: SERVICE,
      onClose: vi.fn(),
    });
    await waitFor(() => expect(result.current.draft).not.toBeNull());
    expect(result.current.hasUnsavedChanges).toBe(false);

    await act(async () => {
      await result.current.save({
        ...result.current.draft!,
        tags: ["medical", "new"],
      });
    });

    await waitFor(() =>
      expect(mocks.updateMcpToolService).toHaveBeenCalledTimes(1)
    );
    const payload = sentPayload(mocks.updateMcpToolService);
    expect(payload.tags).toEqual(["medical", "new"]);
    expect(payload).not.toHaveProperty("grant");
    for (const field of LEGACY_FIELDS)
      expect(payload).not.toHaveProperty(field);
  });

  it("sends the grant the editor confirmed and counts it as an unsaved change", async () => {
    const { result } = setupHook(useMcpServiceDetail, {
      selectedService: SERVICE,
      onClose: vi.fn(),
    });
    await waitFor(() => expect(result.current.draft).not.toBeNull());

    act(() => result.current.setGrant(GRANT));
    expect(result.current.hasUnsavedChanges).toBe(true);

    await act(async () => {
      await result.current.save();
    });

    expect(sentPayload(mocks.updateMcpToolService).grant).toEqual(
      GRANT_PAYLOAD
    );

    // A tenant-wide grant that is confirmed unchanged is not a change.
    act(() => result.current.setGrant(null));
    expect(result.current.hasUnsavedChanges).toBe(false);
  });
});
