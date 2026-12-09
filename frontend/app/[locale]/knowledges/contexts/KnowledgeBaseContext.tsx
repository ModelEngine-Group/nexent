// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import {
  createContext,
  useReducer,
  useEffect,
  useContext,
  ReactNode,
  useCallback,
  useMemo,
  useRef,
  useState,
} from "react";
import { useTranslation } from "react-i18next";

import knowledgeBaseService from "@/services/knowledgeBaseService";

import {
  KnowledgeBase,
  KnowledgeBaseState,
  KnowledgeBaseAction,
  DataMateSyncError,
  KnowledgeBaseListFacets,
  KnowledgeBaseListQuery,
  KnowledgeBaseStatistics,
} from "@/types/knowledgeBase";
import { KNOWLEDGE_BASE_ACTION_TYPES } from "@/const/knowledgeBase";

import { useConfig } from "@/hooks/useConfig";
import log from "@/lib/logger";

const KNOWLEDGE_BASE_PAGE_SIZE = 10;

interface KnowledgeBaseListPagination {
  total: number;
  hasMore: boolean;
  nextOffset: number | null;
  facets: KnowledgeBaseListFacets;
  estimatedRowHeight: number;
  estimatedItemHeights: Record<string, number> | null;
}

// Reducer function
const knowledgeBaseReducer = (
  state: KnowledgeBaseState,
  action: KnowledgeBaseAction
): KnowledgeBaseState => {
  switch (action.type) {
    case KNOWLEDGE_BASE_ACTION_TYPES.FETCH_SUCCESS:
      return {
        ...state,
        knowledgeBases: action.payload,
        error: null,
      };
    case KNOWLEDGE_BASE_ACTION_TYPES.APPEND_PAGE: {
      const existing = new Set(state.knowledgeBases.map((kb) => kb.id));
      return {
        ...state,
        knowledgeBases: [
          ...state.knowledgeBases,
          ...action.payload.filter((kb) => !existing.has(kb.id)),
        ],
      };
    }
    case KNOWLEDGE_BASE_ACTION_TYPES.MERGE_STATISTICS: {
      const merge = (kb: KnowledgeBase) => {
        const stats = action.payload.get(Number(kb.knowledge_id));
        return kb.source === "nexent" && stats ? { ...kb, ...stats } : kb;
      };
      return {
        ...state,
        knowledgeBases: state.knowledgeBases.map(merge),
        activeKnowledgeBase: state.activeKnowledgeBase
          ? merge(state.activeKnowledgeBase)
          : null,
      };
    }
    case KNOWLEDGE_BASE_ACTION_TYPES.SELECT_KNOWLEDGE_BASE:
      return {
        ...state,
        selectedIds: action.payload,
      };
    case KNOWLEDGE_BASE_ACTION_TYPES.SET_ACTIVE:
      return {
        ...state,
        activeKnowledgeBase: action.payload,
      };
    case KNOWLEDGE_BASE_ACTION_TYPES.SET_MODEL:
      return {
        ...state,
        currentEmbeddingModel: action.payload,
      };
    case KNOWLEDGE_BASE_ACTION_TYPES.DELETE_KNOWLEDGE_BASE:
      return {
        ...state,
        knowledgeBases: state.knowledgeBases.filter(
          (kb) => kb.id !== action.payload
        ),
        selectedIds: state.selectedIds.filter((id) => id !== action.payload),
        activeKnowledgeBase:
          state.activeKnowledgeBase?.id === action.payload
            ? null
            : state.activeKnowledgeBase,
      };
    case KNOWLEDGE_BASE_ACTION_TYPES.ADD_KNOWLEDGE_BASE:
      if (state.knowledgeBases.some((kb) => kb.id === action.payload.id)) {
        return state; // If the knowledge base already exists, do not insert it
      }
      return {
        ...state,
        knowledgeBases: [...state.knowledgeBases, action.payload],
      };
    case KNOWLEDGE_BASE_ACTION_TYPES.UPDATE_KNOWLEDGE_BASE:
      return {
        ...state,
        knowledgeBases: state.knowledgeBases.map((kb) =>
          kb.id === action.payload.id ? action.payload : kb
        ),
      };
    case KNOWLEDGE_BASE_ACTION_TYPES.LOADING:
      return {
        ...state,
        isLoading: action.payload,
      };
    case KNOWLEDGE_BASE_ACTION_TYPES.SET_SYNC_LOADING:
      return {
        ...state,
        syncLoading: action.payload,
      };
    case KNOWLEDGE_BASE_ACTION_TYPES.SET_DATA_MATE_SYNC_ERROR:
      return {
        ...state,
        dataMateSyncError: action.payload,
      };
    case KNOWLEDGE_BASE_ACTION_TYPES.ERROR:
      return {
        ...state,
        error: action.payload,
      };
    default:
      return state;
  }
};

