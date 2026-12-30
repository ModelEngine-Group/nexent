// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import type React from "react";
import type { GrantDraft } from "@/types/resourceGrant";
import { toGrantPayload } from "@/services/resourceGrantService";
import type { TFunction } from "i18next";
import {
  useState,
  useEffect,
  useRef,
  useLayoutEffect,
  useCallback,
  useMemo,
} from "react";
import { useTranslation } from "react-i18next";
import { useSearchParams } from "next/navigation";

import { App, ConfigProvider, Modal, Drawer, theme, Button, Input } from "antd";
import { ArrowLeft, FolderOpen, FolderPlus } from "lucide-react";
import { ExclamationCircleFilled, WarningFilled } from "@ant-design/icons";
import {
  KNOWLEDGE_BASE_ACTION_TYPES,
  NON_TERMINAL_STATUSES,
} from "@/const/knowledgeBase";
import { ErrorCode } from "@/const/errorCode";
import { getKnowledgeResourceLimitMessage } from "@/const/errorMessageI18n";
import { useConfirmModal } from "@/hooks/useConfirmModal";
import { useKnowledgeDeletions } from "@/hooks/knowledge/useKnowledgeDeletions";
import log from "@/lib/logger";
import { formatKnowledgeBaseDeleteError } from "@/lib/knowledgeBaseDeleteError";
import knowledgeBaseService from "@/services/knowledgeBaseService";
import knowledgeBasePollingService from "@/services/knowledgeBasePollingService";
import { KnowledgeBase } from "@/types/knowledgeBase";
import { useConfig } from "@/hooks/useConfig";
import { useModelList } from "@/hooks/model/useModelList";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { ModelEditDialog } from "@/components/model/ModelEditDialog";
import type { ModelOption } from "@/types/modelConfig";
import { SETUP_PAGE_CONTAINER, STANDARD_CARD } from "@/const/layoutConstants";
import { QUOTA_USAGE_CHANGED_EVENT } from "@/lib/quotaEvents";
import quotaService from "@/services/quotaService";
import type { KBQuotaStatus, QuotaUsageResponse } from "@/types/quota";
import type { TagResourcePredicate } from "@/types/tagManagement";

import KnowledgeBaseList from "./components/knowledge/KnowledgeBaseList";
import DocumentList from "./components/document/DocumentList";
import KnowledgeBaseDeleteNotice from "@/components/knowledge-base/KnowledgeBaseDeleteNotice";
import {
  useKnowledgeBaseContext,
  KnowledgeBaseProvider,
} from "./contexts/KnowledgeBaseContext";
import {
  useDocumentContext,
  DocumentProvider,
} from "./contexts/DocumentContext";
import { useUIContext, UIProvider } from "./contexts/UIStateContext";

const EMBEDDING_MODEL_OPTION_DELIMITER = "::";
// Address parameter that keeps the open knowledge base across refreshes.
const KNOWLEDGE_BASE_URL_PARAM = "kb";

function readBrowserKnowledgeBaseId() {
  return new URLSearchParams(window.location.search).get(
    KNOWLEDGE_BASE_URL_PARAM
  );
}
const normalizeEmbeddingModelType = (type: string) =>
  (type || "").trim().toLowerCase();

const isApiErrorCode = (error: unknown, code: string | number): boolean =>
  typeof error === "object" &&
  error !== null &&
  "code" in error &&
  String((error as { code?: unknown }).code) === String(code);

const getKnowledgeBaseCreateErrorMessage = (
  error: unknown,
  name: string,
  t: TFunction
) => {
  const resourceLimitMessage = getKnowledgeResourceLimitMessage(error, t);
  if (resourceLimitMessage) {
    return resourceLimitMessage;
  }
  if (isApiErrorCode(error, 409)) {
    return t("knowledgeBase.message.nameExists", { name });
  }
  if (isApiErrorCode(error, ErrorCode.TENANT_PERSONAL_KB_QUOTA_EXCEEDED)) {
    return t("quota.personalKbUploadBlocked");
  }
  if (isApiErrorCode(error, ErrorCode.TENANT_PERSONAL_KB_QUOTA_UNAVAILABLE)) {
    return t(`errorCode.${ErrorCode.TENANT_PERSONAL_KB_QUOTA_UNAVAILABLE}`);
  }
  if (isApiErrorCode(error, 413)) {
    return t("quota.uploadBlocked");
  }
  return t("knowledgeBase.message.createUploadError");
};

const getKnowledgeBaseUploadErrorMessage = (error: unknown, t: TFunction) => {
  const resourceLimitMessage = getKnowledgeResourceLimitMessage(error, t);
  if (resourceLimitMessage) {
    return resourceLimitMessage;
  }
  if (isApiErrorCode(error, ErrorCode.TENANT_PERSONAL_KB_QUOTA_EXCEEDED)) {
    return t("quota.personalKbUploadBlocked");
  }
  if (isApiErrorCode(error, ErrorCode.TENANT_PERSONAL_KB_QUOTA_UNAVAILABLE)) {
    return t(`errorCode.${ErrorCode.TENANT_PERSONAL_KB_QUOTA_UNAVAILABLE}`);
  }
  if (isApiErrorCode(error, 413)) {
    return t("quota.uploadBlocked");
  }
  return t("document.message.uploadError");
};

const toEmbeddingModelOptionValue = (displayName: string, type: string) =>
  `${displayName}${EMBEDDING_MODEL_OPTION_DELIMITER}${type}`;

const parseEmbeddingModelOptionValue = (value: string) => {
  const normalizedValue = (value || "").trim();
  const delimiterIndex = normalizedValue.lastIndexOf(
    EMBEDDING_MODEL_OPTION_DELIMITER
  );
  if (delimiterIndex >= 0) {
    const displayName = normalizedValue.slice(0, delimiterIndex);
    const type = normalizedValue.slice(
      delimiterIndex + EMBEDDING_MODEL_OPTION_DELIMITER.length
    );
    return {
      displayName: displayName || "",
      type: (type || "").trim(),
      isMultimodal:
        normalizeEmbeddingModelType(type || "") === "multi_embedding",
    };
  }
  return {
    displayName: normalizedValue || "",
    type: "",
    isMultimodal: false,
  };
};

// Combined AppProvider implementation
interface AppProviderProps {
  children: React.ReactNode;
}

/**
 * AppProvider - Provides global state management for the application
 *
 * Combines knowledge base, document and UI state management together for easy one-time import of all contexts
 */
const AppProvider: React.FC<AppProviderProps> = ({ children }) => {
  return (
    <KnowledgeBaseProvider>
      <DocumentProvider>
        <UIProvider>{children}</UIProvider>
      </DocumentProvider>
    </KnowledgeBaseProvider>
  );
};

// Update the wrapper component
interface DataConfigWrapperProps {
  isActive?: boolean;
}

export default function DataConfigWrapper({
  isActive = false,
}: DataConfigWrapperProps) {
  return (
    // The root provider disables drawer mask dismissal globally; the knowledge
    // page opts back in so file preview and tag sidebars collapse on outside
    // clicks, mirroring the resource repository page.
    <ConfigProvider drawer={{ mask: { closable: true } }}>
      <AppProvider>
        <DataConfig isActive={isActive} />
      </AppProvider>
    </ConfigProvider>
  );
}

