// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { beforeEach as beforeEachI18n } from "vitest";
import i18n from "i18next";
import { initializeTestI18n } from "./i18n";
import {
  cloneElement,
  type ComponentPropsWithoutRef,
  type ReactElement,
  type ReactNode,
} from "react";
import { beforeEach, expect, it, vi } from "vitest";
import {
  render as renderComponent,
  screen,
  within,
  act,
  waitFor,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import {
  ComposerAttachment,
  ComposerDictation,
} from "@/app/newchat/assistant-ui/composer-tools";
import { Composer } from "@/app/newchat/assistant-ui/composer";
import type { ComposerKnowledgeBase } from "@/hooks/chat/useComposerResources";
import {
  DEFAULT_CONVERSATION_KNOWLEDGE_SCOPE,
  type ConversationKnowledgeScope,
  type KnowledgeCapabilities,
} from "@/types/knowledgeScope";
import { conversationService } from "@/services/conversationService";

vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({ user: { id: "user", tenantId: "tenant" } }),
}));
vi.mock("@/services/conversationService", () => ({
  conversationService: { getKnowledgeCapabilities: vi.fn() },
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  useParams: () => ({ locale: "zh" }),
}));
const deployment = vi.hoisted(() => ({
  enableAidpKnowledge: false,
  isDeploymentReady: true,
}));
vi.mock("@/components/providers/deploymentProvider", () => ({
  useDeployment: () => deployment,
}));
const resourceQueries = vi.hoisted(() => ({
  knowledge: vi.fn<
    (enabled: boolean, aidp: boolean) => { data?: ComposerKnowledgeBase[] }
  >(() => ({})),
  skills: vi.fn(() => ({ data: [], isLoading: false })),
}));
vi.mock("@/hooks/chat/useComposerResources", () => ({
  useComposerKnowledgeBases: resourceQueries.knowledge,
  useComposerSkills: resourceQueries.skills,
}));
vi.mock("@/hooks/agent/useToolList", () => ({
  useToolList: () => ({
    isLoading: false,
    availableTools: [
      {
        name: "knowledge_base_search",
        initParams: [{ name: "top_k", type: "number", value: 5 }],
      },
    ],
  }),
}));

function render(ui: ReactElement) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return renderComponent(ui, {
    wrapper: ({ children }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    ),
  });
}

beforeEachI18n(async () => {
  await initializeTestI18n();
});

const runtime = vi.hoisted(() => ({
  thread: { isRunning: false, messages: [] },
  threads: { mainThreadId: "fixture-thread" },
  composer: {
    text: "question",
    dictation: false,
    attachments: [] as { id: string }[],
  },
  cancel: vi.fn(),
}));
beforeEach(() => {
  deployment.enableAidpKnowledge = false;
  deployment.isDeploymentReady = true;
  runtime.thread.isRunning = false;
  runtime.composer.text = "question";
  runtime.composer.dictation = false;
  runtime.composer.attachments = [];
  runtime.cancel.mockReset();
  vi.mocked(conversationService.getKnowledgeCapabilities).mockReset();
  resourceQueries.knowledge.mockReset();
  resourceQueries.knowledge.mockReturnValue({});
  resourceQueries.skills.mockClear();
});
vi.mock("@assistant-ui/react", () => {
  const Wrapper = ({ children }: { children: ReactNode }) => <>{children}</>;
  return {
    useAui: () => ({
      composer: () => ({ setText: vi.fn() }),
      threads: () => ({ __internal_getAssistantRuntime: () => undefined }),
    }),
    useAuiState: (select: (state: typeof runtime) => unknown) =>
      select(runtime),
    AuiIf: ({
      condition,
      children,
    }: {
      condition: (state: typeof runtime) => boolean;
      children: ReactNode;
    }) => (condition(runtime) ? children : null),
    ComposerPrimitive: {
      Root: Wrapper,
      Unstable_TriggerPopoverRoot: Wrapper,
      AddAttachment: Wrapper,
      Input: ({
        submitMode: _submitMode,
        ...props
      }: ComponentPropsWithoutRef<"textarea"> & { submitMode?: string }) => {
        void _submitMode;
        return <textarea {...props} defaultValue={runtime.composer.text} />;
      },
      Send: Wrapper,
      Cancel: ({
        children,
      }: {
        children: ReactElement<{ onClick?: () => void }>;
      }) => cloneElement(children, { onClick: runtime.cancel }),
      Dictate: Wrapper,
      StopDictation: Wrapper,
    },
  };
});
vi.mock("react-i18next", async (importOriginal) => ({
  ...(await importOriginal<typeof import("react-i18next")>()),
  useTranslation: () => ({
    t: (key: string, options?: Record<string, string>) =>
      key.startsWith("ui.localization.") ? i18n.t(key, options) : key,
    i18n: { language: "zh-CN" },
  }),
}));
const lexicalInputProps = vi.hoisted(() => vi.fn());
vi.mock("@assistant-ui/react-lexical", () => ({
  LexicalComposerInput: (props: {
    placeholder?: string;
    "aria-label"?: string;
    formatter?: unknown;
    submitMode?: string;
  }) => {
    lexicalInputProps(props);
    return (
      <textarea
        aria-label={props["aria-label"]}
        placeholder={props.placeholder}
        defaultValue={runtime.composer.text}
      />
    );
  },
}));
vi.mock("@/app/newchat/adapter/remote-chat-model-adapter", () => ({
  planRegistry: { subscribe: () => () => {}, data: null },
}));
const selectorProps = vi.hoisted(() => vi.fn());
vi.mock("@/app/newchat/ui/model-selector", () => ({
  ModelSelector: (props: unknown) => {
    selectorProps(props);
    return <button>模型</button>;
  },
}));

it("SU-AC-07 delegates parameters to the shared selector without a second effort controller", () => {
  render(
    <Composer
      models={[{ id: "1", name: "model" }]}
      selectedModelId="1"
      chatMode="execution"
      onChatModeChange={vi.fn()}
    />
  );
  const props = selectorProps.mock.lastCall?.[0];
  expect(props).not.toHaveProperty("onEffortChange");
  expect(props).not.toHaveProperty("parameterSettings");
  expect(props).toHaveProperty("parameterSettingsScopeKey");
});

it("caps the workbench model selector width so long names truncate on one row", () => {
  render(
    <Composer
      models={[{ id: "1", name: "model" }]}
      selectedModelId="1"
      chatMode="execution"
      onChatModeChange={vi.fn()}
    />
  );
  const props = selectorProps.mock.lastCall?.[0] as { className?: string };
  expect(props.className).toContain("max-w-[280px]");
  expect(props.className).not.toContain("max-w-[180px]");
});

