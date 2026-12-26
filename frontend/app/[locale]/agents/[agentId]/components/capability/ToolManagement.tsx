// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { ResourceVersions } from "@/components/evolution/ResourceVersions";
import { useState, useCallback, useMemo, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Button, Tooltip } from "antd";
import { useToolList } from "@/hooks/agent/useToolList";
import { useConfirmModal } from "@/hooks/useConfirmModal";
import { useAgentStore } from "@/stores/agentStore";
import { useAgentReadOnly } from "@/hooks/agent/useAgentReadOnly";
import { usePrefetchKnowledgeBases } from "@/hooks/useKnowledgeBaseSelector";
import { useConfig } from "@/hooks/useConfig";
import { ChevronRight, Settings, Trash2, X, AlertTriangle } from "lucide-react";
import type { Tool, ToolParam } from "@/types/agentConfig";
import { TOOL_SOURCE_TYPES } from "@/const/agentConfig";
import { isManagedKnowledgeTool } from "@/lib/managedKnowledgeTools";
import {
  getToolRemovalWarningKey,
  isMcpGrantMissing,
} from "@/lib/mcpToolGrant";
import {
  SelectedResourceRow,
  SelectedResourceTag,
} from "@/components/common/SelectedResourceRow";
import ToolConfigModal from "../../../components/capability/tool/ToolConfigModal";
import { SelectedMcpToolGroup } from "./tool/SelectedMcpToolGroup";
import { SelectedToolIcon } from "./tool/SelectedToolIcon";
import { useMergedToolParams } from "./tool/useMergedToolParams";
import {
  TOOLS_REQUIRING_EMBEDDING,
  TOOLS_REQUIRING_IMAGE_UNDERSTANDING,
  TOOLS_REQUIRING_AUDIO_UNDERSTANDING,
  TOOLS_REQUIRING_VIDEO_UNDERSTANDING,
  getToolKbType,
  getToolLabels,
  mergeCanonicalTool,
} from "../../../components/capability/tool/utils";

// --- Local tool helpers (not in utils) ---

const EMPTY_TOOLS: Tool[] = [];

function getMcpService(tool: Tool) {
  return tool.source === TOOL_SOURCE_TYPES.MCP ? tool.usage?.trim() : undefined;
}

function isToolDisabledDueToVlm(
  name: string,
  img: boolean,
  vid: boolean,
  audio: boolean
): boolean {
  if (TOOLS_REQUIRING_IMAGE_UNDERSTANDING.includes(name)) return !img;
  if (TOOLS_REQUIRING_AUDIO_UNDERSTANDING.includes(name)) return !audio;
  if (TOOLS_REQUIRING_VIDEO_UNDERSTANDING.includes(name)) return !vid;
  return false;
}

function isToolDisabledDueToEmbedding(name: string, emb: boolean): boolean {
  if (!TOOLS_REQUIRING_EMBEDDING.includes(name)) return false;
  return !emb;
}

type SourceKey = "local" | "mcp" | "langchain";
const SOURCE_META: Record<
  SourceKey,
  { sourceValue: string; label: string; dot: string; accentClass: string }
> = {
  local: {
    sourceValue: TOOL_SOURCE_TYPES.LOCAL,
    label: "toolPool.group.local",
    dot: "bg-emerald-500",
    accentClass: "bg-emerald-500/10 text-emerald-600",
  },
  mcp: {
    sourceValue: TOOL_SOURCE_TYPES.MCP,
    label: "toolPool.group.mcp",
    dot: "bg-sky-500",
    accentClass: "bg-sky-500/10 text-sky-600",
  },
  langchain: {
    sourceValue: TOOL_SOURCE_TYPES.LANGCHAIN,
    label: "toolPool.group.langchain",
    dot: "bg-violet-500",
    accentClass: "bg-violet-500/10 text-violet-600",
  },
};