// Create context with default values
export const KnowledgeBaseContext = createContext<{
  state: KnowledgeBaseState;
  dispatch: React.Dispatch<KnowledgeBaseAction>;
  fetchKnowledgeBases: (
    skipHealthCheck?: boolean,
    shouldLoadSelected?: boolean,
    includeDataMateSync?: boolean,
    query?: KnowledgeBaseListQuery
  ) => Promise<void>;
  loadMoreKnowledgeBases: () => Promise<void>;
  listPagination: KnowledgeBaseListPagination;
  isLoadingMore: boolean;
  createKnowledgeBase: (
    name: string,
    description: string,
    source?: string,
    ingroup_permission?: string,
    group_ids?: number[],
    embeddingModelId?: number,
    preserve_source_file?: boolean,
    quota_limit_bytes?: number | null
  ) => Promise<KnowledgeBase>;
  deleteKnowledgeBase: (id: string, onPending?: () => void) => Promise<true | "pending" | "blocked">;
  selectKnowledgeBase: (id: string) => void;
  setActiveKnowledgeBase: (kb: KnowledgeBase | null) => void;
  updateKnowledgeBase: (kb: KnowledgeBase) => void;
  isKnowledgeBaseSelectable: (kb: KnowledgeBase) => boolean;
  hasKnowledgeBaseModelMismatch: (kb: KnowledgeBase) => boolean;
  refreshKnowledgeBaseData: (forceRefresh?: boolean) => Promise<void>;
  refreshKnowledgeBaseDataWithDataMate: () => Promise<void>;
}>({
  state: {
    knowledgeBases: [],
    selectedIds: [],
    activeKnowledgeBase: null,
    currentEmbeddingModel: null,
    currentMultiEmbeddingModel: null,
    isLoading: false,
    syncLoading: false,
    error: null,
  },
  dispatch: () => {},
  fetchKnowledgeBases: async () => {},
  loadMoreKnowledgeBases: async () => {},
  listPagination: {
    total: 0,
    hasMore: false,
    nextOffset: null,
    facets: { sources: [], models: [] },
    estimatedRowHeight: 112,
    estimatedItemHeights: null,
  },
  isLoadingMore: false,
  createKnowledgeBase: async () => {
    throw new Error("KnowledgeBaseProvider is required");
  },
  deleteKnowledgeBase: async () => "pending",
  selectKnowledgeBase: () => {},
  setActiveKnowledgeBase: () => {},
  updateKnowledgeBase: () => {},
  isKnowledgeBaseSelectable: () => false,
  hasKnowledgeBaseModelMismatch: () => false,
  refreshKnowledgeBaseData: async () => {},
  refreshKnowledgeBaseDataWithDataMate: async () => {},
});

// Custom hook for using the context
export const useKnowledgeBaseContext = () => useContext(KnowledgeBaseContext);

// Provider component
interface KnowledgeBaseProviderProps {
  children: ReactNode;
}