vi.mock("@/app/newchat/ui/attachment", () => ({
  ComposerAttachments: () => <div data-testid="attachment-preview" />,
  ComposerAddAttachment: ({
    label,
    tooltip,
    icon,
  }: {
    label?: string;
    tooltip?: string;
    icon?: ReactNode;
  }) => (
    <button aria-label={tooltip ?? "附件"} title={tooltip}>
      {icon}
      {label}
    </button>
  ),
}));
const drawerProps = vi.hoisted(() => ({ knowledge: vi.fn(), skills: vi.fn() }));
vi.mock(
  "@/app/newchat/assistant-ui/conversation-knowledge-scope-modal",
  () => ({
    ConversationKnowledgeScopeModal: (props: {
      open: boolean;
      onCancel: () => void;
    }) => {
      drawerProps.knowledge(props);
      return props.open ? (
        <div role="dialog" aria-label="knowledge drawer">
          <button onClick={props.onCancel}>Cancel knowledge</button>
        </div>
      ) : null;
    },
  })
);
vi.mock("@/features/workbench/components/SkillPicker", () => ({
  SkillPicker: (props: { open: boolean; onCancel: () => void }) => {
    drawerProps.skills(props);
    return props.open ? (
      <div role="dialog" aria-label="skill drawer">
        <button onClick={props.onCancel}>Cancel skills</button>
      </div>
    ) : null;
  },
}));
vi.mock("@/app/newchat/ui/skill-file-mention", () => ({
  SkillFileMentionPopover: () => null,
}));
vi.mock("@/app/newchat/ui/directive-text", () => ({
  DirectiveChip: () => null,
}));
vi.mock("@/app/newchat/ui/skill-directives", () => ({
  combinedSkillDirectiveFormatter: {},
  skillDirectiveIconMap: {},
}));
vi.mock("@/components/chat/RuntimeMetadataEditor", () => ({
  RuntimeMetadataEditor: () => null,
}));
vi.mock("@/components/ui/tooltip", () => ({
  Tooltip: ({ children }: { children: ReactNode }) => <>{children}</>,
  TooltipTrigger: ({ children }: { children: ReactNode }) => <>{children}</>,
  TooltipContent: () => null,
}));

const capabilities: KnowledgeCapabilities = {
  agent_id: 41,
  version_no: 1,
  sources: {
    local: {
      enabled: true,
      max_select: 50,
      requires_same_embedding_model: true,
      default_summary: "",
      default_knowledge_ids: [],
      default_range_values: [],
    },
    aidp: {
      enabled: false,
      max_select: 10,
      default_summary: "",
      default_knowledge_ids: [],
      default_range_values: [],
    },
  },
};

const base = {
  models: [],
  chatMode: "execution" as const,
  onChatModeChange: vi.fn(),
  knowledgeCapabilities: capabilities,
};

const disabledKnowledgeScope: ConversationKnowledgeScope = {
  schema_version: 1,
  local: { mode: "disabled", knowledge_ids: [] },
  aidp: { mode: "disabled", kds_ids: [] },
};

it("shows the ordinary Agent chat's selected knowledge without loading its catalog", async () => {
  const onKnowledgeScopeChange = vi.fn();
  const { container } = render(
    <Composer
      {...base}
      knowledgeAgent={{
        id: 41,
        versionNo: 1,
        sources: { local: true, aidp: false },
      }}
      knowledgeScope={{
        schema_version: 1,
        local: { mode: "override", knowledge_ids: ["2", "3"] },
        aidp: { mode: "disabled", kds_ids: [] },
      }}
      knowledgePreview={{
        local: {
          disabled: false,
          knowledge_ids: ["3", "2"],
          display_names: ["Sales", "Support"],
        },
        aidp: { disabled: true, kds_ids: [], display_names: [] },
      }}
      onKnowledgeScopeChange={onKnowledgeScopeChange}
    />
  );
  const chips = container.querySelector<HTMLElement>(
    '[data-slot="composer-resources"]'
  )!;
  expect(chips).toHaveTextContent("SupportSales");
  const support = within(chips).getByText("Support").parentElement!;
  await userEvent.click(within(support).getByRole("button"));
  expect(onKnowledgeScopeChange).toHaveBeenCalledWith(
    expect.objectContaining({
      local: { mode: "override", knowledge_ids: ["3"] },
    }),
    expect.objectContaining({
      local: {
        disabled: false,
        knowledge_ids: ["3"],
        display_names: ["Sales"],
      },
    })
  );
  expect(conversationService.getKnowledgeCapabilities).not.toHaveBeenCalled();
  expect(resourceQueries.knowledge).not.toHaveBeenCalledWith(true, false);
});

it.each(["local", "aidp"] as const)(
  "restores saved %s knowledge names by ID across conversation switches",
  (source) => {
    const aidp = source === "aidp";
    deployment.enableAidpKnowledge = aidp;
    const ids = aidp
      ? ["kds-alpha", "kds-beta", "kds-missing"]
      : ["8", "9", "10"];
    const [alpha, beta, missing] = ids;
    const props = {
      ...base,
      knowledgeCapabilities: null,
      onKnowledgeScopeChange: vi.fn(),
      knowledgeAgent: aidp
        ? { id: 41, versionNo: 1, sources: { local: false, aidp: true } }
        : undefined,
      workbenchPresentation: aidp
        ? undefined
        : {
            mode: "generic_chat" as const,
            allowsSessionKnowledge: true,
            onExitCreation: vi.fn(),
            actions: null,
          },
    };
    const scope = {
      schema_version: 1 as const,
      local: {
        mode: aidp ? ("disabled" as const) : ("override" as const),
        knowledge_ids: aidp ? [] : ids,
      },
      aidp: {
        mode: aidp ? ("override" as const) : ("disabled" as const),
        kds_ids: aidp ? ids : [],
      },
    };
    const preview = {
      local: {
        disabled: aidp,
        knowledge_ids: aidp ? [] : [alpha],
        display_names: aidp ? [] : [`#${alpha}`],
      },
      aidp: {
        disabled: !aidp,
        kds_ids: aidp ? [alpha] : [],
        display_names: aidp ? [alpha] : [],
      },
    };
    const restored = (
      <Composer {...props} knowledgeScope={scope} knowledgePreview={preview} />
    );
    const empty = (
      <Composer {...props} knowledgeScope={disabledKnowledgeScope} />
    );
    const { rerender } = render(empty);
    expect(resourceQueries.knowledge).not.toHaveBeenCalledWith(true, aidp);

    rerender(restored);
    expect(screen.getByText(`#${beta}`)).toBeInTheDocument();

    resourceQueries.knowledge.mockClear();
    rerender(empty);
    resourceQueries.knowledge.mockReturnValue({
      data: [
        { id: beta, name: "Beta Documents", description: "" },
        { id: alpha, name: "Alpha Documents", description: "" },
      ],
    });
    expect(screen.queryByText("Alpha Documents")).not.toBeInTheDocument();
    expect(resourceQueries.knowledge).not.toHaveBeenCalledWith(true, aidp);

    rerender(restored);
    expect(screen.getByText("Alpha Documents")).toBeInTheDocument();
    expect(screen.getByText("Beta Documents")).toBeInTheDocument();
    expect(screen.getByText(`#${missing}`)).toBeInTheDocument();
    expect(resourceQueries.knowledge).toHaveBeenLastCalledWith(true, aidp);
    expect(conversationService.getKnowledgeCapabilities).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  }
);

