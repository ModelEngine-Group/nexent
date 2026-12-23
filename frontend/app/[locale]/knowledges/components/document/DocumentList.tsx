// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import React, {
  useState,
  useRef,
  forwardRef,
  useImperativeHandle,
  useEffect,
  useMemo,
  useCallback,
} from "react";
import { useTranslation } from "react-i18next";

import {
  Alert,
  Input,
  Button,
  App,
  Card,
  Select,
  Progress,
  Spin,
  Tabs,
  Tooltip,
  Pagination,
  Popover,
} from "antd";
const { TextArea } = Input;
import { ReloadOutlined } from "@ant-design/icons";
import {
  Clock3,
  Cpu,
  FileText,
  FolderOpen,
  HardDrive,
  Layers,
  Search,
  Sparkles,
  Trash2,
  Upload,
  AlertCircle,
  Settings2,
  Tag,
} from "lucide-react";
import { NAME_CHECK_STATUS } from "@/const/agentConfig";
import { MarkdownRenderer } from "@/components/common/markdownRenderer";
import { FilePreviewDrawer } from "@/components/common/filePreviewDrawer";

import {
  UI_CONFIG,
  COLUMN_WIDTHS,
  DOCUMENT_NAME_CONFIG,
  LAYOUT,
  DOCUMENT_STATUS,
  KNOWLEDGE_BASE_MAX_FILE_SIZE_MB,
} from "@/const/knowledgeBase";
import { FrequencyOption } from "@/const/scheduler";
import knowledgeBaseService from "@/services/knowledgeBaseService";
import { modelService } from "@/services/modelService";
import { getTenantDefaultGroupId } from "@/services/groupService";
import {
  extractObjectNameFromUrl,
  storageService,
} from "@/services/storageService";
import type { GrantDraft } from "@/types/resourceGrant";
import ResourceAccessSettings from "@/components/common/resource-grant/ResourceAccessSettings";
import type { Document, KnowledgeBase } from "@/types/knowledgeBase";
import { useFilePreviewDisabled } from "@/hooks/useFilePreviewDisabled";
import type { KBQuotaStatus } from "@/types/quota";
import type {
  TagDocumentPredicate,
  TagDocumentBatchStatusEntry,
} from "@/types/tagManagement";
import { ModelOption } from "@/types/modelConfig";
import { formatFileSize } from "@/lib/utils";
import { formatDateOrFallback } from "@/lib/date";
import { getKnowledgeBaseQuotaDisplay } from "@/lib/knowledgeBaseQuota";
import { unwrapKnowledgeBaseSummary } from "@/lib/knowledgeBaseSummary";
import log from "@/lib/logger";
import { useConfig } from "@/hooks/useConfig";
import { useGroupDetails, useGroupList } from "@/hooks/group/useGroupList";

import DocumentStatus from "./DocumentStatus";
import DocumentChunk from "./DocumentChunk";
import UploadArea, { type UploadAreaRef } from "../upload/UploadArea";
import UploadFormatsPopover from "../upload/UploadFormatsPopover";
import ResourceTagAssignmentModal from "@/components/tag/ResourceTagAssignmentModal";
import TagChips from "@/components/tag/TagChips";
import TagDefinitionManagementModal from "@/components/tag/TagDefinitionManagementModal";
import GroupedTagFilter from "@/components/tag/GroupedTagFilter";
import KnowledgeBaseDetailTags from "../knowledge/KnowledgeBaseDetailTags";
import KnowledgeBaseDetailTitle from "../knowledge/KnowledgeBaseDetailTitle";
import KnowledgeBaseAccessCard from "../knowledge/KnowledgeBaseAccessCard";
import KnowledgeBaseCreateSettings from "../knowledge/KnowledgeBaseCreateSettings";

import { useTagDefinitions, useTagLibraries } from "@/hooks/useTagManagement";
import { tagManagementApi } from "@/services/tagManagementService";
import { useDocumentContext } from "../../contexts/DocumentContext";

import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { Can } from "@/components/permission/Can";

interface DocumentListProps {
  documents: Document[];
  onDelete: (id: string, fileId?: string) => void;
  // Knowledge base source, e.g. "nexent" or "datamate"
  knowledgeBaseSource?: string;
  // User-facing knowledge base name (display name)
  knowledgeBaseName?: string;
  catalogKnowledgeBase?: KnowledgeBase;
  onDeleteKnowledgeBase?: () => void;
  onCatalogKnowledgeBaseChange?: (knowledgeBase: KnowledgeBase) => void;
  onCatalogRefresh?: () => void;
  onAccessLost?: () => void;
  // Internal knowledge base ID / Elasticsearch index name
  knowledgeBaseId?: string;
  modelMismatch?: boolean;
  currentModel?: string;
  knowledgeBaseModel?: string;
  embeddingModelInfo?: string;
  isCreatingMode?: boolean;
  onNameChange?: (name: string) => void;
  hasDocuments?: boolean;
  isNewlyCreatedAndWaiting?: boolean; // New prop to track newly created KB waiting for documents
  onChunkCountChange?: () => void; // Callback when chunk count changes
  onRefresh?: () => void;

  // Group permission and user groups for create mode
  grant?: GrantDraft;
  onGrantChange?: (grant: GrantDraft | undefined) => void;
  ingroupPermission?: string;
  onIngroupPermissionChange?: (value: string) => void;
  selectedGroupIds?: number[];
  onSelectedGroupIdsChange?: (values: number[]) => void;
  // Embedding model for create mode
  availableEmbeddingModels?: ModelOption[];
  selectedEmbeddingModel?: string;
  onEmbeddingModelChange?: (value: string) => void;
  onEditEmbeddingModel?: (model: ModelOption) => void;
  isMultimodal?: boolean;
  quotaLimitBytes?: number | null;
  onQuotaLimitBytesChange?: (value: number | null) => void;
  quotaStatus?: KBQuotaStatus;
  onMultimodalChange?: (value: boolean) => void;
  permission?: string; // User's permission for this knowledge base (READ_ONLY, EDIT, etc.)
  preserveSourceFile?: boolean;
  onPreserveSourceFileChange?: (value: boolean) => void;

  // Auto-summary frequency
  summaryFrequency?: string | null;
  onSummaryFrequencyChange?: (frequency: string | null) => void;

  // Upload related props
  isDragging?: boolean;
  onDragOver?: (e: React.DragEvent) => void;
  onDragLeave?: (e: React.DragEvent) => void;
  onDrop?: (e: React.DragEvent) => void;
  onFileSelect: (files: File[]) => void;
  selectedFiles?: File[];
  onUpload?: (files: File[]) => Promise<void>;
  isUploading?: boolean;
  // Tenant storage quota, derived by the parent so this view never re-reads it.
  uploadStorageBlocked?: boolean;
  uploadStorageBlockedMessage?: string;
}

export interface DocumentListRef {
  uppy: any;
}

