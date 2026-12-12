// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

// @ts-nocheck
// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';

import { Thread } from '@/app/[locale]/newchat/assistant-ui/thread';
import { TooltipProvider } from '@/components/ui/tooltip';

const composerProps = vi.hoisted(() => ({ props: null as any }));
const modelList = vi.hoisted(() => ({
  models: [] as Array<{
    id: number;
    name: string;
    displayName: string;
    connect_status: string;
  }>,
}));
const auiState = vi.hoisted(() => ({
  thread: { messages: [], isRunning: false },
  threads: { mainThreadId: null, threadItems: [] },
  message: { content: [], metadata: {}, id: undefined, index: 0, status: { type: 'complete' } },
  composer: { text: '', dictation: false },
}));

vi.mock('react-i18next', () => ({
  initReactI18next: { type: '3rdParty', init: () => undefined },
  useTranslation: () => ({
    t: (key: string, opts?: any) =>
      opts && typeof opts.defaultValue === 'string' ? opts.defaultValue : key,
    i18n: { resolvedLanguage: 'zh', language: 'zh' },
  }),
}));

vi.mock('antd', () => {
  const message = { error: vi.fn(), success: vi.fn(), warning: vi.fn(), info: vi.fn(), loading: vi.fn() };
  return {
    App: { useApp: () => ({ message }) },
    Typography: new Proxy({}, { get: () => (props: any) => props.children }),
    message,
  };
});

vi.mock('react-shiki', () => ({
  useShikiHighlighter: () => ({
    isLoading: false,
    error: null,
    html: '',
  }),
}));

vi.mock('@assistant-ui/react', () => {
  const passthrough = (props: any) =>
    typeof props.children === 'function' ? props.children({}) : props.children;
  const primitives = new Proxy({}, { get: () => passthrough });
  const viewport = {
    subscribe: () => () => {},
    getState: () => ({ isAtBottom: true, scrollToBottom: vi.fn() }),
  };
  return {
    ThreadPrimitive: primitives,
    MessagePrimitive: primitives,
    ActionBarPrimitive: primitives,
    ActionBarMorePrimitive: primitives,
    ErrorPrimitive: primitives,
    AuiIf: passthrough,
    groupPartByType: () => [],
    unstable_defaultDirectiveFormatter: () => null,
    useAui: () => ({
      composer: () => ({ setText: () => {} }),
      modelContext: () => ({ register: () => {} }),
    }),
    useAuiState: (selector: any) => selector(auiState),
    useThreadViewportStore: () => viewport,
  };
});

vi.mock('@/hooks/model/useModelList', () => ({
  useModelList: () => ({ models: modelList.models }),
}));

vi.mock('@/app/[locale]/newchat/assistant-ui/composer', () => ({
  Composer: (props: any) => {
    composerProps.props = props;
    return null;
  },
}));

vi.mock('@/app/[locale]/newchat/ui/sources-panel', () => ({
  SourcesPanel: () => null,
}));

// These cases exercise Thread model selection, not the Markdown runtime.
vi.mock('@/app/[locale]/newchat/ui/markdown-text', () => ({
  MarkdownText: () => null,
}));

vi.mock('@assistant-ui/react-markdown', () => ({
  MarkdownTextPrimitive: () => null,
  unstable_memoizeMarkdownComponents: (components: any) => components,
  useIsMarkdownCodeBlock: () => false,
}));

vi.mock('@/app/[locale]/newchat/ui/shiki-highlighter', () => ({
  SyntaxHighlighter: () => null,
}));

const mAvailable = (id: number, name: string) => ({
  id,
  name,
  displayName: name,
  type: 'llm',
  connect_status: 'available',
});
const mUnavailable = (id: number, name: string) => ({
  id,
  name,
  displayName: name,
  type: 'llm',
  connect_status: 'unavailable',
});

const m1 = mAvailable(1, 'm1');
const m2 = mUnavailable(2, 'm2');
const m3 = mAvailable(3, 'm3');

const baseAgent = (overrides: Record<string, unknown> = {}) => ({
  id: 'agent-1',
  agent_id: 1,
  name: 'agent-1',
  display_name: 'Agent 1',
  description: 'test',
  ...overrides,
});

const noop = () => {};

function renderThread(agent: any, extra: Record<string, unknown> = {}) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: React.PropsWithChildren) => (
    <QueryClientProvider client={queryClient}>
      <TooltipProvider>{children}</TooltipProvider>
    </QueryClientProvider>
  );
  return render(
    <Thread agent={agent} chatMode='planning' onChatModeChange={noop} {...extra} />,
    { wrapper },
  );
}

describe('explicit model invalidation contract', () => {
  it('UT-FE-AUTO-ED44D96A53903DD0 keeps the selected outlet until the catalog removes it', () => {
    const agent = baseAgent({
      model_ids: [1, 2, 3],
      model_names: ['模型A', '模型B', '模型C'],
    });
    modelList.models = [m1, mAvailable(2, 'm2'), m3];
    const { rerender } = renderThread(agent);
    act(() => composerProps.props.onModelChange('2'));
    rerender(<Thread agent={agent} chatMode='planning' onChatModeChange={noop} />);
    expect(composerProps.props.selectedModelId).toBe('2');

    modelList.models = [m1, mUnavailable(2, 'm2'), m3];
    rerender(<Thread agent={agent} chatMode='planning' onChatModeChange={noop} />);
    expect(composerProps.props.models.map((model: any) => model.id)).toEqual(['1', '2', '3']);
    expect(composerProps.props.models.find((model: any) => model.id === '2').connectStatus).toBe('unavailable');
    expect(composerProps.props.selectedModelId).toBe('2');
    expect(composerProps.props.disabled).toBe(false);

    modelList.models = [m1, m3];
    rerender(<Thread agent={agent} chatMode='planning' onChatModeChange={noop} />);
    expect(composerProps.props.models.map((model: any) => model.id)).toEqual(['1', '3']);
    expect(composerProps.props.selectedModelId).toBe('');
    expect(composerProps.props.disabled).toBe(true);
    modelList.models = [];
    rerender(<Thread agent={agent} chatMode='planning' onChatModeChange={noop} />);
    expect(composerProps.props.models).toEqual([]);
    expect(composerProps.props.selectedModelId).toBe('');
    expect(composerProps.props.disabled).toBe(true);
  });
});

// Document preview is outside this case's component contract.
vi.mock("@/components/common/rawStreamPreviewViewer", () => ({ RawStreamPreviewViewer: () => null }));

vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({ user: { id: "component-user", tenantId: "component-tenant" } }),
}));