const lazyKnowledgeProps = {
  ...base,
  knowledgeScope: disabledKnowledgeScope,
  knowledgeCapabilities: null,
  knowledgeAgent: {
    id: 41,
    versionNo: 1,
    sources: { local: true, aidp: false },
  },
  onKnowledgeScopeChange: vi.fn(),
};

it.each(["local", "aidp"] as const)(
  "shows named %s defaults in an inherited conversation without saving on open",
  async (source) => {
    const aidp = source === "aidp";
    const ids = aidp
      ? ["kds-alpha", "kds-beta", "kds-unavailable"]
      : ["1", "2", "3"];
    const [alpha, beta] = ids;
    deployment.enableAidpKnowledge = aidp;
    const request = vi.mocked(conversationService.getKnowledgeCapabilities);
    request.mockResolvedValue({
      ...capabilities,
      sources: {
        local: {
          ...capabilities.sources.local,
          enabled: !aidp,
          default_knowledge_ids: aidp ? [] : ids,
        },
        aidp: {
          ...capabilities.sources.aidp,
          enabled: aidp,
          default_knowledge_ids: aidp ? ids : [],
        },
      },
    });
    resourceQueries.knowledge.mockReturnValue({
      data: [
        { id: beta, name: "Beta Handbook", description: "" },
        { id: alpha, name: "Alpha Handbook", description: "" },
      ],
    });
    const save = vi.fn();
    const props = {
      ...lazyKnowledgeProps,
      knowledgeAgent: { id: 41, versionNo: 1, sources: { local: !aidp, aidp } },
      onKnowledgeScopeChange: save,
    };
    const { rerender } = render(<Composer {...props} knowledgeScope={null} />);
    expect(await screen.findByText("Alpha Handbook")).toBeVisible();
    expect(screen.getByText("Beta Handbook")).toBeVisible();
    expect(screen.queryByText(`#${ids[2]}`)).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "chat.composer.knowledgeBase" })
    ).toHaveTextContent("chat.composer.knowledgeBase2");
    expect(request).toHaveBeenCalledExactlyOnceWith(41, 1);
    expect(resourceQueries.knowledge).toHaveBeenLastCalledWith(true, aidp);
    expect(save).not.toHaveBeenCalled();

    rerender(<Composer {...props} knowledgeScope={disabledKnowledgeScope} />);
    expect(screen.queryByText("Alpha Handbook")).not.toBeInTheDocument();
    expect(resourceQueries.knowledge).toHaveBeenLastCalledWith(false, aidp);
    rerender(
      <Composer
        {...props}
        knowledgeScope={DEFAULT_CONVERSATION_KNOWLEDGE_SCOPE}
      />
    );

    const chip = screen.getByText("Alpha Handbook").parentElement!;
    await userEvent.click(within(chip).getByRole("button"));
    const override: ConversationKnowledgeScope = aidp
      ? {
          ...disabledKnowledgeScope,
          aidp: { mode: "override", kds_ids: [beta] },
        }
      : {
          ...disabledKnowledgeScope,
          local: { mode: "override", knowledge_ids: [beta] },
        };
    expect(save).toHaveBeenCalledWith(override, expect.any(Object));
    rerender(<Composer {...props} knowledgeScope={override} />);
    expect(screen.queryByText("Alpha Handbook")).not.toBeInTheDocument();
    const lastChip = screen.getByText("Beta Handbook").parentElement!;
    await userEvent.click(within(lastChip).getByRole("button"));
    expect(save).toHaveBeenLastCalledWith(
      disabledKnowledgeScope,
      expect.any(Object)
    );
  }
);

it("shows the conversation knowledge button and defers capabilities for an explicit scope", async () => {
  const request = vi.mocked(conversationService.getKnowledgeCapabilities);
  let resolveCapabilities!: (value: KnowledgeCapabilities) => void;
  request.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        resolveCapabilities = resolve;
      })
  );
  const user = userEvent.setup();
  render(<Composer {...lazyKnowledgeProps} />);
  const button = screen.getByRole("button", {
    name: "chat.composer.knowledgeBase",
  });
  expect(button).toBeEnabled();
  expect(request).not.toHaveBeenCalled();
  await user.click(button);
  expect(request).toHaveBeenCalledExactlyOnceWith(41, 1);
  expect(
    screen.getByRole("dialog", { name: "knowledge drawer" })
  ).toBeVisible();
  expect(drawerProps.knowledge).toHaveBeenLastCalledWith(
    expect.objectContaining({ capabilities: null, capabilitiesPending: true })
  );
  await act(async () => resolveCapabilities(capabilities));
  await waitFor(() =>
    expect(drawerProps.knowledge).toHaveBeenLastCalledWith(
      expect.objectContaining({ capabilities, capabilitiesPending: false })
    )
  );
  expect(resourceQueries.knowledge).not.toHaveBeenCalledWith(
    true,
    expect.any(Boolean)
  );
  expect(button).toBeVisible();
});

it.each([
  undefined,
  { local: false, aidp: false },
  { local: false, aidp: true },
])("hides unconfigured local knowledge without querying: %j", (sources) => {
  render(
    <Composer
      {...lazyKnowledgeProps}
      knowledgeAgent={{ id: 41, versionNo: 1, sources }}
    />
  );
  expect(
    screen.queryByRole("button", { name: "chat.composer.knowledgeBase" })
  ).not.toBeInTheDocument();
  expect(conversationService.getKnowledgeCapabilities).not.toHaveBeenCalled();
  expect(resourceQueries.knowledge).not.toHaveBeenCalledWith(
    true,
    expect.any(Boolean)
  );
});

it("shows configured AIDP knowledge without loading until opened", async () => {
  deployment.enableAidpKnowledge = true;
  vi.mocked(conversationService.getKnowledgeCapabilities).mockResolvedValue({
    ...capabilities,
    sources: {
      local: { ...capabilities.sources.local, enabled: false },
      aidp: { ...capabilities.sources.aidp, enabled: true },
    },
  });
  const user = userEvent.setup();
  render(
    <Composer
      {...lazyKnowledgeProps}
      knowledgeAgent={{
        id: 41,
        versionNo: 1,
        sources: { local: false, aidp: true },
      }}
    />
  );
  const button = screen.getByRole("button", {
    name: "chat.composer.knowledgeBase",
  });
  expect(conversationService.getKnowledgeCapabilities).not.toHaveBeenCalled();
  await user.click(button);
  await waitFor(() =>
    expect(
      conversationService.getKnowledgeCapabilities
    ).toHaveBeenCalledExactlyOnceWith(41, 1)
  );
  await user.click(screen.getByRole("button", { name: "Cancel knowledge" }));
  expect(button).toBeVisible();
});