const DocumentListContainer = forwardRef<DocumentListRef, DocumentListProps>(
  (
    {
      documents,
      onDelete,
      knowledgeBaseSource = "",
      knowledgeBaseId = "",
      knowledgeBaseName = "",
      catalogKnowledgeBase,
      onDeleteKnowledgeBase,
      onCatalogKnowledgeBaseChange,
      onCatalogRefresh,
      onAccessLost,
      modelMismatch = false,
      currentModel = "",
      knowledgeBaseModel = "",
      embeddingModelInfo = "",
      isCreatingMode = false,
      onNameChange,
      hasDocuments = false,
      isNewlyCreatedAndWaiting = false, // New prop
      onChunkCountChange,
      onRefresh,
      // Group permission and user groups for create mode
      grant,
      onGrantChange,
      ingroupPermission,
      onIngroupPermissionChange,
      selectedGroupIds,
      onSelectedGroupIdsChange,
      // Embedding model for create mode
      availableEmbeddingModels,
      selectedEmbeddingModel,
      onEmbeddingModelChange,
      // v2.6.0: per-KB embedding model params override
      onEditEmbeddingModel,
      isMultimodal = false,
      onMultimodalChange,
      permission,
      preserveSourceFile = true,
      onPreserveSourceFileChange,
      quotaLimitBytes = null,
      onQuotaLimitBytesChange,
      quotaStatus,
      // Auto-summary frequency
      summaryFrequency,
      onSummaryFrequencyChange,

      // Upload related props
      isDragging = false,
      onDragOver,
      onDragLeave,
      onDrop,
      onFileSelect,
      selectedFiles = [],
      onUpload,
      isUploading = false,
      uploadStorageBlocked = false,
      uploadStorageBlockedMessage,
    },
    ref
  ) => {
    const { message } = App.useApp();
    const uploadAreaRef = useRef<any>(null);
    const detailUploadRef = useRef<UploadAreaRef>(null);
    const [isFileOverList, setIsFileOverList] = useState(false);
    const isDataMate = (knowledgeBaseSource || "").toLowerCase() === "datamate";
    const { state: docState } = useDocumentContext();
    const isFetchingDocuments = knowledgeBaseId
      ? Boolean(docState.loadingKbIds?.has(knowledgeBaseId))
      : false;
    const documentLoadError = knowledgeBaseId
      ? docState.loadErrorsByKbId?.[knowledgeBaseId]
      : undefined;
    const { modelConfig } = useConfig();
    const { user, getAccessibleGroupIds } = useAuthorizationContext();
    const tenantId = user?.tenantId || null;

    // Fetch tenant groups and limit selections to accessible groups (all for admin roles).
    const { data: groupData } = useGroupList(tenantId);
    const accessibleGroupIds = useMemo(
      () => getAccessibleGroupIds(),
      [getAccessibleGroupIds]
    );
    const { groups } = useGroupDetails(
      groupData?.groups ?? [],
      accessibleGroupIds
    );

    // Preview drawer state

    const [selectedFile, setSelectedFile] = useState<{
      objectName: string;
      fileName: string;
      fileType?: string;
      fileSize?: number;
    } | null>(null);
    const handlePreviewClose = useCallback(() => {
      setSelectedFile(null);
    }, []);

    // Use fixed height instead of percentage
    const uploadHeight = UI_CONFIG.UPLOAD_COMPONENT_HEIGHT;
    const groupsEdited = useRef(false);
    const [assignDocId, setAssignDocId] = useState<string | null>(null);
    // Tag metadata is only read after the user opens a tag-related UI.
    const [tagsUiRequested, setTagsUiRequested] = useState(false);
    const {
      data: tagLibraries,
      loading: tagLibrariesLoading,
      error: tagLibrariesError,
      refresh: refreshTagLibraries,
    } = useTagLibraries({ enabled: tagsUiRequested });
    const documentLibrary =
      tagLibraries?.find((lib) => lib.bucket_key === "knowledge_content") ??
      null;
    const {
      data: assignDefinitions,
      loading: assignDefinitionsLoading,
      error: assignDefinitionsError,
      refresh: refreshAssignDefinitions,
    } = useTagDefinitions(documentLibrary?.bucket_id ?? null, {
      enabled: tagsUiRequested,
    });
    const [documentPage, setDocumentPage] = useState(1);
    const [documentPageSize, setDocumentPageSize] = useState(10);
    const [documentSearch, setDocumentSearch] = useState("");
    const [chunkDocumentId, setChunkDocumentId] = useState<string>();

    const [tagManagementOpen, setTagManagementOpen] = useState(false);
    const [documentPredicates, setDocumentPredicates] = useState<
      TagDocumentPredicate[]
    >([]);
    const [documentBatchStatus, setDocumentBatchStatus] = useState<
      TagDocumentBatchStatusEntry[]
    >([]);
    const assignedDocumentTags = useMemo(
      () => documents.flatMap((document) => document.tags ?? []),
      [documents]
    );
    const loadDocumentTagCounts = useCallback(async () => {
      const counts = new Map<number, number>();
      for (const document of documents) {
        const valueIds = new Set(
          document.tags?.map(({ value_id }) => value_id)
        );
        for (const valueId of valueIds) {
          counts.set(valueId, (counts.get(valueId) ?? 0) + 1);
        }
      }
      return counts;
    }, [documents]);

    const activeDocumentIds = useMemo(() => {
      if (documentPredicates.length === 0) return null;
      return new Set(documentBatchStatus.map((entry) => entry.document_id));
    }, [documentBatchStatus, documentPredicates]);

    const projectionByDocument = useMemo(() => {
      const map = new Map<string, TagDocumentBatchStatusEntry>();
      for (const entry of documentBatchStatus) {
        map.set(entry.document_id, entry);
      }
      return map;
    }, [documentBatchStatus]);

    // A new knowledge base or a new tag filter starts from the first page.
    useEffect(() => {
      setDocumentPage(1);
    }, [knowledgeBaseId, documentPredicates]);

    // Batch-fetch document tag assignment and projection status for the
    // currently visible knowledge base. Local documents do not need the tag
    // metadata to render their projection badges.
    useEffect(() => {
      const visibleIds = documents.map((doc) => doc.id);
      if (
        isCreatingMode ||
        !knowledgeBaseId ||
        visibleIds.length === 0 ||
        (isDataMate && !documentLibrary)
      ) {
        setDocumentBatchStatus([]);
        return;
      }
      let cancelled = false;
      const timeoutId = window.setTimeout(() => {
        const readStatus = async () => {
          const documentIds = documentPredicates.length
            ? visibleIds
            : visibleIds.slice(0, 200);
          const entries: TagDocumentBatchStatusEntry[] = [];
          for (
            let offset = 0;
            offset < documentIds.length && !cancelled;
            offset += 200
          ) {
            const batch = await tagManagementApi.getDocumentBatchStatus(
              {
                provider: "local",
                knowledgeBaseId,
                documentIds: documentIds.slice(offset, offset + 200),
              },
              documentPredicates
            );
            entries.push(...batch);
          }
          return entries;
        };
        void readStatus()
          .then((entries) => {
            if (!cancelled) setDocumentBatchStatus(entries);
          })
          .catch((error) => {
            if (!cancelled) {
              log.error("Failed to load document tag status:", error);
              setDocumentBatchStatus([]);
            }
          });
      }, 250);
      return () => {
        cancelled = true;
        window.clearTimeout(timeoutId);
      };
    }, [
      documentLibrary,
      documentPredicates,
      documents,
      isCreatingMode,
      isDataMate,
      knowledgeBaseId,
    ]);

    // Sort documents by create_time (latest first)
    const sortedDocuments = React.useMemo(
      () =>
        [...documents].sort((a, b) => {
          const aTime = new Date(a.create_time).getTime();
          const bTime = new Date(b.create_time).getTime();
          const safeA = Number.isNaN(aTime) ? 0 : aTime;
          const safeB = Number.isNaN(bTime) ? 0 : bTime;
          return safeB - safeA;
        }),
      [documents]
    );

    // Get file icon
    const getFileIcon = (type: string): string => {
      switch (type.toLowerCase()) {
        case "pdf":
          return "📄";
        case "word":
          return "📝";
        case "excel":
          return "📊";
        case "powerpoint":
          return "📑";
        default:
          return "📃";
      }
    };

    // Build model mismatch info
    const getMismatchInfo = (): string => {
      if (embeddingModelInfo) return embeddingModelInfo;
      if (currentModel && knowledgeBaseModel) {
        return t("document.modelMismatch.withModels", {
          currentModel,
          knowledgeBaseModel,
        });
      }
      return t("document.modelMismatch.general");
    };

    // Expose uppy instance to parent component
    useImperativeHandle(ref, () => ({
      uppy: uploadAreaRef.current?.uppy,
    }));
    const showSummary =
      !isCreatingMode &&
      !isDataMate &&
      Boolean(catalogKnowledgeBase && knowledgeBaseId);
    const [showChunk, setShowChunk] = React.useState(false);
    const [nameStatus, setNameStatus] = useState<string>("available");
    const [summary, setSummary] = useState("");
    const [savedSummary, setSavedSummary] = useState("");
    const [isLoadingSummary, setIsLoadingSummary] = useState(showSummary);
    const [isSummarizing, setIsSummarizing] = useState(false);
    const [isSaving, setIsSaving] = useState(false);
    const [summarySaveFailed, setSummarySaveFailed] = useState(false);
    const summarySavePending = useRef(false);
    const [selectedModel, setSelectedModel] = useState<number>(0);
    const [availableModels, setAvailableModels] = useState<ModelOption[]>([]);
    const [isLoadingModels, setIsLoadingModels] = useState(false);
    const [frequencyOptions, setFrequencyOptions] = useState<FrequencyOption[]>(
      []
    );
    const { t } = useTranslation();
    // When the deployment disables file previews, the action downloads instead.
    const filePreviewDisabled = useFilePreviewDisabled();
    const {
      hasQuota,
      totalCapacity: quotaTotal,
      usagePercent: quotaUsagePercent,
    } = getKnowledgeBaseQuotaDisplay(quotaStatus, t);
    const documentListClassName = isCreatingMode
      ? "w-full"
      : "relative min-w-0";

    // Determine if user has read-only permission
    const isReadOnlyMode = permission === "READ_ONLY";
    useEffect(() => {
      if (!showSummary || summary === savedSummary || isReadOnlyMode || isSummarizing) {
        return;
      }
      const preventDraftLoss = (event: BeforeUnloadEvent) => {
        event.preventDefault();
        event.returnValue = "";
      };
      window.addEventListener("beforeunload", preventDraftLoss);
      return () => window.removeEventListener("beforeunload", preventDraftLoss);
    }, [showSummary, summary, savedSummary, isReadOnlyMode, isSummarizing]);
    const supportsListUpload =
      !isCreatingMode && !showChunk && !isDataMate && !isReadOnlyMode;
    const showDropOverlay =
      isFileOverList && supportsListUpload && !isUploading;

    const handleDocumentDrag = (event: React.DragEvent<HTMLDivElement>) => {
      if (!supportsListUpload || !event.dataTransfer.types.includes("Files")) {
        return;
      }

      event.preventDefault();
      event.stopPropagation();
      const canDrop = detailUploadRef.current?.canUpload ?? false;
      event.dataTransfer.dropEffect = canDrop ? "copy" : "none";
      setIsFileOverList(canDrop);
    };

    const handleDocumentDragLeave = (
      event: React.DragEvent<HTMLDivElement>
    ) => {
      if (
        event.relatedTarget instanceof Node &&
        event.currentTarget.contains(event.relatedTarget)
      ) {
        return;
      }
      setIsFileOverList(false);
    };

    const handleDocumentDrop = (event: React.DragEvent<HTMLDivElement>) => {
      const files = Array.from(event.dataTransfer.files);
      setIsFileOverList(false);
      if (!files.length) return;

      event.preventDefault();
      if (!supportsListUpload) return;

      event.stopPropagation();
      void detailUploadRef.current?.uploadDroppedFiles(files).catch(() => {
        // The upload handler reports the error to the user.
      });
    };
    const canToggleMultimodal =
      isCreatingMode && typeof onMultimodalChange === "function";

    // The select value combines the display name and model type.
    const selectedEmbeddingModelOption = React.useMemo<
      ModelOption | undefined
    >(() => {
      if (!selectedEmbeddingModel || !availableEmbeddingModels)
        return undefined;
      const delimiterIndex = selectedEmbeddingModel.lastIndexOf("::");
      if (delimiterIndex < 0) return undefined;
      const displayName = selectedEmbeddingModel.slice(0, delimiterIndex);
      const modelType = selectedEmbeddingModel.slice(delimiterIndex + 2);
      return availableEmbeddingModels.find(
        (m) => m.displayName === displayName && m.type === modelType
      );
    }, [selectedEmbeddingModel, availableEmbeddingModels]);

    // Initialize default group ID when entering create mode
    React.useEffect(() => {
      if (
        !isCreatingMode ||
        !tenantId ||
        !onSelectedGroupIdsChange ||
        groupsEdited.current
      )
        return;
      let active = true;
      void getTenantDefaultGroupId(tenantId)
        .then((defaultGroupId) => {
          if (
            active &&
            !groupsEdited.current &&
            defaultGroupId &&
            accessibleGroupIds.includes(defaultGroupId)
          ) {
            onSelectedGroupIdsChange([defaultGroupId]);
          }
        })
        .catch((error) =>
          log.error("Failed to get tenant default group:", error)
        );
      return () => {
        active = false;
      };
    }, [
      isCreatingMode,
      tenantId,
      accessibleGroupIds,
      onSelectedGroupIdsChange,
    ]);

    const embeddingModelsForOptions = availableEmbeddingModels || [];
    const availableEmbeddingModelKeys = new Set(
      embeddingModelsForOptions
        .filter((model) => model.connect_status === "available")
        .map((model) => `${model.displayName}::${model.type}`)
    );
    const isEmbeddingModelSelectable = (model: ModelOption): boolean => {
      if (model.connect_status === "available") return true;
      if (model.type === "embedding") {
        return availableEmbeddingModelKeys.has(
          `${model.displayName}::multi_embedding`
        );
      }
      if (model.type === "multi_embedding") {
        return availableEmbeddingModelKeys.has(
          `${model.displayName}::embedding`
        );
      }
      return false;
    };

    // Load frequency options from backend API
    useEffect(() => {
      const loadFrequencyOptions = async () => {
        if (showSummary && frequencyOptions.length === 0) {
          try {
            const options =
              await knowledgeBaseService.fetchSummaryFrequencyOptions();
            setFrequencyOptions(options);
          } catch (error) {
            log.error("Failed to load frequency options:", error);
            // Fallback to default options if API fails
            setFrequencyOptions([
              {
                value: "disabled",
                label: t("knowledgeBase.tag.autoSummary.off"),
              },
            ]);
          }
        }
      };
      loadFrequencyOptions();
    }, [showSummary, frequencyOptions.length, t]);

    // Load available models when showing detail
    useEffect(() => {
      const loadModels = async () => {
        if (showSummary && availableModels.length === 0) {
          setIsLoadingModels(true);
          try {
            const models = (await modelService.getLLMModels()).filter(
              (model) => model.connect_status === "available"
            );
            setAvailableModels(models);

            // Determine initial selection order:
            // 1) Knowledge base's own configured model (server-side config)
            // 2) Globally configured default LLM from quick setup (create mode or no KB model)
            // 3) First available model

            let initialModelId: number | null = null;

            // 1) Knowledge base model (if provided)
            if (knowledgeBaseModel) {
              const matchedByName = models.find(
                (m) => m.name === knowledgeBaseModel
              );
              const matchedByDisplay = matchedByName
                ? null
                : models.find((m) => m.displayName === knowledgeBaseModel);
              if (matchedByName) {
                initialModelId = matchedByName.id;
              } else if (matchedByDisplay) {
                initialModelId = matchedByDisplay.id;
              }
            }

            // 2) Fallback to globally configured default LLM
            if (initialModelId === null) {
              const configuredDisplayName = modelConfig?.llm?.displayName || "";
              const configuredModelName = modelConfig?.llm?.modelName || "";

              const matchedByDisplay = models.find(
                (m) =>
                  m.displayName === configuredDisplayName &&
                  configuredDisplayName !== ""
              );
              const matchedByName = matchedByDisplay
                ? null
                : models.find(
                    (m) =>
                      m.name === configuredModelName &&
                      configuredModelName !== ""
                  );

              if (matchedByDisplay) {
                initialModelId = matchedByDisplay.id;
              } else if (matchedByName) {
                initialModelId = matchedByName.id;
              }
            }

            // 3) Final fallback to first available model
            if (initialModelId === null) {
              if (models.length > 0) {
                initialModelId = models[0].id;
              }
            }

            if (initialModelId !== null) {
              setSelectedModel(initialModelId);
            } else {
              message.warning(
                t("businessLogic.config.error.noAvailableModels")
              );
            }
          } catch (error) {
            log.error("Failed to load models:", error);
            message.error(t("modelConfig.error.loadListFailed"));
          } finally {
            setIsLoadingModels(false);
          }
        }
      };
      loadModels();
    }, [showSummary]);

    useEffect(() => {
      if (!showSummary) return;
      let cancelled = false;
      void knowledgeBaseService
        .getSummary(knowledgeBaseId)
        .then((result) => {
          if (cancelled) return;
          const editorText = unwrapKnowledgeBaseSummary(result);
          setSummary(editorText);
          setSavedSummary(editorText);
        })
        .catch((error) => {
          if (cancelled) return;
          log.error(t("knowledgeBase.error.getSummary"), error);
          message.error(t("document.summary.error"));
        })
        .finally(() => {
          if (!cancelled) setIsLoadingSummary(false);
        });
      return () => {
        cancelled = true;
      };
    }, [showSummary, knowledgeBaseId, message, t]);

    const persistSummary = async (
      content: string,
      successMessage = t("document.summary.saveSuccess")
    ) => {
      if (summarySavePending.current) return;
      summarySavePending.current = true;
      setIsSaving(true);
      setSummarySaveFailed(false);
      try {
        await knowledgeBaseService.changeSummary(knowledgeBaseId, content);
        setSavedSummary(content);
        onCatalogRefresh?.();
        message.success(successMessage);
      } catch (error) {
        setSummarySaveFailed(true);
        log.error(t("document.summary.saveError"), error);
        message.error(
          error instanceof Error
            ? error.message
            : t("document.summary.saveFailed")
        );
      } finally {
        summarySavePending.current = false;
        setIsSaving(false);
      }
    };

    // Generate a new summary and save it only after the stream finishes.
    const handleAutoSummary = async () => {
      if (summarySavePending.current || isSummarizing) return;
      if (!knowledgeBaseId) {
        message.warning(t("document.summary.selectKnowledgeBase"));
        return;
      }

      setIsSummarizing(true);
      setSummary("");

      try {
        const result = await knowledgeBaseService.summaryIndex(
          knowledgeBaseId,
          1000,
          (newText) => {
            setSummary((prev) => prev + newText);
          },
          selectedModel
        );
        const editorText = unwrapKnowledgeBaseSummary(result);
        if (
          !editorText.trim() ||
          /^Failed to generate summary(?::| for )/m.test(editorText)
        ) {
          throw new Error(t("knowledgeBase.summary.notGenerated"));
        }
        setSummary(editorText);
        await persistSummary(
          editorText,
          t("document.summary.generatedAndSaved")
        );
      } catch (error) {
        setSummary(summary);
        message.error(t("document.summary.error"));
        log.error(t("document.summary.error"), error);
      } finally {
        setIsSummarizing(false);
      }
    };

    const saveEditedSummary = async (content: string) => {
      if (
        !knowledgeBaseId ||
        isReadOnlyMode ||
        isSummarizing ||
        (content === savedSummary && !summarySaveFailed)
      )
        return;
      if (!content.trim()) {
        setSummary(savedSummary);
        setSummarySaveFailed(false);
        message.warning(t("document.summary.emptyContent"));
        return;
      }

      await persistSummary(content);
    };

    const normalizedDocumentSearch = documentSearch.trim().toLocaleLowerCase();
    const filteredDocuments = sortedDocuments.filter(
      (doc) =>
        (!activeDocumentIds || activeDocumentIds.has(doc.id)) &&
        (!normalizedDocumentSearch ||
          doc.name.toLocaleLowerCase().includes(normalizedDocumentSearch))
    );
    const filteredDocumentCount = filteredDocuments.length;
    const documentPageCount = Math.max(
      1,
      Math.ceil(filteredDocumentCount / documentPageSize)
    );
    const currentDocumentPage = Math.min(documentPage, documentPageCount);
    const pagedDocuments = isDataMate
      ? filteredDocuments
      : filteredDocuments.slice(
          (currentDocumentPage - 1) * documentPageSize,
          currentDocumentPage * documentPageSize
        );

    // Deleting or filtering can shrink the list; converge on the last page
    // without resetting the page while polling refreshes documents.
    useEffect(() => {
      if (documentPage > documentPageCount) setDocumentPage(documentPageCount);
    }, [documentPage, documentPageCount]);

    return (
      <div
        className={`relative flex w-full flex-col overflow-x-hidden ${
          isCreatingMode ? "shadow-sm" : "h-full min-h-0 overflow-y-auto"
        }`}
      >
        {!isCreatingMode && (
          <header className="mb-4 flex shrink-0 flex-wrap items-start justify-between gap-4 border-b border-gray-200 bg-[var(--navigation-surface)] py-4">
            <div className="flex min-w-0 gap-3">
              <span className="flex size-12 shrink-0 items-center justify-center rounded-xl bg-[var(--color-select)] text-[var(--color-brand)]">
                <FolderOpen size={24} aria-hidden />
              </span>
              <div className="min-w-0 space-y-2">
                <KnowledgeBaseDetailTitle
                  key={catalogKnowledgeBase?.id}
                  name={knowledgeBaseName}
                  knowledgeBase={catalogKnowledgeBase}
                  onChange={
                    showSummary &&
                    !isReadOnlyMode &&
                    (!knowledgeBaseSource ||
                      knowledgeBaseSource === "nexent" ||
                      knowledgeBaseSource === "elasticsearch")
                      ? onCatalogKnowledgeBaseChange
                      : undefined
                  }
                />
                {catalogKnowledgeBase && (
                  <div className="flex items-center gap-1 text-xs text-[var(--color-text-secondary)]">
                    <Clock3 size={14} aria-hidden />
                    {t("knowledgeBase.tag.updatedAt", {
                      date: formatDateOrFallback(
                        catalogKnowledgeBase.updatedAt ??
                          catalogKnowledgeBase.createdAt
                      ),
                    })}
                  </div>
                )}
                <dl className="grid grid-cols-[auto_minmax(0,1fr)] items-start gap-x-3 gap-y-3 pt-2 text-sm sm:gap-x-5">
                  {knowledgeBaseModel && (
                    <div className="contents">
                      <dt className="flex items-center gap-2 text-[var(--color-text-secondary)]">
                        <Cpu size={15} className="shrink-0" aria-hidden />
                        {t("knowledgeBase.create.field.embeddingModel")}
                      </dt>
                      <dd className="break-all font-mono">
                        {knowledgeBaseModel}
                      </dd>
                    </div>
                  )}
                  {quotaStatus && (
                    <div className="contents">
                      <dt className="flex items-center gap-2 text-[var(--color-text-secondary)]">
                        <HardDrive size={15} className="shrink-0" aria-hidden />
                        {t("knowledgeBase.capacity.usage")}
                      </dt>
                      <dd className="max-w-md">
                        {quotaStatus.actual_readable ||
                          formatFileSize(quotaStatus.actual_bytes)}
                        <span className="text-[var(--color-text-secondary)]">
                          {" / "}
                          {quotaTotal}
                        </span>
                        {hasQuota && (
                          <Progress
                            percent={quotaUsagePercent}
                            size="small"
                            showInfo={false}
                            status={
                              quotaStatus.kb_warning_level === "exceeded"
                                ? "exception"
                                : "normal"
                            }
                          />
                        )}
                      </dd>
                    </div>
                  )}
                  {catalogKnowledgeBase && (
                    <KnowledgeBaseDetailTags
                      knowledgeBaseId={knowledgeBaseId}
                      readOnly={isReadOnlyMode}
                      onChange={onCatalogRefresh}
                    />
                  )}
                </dl>
                {modelMismatch && (
                  <div className="text-sm text-[var(--color-warning)]">
                    {getMismatchInfo()}
                  </div>
                )}
              </div>
            </div>
            {!isDataMate && (
              <div className="flex flex-wrap items-center gap-2">
                {!isReadOnlyMode && (
                  <UploadArea
                    ref={detailUploadRef}
                    indexName={knowledgeBaseId || knowledgeBaseName}
                    onFileSelect={onFileSelect}
                    onUpload={onUpload}
                    isUploading={isUploading}
                    disabled={uploadStorageBlocked || !knowledgeBaseId}
                    modelMismatch={modelMismatch}
                    triggerSuffix={<UploadFormatsPopover />}
                    renderTrigger={({ disabled, loading }) => (
                      <Tooltip
                        title={
                          uploadStorageBlocked
                            ? uploadStorageBlockedMessage ||
                              t("quota.uploadBlocked")
                            : undefined
                        }
                      >
                        <span className="inline-flex">
                          <Button
                            type="primary"
                            icon={<Upload size={16} aria-hidden />}
                            disabled={disabled}
                            loading={loading}
                            onClick={() => setShowChunk(false)}
                          >
                            {t("knowledgeBase.detail.upload")}
                          </Button>
                        </span>
                      </Tooltip>
                    )}
                  />
                )}
                {onRefresh && (
                  <Button
                    icon={
                      <ReloadOutlined spin={isUploading || isFetchingDocuments} />
                    }
                    onClick={onRefresh}
                    disabled={isUploading || isFetchingDocuments}
                  >
                    {t("common.refresh")}
                  </Button>
                )}
                {!isReadOnlyMode && onDeleteKnowledgeBase && (
                  <Can permission="kb:delete">
                    <Button
                      danger
                      icon={<Trash2 size={16} aria-hidden />}
                      onClick={onDeleteKnowledgeBase}
                    >
                      {t("knowledgeBase.detail.delete")}
                    </Button>
                  </Can>
                )}
              </div>
            )}
          </header>
        )}
        <div
          className={
            showSummary
              ? "grid min-w-0 gap-4 pb-1 xl:grow xl:grid-cols-[minmax(0,1fr)_minmax(280px,28%)]"
              : isCreatingMode
                ? undefined
                : "pb-1"
          }
        >
          <div
            className={
              isCreatingMode
                ? "min-w-0"
                : "min-w-0 rounded-lg bg-white px-4 py-4 sm:px-6"
            }
          >
            {!isCreatingMode && !isDataMate && (
              <>
                <Tabs
                  activeKey={showChunk ? "chunks" : "documents"}
                  onChange={(key) => {
                    setChunkDocumentId(undefined);
                    setShowChunk(key === "chunks");
                  }}
                  items={[
                    {
                      key: "documents",
                      label: t("knowledgeBase.detail.documentsTab", {
                        count: documents.length,
                      }),
                      icon: <FileText size={16} aria-hidden />,
                    },
                    {
                      key: "chunks",
                      label:
                        `${t("document.button.detail")} ${catalogKnowledgeBase?.chunkCount ?? ""}`.trim(),
                      icon: <Layers size={16} aria-hidden />,
                    },
                  ]}
                  tabBarExtraContent={
                    !showChunk && (
                      <Input
                        aria-label={t("knowledgeBase.detail.documentSearch")}
                        placeholder={t("knowledgeBase.detail.documentSearch")}
                        prefix={<Search size={16} aria-hidden />}
                        allowClear
                        value={documentSearch}
                        onChange={(event) => {
                          setDocumentSearch(event.target.value);
                          setDocumentPage(1);
                        }}
                        className="!max-w-56"
                      />
                    )
                  }
                />
                {!showChunk && (
                  <div className="mb-3 flex flex-wrap items-center gap-2">
                    <GroupedTagFilter
                      label={t("document.tagFilter.placeholder")}
                      title={t("document.tagFilter.placeholder")}
                      titleExtra={
                        <code className="rounded-md bg-[var(--color-fill)] px-1.5 py-0.5 text-xs text-[var(--color-text-secondary)]">
                          knowledge_content
                        </code>
                      }
                      description={t("document.tagFilter.description")}
                      definitions={assignDefinitions ?? []}
                      loading={tagLibrariesLoading || assignDefinitionsLoading}
                      error={tagLibrariesError || assignDefinitionsError}
                      onRetry={() => {
                        if (tagLibrariesError) void refreshTagLibraries();
                        else void refreshAssignDefinitions();
                      }}
                      assignedTags={assignedDocumentTags}
                      value={documentPredicates}
                      onChange={setDocumentPredicates}
                      loadCounts={loadDocumentTagCounts}
                      onOpenChange={(open) => {
                        if (open) setTagsUiRequested(true);
                      }}
                      onClick={(event) => event.stopPropagation()}
                    />
                    {!isReadOnlyMode && (
                      <Button
                        icon={<Tag size={16} />}
                        onClick={() => {
                          setTagsUiRequested(true);
                          setTagManagementOpen(true);
                        }}
                      >
                        {t("knowledgeBase.button.tagManagement")}
                      </Button>
                    )}
                  </div>
                )}
              </>
            )}

            {/* Document list */}

            <div
              className={documentListClassName}
              onDragEnter={handleDocumentDrag}
              onDragOver={handleDocumentDrag}
              onDragLeave={handleDocumentDragLeave}
              onDragEnd={() => setIsFileOverList(false)}
              onDrop={handleDocumentDrop}
            >
              {!showChunk &&
                !isCreatingMode &&
                !isFetchingDocuments &&
                documentLoadError && (
                  <Alert
                    type="error"
                    title={documentLoadError}
                    action={
                      <Button onClick={onRefresh}>
                        {t("repository.common.retry")}
                      </Button>
                    }
                  />
                )}
              {showChunk ? (
                <div className="flex h-[65vh] min-h-96 flex-col">
                  <div className="min-h-0 flex-1">
                    <DocumentChunk
                      knowledgeBaseName={knowledgeBaseName}
                      knowledgeBaseId={knowledgeBaseId || knowledgeBaseName}
                      documents={sortedDocuments}
                      initialDocumentId={chunkDocumentId}
                      knowledgeBaseChunkCount={catalogKnowledgeBase?.chunkCount}
                      onChunkCountChange={onChunkCountChange}
                      permission={permission}
                    />
                  </div>
                </div>
              ) : !sortedDocuments.length &&
                (docState.isLoadingDocuments ||
                  isFetchingDocuments ||
                  isNewlyCreatedAndWaiting) ? (
                <div className="flex items-center justify-center h-full border border-gray-200 rounded-md">
                  <div className="text-center">
                    <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-blue-500 mx-auto mb-2"></div>
                    <p className="text-sm text-gray-600">
                      {isNewlyCreatedAndWaiting
                        ? t("document.status.waitingForTask")
                        : t("document.status.loadingList")}
                    </p>
                  </div>
                </div>
              ) : !isCreatingMode && documentLoadError && !sortedDocuments.length ? (
                null
              ) : isCreatingMode ? (
                <div className="flex flex-col">
                  {hasDocuments ||
                  isUploading ||
                  docState.isLoadingDocuments ? (
                    <div className="flex min-h-[220px] items-center justify-center rounded-md border border-gray-200">
                      <div className="text-center">
                        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-blue-500 mx-auto mb-2"></div>
                        <p className="text-sm text-gray-600">
                          {t("document.status.waitingForTask")}
                        </p>
                      </div>
                    </div>
                  ) : (
                    <div>
                      <section className="space-y-5 px-6 py-5">
                        <h3 className="text-body-3 font-semibold">
                          {t("knowledgeBase.create.basicInfo")}
                        </h3>
                        <div>
                          <label
                            htmlFor="kb-create-name"
                            className="mb-2 block text-body-2 font-medium"
                          >
                            {t("knowledgeBase.create.field.name")}{" "}
                            <span className="text-red-500">*</span>
                          </label>
                          <Input
                            id="kb-create-name"
                            maxLength={100}
                            className="!h-8"
                            value={knowledgeBaseName}
                            onChange={(e) =>
                              onNameChange && onNameChange(e.target.value)
                            }
                            placeholder={t(
                              "knowledgeBase.create.namePlaceholder",
                              "例如：产品知识中心"
                            )}
                            size="middle"
                            status={
                              nameStatus ===
                                NAME_CHECK_STATUS.EXISTS_IN_TENANT ||
                              nameStatus ===
                                NAME_CHECK_STATUS.EXISTS_IN_OTHER_TENANT
                                ? "error"
                                : undefined
                            }
                            autoFocus
                            disabled={
                              hasDocuments ||
                              isUploading ||
                              docState.isLoadingDocuments
                            }
                          />
                          {(nameStatus === NAME_CHECK_STATUS.EXISTS_IN_TENANT ||
                            nameStatus ===
                              NAME_CHECK_STATUS.EXISTS_IN_OTHER_TENANT) && (
                            <div className="mt-2 flex items-center gap-1 text-body-1 text-red-500">
                              <AlertCircle size={14} />
                              <span>
                                {t("tenantResources.knowledgeBase.nameExists")}
                              </span>
                            </div>
                          )}
                        </div>

                        {onEmbeddingModelChange && (
                          <div>
                            <label
                              htmlFor="kb-create-model"
                              className="mb-2 block text-body-2 font-medium"
                            >
                              {t("knowledgeBase.create.field.embeddingModel")}{" "}
                              <span className="text-red-500">*</span>
                            </label>
                            <div className="flex flex-wrap items-center gap-2">
                              <Select
                                id="kb-create-model"
                                value={selectedEmbeddingModel}
                                onChange={onEmbeddingModelChange}
                                className="!h-8 min-w-40 flex-1"
                                size="middle"
                                placeholder={
                                  t(
                                    "knowledgeBase.create.embeddingModelPlaceholder"
                                  ) || "Select embedding model"
                                }
                                allowClear={false}
                                options={[
                                  {
                                    label: t(
                                      "modelConfig.option.embeddingModel"
                                    ),
                                    options: embeddingModelsForOptions
                                      .filter(
                                        (model) => model.type === "embedding"
                                      )
                                      .map((model) => ({
                                        value: [
                                          model.displayName,
                                          model.type,
                                        ].join("::"),
                                        label: model.displayName,
                                        disabled:
                                          !isEmbeddingModelSelectable(model),
                                      })),
                                  },
                                  {
                                    label: t(
                                      "modelConfig.option.multiEmbeddingModel"
                                    ),
                                    options: embeddingModelsForOptions
                                      .filter(
                                        (model) =>
                                          model.type === "multi_embedding"
                                      )
                                      .map((model) => ({
                                        value: [
                                          model.displayName,
                                          model.type,
                                        ].join("::"),
                                        label: model.displayName,
                                        disabled:
                                          !isEmbeddingModelSelectable(model),
                                      })),
                                  },
                                ].filter((group) => group.options.length > 0)}
                              />
                              {onEditEmbeddingModel && (
                                <Can permission="model:update">
                                  <Button
                                    className="!h-8"
                                    size="middle"
                                    icon={<Settings2 size={14} />}
                                    disabled={!selectedEmbeddingModelOption}
                                    onClick={() => {
                                      if (selectedEmbeddingModelOption)
                                        onEditEmbeddingModel(
                                          selectedEmbeddingModelOption
                                        );
                                    }}
                                  >
                                    {t("knowledgeBase.create.modelParameters")}
                                  </Button>
                                </Can>
                              )}
                            </div>
                            {selectedEmbeddingModelOption && (
                              <dl className="mt-2 grid grid-cols-2 gap-px overflow-hidden rounded-lg bg-[var(--color-select)] sm:grid-cols-4">
                                {[
                                  [
                                    "knowledgeBase.create.vectorDimension",
                                    selectedEmbeddingModelOption.maxTokens,
                                  ],
                                  [
                                    "modelConfig.slider.expectedChunkSize",
                                    selectedEmbeddingModelOption.expectedChunkSize,
                                  ],
                                  [
                                    "modelConfig.slider.maximumChunkSize",
                                    selectedEmbeddingModelOption.maximumChunkSize,
                                  ],
                                  [
                                    "modelConfig.input.chunkingBatchSize",
                                    selectedEmbeddingModelOption.chunkingBatchSize,
                                  ],
                                ].map(([label, value]) => (
                                  <div
                                    key={label}
                                    className="min-w-0 px-3 py-2"
                                  >
                                    <dt className="text-body-1 text-[var(--color-text-secondary)]">
                                      {t(String(label))}
                                    </dt>
                                    <dd className="text-body-2 font-medium">
                                      {value || "—"}
                                    </dd>
                                  </div>
                                ))}
                              </dl>
                            )}
                          </div>
                        )}

                        <div className="shrink-0">
                          <div className="mb-2 text-body-2 font-medium">
                            {t("knowledgeBase.create.uploadTitle")}{" "}
                            <span className="text-red-500">*</span>
                          </div>
                          <div className="min-h-36">
                            <UploadArea
                              ref={uploadAreaRef}
                              onFileSelect={onFileSelect}
                              onUpload={onUpload || (async () => {})}
                              isUploading={isUploading}
                              isDragging={isDragging}
                              onDragOver={onDragOver}
                              onDragLeave={onDragLeave}
                              onDrop={onDrop}
                              disabled={uploadStorageBlocked || isReadOnlyMode}
                              disabledMessage={
                                uploadStorageBlocked
                                  ? uploadStorageBlockedMessage ||
                                    t(
                                      "quota.uploadBlocked",
                                      "Uploads are blocked - storage limit reached"
                                    )
                                  : undefined
                              }
                              componentHeight={uploadHeight}
                              isCreatingMode
                              indexName={
                                knowledgeBaseId || "new-knowledge-base"
                              }
                              newKnowledgeBaseName={knowledgeBaseName}
                              modelMismatch={modelMismatch}
                              onNameStatusChange={setNameStatus}
                              selectedFiles={selectedFiles}
                              autoUpload={false}
                            />
                          </div>
                          <p className="mt-2 text-body-1 text-[var(--color-text-secondary)]">
                            {t("knowledgeBase.create.uploadHint")}
                          </p>
                        </div>
                      </section>
                      <KnowledgeBaseCreateSettings
                        preserveSourceFile={preserveSourceFile}
                        onPreserveSourceFileChange={onPreserveSourceFileChange}
                        quotaLimitBytes={quotaLimitBytes}
                        onQuotaLimitBytesChange={onQuotaLimitBytesChange}
                        grantField={
                          onGrantChange && (
                            <section
                              aria-labelledby="kb-create-access"
                              className="space-y-3 border-t border-[var(--color-border-separator)] px-6 py-5"
                            >
                              <h3 id="kb-create-access" className="text-body-3 font-semibold">
                                {t("knowledgeBase.detail.access")}
                              </h3>
                              <ResourceAccessSettings
                                resourceType="kb"
                                tenantId={tenantId}
                                value={grant}
                                onDraftChange={onGrantChange}
                                readOnly={hasDocuments}
                              />
                            </section>
                          )
                        }
                        permission={ingroupPermission}
                        onPermissionChange={(value) =>
                          onIngroupPermissionChange?.(value)
                        }
                        groups={groups}
                        selectedGroupIds={selectedGroupIds ?? []}
                        onGroupsChange={(ids) => {
                          groupsEdited.current = true;
                          onSelectedGroupIdsChange?.(ids);
                        }}
                      />
                    </div>
                  )}
                </div>
              ) : filteredDocuments.length > 0 ? (
                <div
                  className={`flex h-full flex-col overflow-hidden rounded-xl border border-[var(--color-border-separator-subtle)] ${isDataMate ? "min-h-0" : "min-h-72"}`}
                >
                  <div className="min-h-0 flex-1 overflow-auto">
                    <table className="min-w-full bg-white">
                      <thead className="sticky top-0 z-10 bg-gray-50">
                        <tr>
                          <th
                            className={`px-4 py-3 text-left text-xs font-medium uppercase tracking-wide text-gray-500 w-[${COLUMN_WIDTHS.NAME}]`}
                          >
                            {t("document.table.header.name")}
                          </th>
                          {!isDataMate && (
                            <th className="min-w-[180px] px-4 py-3 text-left text-xs font-medium uppercase tracking-wide text-gray-500">
                              {t("document.table.header.tags")}
                            </th>
                          )}
                          <th
                            className={`px-4 py-3 text-left text-xs font-medium uppercase tracking-wide text-gray-500 w-[${COLUMN_WIDTHS.STATUS}]`}
                          >
                            {t("document.table.header.status")}
                          </th>
                          {!isDataMate && (
                            <th className="px-4 py-3 text-right text-xs font-medium text-gray-500">
                              {t("knowledgeBase.detail.chunkCount")}
                            </th>
                          )}
                          {!isDataMate && (
                            <th
                              className={`px-4 py-3 text-left text-xs font-medium uppercase tracking-wide text-gray-500 w-[${COLUMN_WIDTHS.SIZE}]`}
                            >
                              {t("document.table.header.size")}
                            </th>
                          )}
                          <th
                            className={`px-4 py-3 text-left text-xs font-medium uppercase tracking-wide text-gray-500 w-[${COLUMN_WIDTHS.DATE}]`}
                          >
                            {t("document.table.header.date")}
                          </th>
                          {!isDataMate && (
                            <th
                              className={`px-4 py-3 text-left text-xs font-medium uppercase tracking-wide text-gray-500 w-[${COLUMN_WIDTHS.ACTION}]`}
                            >
                              {t("document.table.header.action")}
                            </th>
                          )}
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-gray-100">
                        {pagedDocuments.map((doc) => (
                          <tr
                            key={doc.id}
                            className="transition-colors hover:bg-gray-50"
                          >
                            <td className="px-4 py-3">
                              <div className="flex items-center">
                                <span
                                  className={`${LAYOUT.ICON_MARGIN} ${LAYOUT.ICON_SIZE}`}
                                >
                                  {getFileIcon(doc.type)}
                                </span>
                                <span
                                  className={`${LAYOUT.TEXT_SIZE} font-medium text-gray-800 truncate max-w-[${DOCUMENT_NAME_CONFIG.MAX_WIDTH}] whitespace-${DOCUMENT_NAME_CONFIG.WHITE_SPACE} overflow-${DOCUMENT_NAME_CONFIG.OVERFLOW} text-${DOCUMENT_NAME_CONFIG.TEXT_OVERFLOW}`}
                                  title={doc.name}
                                >
                                  {doc.name}
                                </span>
                                {(() => {
                                  const entry = projectionByDocument.get(
                                    doc.id
                                  );
                                  const status =
                                    entry?.projection_status?.status;
                                  if (
                                    status === "pending" ||
                                    status === "failed"
                                  ) {
                                    return (
                                      <Tooltip
                                        title={t(
                                          status === "failed"
                                            ? "document.tagProjection.failed"
                                            : "document.tagProjection.pending"
                                        )}
                                      >
                                        <span
                                          className={`ml-1 inline-flex items-center rounded px-1 text-[10px] leading-4 ${
                                            status === "failed"
                                              ? "bg-red-100 text-red-700"
                                              : "bg-amber-100 text-amber-700"
                                          }`}
                                        >
                                          {status}
                                        </span>
                                      </Tooltip>
                                    );
                                  }
                                  return null;
                                })()}
                              </div>
                            </td>
                            {!isDataMate && (
                              <td className="px-4 py-3 align-middle">
                                <div className="flex items-center">
                                  {knowledgeBaseId &&
                                  (doc.tags ?? []).length > 0 ? (
                                    <TagChips
                                      assignments={doc.tags ?? []}
                                      max={5}
                                      overflowLabel="..."
                                      singleLine
                                    />
                                  ) : (
                                    <span className="text-sm text-gray-400">
                                      —
                                    </span>
                                  )}
                                </div>
                              </td>
                            )}
                            <td className="px-4 py-3">
                              <div className="flex items-center">
                                <DocumentStatus
                                  status={doc.status}
                                  showIcon={true}
                                  errorCode={doc.error_code}
                                  errorReason={doc.error_reason}
                                  kbId={knowledgeBaseId}
                                  docId={doc.id}
                                  fileId={doc.file_id}
                                  processedChunkNum={doc.processed_chunk_num}
                                  totalChunkNum={doc.total_chunk_num}
                                />
                              </div>
                            </td>
                            {!isDataMate && (
                              <td className="px-4 py-3 text-right text-sm tabular-nums text-gray-600">
                                {doc.chunk_num ?? doc.total_chunk_num ?? "—"}
                              </td>
                            )}
                            {!isDataMate && (
                              <td className="px-4 py-3 text-sm text-gray-600">
                                {formatFileSize(doc.size)}
                              </td>
                            )}
                            <td className="px-4 py-3 text-sm text-gray-600">
                              {new Date(doc.create_time).toLocaleString()}
                            </td>
                            {!isDataMate && (
                              <td className="px-4 py-3">
                                <div className="flex flex-wrap gap-2">
                                  {(doc.chunk_num ?? doc.total_chunk_num ?? 0) >
                                    0 && (
                                    <button
                                      type="button"
                                      className={LAYOUT.ACTION_PREVIEW_TEXT}
                                      onClick={() => {
                                        setChunkDocumentId(doc.id);
                                        setShowChunk(true);
                                      }}
                                    >
                                      {t("knowledgeBase.detail.viewChunks")}
                                    </button>
                                  )}
                                  <button
                                    onClick={() => {
                                      const objectName =
                                        extractObjectNameFromUrl(doc.id) ||
                                        undefined;
                                      if (!objectName) {
                                        message.warning(
                                          t("filePreview.previewFailed")
                                        );
                                        return;
                                      }

                                      if (filePreviewDisabled) {
                                        storageService
                                          .downloadFile(objectName, doc.name)
                                          .catch(() => {
                                            message.error(
                                              t("aidpKnowledge.downloadFailed")
                                            );
                                          });
                                        return;
                                      }

                                      setSelectedFile({
                                        objectName,
                                        fileName: doc.name,
                                        fileType: doc.type,
                                        fileSize: doc.size,
                                      });
                                    }}
                                    className={LAYOUT.ACTION_PREVIEW_TEXT}
                                    title={
                                      filePreviewDisabled
                                        ? t("filePreview.download")
                                        : t("common.preview")
                                    }
                                  >
                                    {filePreviewDisabled
                                      ? t("filePreview.download")
                                      : t("common.preview")}
                                  </button>
                                  <Popover
                                    trigger="click"
                                    placement="bottomRight"
                                    open={assignDocId === doc.id}
                                    onOpenChange={(open) => {
                                      if (open && knowledgeBaseId) {
                                        setTagsUiRequested(true);
                                        setAssignDocId(doc.id);
                                      } else {
                                        setAssignDocId((current) =>
                                          current === doc.id ? null : current
                                        );
                                      }
                                    }}
                                    destroyOnHidden
                                    styles={{ container: { padding: 0 } }}
                                    content={
                                      <>
                                        {assignDocId === doc.id && (
                                          <ResourceTagAssignmentModal
                                            open
                                            onClose={() =>
                                              setAssignDocId((current) =>
                                                current === doc.id
                                                  ? null
                                                  : current
                                              )
                                            }
                                            resourceType="knowledge_document"
                                            resourceId={doc.id}
                                            definitions={
                                              assignDefinitions ?? []
                                            }
                                            canEdit={!isReadOnlyMode}
                                            provider="local"
                                            knowledgeBaseId={knowledgeBaseId}
                                            definitionsLoading={
                                              tagLibrariesLoading ||
                                              assignDefinitionsLoading
                                            }
                                            panelHeading={{
                                              title: t(
                                                "tagManagement.assignmentPanel.document",
                                                { name: doc.name }
                                              ),
                                              description: t(
                                                "tagManagement.assignmentPanel.documentHint"
                                              ),
                                            }}
                                            onSaved={() => onRefresh?.()}
                                          />
                                        )}
                                      </>
                                    }
                                  >
                                    <button
                                      type="button"
                                      className={LAYOUT.ACTION_PREVIEW_TEXT}
                                      title={t("document.action.assignTags")}
                                      aria-haspopup="dialog"
                                      aria-expanded={assignDocId === doc.id}
                                    >
                                      {t("document.action.assignTags")}
                                    </button>
                                  </Popover>
                                  {!isReadOnlyMode && (
                                    <button
                                      onClick={() =>
                                        onDelete(doc.id, doc.file_id)
                                      }
                                      className={LAYOUT.ACTION_DELETE_TEXT}
                                      title={
                                        doc.status ===
                                          DOCUMENT_STATUS.PROCESSING ||
                                        doc.status ===
                                          DOCUMENT_STATUS.FORWARDING
                                          ? t("document.delete.terminateTask")
                                          : undefined
                                      }
                                    >
                                      {t("common.delete")}
                                    </button>
                                  )}
                                </div>
                              </td>
                            )}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  {!isDataMate && (
                    <div className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-t border-gray-100 px-4 py-2 text-xs">
                      <span>
                        {t("agentConfig.list.total", {
                          count: filteredDocumentCount,
                        })}
                      </span>
                      <div className="flex items-center gap-2">
                        <Select
                          aria-label={t("agentConfig.list.pageSize")}
                          value={documentPageSize}
                          options={[10, 20, 50].map((size) => ({
                            value: size,
                            label: t("agentConfig.list.perPage", {
                              count: size,
                            }),
                          }))}
                          onChange={(size) => {
                            setDocumentPageSize(size);
                            setDocumentPage(1);
                          }}
                          className="!h-8 !w-[116px]"
                        />
                        <Pagination
                          current={currentDocumentPage}
                          pageSize={documentPageSize}
                          total={filteredDocumentCount}
                          showSizeChanger={false}
                          onChange={setDocumentPage}
                        />
                      </div>
                    </div>
                  )}
                </div>
              ) : (
                <div className="flex h-full min-h-[180px] items-center justify-center rounded-xl border border-dashed border-[var(--color-border-separator-subtle)] bg-gray-50/40 text-center text-sm text-gray-400">
                  {normalizedDocumentSearch || documentPredicates.length > 0
                    ? t("knowledgeBase.detail.noMatchingDocuments")
                    : t("document.hint.noDocuments")}
                </div>
              )}
              {showDropOverlay && (
                <div
                  role="status"
                  className="pointer-events-none absolute inset-0 z-20 flex flex-col items-center justify-center gap-2 rounded-xl border-2 border-dashed border-[var(--color-brand)] bg-[color-mix(in_srgb,var(--color-select)_65%,transparent)] p-4 text-center text-[var(--color-brand)] backdrop-blur-[1px]"
                >
                  <Upload size={24} aria-hidden />
                  <p className="font-medium">
                    {t("knowledgeBase.upload.dropToUpload")}
                  </p>
                  <p className="text-xs">
                    {t("knowledgeBase.upload.supportedFormats")} ·{" "}
                    {t("knowledgeBase.upload.fileSizeLimit", {
                      limit: KNOWLEDGE_BASE_MAX_FILE_SIZE_MB,
                    })}
                  </p>
                </div>
              )}
            </div>

            {!isCreatingMode && isDataMate && (
              <p className="pt-3 text-sm text-[var(--color-text-secondary)]">
                {t("knowledgeBase.datamate.editDisabled")}
              </p>
            )}
          </div>
          {showSummary && (
            <aside className="flex min-w-0 flex-col rounded-lg bg-white">
              <Card
                size="small"
                variant="borderless"
                className="!shadow-none ring-1 ring-inset ring-gray-100 hover:ring-gray-200 focus-within:ring-gray-200"
              >
                <div className="flex min-w-0 flex-col">
                  <div className="mb-3 space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <h3 className="flex items-center gap-2 font-semibold">
                        <Sparkles
                          size={16}
                          className="text-[var(--color-brand)]"
                          aria-hidden
                        />
                        {t("document.summary.title")}
                      </h3>
                      <Button
                        icon={<Sparkles size={16} aria-hidden />}
                        data-summary-action
                        onClick={handleAutoSummary}
                        loading={isSummarizing}
                        disabled={
                          !knowledgeBaseId ||
                          isSummarizing ||
                          isLoadingSummary ||
                          isSaving ||
                          !selectedModel ||
                          isReadOnlyMode
                        }
                      >
                        {t("document.button.autoSummary")}
                      </Button>
                    </div>
                    <div className="grid grid-cols-[minmax(0,1fr)_minmax(6rem,25%)] gap-2">
                      <div className="flex min-w-0 flex-col gap-1">
                        <span className="text-sm text-[var(--color-text-secondary)]">
                          {t("document.summary.modelLabel")}
                        </span>
                        <Select
                          value={selectedModel || undefined}
                          onChange={setSelectedModel}
                          loading={isLoadingModels}
                          disabled={isReadOnlyMode || isSummarizing}
                          aria-label={t("document.summary.modelLabel")}
                          className="w-full min-w-0"
                          placeholder={t("document.summary.modelPlaceholder")}
                          options={availableModels.map((model) => ({
                            value: model.id,
                            label: model.displayName,
                            disabled: model.connect_status === "unavailable",
                          }))}
                        />
                      </div>
                      <div className="flex min-w-0 flex-col gap-1">
                        <span className="text-sm text-[var(--color-text-secondary)]">
                          {t("knowledgeBase.tag.autoSummary.label")}
                        </span>
                        <Select
                          value={summaryFrequency || "disabled"}
                          aria-label={t("knowledgeBase.tag.autoSummary.label")}
                          onChange={(value) => {
                            const freq = value === "disabled" ? null : value;
                            if (onSummaryFrequencyChange) {
                              onSummaryFrequencyChange(freq);
                            }
                          }}
                          disabled={isReadOnlyMode}
                          className="w-full"
                          placeholder={t("knowledgeBase.tag.autoSummary.off")}
                          options={frequencyOptions.map((opt) => ({
                            value: opt.value,
                            label:
                              opt.value === "disabled"
                                ? t("knowledgeBase.tag.autoSummary.off")
                                : opt.label,
                          }))}
                        />
                      </div>
                    </div>
                  </div>
                  {isLoadingSummary || isReadOnlyMode || isSummarizing ? (
                    <div className="min-h-48 max-h-96 overflow-auto rounded-lg border border-[var(--color-border-separator)]">
                      {isLoadingSummary ? (
                        <div className="flex justify-center py-10">
                          <Spin />
                        </div>
                      ) : (
                        <div className="p-3 text-sm leading-relaxed whitespace-pre-wrap">
                          <MarkdownRenderer content={summary} />
                        </div>
                      )}
                    </div>
                  ) : (
                    <TextArea
                      aria-label={t("document.summary.title")}
                      value={summary}
                      disabled={isSaving}
                      onChange={(event) => setSummary(event.target.value)}
                      onBlur={(event) => {
                        if (
                          !(event.relatedTarget instanceof Element) ||
                          !event.relatedTarget.closest("[data-summary-action]")
                        ) {
                          void saveEditedSummary(event.currentTarget.value);
                        }
                      }}
                      className="!min-h-48"
                      rows={8}
                      placeholder={t("document.summary.placeholder")}
                    />
                  )}
                  <div className="mt-3 space-y-1">
                    <p className="text-xs text-[var(--color-text-secondary)]">
                      {t("document.summary.retrievalHint")}
                    </p>
                    {!isReadOnlyMode &&
                      (isSaving || (summarySaveFailed && !isSummarizing)) && (
                        <div
                          className="flex items-center gap-2 text-xs text-[var(--color-text-secondary)]"
                          role="status"
                        >
                          {isSaving ? (
                            t("common.saving")
                          ) : (
                            <>
                              {t("document.summary.saveFailed")}
                              <Button
                                type="link"
                                size="small"
                                data-summary-action
                                disabled={!summary.trim()}
                                onClick={() => void saveEditedSummary(summary)}
                              >
                                {t("repository.common.retry")}
                              </Button>
                            </>
                          )}
                        </div>
                      )}
                  </div>
                </div>
              </Card>
              {catalogKnowledgeBase && (
                <>
                  <div
                    aria-hidden
                    className="h-4 shrink-0 bg-[var(--navigation-surface)]"
                  />
                  <KnowledgeBaseAccessCard
                    knowledgeBase={catalogKnowledgeBase}
                    groups={groups}
                    onAccessLost={onAccessLost}
                    onChange={
                      isReadOnlyMode ? undefined : onCatalogKnowledgeBaseChange
                    }
                  />
                </>
              )}
            </aside>
          )}
        </div>
        {/* File preview drawer */}
        <TagDefinitionManagementModal
          open={tagManagementOpen}
          onClose={() => {
            setTagManagementOpen(false);
            void refreshAssignDefinitions();
          }}
          bucketId={documentLibrary?.bucket_id ?? 0}
          bucketName={documentLibrary?.bucket_name ?? ""}
          canManage={!isReadOnlyMode}
          documentTags
        />

        {selectedFile && (
          <FilePreviewDrawer
            open={!!selectedFile}
            objectName={selectedFile.objectName}
            fileName={selectedFile.fileName}
            fileType={selectedFile.fileType}
            fileSize={selectedFile.fileSize}
            previewContext="knowledgeBase"
            onClose={handlePreviewClose}
          />
        )}
      </div>
    );
  }
);

export default DocumentListContainer;
