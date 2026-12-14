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
    user: { tenantId: "tenant-1", email: "creator@example.com" },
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
vi.mock("@/components/tag/ResourceTagChips", () => ({
  default: () => null,
}));
vi.mock("@/components/tag/ResourceTagAssignmentModal", () => ({
  default: () => null,
}));
vi.mock("@/components/tag/TagDefinitionManagementModal", () => ({
  default: () => null,
}));
vi.mock("@/hooks/useTagManagement", () => ({
  useTagDefinitions: () => ({ data: [] }),
  useTagLibraries: () => ({ data: [] }),
}));
vi.mock("@/app/resource-space/mcp/components/shared/ContainerPortField", () => ({
  default: () => null,
}));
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

// The group tree is loaded when the dialog opens or the group scope is picked,
// so a test has to wait for it.
async function check(groupName: string) {
  const node = within(await screen.findByRole("tree"))
    .getByText(groupName)
    .closest(".ant-tree-treenode")!;
  fireEvent.click(node.querySelector(".ant-tree-checkbox")!);
}

// The grant button stays disabled until the grant options of the resource are
// loaded, so a test has to wait for them before it opens the dialog. The
// dialog is found by its title: inside the service modal both antd modals
// share one ``aria-labelledby`` id in jsdom, so the dialog has no usable
// accessible name. A draft that is tenant-wide shows no group tree until the
// group scope is picked.
async function openGrantEditor(name = t("resourceGrant.edit")) {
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
  it("offers the shared grant field in the authorization step", async () => {
      show(<AddMcpServiceLocalSection active onClose={vi.fn()} onAdded={vi.fn()} />);
      fillRemoteLinkForm();
      await goToGrantStep();

      expect(await screen.findByText(t("resourceGrant.title"))).toBeVisible();
      const editor = screen.getByRole("button", {
        name: t("resourceGrant.edit"),
      });
      await waitFor(() => expect(editor).toBeEnabled());
      expect(
        screen.queryByText(t("tenantResources.knowledgeBase.groupNames"))
      ).not.toBeInTheDocument();
      expect(
        screen.queryByText(t("tenantResources.knowledgeBase.permission"))
      ).not.toBeInTheDocument();
      expect(
        screen.queryByText(t("mcpTools.detail.groupPermissionUnsupported"))
      ).not.toBeInTheDocument();
  });

  it("sends no grant and no legacy group fields when none was set", async () => {
    show(<AddMcpServiceLocalSection active onClose={vi.fn()} onAdded={vi.fn()} />);
    fillRemoteLinkForm();
    await goToGrantStep();
    fireEvent.click(
      screen.getByRole("button", { name: t("common.confirm") })
    );

    await waitFor(() =>
      expect(mocks.addMcpToolService).toHaveBeenCalledTimes(1)
    );
    const payload = sentPayload(mocks.addMcpToolService);
    expect(payload.server_url).toBe("https://remote.example/mcp");
    expectNoGrant(payload);
  });

  it("sends the grant confirmed in the shared dialog with the new service", async () => {
    show(<AddMcpServiceLocalSection active onClose={vi.fn()} onAdded={vi.fn()} />);
    fillRemoteLinkForm();
    await openGrantEditor();
    await check("内科");
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: label("确定") }));
    expect(
      await screen.findByText(
        "已授权 1 个用户组：内科（可编辑 0 个，可查看 1 个）"
      )
    ).toBeVisible();

    fireEvent.click(
      screen.getByRole("button", { name: t("common.confirm") })
    );
    await waitFor(() =>
      expect(mocks.addMcpToolService).toHaveBeenCalledTimes(1)
    );
    const payload = sentPayload(mocks.addMcpToolService);
    // A newly granted group starts from the default action of the service.
    expect(payload.grant).toEqual({
      scope: "groups",
      items: [{ group_id: 2, action: "view" }],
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
  const next = screen.queryByRole("button", { name: t("mcpTools.addModal.next") });
  if (!next) return;
  fireEvent.click(next);
  await waitFor(() => expect(screen.queryByRole("button", { name: t("mcpTools.addModal.next") })).not.toBeInTheDocument());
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
    // The open animation keeps an antd modal transparent in jsdom, so content
    // of the modal is asserted by presence rather than by visibility.
    expect(
      await screen.findByText(
        "已授权 2 个用户组：医务科、心血管内科（可编辑 1 个，可查看 1 个）"
      )
    ).toBeInTheDocument();

    const payload = await saveService();

    // The list item carries the group summary. Sending it back would turn the
    // "view" grant of one group into "edit" or the other way round.
    expect(payload.mcp_id).toBe(7);
    expect(payload).not.toHaveProperty("grant");
    for (const field of LEGACY_FIELDS)
      expect(payload).not.toHaveProperty(field);
  });

  it("narrows a tenant-wide grant to groups when the editor confirms the change", async () => {
    mocks.getResourceGrants.mockResolvedValue(TENANT_WIDE);
    show(<McpServiceDetailModal selectedService={SERVICE} onClose={vi.fn()} />);
    expect(
      await screen.findByText(t("resourceGrant.allEdit"))
    ).toBeInTheDocument();

    await openGrantEditor();
    expect(
      await screen.findByRole("radio", { name: t("resourceGrant.everyone") })
    ).toBeChecked();
    // The tenant-wide scope is offered only while the draft still is tenant-wide.
    fireEvent.click(screen.getByRole("radio", { name: "指定的用户组" }));
    expect(
      screen.queryByRole("radio", { name: t("resourceGrant.everyone") })
    ).not.toBeInTheDocument();
    await check("内科");
    fireEvent.click(screen.getByRole("button", { name: label("确定") }));

    const payload = await saveService();

    expect(payload.grant).toEqual({
      scope: "groups",
      items: [{ group_id: 2, action: "view" }],
    });
  });

  it("keeps a tenant-wide grant when the dialog is confirmed without a change", async () => {
    mocks.getResourceGrants.mockResolvedValue(TENANT_WIDE);
    show(<McpServiceDetailModal selectedService={SERVICE} onClose={vi.fn()} />);
    await screen.findByText(t("resourceGrant.allEdit"));

    await openGrantEditor();
    fireEvent.click(await screen.findByRole("button", { name: label("确定") }));
    const payload = await saveService();

    // The service no longer accepts a tenant-wide grant, so an unchanged one is
    // not sent at all.
    expect(payload).not.toHaveProperty("grant");
    for (const field of LEGACY_FIELDS)
      expect(payload).not.toHaveProperty(field);
  });

  it("only shows the grants to a viewer of the service", async () => {
    mocks.getResourceGrants.mockResolvedValue(TENANT_WIDE);
    show(
      <McpServiceDetailModal
        selectedService={{ ...SERVICE, permission: "READ_ONLY" }}
        onClose={vi.fn()}
      />
    );

    await openGrantEditor(t("resourceGrant.view"));
    expect(
      await screen.findByRole("radio", { name: "指定的用户组" })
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

    act(() => result.current.addTag("new"));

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