it("closes lazy knowledge when configuration is removed without saving", async () => {
  vi.mocked(conversationService.getKnowledgeCapabilities).mockResolvedValue(
    capabilities
  );
  const user = userEvent.setup();
  const view = render(<Composer {...lazyKnowledgeProps} />);
  await user.click(
    screen.getByRole("button", { name: "chat.composer.knowledgeBase" })
  );
  view.rerender(
    <Composer
      {...lazyKnowledgeProps}
      knowledgeAgent={{
        id: 41,
        versionNo: 1,
        sources: { local: false, aidp: false },
      }}
    />
  );
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "chat.composer.knowledgeBase" })
  ).not.toBeInTheDocument();
  expect(lazyKnowledgeProps.onKnowledgeScopeChange).not.toHaveBeenCalled();
});

it("offers a retry without changing configuration-derived button visibility", async () => {
  const request = vi.mocked(conversationService.getKnowledgeCapabilities);
  request.mockRejectedValueOnce(new Error("offline")).mockResolvedValueOnce({
    ...capabilities,
    sources: {
      ...capabilities.sources,
      local: { ...capabilities.sources.local, enabled: false },
    },
  });
  const user = userEvent.setup();
  render(<Composer {...lazyKnowledgeProps} />);
  const button = screen.getByRole("button", {
    name: "chat.composer.knowledgeBase",
  });
  await user.click(button);
  await waitFor(() =>
    expect(drawerProps.knowledge).toHaveBeenLastCalledWith(
      expect.objectContaining({ capabilitiesUnavailable: true })
    )
  );
  expect(button).toBeVisible();
  await act(async () => {
    drawerProps.knowledge.mock.lastCall?.[0].onRetryCapabilities();
  });
  await waitFor(() => expect(request).toHaveBeenCalledTimes(2));
  expect(button).toBeVisible();
  expect(
    screen.getByRole("dialog", { name: "knowledge drawer" })
  ).toBeVisible();
  await user.click(screen.getByRole("button", { name: "Cancel knowledge" }));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(button).toBeVisible();
});

it("isolates late or mismatched knowledge capabilities when switching agents", async () => {
  const request = vi.mocked(conversationService.getKnowledgeCapabilities);
  let resolveFirst!: (value: KnowledgeCapabilities) => void;
  request
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveFirst = resolve;
        })
    )
    .mockResolvedValueOnce(capabilities);
  const user = userEvent.setup();
  const view = render(<Composer {...lazyKnowledgeProps} />);
  const getButton = () =>
    screen.getByRole("button", { name: "chat.composer.knowledgeBase" });
  await user.click(getButton());
  view.rerender(
    <Composer
      {...lazyKnowledgeProps}
      knowledgeAgent={{
        id: 42,
        versionNo: 2,
        sources: { local: true, aidp: false },
      }}
    />
  );
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(request).toHaveBeenCalledTimes(1);
  await user.click(getButton());
  await act(async () => resolveFirst(capabilities));
  await waitFor(() =>
    expect(drawerProps.knowledge).toHaveBeenLastCalledWith(
      expect.objectContaining({
        capabilities: null,
        capabilitiesUnavailable: true,
      })
    )
  );
  expect(request).toHaveBeenLastCalledWith(42, 2);
});

it.each([
  [false, true, false, true],
  [true, false, true, true],
  [false, false, true, false],
  [true, true, false, false],
  [false, false, false, false],
  [true, false, false, false],
])(
  "knowledge action follows deployment=%s local=%s aidp=%s",
  (aidp, local, remote, visible) => {
    deployment.enableAidpKnowledge = aidp;
    render(
      <Composer
        {...base}
        onKnowledgeScopeChange={vi.fn()}
        knowledgeCapabilities={{
          ...capabilities,
          sources: {
            local: { ...capabilities.sources.local, enabled: local },
            aidp: { ...capabilities.sources.aidp, enabled: remote },
          },
        }}
      />
    );
    expect(
      Boolean(
        screen.queryByRole("button", { name: "chat.composer.knowledgeBase" })
      )
    ).toBe(visible);
  }
);

it("unsupported or pending capability hides saved knowledge chips without mutating scope", () => {
  const scope = {
    schema_version: 1 as const,
    local: { mode: "override" as const, knowledge_ids: ["1"] },
    aidp: { mode: "disabled" as const, kds_ids: [] },
  };
  const save = vi.fn();
  const view = render(
    <Composer
      {...base}
      knowledgeScope={scope}
      onKnowledgeScopeChange={save}
      knowledgeCapabilities={null}
    />
  );
  expect(
    screen.queryByRole("button", { name: "chat.composer.knowledgeBase" })
  ).toBeNull();
  expect(screen.queryByLabelText("当前挂载资源")).toBeNull();
  view.rerender(
    <Composer {...base} knowledgeScope={scope} onKnowledgeScopeChange={save} />
  );
  expect(
    screen.getByRole("button", { name: "chat.composer.knowledgeBase" })
  ).toBeEnabled();
  expect(scope.local.knowledge_ids).toEqual(["1"]);
  expect(save).not.toHaveBeenCalled();
  deployment.isDeploymentReady = false;
  view.rerender(<Composer {...base} onKnowledgeScopeChange={save} />);
  expect(
    screen.queryByRole("button", { name: "chat.composer.knowledgeBase" })
  ).toBeNull();
});

it("closes the knowledge drawer on capability loss and owner change without reopening or saving", async () => {
  const save = vi.fn();
  const view = render(<Composer {...base} onKnowledgeScopeChange={save} />);
  await userEvent.click(
    screen.getByRole("button", { name: "chat.composer.knowledgeBase" })
  );
  expect(screen.getByRole("dialog")).toBeInTheDocument();
  view.rerender(
    <Composer
      {...base}
      onKnowledgeScopeChange={save}
      knowledgeCapabilities={null}
    />
  );
  expect(screen.queryByRole("dialog")).toBeNull();
  view.rerender(<Composer {...base} onKnowledgeScopeChange={save} />);
  expect(screen.queryByRole("dialog")).toBeNull();
  await userEvent.click(
    screen.getByRole("button", { name: "chat.composer.knowledgeBase" })
  );
  view.rerender(
    <Composer
      {...base}
      onKnowledgeScopeChange={save}
      knowledgeCapabilities={{ ...capabilities, agent_id: 42 }}
    />
  );
  expect(screen.queryByRole("dialog")).toBeNull();
  await userEvent.click(
    screen.getByRole("button", { name: "chat.composer.knowledgeBase" })
  );
  view.rerender(
    <Composer
      {...base}
      onKnowledgeScopeChange={save}
      knowledgeCapabilities={{ ...capabilities, agent_id: 42, version_no: 2 }}
    />
  );
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(save).not.toHaveBeenCalled();
});

