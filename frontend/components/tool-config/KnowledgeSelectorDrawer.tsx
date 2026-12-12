// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useState, useMemo, useCallback, useEffect } from "react";
import { useTranslation } from "react-i18next";
import { useEmbeddingModelDialog } from "@/hooks/knowledge/useEmbeddingModelDialog";
import { KnowledgeModelMismatchModal } from "@/components/tool-config/KnowledgeModelMismatchModal";

import { Button, Empty, Select, Spin } from "antd";

import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { useGroupList } from "@/hooks/group/useGroupList";
import { KnowledgeBase } from "@/types/knowledgeBase";
import { ToolKbType, getKnowledgeBaseSourcesForTool } from "./index";
import {
  isEmbeddingModelCompatible as isEmbeddingModelCompatibleBase,
  isMultimodalConstraintMismatch as isMultimodalConstraintMismatchBase,
  getKnowledgeBaseEmbeddingIdentity,
} from "@/lib/knowledgeBaseCompatibility";
import { useModelList } from "@/hooks/model/useModelList";
import knowledgeBaseService from "@/services/knowledgeBaseService";
import log from "@/lib/logger";
import EmbeddingModelConfigDialog from "./EmbeddingModelConfigDialog";
import { ResourceDrawer } from "@/components/resource-picker/ResourceDrawer";
import { KnowledgeSelectionList } from "@/components/resource-picker/KnowledgeSelectionList";
import styles from "@/components/resource-picker/ResourcePickerDrawer.module.css";
import { formatDate, formatDateOrFallback } from "@/lib/date";
import { cn } from "@/lib/utils";

interface KnowledgeBaseSelectorProps {
  isOpen: boolean;
  onClose: () => void;
  onConfirm: (selectedKnowledgeBases: KnowledgeBase[]) => void;
  selectedIds: string[];
  toolType: ToolKbType;
  title?: string;
  maxSelect?: number;
  // Dify/iData configuration for fetching knowledge bases
  difyConfig?: {
    serverUrl?: string;
    apiKey?: string;
    userId?: string;
    knowledgeSpaceId?: string;
  };
}

interface KnowledgeSelectorDrawerProps extends KnowledgeBaseSelectorProps {
  knowledgeBases: KnowledgeBase[];
  isLoading?: boolean;
  getModelDisplayName?: (modelId: string) => string;
  onSync?: (
    toolType: string,
    difyConfig?: { serverUrl?: string; apiKey?: string }
  ) => void | Promise<void>;
  onSyncComplete?: (knowledgeBases: KnowledgeBase[]) => void;
  syncLoading?: boolean; // Loading state for sync button
  // Selection validation props
  isSelectable?: (kb: KnowledgeBase) => boolean;
  currentEmbeddingModel?: string | null;
  currentMultiEmbeddingModel?: string | null;
  currentEmbeddingModelId?: number | null;
  currentMultiEmbeddingModelId?: number | null;
  toolMultimodal?: boolean | null;
  // Dify/iData configuration for fetching knowledge bases
  difyConfig?: {
    serverUrl?: string;
    apiKey?: string;
    userId?: string;
    knowledgeSpaceId?: string;
  };
}