interface DataConfigProps {
  isActive: boolean;
}

function DataConfig({ isActive }: DataConfigProps) {
  const { t } = useTranslation();
  const { deletions, trackDeletions } = useKnowledgeDeletions();
  const { message } = App.useApp();
  const { confirm } = useConfirmModal();
  const {
    modelConfig,
    data: configData,
    invalidateConfig,
    config,
    updateConfig,
    saveConfig,
  } = useConfig();
  const { token } = theme.useToken();
  const { user } = useAuthorizationContext();

  const [quotaUsage, setQuotaUsage] = useState<QuotaUsageResponse | null>(null);

  const loadQuotaUsage = useCallback(
    async (forceRefresh = false) => {
      if (!user?.tenantId) {
        setQuotaUsage(null);
        return;
      }

      try {
        const usage = await quotaService.getQuotaUsage(
          user.tenantId,
          forceRefresh,
          true
        );
        setQuotaUsage(usage);
      } catch (error) {
        log.warn("Failed to load knowledge base quota usage:", error);
      }
    },
    [user?.tenantId]
  );

  useEffect(() => {
    void loadQuotaUsage();
    const handleQuotaUsageChanged = () => {
      void loadQuotaUsage(true);
    };
    window.addEventListener(QUOTA_USAGE_CHANGED_EVENT, handleQuotaUsageChanged);
    return () =>
      window.removeEventListener(
        QUOTA_USAGE_CHANGED_EVENT,
        handleQuotaUsageChanged
      );
  }, [loadQuotaUsage]);

  // Clear cache when component initializes
  useEffect(() => {
    localStorage.removeItem("preloaded_kb_data");
    localStorage.removeItem("kb_cache");
    loadDataMateConfig();
  }, []);

  // Load DataMate URL configuration from React Query cached data
  const loadDataMateConfig = () => {
    if (configData?.app && typeof configData.app.datamateUrl === "string") {
      setDataMateUrl(configData.app.datamateUrl);
    } else {
      setDataMateUrl("");
    }

    if (
      configData?.app &&
      typeof configData.app.modelEngineEnabled === "boolean"
    ) {
      setModelEngineEnabled(configData.app.modelEngineEnabled);
    }

    return configData?.app?.datamateUrl || "";
  };

  // Get context values
  const {
    state: kbState,
    fetchKnowledgeBases,
    listPagination,
    createKnowledgeBase,
    deleteKnowledgeBase,
    setActiveKnowledgeBase,
    updateKnowledgeBase,
    refreshKnowledgeBaseData,
    refreshKnowledgeBaseDataWithDataMate,
    dispatch: kbDispatch,
  } = useKnowledgeBaseContext();

  const {
    state: docState,
    clearDocuments,
    fetchDocuments,
    uploadDocuments,
    deleteDocument,
  } = useDocumentContext();

  const { state: uiState, setDragging, dispatch: uiDispatch } = useUIContext();

  // Check if ModelEngine is enabled (from config API)
  const [modelEngineEnabled, setModelEngineEnabled] = useState(false);

  // Create mode state
  const [isCreatingMode, setIsCreatingMode] = useState(false);
  const [newKbName, setNewKbName] = useState("");
  const [newKbGrant, setNewKbGrant] = useState<GrantDraft>();
  const [newKbPreserveSourceFile, setNewKbPreserveSourceFile] =
    useState<boolean>(true);
  const [newKbQuotaBytes, setNewKbQuotaBytes] = useState<number | null>(null);
  const [newKbEmbeddingModel, setNewKbEmbeddingModel] = useState<string>(""); // Selected embedding model for new KB
  const [editingEmbeddingModel, setEditingEmbeddingModel] =
    useState<ModelOption | null>(null);
  const [modelEditorContainer, setModelEditorContainer] =
    useState<HTMLDivElement | null>(null);
  const [uploadFiles, setUploadFiles] = useState<File[]>([]);
  const [hasClickedUpload, setHasClickedUpload] = useState(false);
  const [showEmbeddingWarning, setShowEmbeddingWarning] = useState(false);
  const [showAutoDeselectModal, setShowAutoDeselectModal] = useState(false);
  const [newlyCreatedKbId, setNewlyCreatedKbId] = useState<string | null>(null); // Track newly created KB waiting for documents

  // Embedding models are only needed once the create dialog is open.
  const {
    models,
    isSuccess: modelsLoaded,
    isFetching: modelsFetching,
    refetch: refetchModels,
  } = useModelList({
    enabled: isCreatingMode,
  });

  // Search and filter state
  const [searchQuery, setSearchQuery] = useState("");
  const [tagFilter, setTagFilter] = useState<TagResourcePredicate[]>([]);
  const [listPage, setListPage] = useState(1);
  const [listPageSize, setListPageSize] = useState(12);
  const initialLoadStartedRef = useRef(false);
  const listRequestKey = JSON.stringify([listPage, listPageSize, searchQuery]);
  const [completedListRequestKey, setCompletedListRequestKey] = useState<
    string | null
  >(null);
  const initialListPending = completedListRequestKey !== listRequestKey;
  const contentRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    let cancelled = false;
    const initial = !initialLoadStartedRef.current;
    const timer = window.setTimeout(
      () => {
        initialLoadStartedRef.current = true;
        void fetchKnowledgeBases(!initial, false, initial, {
          keyword: searchQuery,
          offset: (listPage - 1) * listPageSize,
          limit: listPageSize,
        })
          .catch((error) => {
            log.error("Failed to load the knowledge catalog page", error);
          })
          .finally(() => {
            if (!cancelled) setCompletedListRequestKey(listRequestKey);
          });
      },
      initial ? 0 : 250
    );
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [
    fetchKnowledgeBases,
    listRequestKey,
    listPage,
    listPageSize,
    searchQuery,
  ]);

  // The open knowledge base is mirrored into the address (`?kb=<id>`) so that
  // a refresh or a shared link reopens it instead of falling back to the list.
  const searchParams = useSearchParams();
  // The router notifies us of navigation, but native history updates do not
  // immediately update its query snapshot.
  const urlKnowledgeBaseId =
    typeof window === "undefined"
      ? searchParams.get(KNOWLEDGE_BASE_URL_PARAM)
      : readBrowserKnowledgeBaseId();
  const activeKnowledgeBaseId = kbState.activeKnowledgeBase?.id ?? null;
  // Last values this effect has already reacted to. The address starts as
  // `undefined` so that an id present on load counts as a change.
  const handledUrlKnowledgeBaseIdRef = useRef<string | null | undefined>(
    undefined
  );
  const handledActiveKnowledgeBaseIdRef = useRef<string | null>(null);
  const restoreRequestIdRef = useRef(0);
  const dataMateEndpoint = configData?.app?.datamateUrl ?? null;

  const writeUrlKnowledgeBaseId = useCallback((id: string | null) => {
    const url = new URL(window.location.href);
    if (id) {
      url.searchParams.set(KNOWLEDGE_BASE_URL_PARAM, id);
    } else {
      url.searchParams.delete(KNOWLEDGE_BASE_URL_PARAM);
    }
    const query = url.searchParams.toString();
    window.history.replaceState(
      window.history.state,
      "",
      `${url.pathname}${query ? `?${query}` : ""}${url.hash}`
    );
    // The router re-renders with this value; remember it so that render and a
    // later external address change are told apart.
    handledUrlKnowledgeBaseIdRef.current = id;
  }, []);

  const selectKnowledgeBase = useCallback(
    (knowledgeBase: KnowledgeBase | null) => {
      restoreRequestIdRef.current += 1;
      writeUrlKnowledgeBaseId(knowledgeBase?.id ?? null);
      setActiveKnowledgeBase(knowledgeBase);
    },
    [setActiveKnowledgeBase, writeUrlKnowledgeBaseId]
  );

  useEffect(() => {
    const urlChanged =
      urlKnowledgeBaseId !== handledUrlKnowledgeBaseIdRef.current;
    handledUrlKnowledgeBaseIdRef.current = urlKnowledgeBaseId;
    const activeChanged =
      activeKnowledgeBaseId !== handledActiveKnowledgeBaseIdRef.current;
    handledActiveKnowledgeBaseIdRef.current = activeKnowledgeBaseId;

    const deleting = deletions?.find((item) => item.index_name === urlKnowledgeBaseId);
    if (deleting && urlKnowledgeBaseId) {
      knowledgeBasePollingService.stopDocumentPolling(urlKnowledgeBaseId);
      clearDocuments(urlKnowledgeBaseId);
      selectKnowledgeBase(null);
      if (deleting.status === "pending") message.info(t("knowledgeBase.message.deletePending"));
      return;
    }

    if (urlChanged) {
      // The address changed outside this page (page load, pasted link, or a
      // navigation back to the plain list address): apply it to the page.
      const requestId = ++restoreRequestIdRef.current;
      if (urlKnowledgeBaseId === activeKnowledgeBaseId) return;
      if (urlKnowledgeBaseId === null) {
        setActiveKnowledgeBase(null);
        return;
      }
      const restore = async () => {
        try {
          const knowledgeBase = await knowledgeBaseService.getKnowledgeBase(
            urlKnowledgeBaseId,
            dataMateEndpoint
          );
          if (
            requestId !== restoreRequestIdRef.current ||
            readBrowserKnowledgeBaseId() !== urlKnowledgeBaseId
          ) {
            return;
          }
          if (knowledgeBase && knowledgeBase.id === urlKnowledgeBaseId) {
            setActiveKnowledgeBase(knowledgeBase);
            void fetchDocuments(knowledgeBase.id, false, knowledgeBase.source);
          } else {
            selectKnowledgeBase(null);
            message.info(t("knowledgeBase.message.unavailable"));
          }
        } catch (error) {
          if (
            requestId !== restoreRequestIdRef.current ||
            readBrowserKnowledgeBaseId() !== urlKnowledgeBaseId
          ) {
            return;
          }
          if (
            [403, 404, ErrorCode.FORBIDDEN, ErrorCode.KNOWLEDGE_NOT_FOUND, ErrorCode.INDEX_NOT_FOUND]
              .some((code) => isApiErrorCode(error, code))
          ) {
            selectKnowledgeBase(null);
            message.info(t("knowledgeBase.message.unavailable"));
            return;
          }
          message.error(t("knowledgeBase.error.fetchListRetry"));
          // Keep the id in the address so that a reload can try again.
          log.error(
            "Failed to restore the knowledge base from the address:",
            error
          );
        }
      };
      void restore();
      return;
    }

    if (activeChanged && activeKnowledgeBaseId !== urlKnowledgeBaseId) {
      // The open knowledge base changed inside the page: mirror it into the
      // address and drop any restore that is still in flight.
      restoreRequestIdRef.current += 1;
      writeUrlKnowledgeBaseId(activeKnowledgeBaseId);
    }
  }, [
    urlKnowledgeBaseId,
    activeKnowledgeBaseId,
    deletions,
    clearDocuments,
    message,
    t,
    setActiveKnowledgeBase,
    fetchDocuments,
    selectKnowledgeBase,
    writeUrlKnowledgeBaseId,
    dataMateEndpoint,
  ]);

  const availableEmbeddingModels = useMemo(() => {
    const embeddingRelatedModels = models.filter(
      (model) => model.type === "embedding" || model.type === "multi_embedding"
    );
    const availableKeys = new Set(
      embeddingRelatedModels
        .filter((model) => model.connect_status === "available")
        .map((model) => `${model.displayName}::${model.type}`)
    );

    return embeddingRelatedModels.filter((model) => {
      if (model.connect_status === "available") {
        return true;
      }

      // For paired records created from a multi-embedding model, mirror availability by display name.
      if (model.type === "embedding") {
        return availableKeys.has(`${model.displayName}::multi_embedding`);
      }
      if (model.type === "multi_embedding") {
        return availableKeys.has(`${model.displayName}::embedding`);
      }
      return false;
    });
  }, [models]);

  // Select the default embedding model only while creating and only when the
  // user has not picked one, so closing the dialog never rewrites a draft.
  useEffect(() => {
    if (!isCreatingMode || !modelsLoaded || newKbEmbeddingModel) return;

    const configEmbeddingModel =
      modelConfig?.embedding?.displayName?.trim() || "";
    const configMultiEmbeddingModel =
      modelConfig?.multiEmbedding?.displayName?.trim() || "";
    const preferredModel = [
      { modelName: configEmbeddingModel, type: "embedding" },
      { modelName: configMultiEmbeddingModel, type: "multi_embedding" },
    ].find(
      ({ modelName, type }) =>
        !!modelName &&
        availableEmbeddingModels.some(
          (model) => model.displayName === modelName && model.type === type
        )
    );
    const defaultModel =
      (preferredModel &&
        toEmbeddingModelOptionValue(
          preferredModel.modelName,
          preferredModel.type
        )) ||
      (availableEmbeddingModels[0]
        ? toEmbeddingModelOptionValue(
            availableEmbeddingModels[0].displayName,
            availableEmbeddingModels[0].type
          )
        : "");
    if (defaultModel) {
      setNewKbEmbeddingModel(defaultModel);
    }
  }, [
    isCreatingMode,
    modelsLoaded,
    newKbEmbeddingModel,
    availableEmbeddingModels,
    modelConfig?.embedding?.displayName,
    modelConfig?.multiEmbedding?.displayName,
  ]);

  const resolveEmbeddingModelId = useCallback(
    ({
      displayName,
      modelType,
    }: {
      displayName?: string;
      modelType?: string;
    }) => {
      const normalizedDisplayName = (displayName || "").trim();
      const normalizedModelType = normalizeEmbeddingModelType(modelType || "");
      if (!normalizedDisplayName || !normalizedModelType) return undefined;

      return availableEmbeddingModels.find(
        (model) =>
          model.displayName === normalizedDisplayName &&
          model.type === normalizedModelType
      )?.id;
    },
    [availableEmbeddingModels]
  );

  // Open warning modal only when neither embedding nor multi-embedding is configured.
  useEffect(() => {
    const singleEmbeddingModelName =
      modelConfig?.embedding?.displayName?.trim();
    const multiEmbeddingModelName =
      modelConfig?.multiEmbedding?.displayName?.trim();
    setShowEmbeddingWarning(
      !singleEmbeddingModelName && !multiEmbeddingModelName
    );
  }, [
    modelConfig?.embedding?.displayName,
    modelConfig?.multiEmbedding?.displayName,
  ]);

  // Add event listener for selecting new knowledge base
  useEffect(() => {
    const handleSelectNewKnowledgeBase = (e: CustomEvent) => {
      const { knowledgeBase } = e.detail;
      if (knowledgeBase) {
        setIsCreatingMode(false);
        setHasClickedUpload(false);
        selectKnowledgeBase(knowledgeBase);
        fetchDocuments(knowledgeBase.id, false, knowledgeBase.source);
      }
    };

    window.addEventListener(
      "selectNewKnowledgeBase",
      handleSelectNewKnowledgeBase as EventListener
    );

    return () => {
      window.removeEventListener(
        "selectNewKnowledgeBase",
        handleSelectNewKnowledgeBase as EventListener
      );
    };
  }, [
    kbState.knowledgeBases,
    selectKnowledgeBase,
    fetchDocuments,
    setIsCreatingMode,
    setHasClickedUpload,
  ]);

  // User configuration loading and saving logic based on isActive state
  // Listen for isActive state changes
  useLayoutEffect(() => {
    // Clear cache that might affect state
    localStorage.removeItem("preloaded_kb_data");
    localStorage.removeItem("kb_cache");
  }, [isActive]);

  // Generate the default name from knowledge bases visible to the current user.
  const generateVisibleKbName = (existingKbs: KnowledgeBase[]): string => {
    const baseNamePrefix = t("knowledgeBase.name.new");
    const existingNames = new Set(existingKbs.map((kb) => kb.name));

    let counter = 1;
    while (true) {
      const candidate =
        counter === 1 ? baseNamePrefix : `${baseNamePrefix}${counter - 1}`;

      if (!existingNames.has(candidate)) {
        return candidate;
      }

      counter++;
    }
  };

  // Handle knowledge base click logic, set current active knowledge base
  const handleKnowledgeBaseClick = (
    kb: KnowledgeBase,
    fromUserClick: boolean = true
  ) => {
    // Only reset creation mode when user clicks
    if (fromUserClick) {
      setIsCreatingMode(false); // Reset creating mode
      setHasClickedUpload(false); // Reset upload button click state
    }

    // Whether switching knowledge base or not, need to get latest document information
    const isChangingKB =
      !kbState.activeKnowledgeBase || kb.id !== kbState.activeKnowledgeBase.id;

    // If switching knowledge base, update active state and clear newly created flag
    if (isChangingKB) {
      selectKnowledgeBase(kb);
      // Clear newly created flag when switching to a different knowledge base
      if (newlyCreatedKbId !== null && newlyCreatedKbId !== kb.id) {
        setNewlyCreatedKbId(null);
      }
    }

    void fetchDocuments(kb.id, true, kb.source)
      .then(() => fetchKnowledgeBases(false, true))
      .catch((error) =>
        log.error("Failed to refresh the knowledge base catalog:", error)
      );
  };

  // Add a drag and drop upload related handler function
  const handleDragOver = (e: React.DragEvent) => {
    e.preventDefault();
    setDragging(true);
  };

  const handleDragLeave = () => {
    setDragging(false);
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setDragging(false);

    // Only the upload drop zone accepts files. A drop anywhere else keeps the
    // browser from navigating, but never queues an upload.
    // Do not allow uploads when active KB source is datamate
    if (
      kbState.activeKnowledgeBase &&
      kbState.activeKnowledgeBase.source === "datamate" &&
      !isCreatingMode
    ) {
      message.warning(t("document.message.uploadDisabledForDataMate"));
    }
  };

  // Handle knowledge base deletion
  const handleDelete = async (id: string) => {
    // Find the knowledge base to check its source
    const kb =
      kbState.knowledgeBases.find((kb) => kb.id === id) ??
      (kbState.activeKnowledgeBase?.id === id
        ? kbState.activeKnowledgeBase
        : undefined);

    if (kb?.source === "datamate") {
      // Show informational message for DataMate knowledge bases
      Modal.info({
        title: t("knowledgeBase.modal.deleteDataMate.title", { name: kb.name }),
        content: t("knowledgeBase.modal.deleteDataMate.content"),
        okText: t("common.confirm"),
        centered: true,
      });
      return;
    }

    // Deletion cascades: the dialog lists the agents that lose their binding,
    // plus a fixed notice for conversations.
    const preview = await knowledgeBaseService.previewBoundAgents(id);

    // Normal delete confirmation for local knowledge bases
    confirm({
      title: t("knowledgeBase.modal.deleteConfirm.title", {
        name: kb?.name ?? id,
      }),
      content: (
        <div>
          <div>{t("knowledgeBase.modal.deleteConfirm.content")}</div>
          <KnowledgeBaseDeleteNotice preview={preview} />
        </div>
      ),
      okText: t("knowledgeBase.modal.deleteConfirm.confirm"),
      cancelText: t("common.cancel"),
      danger: true,
      onOk: async () => {
        try {
          const receipt = await deleteKnowledgeBase(id);
          knowledgeBasePollingService.stopDocumentPolling(id);
          clearDocuments(id);
          if (readBrowserKnowledgeBaseId() === id) returnToCatalog();
          if (receipt.status === "pending") {
            trackDeletions([receipt.knowledge_id]);
            message.info(t("knowledgeBase.message.deletePending"));
          } else {
            message.success(t("knowledgeBase.message.deleteSuccess"));
          }
          refreshKnowledgeBaseCatalog();
        } catch (error) {
          message.error(
            formatKnowledgeBaseDeleteError(
              error,
              t,
              "knowledgeBase.message.deleteError"
            )
          );
        }
      },
    });
  };

  // Handle knowledge base sync (includes both indices and DataMate sync and create records)
  const handleSync = async () => {
    // Set sync loading state
    kbDispatch({
      type: KNOWLEDGE_BASE_ACTION_TYPES.SET_SYNC_LOADING,
      payload: true,
    });

    try {
      // Check if ModelEngine is enabled to determine sync behavior
      if (modelEngineEnabled) {
        // When ModelEngine is enabled, sync both local and DataMate knowledge bases
        await refreshKnowledgeBaseDataWithDataMate();
      } else {
        // When ModelEngine is disabled, only sync local knowledge bases
        await refreshKnowledgeBaseData(true);
      }

      // Use unified success message
      message.success(t("knowledgeBase.message.syncSuccess"));
    } catch (error) {
      // Check if it's a DataMate sync error
      if (error instanceof Error && error.name === "DataMateSyncError") {
        // Show DataMate-specific friendly error message
        message.error(t("knowledgeBase.message.syncDataMateError"));
      } else {
        // Use unified error message
        message.error(t("knowledgeBase.message.syncError"));
      }
    } finally {
      // Clear sync loading state
      kbDispatch({
        type: KNOWLEDGE_BASE_ACTION_TYPES.SET_SYNC_LOADING,
        payload: false,
      });
    }
  };

  // Handle DataMate configuration
  const [showDataMateConfigModal, setShowDataMateConfigModal] = useState(false);
  const [dataMateUrl, setDataMateUrl] = useState("");
  const [dataMateUrlError, setDataMateUrlError] = useState<string | null>(null);

  /**
   * Validate DataMate URL format
   * @param url URL to validate
   * @returns Error message if invalid, null if valid
   */
  const validateDataMateUrl = useCallback(
    (url: string): string | null => {
      if (!url || url.trim() === "") {
        return null; // Empty URL is valid (optional field)
      }

      // Check if URL has http:// or https:// protocol
      if (!url.startsWith("http://") && !url.startsWith("https://")) {
        return t("knowledgeBase.error.invalidUrlProtocol");
      }

      // Check if URL is a valid format (has hostname)
      try {
        const urlObj = new URL(url);
        if (!urlObj.hostname || urlObj.hostname.trim() === "") {
          return t("knowledgeBase.error.invalidUrlFormat");
        }
      } catch {
        return t("knowledgeBase.error.invalidUrlFormat");
      }

      return null; // Valid URL
    },
    [t]
  );

  // Monitor DataMate URL changes and validate
  useEffect(() => {
    // Clear error when URL changes
    if (dataMateUrlError) {
      setDataMateUrlError(null);
    }
  }, [dataMateUrl]);

  const handleDataMateConfig = () => {
    setShowDataMateConfigModal(true);
  };

  const handleDataMateConfigSave = async () => {
    // Validate URL format before saving
    const urlError = validateDataMateUrl(dataMateUrl);
    if (urlError) {
      setDataMateUrlError(urlError);
      return;
    }

    // Test connection and sync if URL is provided (non-empty)
    if (dataMateUrl.trim() !== "") {
      setDataMateUrlError(t("knowledgeBase.message.testingConnection"));
      try {
        // First test basic connection
        const connectionResult =
          await knowledgeBaseService.testDataMateConnection(dataMateUrl);
        if (!connectionResult.success) {
          setDataMateUrlError(t("knowledgeBase.error.connectionFailed"));
          return;
        }

        // Then test the actual sync endpoint (sync_datamate_knowledge)
        // This is the actual operation that will be used when syncing knowledge bases
        setDataMateUrlError(t("knowledgeBase.message.testingSync"));
        await knowledgeBaseService.syncDataMateAndCreateRecords(dataMateUrl);
      } catch (error) {
        setDataMateUrlError(t("knowledgeBase.error.syncFailed"));
        return;
      }
    }

    // Clear any previous error and proceed with saving
    setDataMateUrlError(null);

    try {
      const currentConfig = config;
      const updatedConfig = {
        ...currentConfig,
        app: {
          ...currentConfig.app,
          datamateUrl: dataMateUrl,
        },
      };

      updateConfig(updatedConfig);

      const ok = await saveConfig(updatedConfig as any);
      if (!ok) {
        message.error(t("knowledgeBase.message.dataMateConfigError"));
        return;
      }

      message.success(t("knowledgeBase.message.dataMateConfigSaved"));
      setDataMateUrl(dataMateUrl);
      await handleSync();
      setShowDataMateConfigModal(false);
    } catch (error) {
      log.error("Failed to save DataMate configuration:", error);
      message.error(t("knowledgeBase.message.dataMateConfigError"));
    }
  };

  // Reuse the page-level quota snapshot for upload blocking; the document
  // view must not issue a second quota request.
  const uploadStorageBlocked = quotaUsage?.tenant_warning_level === "blocked";
  const uploadStorageBlockedMessage = uploadStorageBlocked
    ? `Storage full — ${quotaUsage?.total_readable || "0"} / ${quotaUsage?.hard_limit_readable || "?"}. Uploads are blocked.`
    : undefined;

  // Refresh the catalog page after detail changes, keeping the current
  // keyword, filters and page.
  const refreshKnowledgeBaseCatalog = useCallback(() => {
    void fetchKnowledgeBases(false, true, false, {
      keyword: searchQuery,
      offset: (listPage - 1) * listPageSize,
      limit: listPageSize,
    });
  }, [fetchKnowledgeBases, listPage, listPageSize, searchQuery]);

  const returnToCatalog = () => {
    selectKnowledgeBase(null);
    setIsCreatingMode(false);
    setHasClickedUpload(false);
    setUploadFiles([]);
  };

  // Handle new knowledge base creation
  const handleCreateNew = () => {
    // Clear active knowledge base selection when entering create mode
    // This prevents issues with chunk loading from previously selected KB
    selectKnowledgeBase(null);

    // Generate the default name without probing hidden tenant knowledge bases.
    const defaultName = generateVisibleKbName(kbState.knowledgeBases);
    setNewKbName(defaultName);
    setNewKbGrant(undefined);
    setNewKbPreserveSourceFile(true);
    setNewKbQuotaBytes(null);
    // Clear the previous choice; the load effect picks the default once the
    // embedding models have actually arrived.
    setNewKbEmbeddingModel("");
    setIsCreatingMode(true);
    setHasClickedUpload(false); // Reset upload button click state
    setUploadFiles([]); // Reset upload files array, clear all pending upload files
  };

  // Handle document deletion
  const handleDeleteDocument = (docId: string, fileId?: string) => {
    const kbId = kbState.activeKnowledgeBase?.id;
    if (!kbId) return;
    if (kbState.activeKnowledgeBase?.permission === "READ_ONLY") {
      message.error(t("errorCode.000202", "Access forbidden."));
      return;
    }

    confirm({
      title: t("document.modal.deleteConfirm.title"),
      content: t("document.modal.deleteConfirm.content"),
      okText: t("common.confirm"),
      cancelText: t("common.cancel"),
      danger: true,
      onOk: async () => {
        try {
          const status = await deleteDocument(kbId, docId, fileId);
          if (status === "pending") {
            message.info(t("document.message.deletePending"));
          } else {
            message.success(t("document.message.deleteSuccess"));
          }
        } catch (error) {
          message.error(
            t(
              isApiErrorCode(error, "KNOWLEDGE_DELETION_SOURCE_UNVERIFIED")
                ? "document.message.deleteSourceUnverified"
                : "document.message.deleteError"
            )
          );
        }
      },
    });
  };

  // Create the knowledge base from the modal, then upload the selected files if any.
  const handleFileUpload = async (selectedFiles: File[] = uploadFiles) => {
    if (
      !isCreatingMode &&
      kbState.activeKnowledgeBase?.permission === "READ_ONLY"
    ) {
      message.error(t("errorCode.000202", "Access forbidden."));
      return;
    }
    if (!isCreatingMode && !selectedFiles.length) {
      message.warning(t("document.message.noFiles"));
      return;
    }
    const filesToUpload = selectedFiles;

    if (isCreatingMode) {
      if (newKbGrant?.scope === "groups" && !newKbGrant.items.length) {
        message.warning(t("resourceGrant.selectGroupsHint"));
        return;
      }
      if (!newKbName || newKbName.trim() === "") {
        message.warning(t("knowledgeBase.message.nameRequired"));
        return;
      }
      if (!newKbEmbeddingModel) {
        message.warning(t("knowledgeBase.message.embeddingModelRequired"));
        return;
      }
      if (!selectedFiles.length) {
        message.warning(t("knowledgeBase.message.noFiles"));
        return;
      }

      setHasClickedUpload(true);
      let knowledgeBaseCreated = false;

      try {
        const nameExistsResult =
          await knowledgeBaseService.checkKnowledgeBaseNameExists(
            newKbName.trim()
          );

        if (nameExistsResult) {
          message.error(
            t("knowledgeBase.message.nameExists", { name: newKbName.trim() })
          );
          setHasClickedUpload(false);
          return;
        }

        const parsedSelectedModel =
          parseEmbeddingModelOptionValue(newKbEmbeddingModel);
        const selectedModelId = resolveEmbeddingModelId({
          displayName: parsedSelectedModel.displayName,
          modelType: parsedSelectedModel.type,
        });
        if (selectedModelId === undefined) {
          throw new Error("Selected embedding model could not be resolved");
        }

        const newKB = await createKnowledgeBase(
          newKbName.trim(),
          t("knowledgeBase.description.default"),
          "elasticsearch",
          undefined,
          undefined,
          selectedModelId,
          newKbPreserveSourceFile,
          newKbQuotaBytes,
          newKbGrant ? toGrantPayload(newKbGrant) : undefined
        );
        knowledgeBaseCreated = true;
        knowledgeBasePollingService.triggerKnowledgeBaseListUpdate(true);

        setIsCreatingMode(false);
        selectKnowledgeBase(newKB);
        setHasClickedUpload(false);
        setNewlyCreatedKbId(filesToUpload.length > 0 ? newKB.id : null); // Mark this KB as newly created when files need processing

        if (!filesToUpload.length) {
          setUploadFiles([]);
          return;
        }

        await uploadDocuments(newKB.id, filesToUpload);
        if (readBrowserKnowledgeBaseId() !== newKB.id) return;
        setUploadFiles([]);

        knowledgeBasePollingService
          .handleNewKnowledgeBaseCreation(
            newKB.id,
            newKB.name,
            0,
            filesToUpload.length,
            (populatedKB) => {
              if (readBrowserKnowledgeBaseId() === newKB.id) {
                setActiveKnowledgeBase(populatedKB);
              }
              knowledgeBasePollingService.triggerKnowledgeBaseListUpdate(true);
              // Clear the newly created flag when documents are ready
              setNewlyCreatedKbId((pending) =>
                pending === newKB.id ? null : pending
              );
            }
          )
          .catch((pollingError) => {
            log.error("Knowledge base creation polling failed:", pollingError);
            // Clear the flag even on error to avoid stuck loading state
            setNewlyCreatedKbId((pending) =>
              pending === newKB.id ? null : pending
            );
          });
      } catch (error) {
        message.error(
          knowledgeBaseCreated
            ? t("knowledgeBase.message.createdUploadFailed", {
                reason: getKnowledgeBaseUploadErrorMessage(error, t),
              })
            : getKnowledgeBaseCreateErrorMessage(error, newKbName.trim(), t)
        );
        setHasClickedUpload(false);
        // Clear the waiting flag so a failed upload cannot leave the page
        // stuck on "waiting for task creation".
        setNewlyCreatedKbId(null);
        throw error;
      }
      return;
    }

    const kbId = kbState.activeKnowledgeBase?.id;
    if (!kbId) {
      message.warning(t("knowledgeBase.message.selectFirst"));
      return;
    }

    try {
      const activeKbModelId = resolveEmbeddingModelId({
        displayName: kbState.activeKnowledgeBase?.embeddingModel,
        modelType: kbState.activeKnowledgeBase?.is_multimodal
          ? "multi_embedding"
          : "embedding",
      });

      await uploadDocuments(kbId, filesToUpload);
      if (readBrowserKnowledgeBaseId() !== kbId) return;
      setUploadFiles([]);
      message.success(t("knowledgeBase.message.uploadSubmitted"));

      knowledgeBasePollingService.triggerKnowledgeBaseListUpdate(true);

      knowledgeBasePollingService.startDocumentStatusPolling(kbId);
    } catch (error) {
      message.error(getKnowledgeBaseUploadErrorMessage(error, t));
      throw error;
    }
  };

  // File selection handling
  const handleFileSelect = (files: File[]) => {
    if (files && files.length > 0) {
      setUploadFiles(files);
    }
  };

  // Get current viewing knowledge base documents
  const viewingDocuments = (() => {
    // In creation mode return empty array because new knowledge base has no documents yet
    if (isCreatingMode) {
      return [];
    }

    // In normal mode, use activeKnowledgeBase
    return kbState.activeKnowledgeBase
      ? docState.documentsMap[kbState.activeKnowledgeBase.id] || []
      : [];
  })();

  // Get current knowledge base name
  const viewingKbName =
    kbState.activeKnowledgeBase?.name || (isCreatingMode ? newKbName : "");

  const activeKnowledgeBaseQuota: KBQuotaStatus | undefined = useMemo(() => {
    const activeKnowledgeBase = kbState.activeKnowledgeBase;
    if (!activeKnowledgeBase) return undefined;

    const indexName = activeKnowledgeBase.index_name || activeKnowledgeBase.id;
    return quotaUsage?.breakdown?.find(
      (quota) => quota.index_name === indexName
    );
  }, [kbState.activeKnowledgeBase, quotaUsage]);

  // Check if current knowledge base is newly created and waiting for documents
  const isNewlyCreatedAndWaiting =
    newlyCreatedKbId !== null &&
    kbState.activeKnowledgeBase?.id === newlyCreatedKbId &&
    viewingDocuments.length === 0;

  // As long as any document upload succeeds, immediately switch creation mode to false
  useEffect(() => {
    if (isCreatingMode && viewingDocuments.length > 0) {
      setIsCreatingMode(false);
    }
  }, [isCreatingMode, viewingDocuments.length]);

  // Clear newly created flag when documents arrive
  useEffect(() => {
    if (newlyCreatedKbId !== null && viewingDocuments.length > 0) {
      setNewlyCreatedKbId(null);
    }
  }, [newlyCreatedKbId, viewingDocuments.length]);

  const source = kbState.activeKnowledgeBase?.source;
  const localKbId =
    source === "nexent" || source === "elasticsearch"
      ? activeKnowledgeBaseId
      : null;
  const hasPendingDocuments = viewingDocuments.some((doc) =>
    NON_TERMINAL_STATUSES.includes(doc.status)
  );

  useEffect(() => {
    knowledgeBasePollingService.setActiveKnowledgeBase(localKbId);
    return () => knowledgeBasePollingService.setActiveKnowledgeBase(null);
  }, [localKbId]);

  // Reopening the detail has no upload callback to restart status updates.
  useEffect(() => {
    if (!localKbId || !hasPendingDocuments) return;
    knowledgeBasePollingService.startDocumentStatusPolling(localKbId);
    return () => knowledgeBasePollingService.stopDocumentPolling();
  }, [localKbId, hasPendingDocuments]);

  // In creation mode, reset "name already exists" state when knowledge base name changes
  const handleNameChange = (name: string) => {
    setNewKbName(name);
  };

  const handleCloseCreateModal = () => {
    setEditingEmbeddingModel(null);
    setIsCreatingMode(false);
    setHasClickedUpload(false);
    setUploadFiles([]);
  };
  const canDismissCreateDrawer =
    !editingEmbeddingModel && !hasClickedUpload && !docState.isUploading;

  const refreshEditedEmbeddingModel = async (model: ModelOption) => {
    const refreshed = await refetchModels();
    const updatedModel = refreshed.data?.find(({ id }) => id === model.id);
    if (refreshed.isError || !updatedModel) return;

    const previousValue = toEmbeddingModelOptionValue(
      model.displayName,
      model.type
    );
    const updatedValue = toEmbeddingModelOptionValue(
      updatedModel.displayName,
      updatedModel.type
    );
    setNewKbEmbeddingModel((current) =>
      current === previousValue ? updatedValue : current
    );
  };

  const pageClassName = `h-full w-full p-6${
    kbState.activeKnowledgeBase ? " bg-[var(--navigation-surface)]" : ""
  }`;
  const contentStyle = kbState.activeKnowledgeBase
    ? {
        maxWidth: SETUP_PAGE_CONTAINER.MAX_WIDTH,
        padding: `0 ${SETUP_PAGE_CONTAINER.HORIZONTAL_PADDING}`,
      }
    : undefined;

  // If Embedding model is not configured, show warning container instead of content
  if (showEmbeddingWarning) {
    return (
      <div className={pageClassName}>
        <div className="w-full h-full mx-auto relative" style={contentStyle}>
          <div
            className={STANDARD_CARD.BASE_CLASSES}
            style={{
              height: SETUP_PAGE_CONTAINER.MAIN_CONTENT_HEIGHT,
              padding: STANDARD_CARD.PADDING,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
            }}
          >
            <div className="text-center">
              <WarningFilled
                className="text-yellow-500 mb-4"
                style={{ fontSize: 48 }}
              />
              <div className="text-base text-gray-800 font-semibold">
                {t("embedding.knowledgeBaseDisabledWarningModal.title")}
              </div>
            </div>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className={pageClassName}>
      <div
        className="w-full h-full mx-auto relative"
        style={contentStyle}
        ref={contentRef}
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        onDrop={handleDrop}
      >
        <div className="w-full h-full">
          {!kbState.activeKnowledgeBase ? (
            <>
              <KnowledgeBaseList
                knowledgeBases={kbState.knowledgeBases}
                activeKnowledgeBase={kbState.activeKnowledgeBase}
                isLoading={kbState.isLoading}
                syncLoading={kbState.syncLoading}
                totalCount={listPagination.total}
                page={listPage}
                pageSize={listPageSize}
                onPageChange={setListPage}
                onPageSizeChange={(size) => {
                  setListPageSize(size);
                  setListPage(1);
                }}
                error={kbState.error}
                onRetry={() => {
                  void fetchKnowledgeBases(true, false, false);
                }}
                quotaUsage={quotaUsage}
                serverFiltered
                initialLoadPending={initialListPending}
                onClick={handleKnowledgeBaseClick}
                onSync={handleSync}
                onCreateNew={handleCreateNew}
                onDataMateConfig={handleDataMateConfig}
                showDataMateConfig={modelEngineEnabled}
                getModelDisplayName={(modelId) => modelId}
                containerHeight={SETUP_PAGE_CONTAINER.MAIN_CONTENT_HEIGHT}
                onKnowledgeBaseChange={() => {}} // No need to trigger repeatedly here as it's already handled in handleKnowledgeBaseClick
                onCatalogRefresh={(pendingIds) => {
                  if (pendingIds?.length) {
                    trackDeletions(pendingIds);
                    message.info(t("knowledgeBase.batch.pending", { count: pendingIds.length }));
                  }
                  refreshKnowledgeBaseCatalog();
                }}
                // Search and filter props
                tagFilter={tagFilter}
                onTagFilterChange={(values) => {
                  setTagFilter(values);
                  setListPage(1);
                }}
                searchQuery={searchQuery}
                onSearchChange={(value) => {
                  setSearchQuery(value);
                  setListPage(1);
                }}
              />
              <Drawer
                open={isCreatingMode}
                title={
                  <div className="flex items-center gap-3">
                    <span className="flex size-11 shrink-0 items-center justify-center rounded-lg bg-[var(--color-select)] text-[var(--color-brand)]">
                      <FolderPlus size={21} aria-hidden />
                    </span>
                    <div>
                      <h2 className="text-lg font-semibold">
                        {t("document.title.createNew")}
                      </h2>
                      <p className="mt-1 text-body-1 font-normal text-[var(--color-text-secondary)]">
                        {t("knowledgeBase.create.subtitle")}
                      </p>
                    </div>
                  </div>
                }
                footer={
                  <div className="flex justify-end gap-3">
                    <Button
                      onClick={handleCloseCreateModal}
                      disabled={hasClickedUpload || docState.isUploading}
                    >
                      {t("common.cancel")}
                    </Button>
                    <Button
                      type="primary"
                      loading={hasClickedUpload || docState.isUploading}
                      disabled={
                        !newKbName.trim() ||
                        (newKbGrant?.scope === "groups" &&
                          !newKbGrant.items.length) ||
                        !newKbEmbeddingModel ||
                        !uploadFiles.length ||
                        modelsFetching ||
                        hasClickedUpload ||
                        docState.isUploading
                      }
                      onClick={() => {
                        void handleFileUpload(uploadFiles).catch(() => {
                          // The upload handler reports creation and upload errors.
                        });
                      }}
                    >
                      {t("knowledgeBase.create.submit")}
                    </Button>
                  </div>
                }
                placement="right"
                size="min(800px, 100vw)"
                closable={{
                  placement: "end",
                  disabled: hasClickedUpload || docState.isUploading,
                }}
                keyboard={canDismissCreateDrawer}
                mask={{ closable: false }}
                destroyOnHidden
                onClose={handleCloseCreateModal}
                styles={{
                  body: { padding: 0 },
                  header: { padding: "20px 24px" },
                  footer: { padding: "12px 24px" },
                }}
              >
                <DocumentList
                  key="create-mode"
                  documents={[]}
                  onDelete={() => {}}
                  knowledgeBaseSource=""
                  isCreatingMode={true}
                  knowledgeBaseId=""
                  knowledgeBaseName={newKbName}
                  onNameChange={handleNameChange}
                  selectedFiles={uploadFiles}
                  hasDocuments={hasClickedUpload || docState.isUploading}
                  // Group permission and user groups for create mode
                  grant={newKbGrant}
                  onGrantChange={setNewKbGrant}
                  preserveSourceFile={newKbPreserveSourceFile}
                  onPreserveSourceFileChange={setNewKbPreserveSourceFile}
                  quotaLimitBytes={newKbQuotaBytes}
                  onQuotaLimitBytesChange={setNewKbQuotaBytes}
                  // Embedding model for create mode
                  availableEmbeddingModels={availableEmbeddingModels}
                  selectedEmbeddingModel={newKbEmbeddingModel}
                  onEmbeddingModelChange={setNewKbEmbeddingModel}
                  onEditEmbeddingModel={setEditingEmbeddingModel}
                  // Upload related props
                  isDragging={uiState.isDragging}
                  onDragOver={handleDragOver}
                  onDragLeave={handleDragLeave}
                  onDrop={handleDrop}
                  onFileSelect={handleFileSelect}
                  onUpload={handleFileUpload}
                  isUploading={docState.isUploading}
                  uploadStorageBlocked={uploadStorageBlocked}
                  uploadStorageBlockedMessage={uploadStorageBlockedMessage}
                />
                <div ref={setModelEditorContainer} />
                {editingEmbeddingModel && modelEditorContainer && (
                  <ModelEditDialog
                    key={editingEmbeddingModel.id}
                    model={editingEmbeddingModel}
                    defaultAdvancedOpen
                    portalContainer={modelEditorContainer}
                    onClose={() => setEditingEmbeddingModel(null)}
                    onSuccess={() =>
                      void refreshEditedEmbeddingModel(editingEmbeddingModel)
                    }
                  />
                )}
              </Drawer>
            </>
          ) : (
            <div className="flex h-full min-h-0 flex-col">
              <header className="flex min-h-16 shrink-0 items-center border-b border-gray-200 bg-[var(--navigation-surface)] py-3">
                <Button
                  type="text"
                  className="!inline-flex !h-10 min-w-0 max-w-full !gap-2 !rounded-lg !bg-white !px-3 hover:!bg-[var(--color-select)]"
                  aria-label={t("knowledgeBase.page.back")}
                  title={t("knowledgeBase.page.back")}
                  onClick={returnToCatalog}
                >
                  <ArrowLeft size={14} className="shrink-0" aria-hidden />
                  <span className="flex size-5 shrink-0 items-center justify-center rounded bg-[var(--color-select)] text-[var(--color-brand)]">
                    <FolderOpen size={14} aria-hidden />
                  </span>
                  <span className="truncate">{viewingKbName}</span>
                </Button>
              </header>
              <div className="min-h-0 flex-1">
                <DocumentList
                  key={`kb-${kbState.activeKnowledgeBase.id}`}
                  documents={viewingDocuments}
                  onDelete={handleDeleteDocument}
                  knowledgeBaseSource={kbState.activeKnowledgeBase?.source}
                  knowledgeBaseId={kbState.activeKnowledgeBase.id}
                  knowledgeBaseName={viewingKbName}
                  catalogKnowledgeBase={kbState.activeKnowledgeBase}
                  onCatalogRefresh={refreshKnowledgeBaseCatalog}
                  onAccessLost={() => {
                    returnToCatalog();
                    refreshKnowledgeBaseCatalog();
                  }}
                  onDeleteKnowledgeBase={() =>
                    void handleDelete(kbState.activeKnowledgeBase!.id)
                  }
                  onCatalogKnowledgeBaseChange={(updatedKnowledgeBase) => {
                    updateKnowledgeBase(updatedKnowledgeBase);
                    if (
                      readBrowserKnowledgeBaseId() === updatedKnowledgeBase.id
                    ) {
                      setActiveKnowledgeBase(updatedKnowledgeBase);
                    }
                  }}
                  quotaStatus={activeKnowledgeBaseQuota}
                  knowledgeBaseModel={
                    kbState.activeKnowledgeBase.embeddingModel
                  }
                  hasDocuments={viewingDocuments.length > 0}
                  isNewlyCreatedAndWaiting={isNewlyCreatedAndWaiting}
                  onChunkCountChange={() => {
                    // Trigger knowledge base list update to refresh chunk count
                    knowledgeBasePollingService.triggerKnowledgeBaseListUpdate(
                      true
                    );
                  }}
                  onRefresh={() => {
                    if (kbState.activeKnowledgeBase) {
                      void fetchDocuments(
                        kbState.activeKnowledgeBase.id,
                        true,
                        kbState.activeKnowledgeBase.source
                      );
                    }
                  }}
                  permission={kbState.activeKnowledgeBase?.permission}
                  summaryFrequency={
                    kbState.activeKnowledgeBase?.summaryFrequency
                  }
                  onSummaryFrequencyChange={(frequency) => {
                    if (kbState.activeKnowledgeBase) {
                      knowledgeBaseService
                        .updateSummaryFrequency(
                          kbState.activeKnowledgeBase.id,
                          frequency
                        )
                        .then(() => {
                          const updatedKB: KnowledgeBase = {
                            ...kbState.activeKnowledgeBase!,
                            summaryFrequency: frequency,
                          };
                          updateKnowledgeBase(updatedKB);
                          if (readBrowserKnowledgeBaseId() === updatedKB.id) {
                            setActiveKnowledgeBase(updatedKB);
                          }
                        })
                        .catch((error) => {
                          log.error(
                            "Failed to update summary frequency:",
                            error
                          );
                        });
                    }
                  }}
                  // Upload related props
                  isDragging={uiState.isDragging}
                  onDragOver={handleDragOver}
                  onDragLeave={handleDragLeave}
                  onDrop={handleDrop}
                  onFileSelect={handleFileSelect}
                  onUpload={handleFileUpload}
                  isUploading={docState.isUploading}
                  uploadStorageBlocked={uploadStorageBlocked}
                  uploadStorageBlockedMessage={uploadStorageBlockedMessage}
                />
              </div>
            </div>
          )}
        </div>
      </div>

      <Modal
        open={showAutoDeselectModal}
        title={null}
        onOk={() => setShowAutoDeselectModal(false)}
        onCancel={() => setShowAutoDeselectModal(false)}
        okText={t("common.confirm")}
        cancelButtonProps={{ style: { display: "none" } }}
        centered
        okButtonProps={{ type: "primary", danger: true }}
        getContainer={() => contentRef.current || document.body}
      >
        <div className="flex items-start gap-4">
          <ExclamationCircleFilled
            style={{
              color: token.colorWarning,
              fontSize: "22px",
              marginTop: "2px",
            }}
          />
          <div className="flex-1">
            <div className="text-base font-medium mb-3">
              {t("embedding.knowledgeBaseAutoDeselectModal.title")}
            </div>
            <div className="text-sm leading-6">
              {t("embedding.knowledgeBaseAutoDeselectModal.content")}
            </div>
          </div>
        </div>
      </Modal>

      <Modal
        open={showDataMateConfigModal}
        title={t("knowledgeBase.modal.dataMateConfig.title")}
        onOk={handleDataMateConfigSave}
        onCancel={() => {
          setShowDataMateConfigModal(false);
          // Clear error state
          setDataMateUrlError(null);
          // Reload config to ensure we have the latest values
          loadDataMateConfig();
        }}
        okText={t("common.save")}
        cancelText={t("common.cancel")}
        centered
        getContainer={() => contentRef.current || document.body}
        confirmLoading={kbState.syncLoading}
      >
        <div className="space-y-4">
          <div className="text-sm text-gray-600">
            {t("knowledgeBase.modal.dataMateConfig.description")}
          </div>
          <div className="space-y-3">
            <label className="block text-sm font-medium text-gray-700">
              {t("knowledgeBase.modal.dataMateConfig.urlLabel")}
            </label>
            <Input
              value={dataMateUrl}
              onChange={(e) => setDataMateUrl(e.target.value)}
              onBlur={() => {
                // Validate on blur
                const error = validateDataMateUrl(dataMateUrl);
                setDataMateUrlError(error);
              }}
              placeholder={t(
                "knowledgeBase.modal.dataMateConfig.urlPlaceholder"
              )}
            />
            {dataMateUrlError && (
              <div className="text-sm text-red-600">{dataMateUrlError}</div>
            )}
          </div>
        </div>
      </Modal>
    </div>
  );
}