it("Workbench retains knowledge selection without ordinary-chat capabilities", async () => {
  render(
    <Composer
      {...base}
      knowledgeCapabilities={null}
      onKnowledgeScopeChange={vi.fn()}
      workbenchPresentation={{
        mode: "generic_chat",
        allowsSessionKnowledge: true,
        actions: null,
        onExitCreation: vi.fn(),
      }}
    />
  );
  await userEvent.click(
    screen.getByRole("button", { name: "chat.composer.knowledgeBase" })
  );
  expect(screen.getByRole("dialog")).toBeInTheDocument();
});

it.each(["session", "published"] as const)(
  "uses the same knowledge count and lazy drawer for %s chat",
  async (kind) => {
    const request = vi.mocked(conversationService.getKnowledgeCapabilities);
    request.mockResolvedValue(capabilities);
    const onOpenChange = vi.fn();
    render(
      <Composer
        {...lazyKnowledgeProps}
        knowledgeAgent={
          kind === "published" ? lazyKnowledgeProps.knowledgeAgent : undefined
        }
        workbenchPresentation={
          kind === "session"
            ? {
                mode: "generic_chat",
                allowsSessionKnowledge: true,
                onKnowledgeOpenChange: onOpenChange,
                onExitCreation: vi.fn(),
                actions: null,
              }
            : undefined
        }
        knowledgeScope={{
          schema_version: 1,
          local: { mode: "override", knowledge_ids: ["3"] },
          aidp: { mode: "disabled", kds_ids: [] },
        }}
      />
    );
    const entry = screen.getByRole("button", {
      name: "chat.composer.knowledgeBase",
    });
    expect(entry).toHaveTextContent("chat.composer.knowledgeBase1");
    expect(screen.queryByLabelText("当前挂载资源")).not.toBeInTheDocument();
    expect(request).not.toHaveBeenCalled();
    await userEvent.click(entry);
    expect(
      screen.getByRole("dialog", { name: "knowledge drawer" })
    ).toBeVisible();
    if (kind === "session") {
      expect(onOpenChange).toHaveBeenLastCalledWith(true);
      expect(request).not.toHaveBeenCalled();
    } else {
      expect(request).toHaveBeenCalledExactlyOnceWith(41, 1);
    }
  }
);

it("discards an open drawer when the deployment source changes", async () => {
  const save = vi.fn();
  const props = {
    ...base,
    onKnowledgeScopeChange: save,
    knowledgeCapabilities: {
      ...capabilities,
      sources: {
        ...capabilities.sources,
        aidp: { ...capabilities.sources.aidp, enabled: true },
      },
    },
  };
  const view = render(<Composer {...props} />);
  await userEvent.click(
    screen.getByRole("button", { name: "chat.composer.knowledgeBase" })
  );
  deployment.enableAidpKnowledge = true;
  view.rerender(<Composer {...props} />);
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(
    screen.getByRole("button", { name: "chat.composer.knowledgeBase" })
  ).toBeEnabled();
  deployment.enableAidpKnowledge = false;
  view.rerender(<Composer {...props} />);
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(save).not.toHaveBeenCalled();
});

it("hides knowledge controls when entering a Workbench creation mode", async () => {
  const props = {
    ...base,
    onKnowledgeScopeChange: vi.fn(),
    workbenchPresentation: {
      mode: "generic_chat" as const,
      actions: null,
      onExitCreation: vi.fn(),
    },
  };
  const view = render(<Composer {...props} />);
  await userEvent.click(
    screen.getByRole("button", { name: "chat.composer.knowledgeBase" })
  );
  view.rerender(
    <Composer
      {...props}
      workbenchPresentation={{
        ...props.workbenchPresentation,
        mode: "agent_create",
      }}
    />
  );
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(
    screen.queryByRole("button", { name: "chat.composer.knowledgeBase" })
  ).toBeNull();
  view.rerender(<Composer {...props} />);
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(props.onKnowledgeScopeChange).not.toHaveBeenCalled();
});

const entryConfigurations = [
  { name: "default", props: {} },
  { name: "newchat", props: { onKnowledgeScopeChange: vi.fn() } },
  { name: "nl2agent", props: { onChatModeChange: undefined } },
  {
    name: "workbench",
    props: {
      workbenchPresentation: {
        mode: "generic_chat" as const,
        onExitCreation: vi.fn(),
        actions: null,
      },
    },
  },
];

it.each([
  ...entryConfigurations,
  { name: "nl2agent configuration", props: { configurationLayout: true } },
  { name: "debug and compare", props: { debugLayout: true } },
  {
    name: "workbench agent creation",
    props: {
      workbenchPresentation: {
        mode: "agent_create" as const,
        actions: null,
        onExitCreation: vi.fn(),
      },
    },
  },
  {
    name: "workbench skill creation",
    props: {
      workbenchPresentation: {
        mode: "skill_create" as const,
        actions: null,
        onExitCreation: vi.fn(),
      },
    },
  },
  { name: "nl2skill Lexical", props: { skillFiles: [] } },
  {
    name: "workbench skill draft Lexical",
    props: {
      skillFiles: [{ path: "scripts/test.py", content: "print(1)" }],
      workbenchPresentation: {
        mode: "skill_create" as const,
        actions: null,
        onExitCreation: vi.fn(),
      },
    },
  },
])(
  "$name has no visible hint and preserves editable drafts",
  async ({ props }) => {
    const view = render(<Composer {...base} {...props} />);
    const input = screen.getByRole("textbox", {
      name: "chat.composer.inputLabel",
    });
    expect(input).toHaveAttribute("placeholder", "");
    expect(input).toHaveValue("question");
    await userEvent.clear(input);
    expect(input).toHaveValue("");
    await userEvent.type(input, "A draft / @ reference");
    expect(input).toHaveValue("A draft / @ reference");
    expect(view.container).not.toHaveTextContent("chat.composer.placeholder");
    if ("skillFiles" in props) {
      expect(lexicalInputProps.mock.lastCall?.[0]).toMatchObject({
        formatter: {},
        submitMode: "enter",
      });
    }
  }
);