export const KnowledgeBaseProvider: React.FC<KnowledgeBaseProviderProps> = ({
  children,
}) => {
  const { t } = useTranslation();
  const queryRef = useRef<KnowledgeBaseListQuery>({});
  const listRequestIdRef = useRef(0);
  const statisticsAbortRef = useRef<AbortController | null>(null);
  const startListRequest = useCallback(() => {
    statisticsAbortRef.current?.abort();
    statisticsAbortRef.current = new AbortController();
    return ++listRequestIdRef.current;
  }, []);

  useEffect(() => () => statisticsAbortRef.current?.abort(), []);
  const [isLoadingMore, setIsLoadingMore] = useState(false);
  const [listPagination, setListPagination] =
    useState<KnowledgeBaseListPagination>({
      total: 0,
      hasMore: false,
      nextOffset: null,
      facets: { sources: [], models: [] },
      estimatedRowHeight: 112,
      estimatedItemHeights: null,
    });
  const { appConfig } = useConfig();
  const [state, dispatch] = useReducer(knowledgeBaseReducer, {
    knowledgeBases: [],
    selectedIds: [],
    activeKnowledgeBase: null,
    currentEmbeddingModel: null,
    currentMultiEmbeddingModel: null,
    isLoading: false,
    syncLoading: false,
    error: null,
    dataMateSyncError: undefined,
  });

  // Knowledge bases use their own embedding model. Global model configuration
  // must not prevent a knowledge base with content from being selected.
  const isKnowledgeBaseSelectable = useCallback(
    (kb: KnowledgeBase): boolean => {
      // Check if knowledge base has content (documents or chunks)
      const hasContent =
        (kb.documentCount || 0) > 0 || (kb.chunkCount || 0) > 0;

      // Empty knowledge bases cannot be selected
      if (!hasContent) {
        return false;
      }

      return true;
    },
    []
  );

  // Kept for context API compatibility; model availability is checked by the
  // knowledge base page against the knowledge base's own model record.
  const hasKnowledgeBaseModelMismatch = useCallback(() => false, []);

  const dataMateEndpoint = appConfig?.datamateUrl ?? null;
  const loadPageStatistics = useCallback(
    async (page: KnowledgeBase[], requestId: number) => {
      const ids = [
        ...new Set(
          page
            .filter(
              (kb) => kb.source === "nexent" && kb.statisticsState === "pending"
            )
            .map((kb) => Number(kb.knowledge_id))
            .filter((id) => Number.isSafeInteger(id) && id > 0)
        ),
      ];
      if (ids.length === 0) return;
      const signal = statisticsAbortRef.current?.signal;
      const fallback = { statisticsState: "unavailable" as const };
      let statistics: Map<number, KnowledgeBaseStatistics> | undefined;
      try {
        statistics = await knowledgeBaseService.getPageStatistics(ids, signal);
      } catch (error) {
        if (signal?.aborted || requestId !== listRequestIdRef.current) return;
        log.warn("Knowledge base page statistics unavailable", error);
      }
      if (signal?.aborted || requestId !== listRequestIdRef.current) return;
      dispatch({
        type: KNOWLEDGE_BASE_ACTION_TYPES.MERGE_STATISTICS,
        payload: new Map(ids.map((id) => [id, statistics?.get(id) ?? fallback])),
      });
    },
    []
  );

  const readCatalogPage = useCallback(
    async (
      skipHealthCheck: boolean,
      includeDataMateSync: boolean,
      query: KnowledgeBaseListQuery
    ) => {
      const result = await knowledgeBaseService.getKnowledgeBasesInfo(
        skipHealthCheck,
        includeDataMateSync,
        null,
        dataMateEndpoint,
        query,
        { strict: true, deferStatistics: true }
      );
      if (!includeDataMateSync || !dataMateEndpoint) return result;
      // Sync may append all external records; read the canonical page afterwards.
      const page = await knowledgeBaseService.getKnowledgeBasesInfo(
        true,
        false,
        null,
        dataMateEndpoint,
        query,
        { strict: true, deferStatistics: true }
      );
      return { ...page, dataMateSyncError: result.dataMateSyncError };
    },
    [dataMateEndpoint]
  );

  // Load knowledge base data (supports force fetch from server and load selected status) - optimized with useCallback
  const fetchKnowledgeBases = useCallback(
    async (
      skipHealthCheck = true,
      shouldLoadSelected = true,
      includeDataMateSync = true,
      query?: KnowledgeBaseListQuery
    ) => {
      if (query) queryRef.current = query;
      const requestId = startListRequest();

      dispatch({ type: KNOWLEDGE_BASE_ACTION_TYPES.LOADING, payload: true });
      // Clear previous DataMate sync error
      dispatch({
        type: KNOWLEDGE_BASE_ACTION_TYPES.SET_DATA_MATE_SYNC_ERROR,
        payload: undefined,
      });
      try {
        // Clear possible cache interference
        localStorage.removeItem("preloaded_kb_data");
        localStorage.removeItem("kb_cache");

        const result = await readCatalogPage(
          skipHealthCheck,
          includeDataMateSync,
          {
            ...queryRef.current,
            offset: queryRef.current.offset ?? 0,
            limit:
              query?.limit ??
              queryRef.current.limit ??
              KNOWLEDGE_BASE_PAGE_SIZE,
          }
        );
        if (requestId !== listRequestIdRef.current) return;

        dispatch({
          type: KNOWLEDGE_BASE_ACTION_TYPES.FETCH_SUCCESS,
          payload: result.knowledgeBases,
        });
        void loadPageStatistics(result.knowledgeBases, requestId);
        const externalCount = Math.max(
          0,
          result.knowledgeBases.length -
            (result.pageCount ?? result.knowledgeBases.length)
        );
        setListPagination({
          total: (result.total ?? result.knowledgeBases.length) + externalCount,
          hasMore: result.hasMore ?? false,
          nextOffset: result.nextOffset ?? null,
          facets: result.facets ?? { sources: [], models: [] },
          estimatedRowHeight: result.estimatedRowHeight ?? 112,
          estimatedItemHeights: result.estimatedItemHeights ?? null,
        });

        // Set DataMate sync error if present and throw to trigger error handling
        if (result.dataMateSyncError) {
          dispatch({
            type: KNOWLEDGE_BASE_ACTION_TYPES.SET_DATA_MATE_SYNC_ERROR,
            payload: result.dataMateSyncError,
          });
          // Throw DataMateSyncError to signal failure to the caller
          throw new DataMateSyncError(result.dataMateSyncError);
        }
      } catch (error) {
        if (requestId !== listRequestIdRef.current) return;
        // Check if it's a DataMate sync error
        if (error instanceof DataMateSyncError) {
          // Re-throw DataMateSyncError to be handled by the caller
          throw error;
        }
        log.error(t("knowledgeBase.error.fetchList"), error);
        dispatch({
          type: KNOWLEDGE_BASE_ACTION_TYPES.ERROR,
          payload: t("knowledgeBase.error.fetchListRetry"),
        });
      } finally {
        if (requestId === listRequestIdRef.current) {
          dispatch({
            type: KNOWLEDGE_BASE_ACTION_TYPES.LOADING,
            payload: false,
          });
        }
      }
    },
    [readCatalogPage, loadPageStatistics, startListRequest, t]
  );

  const loadMoreKnowledgeBases = useCallback(async () => {
    if (isLoadingMore || !listPagination.hasMore) return;
    const requestId = listRequestIdRef.current;
    setIsLoadingMore(true);
    try {
      const result = await readCatalogPage(true, false, {
        ...queryRef.current,
        offset: listPagination.nextOffset ?? state.knowledgeBases.length,
        limit: KNOWLEDGE_BASE_PAGE_SIZE,
      });
      if (requestId !== listRequestIdRef.current) return;
      dispatch({
        type: KNOWLEDGE_BASE_ACTION_TYPES.APPEND_PAGE,
        payload: result.knowledgeBases,
      });
      void loadPageStatistics(result.knowledgeBases, requestId);
      setListPagination((current) => ({
        ...current,
        total: Math.max(current.total, result.total ?? current.total),
        hasMore: result.hasMore ?? false,
        nextOffset: result.nextOffset ?? null,
        facets: result.facets ?? current.facets,
      }));
    } catch (error) {
      log.error("Failed to load the next knowledge base page:", error);
    } finally {
      setIsLoadingMore(false);
    }
  }, [
    readCatalogPage,
    loadPageStatistics,
    isLoadingMore,
    listPagination.hasMore,
    listPagination.nextOffset,
    state.knowledgeBases.length,
  ]);

  // Select knowledge base - memoized with useCallback
  const selectKnowledgeBase = useCallback(
    (id: string) => {
      const kb = state.knowledgeBases.find((kb) => kb.id === id);
      if (!kb) return;

      const isSelected = state.selectedIds.includes(id);

      // If trying to select an item, check for model compatibility. Deselection is always allowed.
      if (!isSelected && !isKnowledgeBaseSelectable(kb)) {
        log.warn(`Cannot select knowledge base ${kb.name}, model mismatch`);
        return;
      }

      // Toggle selection status
      const newSelectedIds = isSelected
        ? state.selectedIds.filter((kbId) => kbId !== id)
        : [...state.selectedIds, id];

      // Update state
      dispatch({
        type: KNOWLEDGE_BASE_ACTION_TYPES.SELECT_KNOWLEDGE_BASE,
        payload: newSelectedIds,
      });

      // Note: removed logic for saving selection status to config
      // This feature is no longer needed as we don't store data config
    },
    [state.knowledgeBases, state.selectedIds, isKnowledgeBaseSelectable]
  );

  // Set current active knowledge base - memoized with useCallback
  const setActiveKnowledgeBase = useCallback((kb: KnowledgeBase | null) => {
    dispatch({ type: KNOWLEDGE_BASE_ACTION_TYPES.SET_ACTIVE, payload: kb });
  }, []);

  // Update knowledge base in list - memoized with useCallback
  const updateKnowledgeBase = useCallback((kb: KnowledgeBase) => {
    dispatch({
      type: KNOWLEDGE_BASE_ACTION_TYPES.UPDATE_KNOWLEDGE_BASE,
      payload: kb,
    });
  }, []);

  // Create knowledge base - memoized with useCallback
  const createKnowledgeBase = useCallback(
    async (
      name: string,
      description: string,
      source: string = "elasticsearch",
      ingroup_permission?: string,
      group_ids?: number[],
      embeddingModelId?: number,
      preserve_source_file?: boolean,
      quota_limit_bytes?: number | null
    ) => {
      try {
        if (embeddingModelId === undefined) {
          throw new Error("Embedding model ID is required");
        }
        const newKB = await knowledgeBaseService.createKnowledgeBase({
          name,
          description,
          source,
          embeddingModelId,
          ingroup_permission,
          group_ids,
          preserve_source_file,
          quota_limit_bytes,
        });
        return newKB;
      } catch (error) {
        log.error(t("knowledgeBase.error.create"), error);
        dispatch({
          type: KNOWLEDGE_BASE_ACTION_TYPES.ERROR,
          payload: t("knowledgeBase.error.createRetry"),
        });
        throw error;
      }
    },
    [t]
  );

  // Delete knowledge base - memoized with useCallback
  const deleteKnowledgeBase = useCallback(
    async (...args: Parameters<typeof knowledgeBaseService.deleteKnowledgeBase>) => {
      try {
        const status = await knowledgeBaseService.deleteKnowledgeBase(...args);
        if (status) return status;
        dispatch({
          type: KNOWLEDGE_BASE_ACTION_TYPES.DELETE_KNOWLEDGE_BASE,
          payload: args[0],
        });
        return true;
      } catch (error) {
        log.error(t("knowledgeBase.error.delete"), error);
        dispatch({
          type: KNOWLEDGE_BASE_ACTION_TYPES.ERROR,
          payload: t("knowledgeBase.error.deleteRetry"),
        });
        // Keep the original API error so the caller can show its EDS code/details.
        throw error;
      }
    },
    [t]
  );

  // Add a function to refresh the knowledge base data
  const refreshKnowledgeBaseData = useCallback(
    async (forceRefresh = false) => {
      const requestId = startListRequest();
      try {
        const result = await readCatalogPage(false, true, {
          ...queryRef.current,
          offset: queryRef.current.offset ?? 0,
          limit: queryRef.current.limit ?? KNOWLEDGE_BASE_PAGE_SIZE,
        });
        if (requestId !== listRequestIdRef.current) return;

        dispatch({
          type: KNOWLEDGE_BASE_ACTION_TYPES.FETCH_SUCCESS,
          payload: result.knowledgeBases,
        });
        void loadPageStatistics(result.knowledgeBases, requestId);
        dispatch({ type: KNOWLEDGE_BASE_ACTION_TYPES.LOADING, payload: false });
        setListPagination((current) => ({
          ...current,
          total: result.total ?? result.knowledgeBases.length,
          hasMore: result.hasMore ?? false,
          nextOffset: result.nextOffset ?? null,
          facets: result.facets ?? current.facets,
        }));

        if (result.dataMateSyncError) {
          dispatch({
            type: KNOWLEDGE_BASE_ACTION_TYPES.SET_DATA_MATE_SYNC_ERROR,
            payload: result.dataMateSyncError,
          });
        }

        // If there is an active knowledge base, also refresh its document information
        if (state.activeKnowledgeBase) {
          // Publish document update event to notify document list component to refresh document data
          try {
            const documents = await knowledgeBaseService.getAllFiles(
              state.activeKnowledgeBase.id,
              state.activeKnowledgeBase.source
            );
            log.log("documents", documents);
            window.dispatchEvent(
              new CustomEvent("documentsUpdated", {
                detail: {
                  kbId: state.activeKnowledgeBase.id,
                  documents,
                },
              })
            );
          } catch (error) {
            log.error("Failed to refresh document information:", error);
          }
        }
      } catch (error) {
        if (requestId !== listRequestIdRef.current) return;
        dispatch({ type: KNOWLEDGE_BASE_ACTION_TYPES.LOADING, payload: false });
        log.error("Failed to refresh knowledge base data:", error);
        dispatch({
          type: KNOWLEDGE_BASE_ACTION_TYPES.ERROR,
          payload: "Failed to refresh knowledge base data",
        });
      }
    },
    [
      state.activeKnowledgeBase,
      readCatalogPage,
      startListRequest,
      loadPageStatistics,
    ]
  );

  // Add a function to refresh the knowledge base data with DataMate sync and create records
  const refreshKnowledgeBaseDataWithDataMate = useCallback(async () => {
    const requestId = startListRequest();
    try {
      const result = await readCatalogPage(false, true, {
        ...queryRef.current,
        offset: queryRef.current.offset ?? 0,
        limit: queryRef.current.limit ?? KNOWLEDGE_BASE_PAGE_SIZE,
      });
      if (requestId !== listRequestIdRef.current) return;

      dispatch({
        type: KNOWLEDGE_BASE_ACTION_TYPES.FETCH_SUCCESS,
        payload: result.knowledgeBases,
      });
      void loadPageStatistics(result.knowledgeBases, requestId);
      dispatch({ type: KNOWLEDGE_BASE_ACTION_TYPES.LOADING, payload: false });
      setListPagination((current) => ({
        ...current,
        total: result.total ?? result.knowledgeBases.length,
        hasMore: result.hasMore ?? false,
        nextOffset: result.nextOffset ?? null,
        facets: result.facets ?? current.facets,
      }));

      // Handle DataMate sync error
      if (result.dataMateSyncError) {
        dispatch({
          type: KNOWLEDGE_BASE_ACTION_TYPES.SET_DATA_MATE_SYNC_ERROR,
          payload: result.dataMateSyncError,
        });
        // Throw DataMateSyncError to signal failure to the caller
        throw new DataMateSyncError(result.dataMateSyncError);
      }

      // If there is an active knowledge base, also refresh its document information
      if (state.activeKnowledgeBase) {
        // Publish document update event to notify document list component to refresh document data
        try {
          const documents = await knowledgeBaseService.getAllFiles(
            state.activeKnowledgeBase.id,
            state.activeKnowledgeBase.source
          );
          log.log("documents", documents);
          window.dispatchEvent(
            new CustomEvent("documentsUpdated", {
              detail: {
                kbId: state.activeKnowledgeBase.id,
                documents,
              },
            })
          );
        } catch (error) {
          log.error("Failed to refresh document information:", error);
        }
      }
    } catch (error) {
      if (requestId !== listRequestIdRef.current) return;
      dispatch({ type: KNOWLEDGE_BASE_ACTION_TYPES.LOADING, payload: false });
      // Check if it's a DataMate sync error - re-throw to be handled by caller
      if (error instanceof DataMateSyncError) {
        throw error;
      }
      log.error("Failed to refresh knowledge base data with DataMate:", error);
      dispatch({
        type: KNOWLEDGE_BASE_ACTION_TYPES.ERROR,
        payload: "Failed to refresh knowledge base data with DataMate",
      });
    }
  }, [
    state.activeKnowledgeBase,
    readCatalogPage,
    startListRequest,
    loadPageStatistics,
  ]);

  // Initial data loading - with optimized dependencies
  useEffect(() => {
    // Use ref to track if data has been loaded to avoid duplicate loading
    let initialDataLoaded = false;

    // Listen for knowledge base data update event
    const handleKnowledgeBaseDataUpdated = (e: Event) => {
      // Check if need to force fetch data from server
      const customEvent = e as CustomEvent;
      const forceRefresh = customEvent.detail?.forceRefresh === true;

      // If first time loading data or force refresh, get from server
      if (!initialDataLoaded || forceRefresh) {
        // For force refresh, don't reload user selections to preserve current state
        fetchKnowledgeBases(false, !forceRefresh, true);
        initialDataLoaded = true;
      }
    };

    window.addEventListener(
      "knowledgeBaseDataUpdated",
      handleKnowledgeBaseDataUpdated as EventListener
    );

    return () => {
      window.removeEventListener(
        "knowledgeBaseDataUpdated",
        handleKnowledgeBaseDataUpdated as EventListener
      );
    };
  }, [fetchKnowledgeBases]);

  // Memoized context value to prevent unnecessary re-renders
  const contextValue = useMemo(
    () => ({
      state,
      dispatch,
      fetchKnowledgeBases,
      loadMoreKnowledgeBases,
      listPagination,
      isLoadingMore,
      createKnowledgeBase,
      deleteKnowledgeBase,
      selectKnowledgeBase,
      setActiveKnowledgeBase,
      updateKnowledgeBase,
      isKnowledgeBaseSelectable,
      hasKnowledgeBaseModelMismatch,
      refreshKnowledgeBaseData,
      refreshKnowledgeBaseDataWithDataMate,
    }),
    [
      state,
      dispatch,
      fetchKnowledgeBases,
      loadMoreKnowledgeBases,
      listPagination,
      isLoadingMore,
      createKnowledgeBase,
      deleteKnowledgeBase,
      selectKnowledgeBase,
      setActiveKnowledgeBase,
      updateKnowledgeBase,
      isKnowledgeBaseSelectable,
      hasKnowledgeBaseModelMismatch,
      refreshKnowledgeBaseData,
      refreshKnowledgeBaseDataWithDataMate,
    ]
  );

  return (
    <KnowledgeBaseContext.Provider value={contextValue}>
      {children}
    </KnowledgeBaseContext.Provider>
  );
};