interface ToolManagementProps {
  currentAgentId?: number;
  hideEmpty?: boolean;
  highFidelity?: boolean;
  addEntry?: ReactNode;
}

/** Display selected tools while retaining their existing configuration controller. */
export default function ToolManagement({
  currentAgentId,
  hideEmpty = false,
  highFidelity = false,
  addEntry,
}: ToolManagementProps) {
  const { t } = useTranslation("common");
  const { confirm } = useConfirmModal();
  const isReadOnly = useAgentReadOnly();
  const { prefetchKnowledgeBases } = usePrefetchKnowledgeBases();
  const {
    isImageUnderstandingAvailable,
    isVideoUnderstandingAvailable,
    isAudioUnderstandingAvailable,
    isEmbeddingAvailable,
  } = useConfig();

  const selectedTools = useAgentStore(
    (state) => state.editedAgent?.tools ?? EMPTY_TOOLS
  );
  const updateTools = useAgentStore((state) => state.updateTools);

  const [modalOpen, setModalOpen] = useState(false);
  const [configTool, setConfigTool] = useState<Tool | null>(null);
  const [configParams, setConfigParams] = useState<ToolParam[]>([]);
  const [collapsedCats, setCollapsedCats] = useState<Record<string, boolean>>(
    {}
  );

  // Canonical tool list (with `inputs`) — used to backfill any missing
  // fields on the stored tool object so the tool test panel always
  // operates in parsed mode and shows the manual-input toggle.
  const { availableTools, selectableTools } = useToolList({
    enabled: true,
  });

  // Tool availability is refreshed independently from the agent draft. Do not
  // persist a cleanup during initialization because it is indistinguishable
  // from a user tool edit and can race with agent switching.

  // Keep system-managed tools in the draft for persistence, but omit them from
  // the user-facing selected-tools list.
  const visibleSelectedTools = useMemo(() => {
    return selectedTools.filter((tool) => {
      if (tool.is_skill_dependency_only || isManagedKnowledgeTool(tool)) return false;
      const canonicalTool = availableTools.find(
        (availableTool: Tool) => String(availableTool.id) === String(tool.id)
      );
      return (canonicalTool ?? tool).is_user_selectable !== false;
    });
  }, [availableTools, selectedTools]);

  const selectedRows = useMemo(
    () =>
      visibleSelectedTools.map((tool) => {
        const canonical = mergeCanonicalTool(tool, availableTools);
        return {
          ...canonical,
          source: canonical.source ?? tool.source,
          usage: canonical.usage?.trim() ? canonical.usage : tool.usage,
        };
      }),
    [availableTools, visibleSelectedTools]
  );
  const selectedServices = useMemo(() => {
    const services = new Map<string, Tool[]>();
    for (const tool of selectedRows) {
      const service = getMcpService(tool);
      if (!service) continue;
      const tools = services.get(service) ?? [];
      tools.push(tool);
      services.set(service, tools);
    }
    return services;
  }, [selectedRows]);
  // The tools of each selected service that the user may still add. The tool
  // list leaves out the tools of MCP services the user holds no grant for.
  const serviceCatalog = useMemo(() => {
    const catalog = new Map<string, Tool[]>();
    for (const tool of selectableTools as Tool[]) {
      const service = getMcpService(tool);
      if (!service || !selectedServices.has(service)) continue;
      const tools = catalog.get(service) ?? [];
      tools.push(tool);
      catalog.set(service, tools);
    }
    return catalog;
  }, [selectableTools, selectedServices]);

  // --- Group by source → category ---
  const grouped = groupToolsBySource(selectedRows);

  const mergeParams = useMergedToolParams(currentAgentId);

  const openConfig = useCallback(
    async (tool: Tool, preparedParams?: ToolParam[]) => {
      const kbType = getToolKbType(tool.name);
      if (kbType) prefetchKnowledgeBases(kbType);
      const current = useAgentStore.getState().editedAgent?.tools ?? [];
      const configured = current.find(
        (t) => parseInt(t.id) === parseInt(tool.id)
      );
      const configuredTool = configured
        ? { ...tool, ...configured, initParams: configured.initParams }
        : tool;
      const toolToUse = mergeCanonicalTool(configuredTool, availableTools);
      const merged = preparedParams ?? (await mergeParams(toolToUse));
      if (
        !merged ||
        useAgentStore.getState().agentId !== (currentAgentId ?? null)
      )
        return;
      setConfigTool(toolToUse);
      setConfigParams(merged);
      setModalOpen(true);
    },
    [mergeParams, prefetchKnowledgeBases, availableTools, currentAgentId]
  );

  const removeTool = useCallback(
    (toolId: string) => {
      const agentId = useAgentStore.getState().agentId;
      const remove = () => {
        const state = useAgentStore.getState();
        if (state.agentId !== agentId || state.isReadOnly) return;
        updateTools(
          (state.editedAgent?.tools ?? []).filter((tool) => tool.id !== toolId)
        );
      };
      const tool = selectedRows.find((item) => item.id === toolId);
      const warningKey = tool ? getToolRemovalWarningKey(tool) : null;
      if (warningKey) {
        confirm({
          title: t("toolPool.remove"),
          content: t(warningKey),
          onOk: remove,
        });
      } else remove();
    },
    [confirm, selectedRows, t, updateTools]
  );

  const toggleCat = (cat: string) =>
    setCollapsedCats((p) => ({ ...p, [cat]: !p[cat] }));

  const configModal = modalOpen ? (
    <ToolConfigModal
      isOpen={modalOpen}
      onCancel={() => {
        setModalOpen(false);
        setConfigTool(null);
        setConfigParams([]);
      }}
      tool={configTool!}
      initialParams={configParams}
      selectedTool={configTool}
      showVersions={!!currentAgentId && !isReadOnly && selectedTools.some(
        t => String(t.id) === String(configTool?.id) && !t.is_skill_dependency_only
      )}
      currentAgentId={currentAgentId}
    />
  ) : null;

  if (highFidelity) {
    const renderedServices = new Set<string>();
    const getUnavailableReason = (tool: Tool) => {
      if (tool.blocked_by_denylist) return "resourceDenylist.existingBinding";
      if (isMcpGrantMissing(tool)) return "toolPool.mcpGrantMissing";
      if (tool.unavailable_reasons?.includes("mcp_model_unavailable")) {
        return "toolPool.mcpModelUnavailableTooltip";
      }
      if (
        isToolDisabledDueToVlm(
          tool.name,
          isImageUnderstandingAvailable,
          true,
          true
        )
      ) {
        return "toolPool.imageUnderstandingDisabledTooltip";
      }
      if (
        isToolDisabledDueToVlm(
          tool.name,
          true,
          isVideoUnderstandingAvailable,
          true
        )
      ) {
        return "toolPool.videoUnderstandingDisabledTooltip";
      }
      if (
        isToolDisabledDueToVlm(
          tool.name,
          true,
          true,
          isAudioUnderstandingAvailable
        )
      ) {
        return "toolPool.audioUnderstandingDisabledTooltip";
      }
      if (isToolDisabledDueToEmbedding(tool.name, isEmbeddingAvailable)) {
        return "toolPool.embeddingDisabledTooltip";
      }
    };

    return (
      <>
        <div
          data-testid="agent-selected-tool-grid"
          className="grid grid-cols-1 gap-4 @min-[640px]/agent-config:grid-cols-2"
        >
          {/* Existing MCP bindings may remain versioned after the catalog stops
              offering them for selection. Keep add/configure/remove restricted. */}
          {currentAgentId && !isReadOnly && selectedTools
            .filter((tool) =>
              tool.source === TOOL_SOURCE_TYPES.MCP &&
              !tool.is_skill_dependency_only &&
              !isManagedKnowledgeTool(tool) &&
              !visibleSelectedTools.includes(tool)
            )
            .map((tool) => (
              <SelectedResourceRow
                key={tool.id}
                name={tool.name}
                icon={<SelectedToolIcon />}
                actions={
                  <ResourceVersions
                    agent={currentAgentId}
                    kind="tool"
                    resourceId={Number(tool.id)}
                    name={tool.name}
                  />
                }
              />
            ))}
          {selectedRows.map((tool) => {
            const service = getMcpService(tool);
            if (service) {
              if (renderedServices.has(service)) return null;
              renderedServices.add(service);
              const catalog = serviceCatalog.get(service) ?? [];
              const tools = new Map(
                catalog.map((item) => [String(item.id), item])
              );
              for (const selected of selectedServices.get(service) ?? []) {
                tools.set(String(selected.id), selected);
              }
              return (
                <SelectedMcpToolGroup
                  key={`mcp-${currentAgentId}-${service}`}
                  name={service}
                  tools={Array.from(tools.values()).sort((a, b) =>
                    a.name.localeCompare(b.name)
                  )}
                  catalogIds={new Set(catalog.map((item) => String(item.id)))}
                  selectedTools={selectedTools}
                  agentId={currentAgentId}
                  isReadOnly={isReadOnly}
                  getUnavailableReason={getUnavailableReason}
                  // Saving the parameters of a binding enables the tool again,
                  // which the server refuses without a grant for its service.
                  canConfigure={(tool) => !isMcpGrantMissing(tool)}
                  onConfigure={openConfig}
                />
              );
            }
            const labels = getToolLabels(tool);
            const isModelUnavailable = tool.unavailable_reasons?.includes(
              "mcp_model_unavailable"
            );
            const isCapabilityUnavailable =
              isToolDisabledDueToVlm(
                tool.name,
                isImageUnderstandingAvailable,
                isVideoUnderstandingAvailable,
                isAudioUnderstandingAvailable
              ) ||
              isToolDisabledDueToEmbedding(tool.name, isEmbeddingAvailable);

            return (
              <SelectedResourceRow
                key={tool.id}
                data-testid={`agent-selected-tool-${tool.id}`}
                name={tool.name}
                className="shadow-none"
                icon={<SelectedToolIcon />}
                metadata={
                  <>
                    {tool.blocked_by_denylist && (
                      <SelectedResourceTag>
                        {t("resourceDenylist.existingBinding")}
                      </SelectedResourceTag>
                    )}
                    {isMcpGrantMissing(tool) && (
                      <SelectedResourceTag>
                        {t("toolPool.mcpGrantMissing")}
                      </SelectedResourceTag>
                    )}
                    {labels.slice(0, 2).map((label) => (
                      <SelectedResourceTag key={label} title={label}>
                        {label}
                      </SelectedResourceTag>
                    ))}
                    {labels.length > 2 && (
                      <SelectedResourceTag title={labels.slice(2).join(", ")}>
                        +{labels.length - 2}
                      </SelectedResourceTag>
                    )}
                  </>
                }
                actions={
                  <>
                    {isModelUnavailable ? (
                      <Tooltip title={t("toolPool.mcpModelUnavailableTooltip")}>
                        <AlertTriangle
                          size={14}
                          aria-label={t("toolPool.mcpModelUnavailableTooltip")}
                          className="mr-2 shrink-0 text-orange-400"
                        />
                      </Tooltip>
                    ) : isCapabilityUnavailable ? (
                      <AlertTriangle
                        size={14}
                        className="mr-2 shrink-0 text-orange-400"
                      />
                    ) : null}
                    <Tooltip title={t("toolPool.configure")}>
                      <Button
                        type="text"
                        size="small"
                        icon={<Settings size={14} />}
                        aria-label={`${t("toolPool.configure")} ${tool.name}`}
                        disabled={isReadOnly || isMcpGrantMissing(tool)}
                        onClick={() => openConfig(tool)}
                        className="!size-6 !shrink-0 !p-0 !text-[#777777]"
                      />
                    </Tooltip>
                    <Tooltip title={t("toolPool.remove")}>
                      <Button
                        type="text"
                        size="small"
                        icon={<Trash2 size={14} />}
                        aria-label={`${t("toolPool.remove")} ${tool.name}`}
                        disabled={isReadOnly}
                        onClick={() => removeTool(tool.id)}
                        className="!size-6 !shrink-0 !p-0 !text-[#777777] hover:!text-red-500"
                      />
                    </Tooltip>
                  </>
                }
              />
            );
          })}
          {addEntry}
        </div>
        {configModal}
      </>
    );
  }

  if (grouped.length === 0) {
    if (hideEmpty) return null;
    return (
      <div className="flex items-center justify-center rounded-lg border border-dashed border-gray-200 py-10 text-sm text-gray-400">
        {t("toolPool.noToolsSelected")}
      </div>
    );
  }

  return (
    <div className="h-full overflow-y-auto pr-1">
      <div className="mb-3 flex items-center gap-1.5">
        <span className="flex items-center gap-1.5 text-sm font-medium text-gray-700">
          {t("toolPool.selectedToolsLabel")}
          <span className="text-xs text-gray-400">
            ({visibleSelectedTools.length})
          </span>
        </span>
      </div>

      <div className="space-y-4">
        {grouped.map((src) => (
          <div key={src.key}>
            <div className="mb-2 flex items-center gap-1.5 text-xs font-medium text-gray-500">
              <span
                className={`size-1.5 rounded-full ${SOURCE_META[src.key].dot}`}
              />
              {t(SOURCE_META[src.key].label)}（{src.totalCount}）
            </div>

            <div className="space-y-3">
              {src.categories.map((cat) => {
                const catKey = `${src.key}-${cat.category}`;
                const isCollapsed = collapsedCats[catKey] ?? false;
                const accent = SOURCE_META[src.key].accentClass;

                return (
                  <div
                    key={catKey}
                    className="overflow-hidden rounded-lg border border-gray-200 bg-white"
                  >
                    <button
                      onClick={() => toggleCat(catKey)}
                      className={`flex w-full items-center gap-1.5 px-3 py-1.5 text-left transition-colors hover:bg-gray-50 ${
                        !isCollapsed ? "border-b border-gray-100" : ""
                      }`}
                    >
                      <ChevronRight
                        className={`size-3.5 shrink-0 text-gray-400 transition-transform ${!isCollapsed ? "rotate-90" : ""}`}
                      />
                      <span
                        className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${accent}`}
                      >
                        {t(cat.category)}
                      </span>
                      <span className="text-[10px] text-gray-400">
                        {cat.tools.length}
                      </span>
                    </button>

                    {!isCollapsed && (
                      <div className="divide-y divide-gray-100">
                        {cat.tools.map((tool) => {
                          const labels = getToolLabels(tool);
                          const toolUnavailableReasons =
                            tool.unavailable_reasons || [];
                          const isModelUnavailable =
                            toolUnavailableReasons.includes(
                              "mcp_model_unavailable"
                            );
                          const disabled =
                            isToolDisabledDueToVlm(
                              tool.name,
                              isImageUnderstandingAvailable,
                              isVideoUnderstandingAvailable,
                              isAudioUnderstandingAvailable
                            ) ||
                            isToolDisabledDueToEmbedding(
                              tool.name,
                              isEmbeddingAvailable
                            ) ||
                            isModelUnavailable;

                          return (
                            <div
                              key={tool.id}
                              className="group flex items-center gap-2 px-3 py-2"
                            >
                              <div className="min-w-0 flex-1">
                                <div className="flex items-center gap-2">
                                  <span
                                    className={`truncate font-mono text-xs font-medium ${isModelUnavailable ? "text-gray-400" : "text-gray-800"}`}
                                  >
                                    {tool.name}
                                  </span>
                                  {tool.blocked_by_denylist && (
                                    <SelectedResourceTag>
                                      {t("resourceDenylist.existingBinding")}
                                    </SelectedResourceTag>
                                  )}
                                  {isMcpGrantMissing(tool) && (
                                    <SelectedResourceTag>
                                      {t("toolPool.mcpGrantMissing")}
                                    </SelectedResourceTag>
                                  )}
                                  {labels.slice(0, 2).map((l) => (
                                    <span
                                      key={l}
                                      className="shrink-0 rounded bg-blue-50 px-1.5 py-0.5 text-[10px] text-blue-600"
                                    >
                                      {l}
                                    </span>
                                  ))}
                                  {labels.length > 2 && (
                                    <Tooltip title={labels.slice(2).join(", ")}>
                                      <span className="shrink-0 cursor-help rounded bg-gray-100 px-1.5 py-0.5 text-[10px] text-gray-500">
                                        +{labels.length - 2}
                                      </span>
                                    </Tooltip>
                                  )}
                                  {isModelUnavailable && (
                                    <Tooltip
                                      title={t(
                                        "toolPool.mcpModelUnavailableTooltip"
                                      )}
                                    >
                                      <AlertTriangle
                                        size={14}
                                        className="shrink-0 text-orange-400"
                                      />
                                    </Tooltip>
                                  )}
                                  {disabled && !isModelUnavailable && (
                                    <AlertTriangle
                                      size={14}
                                      className="shrink-0 text-orange-400"
                                    />
                                  )}
                                </div>
                              </div>

                              <button
                                type="button"
                                disabled={isReadOnly || isMcpGrantMissing(tool)}
                                onClick={() => openConfig(tool)}
                                className="flex size-7 shrink-0 items-center justify-center rounded-md text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-600"
                                title={t("toolPool.configure")}
                              >
                                <Settings className="size-4" />
                              </button>

                              <button
                                type="button"
                                disabled={isReadOnly}
                                onClick={() => removeTool(tool.id)}
                                className="flex size-7 shrink-0 items-center justify-center rounded-md text-transparent transition-colors hover:bg-red-50 hover:text-red-500 group-hover:text-gray-400"
                                title={t("toolPool.remove")}
                              >
                                <X className="size-4" />
                              </button>
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        ))}
      </div>

      {configModal}
    </div>
  );
}

// ─── Pure helper ─────────────────────────────────────────────────────────────

interface CatGroup {
  category: string;
  tools: Tool[];
}
interface SourceGroup {
  key: SourceKey;
  categories: CatGroup[];
  totalCount: number;
}

function groupToolsBySource(tools: Tool[]): SourceGroup[] {
  const result: SourceGroup[] = [];
  for (const [key, meta] of Object.entries(SOURCE_META) as [
    SourceKey,
    (typeof SOURCE_META)[SourceKey],
  ][]) {
    const srcTools = tools.filter((tool) => tool.source === meta.sourceValue);
    if (srcTools.length === 0) continue;
    const catMap = new Map<string, Tool[]>();
    for (const tool of srcTools) {
      const cat =
        key === "mcp"
          ? tool.usage?.trim() || "toolPool.category.other"
          : tool.category?.trim() || "toolPool.category.other";
      if (!catMap.has(cat)) catMap.set(cat, []);
      catMap.get(cat)!.push(tool);
    }
    const categories = Array.from(catMap.entries())
      .map(([cat, ts]) => ({ category: cat, tools: ts }))
      .sort((a, b) => {
        if (a.category === "toolPool.category.other") return 1;
        if (b.category === "toolPool.category.other") return -1;
        return a.category.localeCompare(b.category);
      });
    result.push({ key, categories, totalCount: srcTools.length });
  }
  return result;
}