it("shares the default shell, text input, model and paper-plane send presentation across entries", () => {
  const presentation = entryConfigurations.map(({ props }) => {
    const view = render(<Composer {...base} {...props} />);
    const send = screen.getByRole("button", { name: "chat.composer.send" });
    expect(send).toHaveClass("bg-transparent", "text-muted-foreground");
    expect(send.querySelector(".lucide-send")).not.toBeNull();
    expect(view.container.querySelector("fieldset")).toHaveClass(
      "bg-card",
      "rounded-[20px]"
    );
    const result = {
      shell: view.container.querySelector("fieldset")!.className,
      input: screen.getByRole("textbox").className,
      send: send.className,
      model: selectorProps.mock.lastCall?.[0].className,
    };
    view.unmount();
    return result;
  });
  for (const entry of presentation.slice(1))
    expect(entry).toEqual(presentation[0]);
});

it.each(entryConfigurations)(
  "$name keeps empty and disabled drafts unsendable",
  ({ props }) => {
    runtime.composer.text = "  ";
    const view = render(<Composer {...base} {...props} />);
    expect(
      screen.getByRole("button", { name: "chat.composer.send" })
    ).toBeDisabled();
    runtime.composer.text = "draft";
    view.rerender(<Composer {...base} {...props} disabled />);
    expect(
      screen.getByRole("button", { name: "chat.composer.send" })
    ).toBeDisabled();
    view.rerender(<Composer {...base} {...props} />);
    expect(
      screen.getByRole("button", { name: "chat.composer.send" })
    ).toBeEnabled();
  }
);

it("omitting optional controls skips resource queries and retain model changes and cancellation", async () => {
  const changed = vi.fn();
  const view = render(
    <Composer {...base} onChatModeChange={undefined} onModelChange={changed} />
  );
  expect(resourceQueries.knowledge).not.toHaveBeenCalledWith(
    true,
    expect.any(Boolean)
  );
  expect(resourceQueries.skills).not.toHaveBeenCalled();
  expect(screen.getAllByRole("button")).toHaveLength(2);
  expect(
    screen.queryByRole("button", { name: "chat.composer.executionMode" })
  ).toBeNull();
  const props = selectorProps.mock.lastCall?.[0];
  props.onValueChange("model-b");
  expect(changed).toHaveBeenCalledExactlyOnceWith("model-b");
  runtime.thread.isRunning = true;
  view.rerender(
    <Composer {...base} onChatModeChange={undefined} onModelChange={changed} />
  );
  expect(selectorProps.mock.lastCall?.[0].disabled).toBe(true);
  await userEvent.click(
    screen.getByRole("button", { name: "chat.composer.stopGenerating" })
  );
  expect(runtime.cancel).toHaveBeenCalledOnce();
});

it("composes attachment and voice controls independently without enabling mode or resource controls", () => {
  const view = render(<Composer {...base} onChatModeChange={undefined} />);
  expect(screen.getAllByRole("button")).toHaveLength(2);
  view.rerender(
    <Composer {...base} onChatModeChange={undefined}>
      <ComposerAttachment />
    </Composer>
  );
  expect(
    screen.getByRole("button", { name: "workbench.controls.uploadAttachment" })
  ).toBeInTheDocument();
  expect(view.container.querySelector(".lucide-mic")).toBeNull();
  view.rerender(
    <Composer {...base} onChatModeChange={undefined}>
      <ComposerDictation configured={false} />
    </Composer>
  );
  expect(
    screen.queryByRole("button", {
      name: "workbench.controls.uploadAttachment",
    })
  ).toBeNull();
  expect(view.container.querySelector(".lucide-mic")).toBeNull();
  expect(resourceQueries.knowledge).not.toHaveBeenCalledWith(
    true,
    expect.any(Boolean)
  );
  expect(resourceQueries.skills).not.toHaveBeenCalled();
  expect(
    screen.queryByRole("button", { name: "chat.composer.executionMode" })
  ).toBeNull();
});

it("dictation entry stays hidden without a configured STT model but remains stoppable mid-dictation", () => {
  const view = render(<ComposerDictation configured={false} />);
  expect(view.container.querySelector(".lucide-mic")).toBeNull();
  expect(view.container.querySelector(".lucide-mic-off")).toBeNull();

  // An in-progress dictation must keep its stop control even if the model
  // configuration is removed while recording.
  runtime.composer.dictation = true;
  view.rerender(<ComposerDictation configured={false} />);
  expect(view.container.querySelector(".lucide-mic")).toBeNull();
  expect(view.container.querySelector(".lucide-mic-off")).not.toBeNull();
});

it("dictation entry renders enabled when an STT model is configured", () => {
  const view = render(<ComposerDictation configured={true} />);
  expect(
    view.container.querySelector(".lucide-mic")!.closest("button")
  ).toBeEnabled();
  expect(view.container.querySelector(".lucide-mic-off")).toBeNull();
});

it("conversation controls retain lazy resource queries and mode changes without an agent picker", async () => {
  const changed = vi.fn();
  const view = render(
    <Composer
      {...base}
      onChatModeChange={changed}
      onKnowledgeScopeChange={vi.fn()}
    />
  );
  expect(resourceQueries.knowledge).not.toHaveBeenCalledWith(
    true,
    expect.any(Boolean)
  );
  expect(resourceQueries.skills).not.toHaveBeenCalled();
  expect(
    screen.queryByRole("button", { name: "workbench.controls.agents" })
  ).toBeNull();
  await userEvent.click(
    screen.getByRole("button", { name: "chat.composer.executionMode" })
  );
  await userEvent.click(
    within(screen.getByRole("dialog")).getByRole("button", {
      name: "chat.composer.planningMode",
    })
  );
  expect(changed).toHaveBeenCalledExactlyOnceWith("planning");
  runtime.thread.isRunning = true;
  view.rerender(
    <Composer
      {...base}
      onChatModeChange={changed}
      onKnowledgeScopeChange={vi.fn()}
    />
  );
  expect(
    screen.getByRole("button", { name: "chat.composer.executionMode" })
  ).toBeDisabled();
  expect(
    screen.getByRole("button", { name: "chat.composer.knowledgeBase" })
  ).toBeDisabled();
  expect(
    screen.queryByRole("button", { name: "chat.composer.skills" })
  ).toBeNull();
  expect(
    screen.queryByRole("button", { name: "chat.composer.plus" })
  ).toBeNull();
});