export default function KnowledgeSelectorDrawer({
  isOpen,
  onClose,
  onConfirm,
  selectedIds,
  toolType,
  title,
  maxSelect,
  knowledgeBases,
  isLoading = false,
  getModelDisplayName = (modelId: string) => modelId,
  onSync,
  onSyncComplete,
  syncLoading = false,
  isSelectable,
  currentEmbeddingModel = null,
  currentMultiEmbeddingModel = null,
  currentEmbeddingModelId = null,
  currentMultiEmbeddingModelId = null,
  toolMultimodal = null,
  difyConfig,
}: KnowledgeSelectorDrawerProps) {
  const { t } = useTranslation("common");
  const isAidpSearch = toolType === "aidp_search";
  const isLocalSearch = toolType === "knowledge_base_search";
  const { data: allModels = [] } = useModelList({ enabled: isLocalSearch });
  const showSourceMetadata = !isAidpSearch;
  const { user, isAuthzReady, hasPermission } = useAuthorizationContext();
  const { data: groupListData } = useGroupList(
    isAidpSearch ? (user?.tenantId ?? null) : null
  );
  const groupNameById = useMemo(
    () =>
      new Map(
        (groupListData?.groups ?? []).map((group) => [
          group.group_id,
          group.group_name,
        ])
      ),
    [groupListData]
  );

  // Memoized lookup function for model display names using the fetched model list
  const resolveModelDisplayName = useMemo(() => {
    const modelLookup = new Map<string, string>();
    allModels.forEach((model) => {
      const displayName = model.displayName || model.name || "";
      if (model.displayName) modelLookup.set(model.displayName, displayName);
      if (model.name) modelLookup.set(model.name, displayName);
      if (model.id) modelLookup.set(String(model.id), displayName);
    });
    return (modelId: string) => modelLookup.get(modelId) || modelId;
  }, [allModels]);

  const [tempSelectedIds, setTempSelectedIds] = useState<string[]>([]);
  // Search and filter state
  const [searchKeyword, setSearchKeyword] = useState("");
  const [selectedSources, setSelectedSources] = useState<string[]>([]);
  const [selectedModels, setSelectedModels] = useState<string[]>([]);
  // Model mismatch confirmation modal state
  const [pendingSelection, setPendingSelection] = useState<{
    id: string;
    kb: KnowledgeBase;
  } | null>(null);
  const [confirmModalOpen, setConfirmModalOpen] = useState(false);
  const [modelMismatchInfo, setModelMismatchInfo] = useState<{
    existingModel: string;
    newModel: string;
    existingKBName: string;
    newKBName: string;
  } | null>(null);

  // Embedding model config dialog state
  const {
    setEmbeddingModelDialogOpen,
    setEmbeddingModelDialogData,
    setEmbeddingModelDialogMismatch,
    configuringKbIds,
    setConfiguringKbIds,
    embeddingModelDialogProps,
  } = useEmbeddingModelDialog();

  // Track configured models for display - use model display name instead of ID
  const [configuredModels, setConfiguredModels] = useState<Map<string, string>>(
    new Map()
  );
  // Track index names of KBs that have been configured (so they won't be checked again)
  const [configuredKbIndexNames, setConfiguredKbIndexNames] = useState<
    Set<string>
  >(new Set());

  // Initialize selection state when modal opens
  useEffect(() => {
    if (isOpen) {
      setTempSelectedIds(selectedIds);
      setSearchKeyword("");
      setSelectedSources([]);
      setSelectedModels([]);
      setEmbeddingModelDialogOpen(false);
      setEmbeddingModelDialogData(null);
      setEmbeddingModelDialogMismatch(false);
      setConfiguringKbIds(new Set());
      setConfiguredModels(new Map());
    }
  }, [
    isOpen,
    setConfiguringKbIds,
    setEmbeddingModelDialogData,
    setEmbeddingModelDialogMismatch,
    setEmbeddingModelDialogOpen,
  ]);

  // Sync tempSelectedIds whenever selectedIds changes while modal is open
  // This ensures selected knowledge bases are always shown correctly
  // especially when URL/API key changes in the parent component
  useEffect(() => {
    if (isOpen) {
      setTempSelectedIds(selectedIds);
    }
  }, [isOpen, selectedIds]);

  // Clear selection when knowledge bases list becomes empty
  // This handles cases where the URL/API key is changed and no knowledge bases are available
  useEffect(() => {
    if (isOpen && knowledgeBases.length === 0 && selectedIds.length > 0) {
      setTempSelectedIds([]);
    }
  }, [isOpen, knowledgeBases, selectedIds]);

  // Get allowed sources for the tool type
  const allowedSources = useMemo(() => {
    return getKnowledgeBaseSourcesForTool(toolType);
  }, [toolType]);

  // Calculate available filter options based on actual knowledge bases
  const availableSources = useMemo(() => {
    const sources = new Set(knowledgeBases.map((kb) => kb.source));
    return Array.from(sources)
      .filter((source) => source && allowedSources.includes(source))
      .sort();
  }, [knowledgeBases, allowedSources]);

  const availableModels = useMemo(() => {
    if (!isLocalSearch) return [];
    const models = new Set(
      knowledgeBases
        .filter((kb) => kb.source === "nexent")
        .map((kb) => kb.embeddingModel)
    );
    return Array.from(models)
      .filter((model) => model && model !== "unknown")
      .sort();
  }, [isLocalSearch, knowledgeBases]);

  const isMultimodalConstraintMismatch = useCallback(
    (kb: KnowledgeBase) => {
      return isMultimodalConstraintMismatchBase(kb, toolMultimodal);
    },
    [toolMultimodal]
  );

  const isEmbeddingModelCompatible = useCallback(
    (kb: KnowledgeBase) => {
      return isEmbeddingModelCompatibleBase(
        kb,
        currentEmbeddingModel,
        currentMultiEmbeddingModel,
        currentEmbeddingModelId,
        currentMultiEmbeddingModelId
      );
    },
    [
      currentEmbeddingModel,
      currentMultiEmbeddingModel,
      currentEmbeddingModelId,
      currentMultiEmbeddingModelId,
    ]
  );

  // Check if a knowledge base can be selected
  const checkCanSelect = useCallback(
    (kb: KnowledgeBase): boolean => {
      // If custom isSelectable function is provided, use it
      if (isSelectable) {
        return isSelectable(kb);
      }

      // Default selection logic:
      // AIDP availability is determined by the permission-filtered backend catalog.
      if (!isAidpSearch) {
        const isEmpty =
          (kb.documentCount || 0) === 0 && (kb.chunkCount || 0) === 0;
        if (isEmpty) {
          return false;
        }
      }

      // For nexent source, check model matching against current tenant config and tool multimodal constraint.
      if (kb.source === "nexent") {
        if (isMultimodalConstraintMismatch(kb)) {
          return false;
        }
        return isEmbeddingModelCompatible(kb);
      }

      return true;
    },
    [
      isSelectable,
      isAidpSearch,
      isEmbeddingModelCompatible,
      isMultimodalConstraintMismatch,
    ]
  );

  const getModelMismatch = useCallback(
    (kb: KnowledgeBase): boolean => {
      if (kb.source !== "nexent") {
        return false;
      }

      const hasMultimodalConstraintMismatch =
        isMultimodalConstraintMismatchBase(kb, toolMultimodal);
      if (hasMultimodalConstraintMismatch) {
        return true;
      }

      return !isEmbeddingModelCompatibleBase(
        kb,
        currentEmbeddingModel,
        currentMultiEmbeddingModel,
        currentEmbeddingModelId,
        currentMultiEmbeddingModelId
      );
    },
    [
      currentEmbeddingModel,
      currentMultiEmbeddingModel,
      currentEmbeddingModelId,
      currentMultiEmbeddingModelId,
      toolMultimodal,
    ]
  );

  // Filter knowledge bases based on tool type, search, and filters
  const filteredKnowledgeBases = useMemo(() => {
    let filtered = knowledgeBases.filter((kb) => {
      // Filter by tool type source
      if (!allowedSources.includes(kb.source)) {
        return false;
      }

      // Keyword search
      const keyword = searchKeyword.trim();
      if (keyword) {
        const matchesSearch =
          kb.name.toLowerCase().includes(keyword.toLowerCase()) ||
          (kb.description &&
            kb.description.toLowerCase().includes(keyword.toLowerCase())) ||
          (kb.nickname &&
            kb.nickname.toLowerCase().includes(keyword.toLowerCase()));
        if (!matchesSearch) return false;
      }

      // Source filter
      if (
        showSourceMetadata &&
        selectedSources.length > 0 &&
        !selectedSources.includes(kb.source)
      ) {
        return false;
      }

      // Model filter
      if (
        isLocalSearch &&
        selectedModels.length > 0 &&
        !selectedModels.includes(kb.embeddingModel)
      ) {
        return false;
      }

      return true;
    });

    // Sort by update time (latest first)
    filtered = [...filtered].sort((a, b) => {
      const aTime = a.updatedAt ? new Date(a.updatedAt).getTime() : 0;
      const bTime = b.updatedAt ? new Date(b.updatedAt).getTime() : 0;
      return bTime - aTime;
    });

    return filtered;
  }, [
    knowledgeBases,
    allowedSources,
    searchKeyword,
    showSourceMetadata,
    isLocalSearch,
    selectedSources,
    selectedModels,
  ]);

  // Toggle selection (still needed for confirm)
  const toggleSelection = useCallback(
    (id: string) => {
      // Find the knowledge base
      const kb = knowledgeBases.find((k) => k.id === id);
      if (!kb) return;

      setTempSelectedIds((prev) => {
        if (prev.includes(id)) {
          // When deselecting, check if we need to clear the model filter
          const newSelected = prev.filter((itemId) => itemId !== id);
          // If no more selections, clear the model filter
          if (newSelected.length === 0) {
            setSelectedModels([]); // Clear the model filter dropdown as well
          } else {
            // Check if remaining selected nexent KBs have consistent models
            const remainingKBs = knowledgeBases.filter(
              (k) => newSelected.includes(k.id) && k.source === "nexent"
            );
            const remainingIdentities = new Set(
              remainingKBs
                .map(getKnowledgeBaseEmbeddingIdentity)
                .filter((identity): identity is string => identity !== null)
            );
            if (
              remainingIdentities.size === 1 &&
              remainingKBs[0]?.embeddingModel
            ) {
              setSelectedModels([remainingKBs[0].embeddingModel]);
            } else if (remainingIdentities.size === 0) {
              setSelectedModels([]);
            }
          }
          return newSelected;
        }

        if (!checkCanSelect(kb)) return prev;

        // Check max select limit
        if (maxSelect && prev.length >= maxSelect) {
          return prev;
        }

        // Check model consistency when adding new selection (only for nexent source)
        // Only apply model consistency check when adding nexent KBs
        const isNewKBNexent = kb.source === "nexent";

        const newKnowledgeBaseIdentity = getKnowledgeBaseEmbeddingIdentity(kb);
        if (isNewKBNexent && newKnowledgeBaseIdentity) {
          // Get existing nexent KBs from selection
          const existingNexentKBs = knowledgeBases.filter(
            (k) => prev.includes(k.id) && k.source === "nexent"
          );
          const existingNexentModelIdentities = new Set(
            existingNexentKBs
              .map(getKnowledgeBaseEmbeddingIdentity)
              .filter((identity): identity is string => identity !== null)
          );

          // If there are existing nexent selections and the new KB has a different model, show confirmation
          if (
            existingNexentModelIdentities.size > 0 &&
            !existingNexentModelIdentities.has(newKnowledgeBaseIdentity)
          ) {
            // Store the pending selection and show confirmation modal
            setModelMismatchInfo({
              existingModel: existingNexentKBs[0]?.embeddingModel || "unknown",
              newModel: kb.embeddingModel,
              existingKBName: existingNexentKBs[0]?.name || "",
              newKBName: kb.name,
            });
            setPendingSelection({ id, kb });
            setConfirmModalOpen(true);
            return prev;
          }
        }

        // Auto-filter by the selected knowledge base's embedding model
        // Only for nexent source with valid embedding model
        if (
          kb.source === "nexent" &&
          kb.embeddingModel &&
          kb.embeddingModel !== "unknown"
        ) {
          setSelectedModels([kb.embeddingModel]);
        }

        return [...prev, id];
      });
    },
    [knowledgeBases, maxSelect, checkCanSelect]
  );

  // Clear all selections
  const clearAllSelections = useCallback(() => {
    setTempSelectedIds([]);
    setSelectedModels([]); // Clear the model filter as well
  }, []);

  // Handle embedding model configuration complete
  const handleEmbeddingModelConfigComplete = useCallback(
    (indexNames: string, modelId: string, modelDisplayName?: string) => {
      // Parse comma-separated index names
      const indexNameList = indexNames.split(",").filter(Boolean);

      // Find KBs matching the index names
      const matchingKBs = knowledgeBases.filter(
        (k) =>
          indexNameList.includes(k.index_name || k.name) ||
          tempSelectedIds.includes(k.id)
      );

      // Deduplicate - keep unique KBs
      const seen = new Set<string>();
      const selectedKBs = matchingKBs.filter((kb) => {
        if (seen.has(kb.id)) return false;
        seen.add(kb.id);
        return true;
      });

      // Update the configured models map with model display name for all KBs
      if (modelDisplayName) {
        setConfiguredModels((prev) => {
          const newMap = new Map(prev);
          selectedKBs.forEach((kb) => {
            newMap.set(kb.id, modelDisplayName);
          });
          return newMap;
        });
      }

      // Track these index names as configured so they won't be checked again
      setConfiguredKbIndexNames((prev) => {
        const newSet = new Set(prev);
        indexNameList.forEach((idxName) => newSet.add(idxName.trim()));
        return newSet;
      });

      // Close the embedding model dialog first
      setEmbeddingModelDialogOpen(false);
      setEmbeddingModelDialogData(null);
      setEmbeddingModelDialogMismatch(false);
      setConfiguringKbIds(new Set());
    },
    [
      knowledgeBases,
      setConfiguringKbIds,
      setEmbeddingModelDialogData,
      setEmbeddingModelDialogMismatch,
      setEmbeddingModelDialogOpen,
      tempSelectedIds,
    ]
  );

  // Handle confirm
  const handleConfirm = useCallback(async () => {
    const selectedKBs = knowledgeBases.filter((kb) =>
      tempSelectedIds.includes(kb.id)
    );

    // Check for model mismatch among selected nexent KBs
    const nexentKBs = selectedKBs.filter((kb) => kb.source === "nexent");
    const nexentModelIds = [
      ...new Set(
        nexentKBs
          .map(getKnowledgeBaseEmbeddingIdentity)
          .filter((identity): identity is string => identity !== null)
      ),
    ];

    if (nexentModelIds.length > 1) {
      // Multiple different models - show the embedding model config dialog
      // to allow user to select a unified model
      const firstKB = nexentKBs[0];
      setEmbeddingModelDialogData({
        indexName: firstKB.index_name || firstKB.name,
        knowledgeName: `${nexentKBs.length} knowledge bases`,
      });
      setEmbeddingModelDialogMismatch(true);
      setEmbeddingModelDialogOpen(true);
      // Track all selected nexent KB index names for batch update
      setConfiguringKbIds(
        new Set(nexentKBs.map((k) => k.index_name || k.name))
      );
      return; // Wait for user to configure before confirming
    }

    // Collect all KBs that need embedding model configuration
    const kbIdsNeedingConfig: string[] = [];
    const kbNamesNeedingConfig: string[] = [];

    // Check each nexent KB that needs config
    for (const kb of selectedKBs) {
      if (kb.source !== "nexent") {
        continue;
      }

      const kbIndexName = kb.index_name || kb.name;

      // Skip if already configured (either in current session or previously)
      if (
        configuringKbIds.has(kb.id) ||
        configuredKbIndexNames.has(kbIndexName)
      ) {
        continue;
      }

      try {
        const status =
          await knowledgeBaseService.getEmbeddingModelStatus(kbIndexName);

        if (status.needs_config) {
          kbIdsNeedingConfig.push(kbIndexName);
          kbNamesNeedingConfig.push(kb.name);
        }
      } catch (error) {
        log.error("Failed to check embedding model status:", error);
        // If API fails, check if the KB might be missing model_id by checking local state
        // If embeddingModel is empty/unknown, add to list needing config
        if (!kb.embeddingModel || kb.embeddingModel === "unknown") {
          kbIdsNeedingConfig.push(kbIndexName);
          kbNamesNeedingConfig.push(kb.name);
        }
      }
    }

    // If any KBs need configuration, show the dialog with all of them
    if (kbIdsNeedingConfig.length > 0) {
      const firstIndexName = kbIdsNeedingConfig[0];
      const knowledgeBaseName =
        kbIdsNeedingConfig.length === 1
          ? kbNamesNeedingConfig[0]
          : `${kbIdsNeedingConfig.length} knowledge bases`;

      setEmbeddingModelDialogData({
        indexName: firstIndexName,
        knowledgeName: knowledgeBaseName,
      });
      setEmbeddingModelDialogMismatch(false);
      setEmbeddingModelDialogOpen(true);
      // Track all KBs that need configuration for batch update
      setConfiguringKbIds(new Set(kbIdsNeedingConfig));
      return; // Wait for user to configure before confirming
    }

    // All checks passed, proceed with confirm
    onConfirm(selectedKBs);
    onClose();
  }, [
    knowledgeBases,
    onConfirm,
    onClose,
    tempSelectedIds,
    setEmbeddingModelDialogData,
    setEmbeddingModelDialogMismatch,
    setEmbeddingModelDialogOpen,
    setConfiguringKbIds,
    configuringKbIds,
    configuredKbIndexNames,
  ]);

  // Handle cancel
  const handleCancel = useCallback(() => {
    setTempSelectedIds(selectedIds);
    // Reset embedding model dialog state to prevent it from staying open
    setEmbeddingModelDialogOpen(false);
    setEmbeddingModelDialogData(null);
    setEmbeddingModelDialogMismatch(false);
    setConfiguringKbIds(new Set());
    onClose();
  }, [
    selectedIds,
    setEmbeddingModelDialogOpen,
    setEmbeddingModelDialogData,
    setEmbeddingModelDialogMismatch,
    setConfiguringKbIds,
    onClose,
  ]);

  // Default title based on tool type
  const defaultTitle = useMemo(() => {
    const titles: Record<string, string> = {
      knowledge_base_search: t("toolConfig.knowledgeBaseSelector.title.local"),
      dify_search: t("toolConfig.knowledgeBaseSelector.title.dify"),
      datamate_search: t("toolConfig.knowledgeBaseSelector.title.datamate"),
      ragflow_search: t("toolConfig.knowledgeBaseSelector.title.ragflow"),
      idata_search: t(
        "toolConfig.knowledgeBaseSelector.title.idata",
        "选择 iData 知识库"
      ),
    };
    return (
      titles[toolType] || t("toolConfig.knowledgeBaseSelector.title.default")
    );
  }, [toolType, t]);

  const selectedIdsSet = new Set(tempSelectedIds);
  const selected = knowledgeBases
    .filter((kb) => selectedIdsSet.has(kb.id))
    .map((kb) => ({ id: kb.id, label: kb.display_name || kb.name }));
  const selectableIds = filteredKnowledgeBases
    .filter(checkCanSelect)
    .map((kb) => kb.id);
  const allSelected =
    selectableIds.length > 0 &&
    selectableIds.every((id) => selectedIdsSet.has(id));

  const handleSelectAll = (checked: boolean) => {
    if (!checked) {
      clearAllSelections();
      return;
    }

    setTempSelectedIds((previous) => {
      const selectedIds = new Set(previous);
      const newIds = selectableIds.filter((id) => !selectedIds.has(id));
      const remaining = maxSelect
        ? Math.max(0, maxSelect - previous.length)
        : undefined;
      return [
        ...previous,
        ...(remaining === undefined ? newIds : newIds.slice(0, remaining)),
      ];
    });
  };

  const handleRefresh = async () => {
    await onSync?.(toolType, difyConfig);
    onSyncComplete?.(knowledgeBases);
  };

  const canReadGroups =
    isAidpSearch && !!user && isAuthzReady && hasPermission("group:view");

  return (
    <>
      <ResourceDrawer
        open={isOpen}
        title={title || defaultTitle}
        onClose={handleCancel}
        onConfirm={() => void handleConfirm()}
        width="min(768px, 100vw)"
        bodyClassName={cn(styles.drawer, styles.knowledge)}
        searchPlaceholder={t("knowledgeBase.search.placeholder")}
        keyword={searchKeyword}
        onSearch={setSearchKeyword}
        tagFilter={
          showSourceMetadata &&
          (availableSources.length > 0 || availableModels.length > 0) ? (
            <div className="flex min-w-0 flex-wrap gap-2">
              {availableSources.length > 0 && (
                <Select
                  mode="multiple"
                  aria-label={t("knowledgeBase.filter.source.placeholder")}
                  placeholder={t("knowledgeBase.filter.source.placeholder")}
                  value={selectedSources}
                  onChange={setSelectedSources}
                  className="w-32 !max-w-full"
                  allowClear
                  maxTagCount="responsive"
                  options={availableSources.map((source) => ({
                    value: source,
                    label: t(`knowledgeBase.source.${source}`, {
                      defaultValue: source,
                    }),
                  }))}
                />
              )}
              {availableModels.length > 0 && (
                <Select
                  mode="multiple"
                  aria-label={t("knowledgeBase.filter.model.placeholder")}
                  placeholder={t("knowledgeBase.filter.model.placeholder")}
                  value={selectedModels}
                  onChange={setSelectedModels}
                  className="w-40 !max-w-full"
                  allowClear
                  maxTagCount="responsive"
                  options={availableModels.map((model) => ({
                    value: model,
                    label: getModelDisplayName(model),
                  }))}
                />
              )}
            </div>
          ) : null
        }
        selected={selected}
        onRemoveSelected={toggleSelection}
        selectedTrailing={
          selected.length ? (
            <Button type="link" size="small" onClick={clearAllSelections}>
              {t("knowledgeBase.button.clearSelection")}
            </Button>
          ) : undefined
        }
        listTitle={t("resourcePicker.list.knowledge")}
        onRefresh={onSync ? () => void handleRefresh() : undefined}
        refreshLoading={syncLoading}
        onSelectAll={handleSelectAll}
        allSelected={allSelected}
        partiallySelected={
          !allSelected && selectableIds.some((id) => selectedIdsSet.has(id))
        }
        selectAllDisabled={isLoading || selectableIds.length === 0}
      >
        {isLoading ? (
          <div className="flex justify-center py-12">
            <Spin />
          </div>
        ) : filteredKnowledgeBases.length ? (
          <KnowledgeSelectionList
            knowledgeBases={filteredKnowledgeBases}
            isAidpSearch={isAidpSearch}
            selection={{
              ids: selectedIdsSet,
              toggle: toggleSelection,
              canSelect: (kb) =>
                selectedIdsSet.has(kb.id) || checkCanSelect(kb),
            }}
            groupNamesFor={(kb) =>
              canReadGroups && kb.ingroup_permission !== "PRIVATE"
                ? (kb.group_ids ?? [])
                    .map((id) => groupNameById.get(id))
                    .filter((name): name is string => Boolean(name))
                : []
            }
            embeddingModelLabelFor={(kb) =>
              configuredModels.get(kb.id) ??
              resolveModelDisplayName(kb.embeddingModel)
            }
            additionalBadgesFor={(kb) => [
              ...(!isAidpSearch && kb.ingroup_permission === "PRIVATE"
                ? [t("knowledgeBase.ingroup.permission.PRIVATE")]
                : []),
              ...(getModelMismatch(kb)
                ? [t("knowledgeBase.tag.modelMismatch")]
                : []),
            ]}
            additionalDetailsFor={(kb) => {
              const date =
                kb.source === "idata"
                  ? formatDate(kb.createdAt)
                  : isAidpSearch || kb.documentCount > 0 || kb.chunkCount > 0
                    ? formatDateOrFallback(kb.createdAt)
                    : undefined;
              return date ? [t("knowledgeBase.tag.createdAt", { date })] : [];
            }}
          />
        ) : (
          <Empty
            description={t(
              searchKeyword.trim()
                ? "knowledgeBase.list.noResults"
                : "knowledgeBase.list.empty"
            )}
          />
        )}
      </ResourceDrawer>

      {/* Model mismatch confirmation modal */}
      <KnowledgeModelMismatchModal
        open={confirmModalOpen}
        info={modelMismatchInfo}
        onCancel={() => {
          setConfirmModalOpen(false);
          setPendingSelection(null);
          setModelMismatchInfo(null);
        }}
        onConfirm={() => {
          if (pendingSelection) {
            const model = pendingSelection.kb.embeddingModel;
            if (model && model !== "unknown") setSelectedModels([model]);
            setTempSelectedIds([pendingSelection.id]);
          }
          setConfirmModalOpen(false);
          setPendingSelection(null);
          setModelMismatchInfo(null);
        }}
      />

      {/* Embedding Model Config Dialog */}
      <EmbeddingModelConfigDialog
        {...embeddingModelDialogProps}
        onConfigComplete={handleEmbeddingModelConfigComplete}
      />
    </>
  );
}