it.each(["skill_create", "agent_create"] as const)(
  "%s examples appear below the Workbench composer",
  (mode) => {
    runtime.composer.text = "";
    const { container } = render(
      <Composer
        {...base}
        workbenchPresentation={{
          mode,
          onExitCreation: vi.fn(),
          actions: null,
        }}
      />
    );
    const input = container.querySelector("fieldset");
    const examples = screen.getByRole("region", {
      name:
        mode === "skill_create"
          ? "workbench.creationExamples.skillSectionLabel"
          : "workbench.creationExamples.agentSectionLabel",
    });
    expect(input).not.toBeNull();
    expect(
      input!.compareDocumentPosition(examples) &
        Node.DOCUMENT_POSITION_FOLLOWING
    ).toBeTruthy();
    expect(examples.parentElement).not.toHaveClass("absolute");
    runtime.composer.text = "question";
  }
);
it("UT-FE-WB-014 composer shows named resources above attachments and preserves toolbar counts", async () => {
  runtime.thread.isRunning = false;
  runtime.composer.attachments = [{ id: "attachment" }];
  const onChatModeChange = vi.fn();
  const onSelectAgent = vi.fn();
  const onRemoveAgent = vi.fn();
  const onRemoveSkill = vi.fn();
  const onKnowledgeScopeChange = vi.fn();
  const { container } = render(
    <Composer
      {...base}
      onChatModeChange={onChatModeChange}
      onKnowledgeScopeChange={onKnowledgeScopeChange}
      onOpenWorkbenchSkillPicker={vi.fn()}
      workbenchPresentation={{
        mode: "generic_chat",
        allowsSessionKnowledge: true,
        onExitCreation: vi.fn(),
        actions: <button>Skill 创建</button>,
      }}
      workbenchResources={{
        agents: Array.from({ length: 8 }, (_, id) => ({
          id,
          name: `Agent ${id}`,
        })),
        skills: [
          { id: 1, name: "Skill One" },
          { id: 2, name: "Skill Two" },
        ],
        onSelectAgent,
        onRemoveAgent,
        onRemoveSkill,
      }}
      knowledgeScope={{
        schema_version: 1,
        local: { mode: "override", knowledge_ids: ["3"] },
        aidp: { mode: "disabled", kds_ids: [] },
      }}
      knowledgePreview={{
        local: {
          disabled: false,
          knowledge_ids: ["3"],
          display_names: ["Sales Handbook"],
        },
        aidp: { disabled: true, kds_ids: [], display_names: [] },
      }}
    >
      <ComposerAttachment />
      <ComposerDictation configured={true} />
    </Composer>
  );
  const before = (left: Element, right: Element) =>
    expect(
      left.compareDocumentPosition(right) & Node.DOCUMENT_POSITION_FOLLOWING
    ).toBeTruthy();
  const mode = screen.getByRole("button", {
    name: "chat.composer.executionMode",
  });
  const chips = container.querySelector<HTMLElement>(
    '[data-slot="composer-resources"]'
  )!;
  const attachmentPreview = screen.getByTestId("attachment-preview");
  before(chips, attachmentPreview);
  before(attachmentPreview, screen.getByRole("textbox"));
  for (const name of ["Agent 0", "Sales Handbook", "Skill One"]) {
    const chip = within(chips).getByText(name).parentElement!;
    expect(chip.querySelector('[aria-hidden="true"] svg')).toBeInTheDocument();
    await userEvent.click(within(chip).getByRole("button"));
  }
  expect(onRemoveAgent).toHaveBeenCalledExactlyOnceWith(0);
  expect(onRemoveSkill).toHaveBeenCalledExactlyOnceWith(1);
  expect(onKnowledgeScopeChange).toHaveBeenCalledExactlyOnceWith(
    {
      schema_version: 1,
      local: { mode: "disabled", knowledge_ids: [] },
      aidp: { mode: "disabled", kds_ids: [] },
    },
    {
      local: { disabled: true, knowledge_ids: [], display_names: [] },
      aidp: { disabled: true, kds_ids: [], display_names: [] },
    }
  );
  expect(
    screen.getByRole("button", { name: "Skill 创建" })
  ).toBeInTheDocument();
  before(screen.getByRole("textbox"), mode);
  const labels = [
    "chat.composer.executionMode",
    "workbench.controls.agents",
    "chat.composer.knowledgeBase",
    "chat.composer.skills",
    "模型",
    "workbench.controls.uploadAttachment",
  ];
  for (let index = 1; index < labels.length; index++) {
    before(
      screen.getByRole("button", { name: labels[index - 1] }),
      screen.getByRole("button", { name: labels[index] })
    );
  }
  for (const [index, count] of [8, 1, 2].entries()) {
    const label = labels[index + 1];
    expect(screen.getByRole("button", { name: label })).toHaveTextContent(
      label + count
    );
  }
  const attachment = screen.getByRole("button", {
    name: "workbench.controls.uploadAttachment",
  });
  expect(attachment).toBeEnabled();
  expect(attachment.textContent).toBe("");
  expect(attachment).toHaveAttribute(
    "title",
    "workbench.controls.uploadAttachment"
  );
  expect(attachment.querySelector(".lucide-paperclip")).not.toBeNull();
  expect(
    attachment.nextElementSibling?.querySelector(".lucide-mic")
  ).not.toBeNull();
  expect(
    screen.getByRole("button", { name: "chat.composer.send" })
  ).toBeEnabled();
  const agentButton = screen.getByRole("button", {
    name: "workbench.controls.agents",
  });
  expect(agentButton?.tagName).toBe("BUTTON");
  await userEvent.click(agentButton as HTMLButtonElement);
  expect(onSelectAgent).toHaveBeenCalledOnce();
  await userEvent.click(mode);
  const choices = within(screen.getByRole("dialog"));
  expect(
    choices.getByRole("button", { name: "chat.composer.executionMode" })
  ).toBeEnabled();
  await userEvent.click(
    choices.getByRole("button", { name: "chat.composer.planningMode" })
  );
  expect(onChatModeChange).toHaveBeenCalledExactlyOnceWith("planning");
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("UT-FE-WB-015 creation composer excludes resources and keeps the draft editable when its adapter is unavailable", () => {
  runtime.thread.isRunning = false;
  render(
    <Composer
      {...base}
      workbenchPresentation={{
        mode: "skill_create",
        onExitCreation: vi.fn(),
        actions: null,
      }}
      disabled
      disabledReason="创建能力尚未接入"
    >
      <ComposerAttachment />
      <ComposerDictation configured={false} />
    </Composer>
  );
  expect(screen.queryByRole("button", { name: "Agent" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Skills" })).toBeNull();
  expect(
    screen.queryByRole("button", { name: "chat.composer.planning" })
  ).toBeNull();
  expect(
    screen.queryByRole("button", { name: "chat.composer.execution" })
  ).toBeNull();
  expect(screen.queryByRole("button", { name: /knowledgeScope/ })).toBeNull();
  expect(screen.getByRole("textbox")).toBeEnabled();
  expect(screen.getByRole("button", { name: "模型" })).toBeEnabled();
  expect(
    screen.getByRole("button", { name: "workbench.controls.uploadAttachment" })
  ).toBeEnabled();
  expect(
    screen.getByRole("button", { name: "chat.composer.send" })
  ).toBeDisabled();
  expect(screen.getByRole("status")).toHaveTextContent("创建能力尚未接入");
});

it("keeps the skill editor from sending directly on Enter during model refresh", () => {
  const view = render(<Composer {...base} skillFiles={[]} sendDisabled />);
  expect(lexicalInputProps.mock.lastCall?.[0].submitMode).toBe("none");
  view.rerender(<Composer {...base} skillFiles={[]} />);
  expect(lexicalInputProps.mock.lastCall?.[0].submitMode).toBe("enter");
});

it("holds sends while checking a saved model without locking the draft", () => {
  runtime.thread.isRunning = false;
  runtime.composer.text = "Draft";
  const view = render(<Composer {...base} sendDisabled />);
  expect(
    screen.getByRole("button", { name: "chat.composer.send" })
  ).toBeDisabled();
  expect(screen.getByRole("textbox")).toBeEnabled();
  view.rerender(<Composer {...base} />);
  expect(
    screen.getByRole("button", { name: "chat.composer.send" })
  ).toBeEnabled();
  runtime.composer.text = "question";
});

it.each([
  ["", false, true],
  ["   ", false, true],
  ["Hello", false, false],
  ["Hello", true, true],
])(
  "Workbench send state for text=%s disabled=%s",
  (text, disabled, unavailable) => {
    runtime.thread.isRunning = false;
    runtime.composer.text = text as string;
    render(
      <Composer
        {...base}
        disabled={disabled as boolean}
        workbenchPresentation={{
          mode: "generic_chat",
          allowsSessionKnowledge: true,
          onExitCreation: vi.fn(),
          actions: null,
        }}
      />
    );
    const send = screen.getByRole("button", { name: "chat.composer.send" });
    expect(send).toHaveClass(
      "bg-transparent",
      "text-muted-foreground",
      "disabled:text-muted-foreground"
    );
    expect(send.hasAttribute("disabled")).toBe(unavailable);
    expect(send.parentElement).toHaveClass("inline-flex");
    runtime.composer.text = "question";
  }
);

it("UT-FE-WB-004 stop remains reachable while running and input recovers when idle", async () => {
  runtime.thread.isRunning = true;
  runtime.cancel.mockReset();
  const { rerender } = render(<Composer {...base} />);
  await userEvent.click(
    screen.getByRole("button", { name: "chat.composer.stopGenerating" })
  );
  expect(runtime.cancel).toHaveBeenCalledOnce();
  runtime.thread.isRunning = false;
  rerender(<Composer {...base} />);
  expect(
    screen.queryByRole("button", { name: "chat.composer.stopGenerating" })
  ).toBeNull();
  expect(screen.getByRole("textbox")).toHaveValue("question");
  expect(
    screen.getByRole("button", { name: "chat.composer.send" })
  ).toBeEnabled();
});

it("hides unconnected ordinary-chat skill selection and retains knowledge cancellation", async () => {
  const save = vi.fn();
  const view = render(<Composer {...base} onKnowledgeScopeChange={save} />);
  expect(
    screen.queryByRole("button", { name: "chat.composer.skills" })
  ).toBeNull();
  expect(
    screen.queryByRole("button", { name: "chat.composer.plus" })
  ).toBeNull();
  await userEvent.click(
    screen.getByRole("button", { name: "chat.composer.knowledgeBase" })
  );
  expect(drawerProps.knowledge.mock.lastCall?.[0].presentation).toBe("drawer");
  await userEvent.click(
    screen.getByRole("button", { name: "Cancel knowledge" })
  );
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(save).not.toHaveBeenCalled();
  view.rerender(<Composer {...base} onKnowledgeScopeChange={save} disabled />);
  expect(
    screen.queryByRole("button", { name: "chat.composer.skills" })
  ).toBeNull();
});

it("retains the Workbench skill action through its existing callback", async () => {
  const open = vi.fn();
  render(
    <Composer
      {...base}
      workbenchPresentation={{
        mode: "generic_chat",
        allowsSessionKnowledge: true,
        actions: null,
        onExitCreation: vi.fn(),
      }}
      onOpenWorkbenchSkillPicker={open}
    />
  );
  await userEvent.click(
    screen.getByRole("button", { name: "chat.composer.skills" })
  );
  expect(open).toHaveBeenCalledOnce();
});

it("forwards knowledge drafts and previews, keeps failed saves open, and closes after successful retry", async () => {
  const scope = {
    schema_version: 1 as const,
    local: { mode: "override" as const, knowledge_ids: ["1"] },
    aidp: { mode: "disabled" as const, kds_ids: [] },
  };
  const save = vi
    .fn()
    .mockRejectedValueOnce(new Error("save unavailable"))
    .mockResolvedValueOnce(undefined);
  render(
    <Composer {...base} knowledgeScope={scope} onKnowledgeScopeChange={save} />
  );
  await userEvent.click(
    screen.getByRole("button", { name: "chat.composer.knowledgeBase" })
  );
  const next = { ...scope },
    preview = { local: { knowledge_ids: ["1"], display_names: ["Alpha"] } };
  await act(async () => {
    await expect(
      drawerProps.knowledge.mock.lastCall?.[0].onConfirm(next, preview)
    ).rejects.toThrow("save unavailable");
  });
  expect(
    screen.getByRole("dialog", { name: "knowledge drawer" })
  ).toBeInTheDocument();
  await act(async () => {
    await drawerProps.knowledge.mock.lastCall?.[0].onConfirm(next, preview);
  });
  expect(save).toHaveBeenLastCalledWith(next, preview);
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("ordinary chat scopes shared parameters to the active thread and locks them while running", () => {
  runtime.threads.mainThreadId = "thread-a";
  runtime.thread.isRunning = false;
  const { rerender } = render(<Composer {...base} />);
  expect(selectorProps.mock.lastCall?.[0]).toMatchObject({
    parameterSettingsScopeKey: "thread-a",
    parameterSettingsDisabled: false,
  });
  runtime.threads.mainThreadId = "thread-b";
  runtime.thread.isRunning = true;
  rerender(<Composer {...base} />);
  expect(selectorProps.mock.lastCall?.[0]).toMatchObject({
    parameterSettingsScopeKey: "thread-b",
    parameterSettingsDisabled: true,
  });
  runtime.thread.isRunning = false;
  rerender(<Composer {...base} disabled />);
  expect(selectorProps.mock.lastCall?.[0].parameterSettingsDisabled).toBe(true);
  runtime.threads.mainThreadId = "fixture-thread";
});

it("UI-SESSION-15 delegates profile preferences to the selector without a second parameter button", () => {
  render(
    <Composer
      {...base}
      conversationId={11}
      selectedModelId="42"
      models={[{ id: "42", name: "Profile model", profileSchemaVersion: 1 }]}
    />
  );
  expect(selectorProps.mock.lastCall?.[0]).toMatchObject({
    conversationId: 11,
    value: "42",
  });
  expect(
    screen.queryByRole("button", { name: "modelProfile.parameters" })
  ).not.toBeInTheDocument();
});
