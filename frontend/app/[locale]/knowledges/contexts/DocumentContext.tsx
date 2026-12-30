// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import {
  createContext,
  useReducer,
  useContext,
  ReactNode,
  useCallback,
  useRef,
  useEffect,
} from "react";
import { useTranslation } from "react-i18next";

import { DOCUMENT_ACTION_TYPES } from "@/const/knowledgeBase";
import knowledgeBaseService from "@/services/knowledgeBaseService";
import type {
  DocumentState,
  DocumentAction,
  DocumentDeletionStatus,
} from "@/types/knowledgeBase";
import type { QuotaStatusResponse } from "@/types/quota";
import log from "@/lib/logger";
import { areDocumentsEqual } from "@/lib/documentStateUtils";

// Reducer function
const documentReducer = (
  state: DocumentState,
  action: DocumentAction
): DocumentState => {
  switch (action.type) {
    case DOCUMENT_ACTION_TYPES.FETCH_SUCCESS:
      const { [action.payload.kbId]: previousError, ...loadErrorsByKbId } =
        state.loadErrorsByKbId ?? {};
      const documentsUnchanged = areDocumentsEqual(
        state.documentsMap[action.payload.kbId],
        action.payload.documents
      );
      if (
        documentsUnchanged &&
        !state.isLoadingDocuments &&
        state.error === null &&
        !previousError
      ) {
        return state;
      }

      return {
        ...state,
        documentsMap: {
          ...state.documentsMap,
          [action.payload.kbId]: documentsUnchanged
            ? state.documentsMap[action.payload.kbId]
            : action.payload.documents,
        },
        isLoadingDocuments: false,
        error: null,
        loadErrorsByKbId,
      };
    case DOCUMENT_ACTION_TYPES.SELECT_DOCUMENT:
      // Toggle document selection
      const docId = action.payload;
      const isSelected = state.selectedIds.includes(docId);
      return {
        ...state,
        selectedIds: isSelected
          ? state.selectedIds.filter((id) => id !== docId)
          : [...state.selectedIds, docId],
      };
    case DOCUMENT_ACTION_TYPES.SELECT_DOCUMENTS:
      return {
        ...state,
        selectedIds: action.payload,
      };
    case DOCUMENT_ACTION_TYPES.SELECT_ALL:
      const { kbId, selected } = action.payload;
      const documents = state.documentsMap[kbId] || [];

      // If selected is true, add all document IDs, else remove all
      const newSelectedIds = selected
        ? [
            ...new Set([
              ...state.selectedIds,
              ...documents.map((doc) => doc.id),
            ]),
          ]
        : state.selectedIds.filter(
            (id) => !documents.some((doc) => doc.id === id)
          );

      return {
        ...state,
        selectedIds: newSelectedIds,
      };
    case DOCUMENT_ACTION_TYPES.SET_UPLOAD_FILES:
      return {
        ...state,
        uploadFiles: action.payload,
      };
    case DOCUMENT_ACTION_TYPES.SET_UPLOADING:
      return {
        ...state,
        isUploading: action.payload,
      };
    case DOCUMENT_ACTION_TYPES.SET_LOADING_DOCUMENTS:
      return {
        ...state,
        isLoadingDocuments: action.payload,
      };
    case DOCUMENT_ACTION_TYPES.DELETE_DOCUMENT:
      const { kbId: deleteKbId, docId: deleteDocId } = action.payload;
      // Remove the document from the map and the selected IDs
      return {
        ...state,
        documentsMap: {
          ...state.documentsMap,
          [deleteKbId]:
            state.documentsMap[deleteKbId]?.filter(
              (doc) => doc.id !== deleteDocId
            ) || [],
        },
        selectedIds: state.selectedIds.filter((id) => id !== deleteDocId),
      };
    case DOCUMENT_ACTION_TYPES.SET_LOADING_KB_ID:
      const { kbId: loadingKbId, isLoading } = action.payload;
      const newLoadingKbIds = new Set(state.loadingKbIds);

      if (isLoading) {
        newLoadingKbIds.add(loadingKbId);
      } else {
        newLoadingKbIds.delete(loadingKbId);
      }

      return {
        ...state,
        loadingKbIds: newLoadingKbIds,
      };
    case DOCUMENT_ACTION_TYPES.CLEAR_DOCUMENTS:
      if (action.kbId) {
        const documentsMap = { ...state.documentsMap };
        const loadErrorsByKbId = { ...state.loadErrorsByKbId };
        const loadingKbIds = new Set(state.loadingKbIds);
        delete documentsMap[action.kbId];
        delete loadErrorsByKbId[action.kbId];
        loadingKbIds.delete(action.kbId);
        return { ...state, documentsMap, loadErrorsByKbId, loadingKbIds };
      }
      return {
        ...state,
        documentsMap: {},
        selectedIds: [],
        error: null,
        loadErrorsByKbId: {},
      };
    case DOCUMENT_ACTION_TYPES.ERROR:
      if (action.kbId) {
        return {
          ...state,
          loadErrorsByKbId: {
            ...state.loadErrorsByKbId,
            [action.kbId]: action.payload,
          },
          isLoadingDocuments: false,
        };
      }
      return {
        ...state,
        error: action.payload,
        isLoadingDocuments: false,
      };
    default:
      return state;
  }
};

// Create context with default values
export const DocumentContext = createContext<{
  state: DocumentState;
  dispatch: React.Dispatch<DocumentAction>;
  clearDocuments: (kbId: string) => void;
  fetchDocuments: (
    kbId: string,
    forceRefresh?: boolean,
    kbSource?: string
  ) => Promise<void>;
  uploadDocuments: (
    kbId: string,
    files: File[]
  ) => Promise<{ quota_status?: QuotaStatusResponse } | undefined>;
  deleteDocument: (
    kbId: string,
    docId: string,
    fileId?: string
  ) => Promise<DocumentDeletionStatus>;
}>({
  state: {
    documentsMap: {},
    selectedIds: [],
    uploadFiles: [],
    isUploading: false,
    loadingKbIds: new Set<string>(),
    isLoadingDocuments: false,
    error: null,
  },
  dispatch: () => {},
  clearDocuments: () => {},
  fetchDocuments: async () => {},
  uploadDocuments: async () => undefined,
  deleteDocument: async () => {
    throw new Error("DocumentProvider is required to delete documents");
  },
});

// Custom hook for using the context
export const useDocumentContext = () => useContext(DocumentContext);

// Provider component
interface DocumentProviderProps {
  children: ReactNode;
}

export const DocumentProvider: React.FC<DocumentProviderProps> = ({
  children,
}) => {
  const { t } = useTranslation();
  const [state, dispatch] = useReducer(documentReducer, {
    documentsMap: {},
    selectedIds: [],
    uploadFiles: [],
    isUploading: false,
    loadingKbIds: new Set<string>(),
    isLoadingDocuments: false,
    error: null,
  });

  const requests = useRef(new Map<string, AbortController>());
  const clearDocuments = useCallback((kbId: string) => {
    requests.current.get(kbId)?.abort();
    requests.current.delete(kbId);
    dispatch({ type: DOCUMENT_ACTION_TYPES.CLEAR_DOCUMENTS, kbId });
  }, []);

  // Listen for document update events
  useEffect(() => {
    const pending = requests.current;
    const handleDocumentsUpdated = (event: Event) => {
      const customEvent = event as CustomEvent;
      if (
        customEvent.detail &&
        customEvent.detail.kbId &&
        customEvent.detail.documents
      ) {
        const { kbId, documents } = customEvent.detail;

        // Update document information directly
        dispatch({
          type: DOCUMENT_ACTION_TYPES.FETCH_SUCCESS,
          payload: { kbId, documents },
        });
      }
    };

    // Add event listener
    window.addEventListener(
      "documentsUpdated",
      handleDocumentsUpdated as EventListener
    );

    // Cleanup function
    return () => {
      pending.forEach((controller) => controller.abort());
      pending.clear();
      window.removeEventListener(
        "documentsUpdated",
        handleDocumentsUpdated as EventListener
      );
    };
  }, []);

  // Fetch documents for a knowledge base
  const fetchDocuments = useCallback(
    async (kbId: string, forceRefresh?: boolean, kbSource?: string) => {
      // Skip if already loading this kb
      if (requests.current.has(kbId)) return;

      // If forceRefresh is false and we have cached data, return directly
      if (
        !forceRefresh &&
        state.documentsMap[kbId] &&
        state.documentsMap[kbId].length > 0
      ) {
        return; // If we have cached data and don't need force refresh, return directly without server request
      }

      const controller = new AbortController();
      requests.current.set(kbId, controller);
      dispatch({
        type: DOCUMENT_ACTION_TYPES.SET_LOADING_KB_ID,
        payload: { kbId, isLoading: true },
      });

      try {
        // Use getAllFiles() to get documents including those not yet in ES
        const documents = await knowledgeBaseService.getAllFiles(
          kbId,
          kbSource,
          controller.signal
        );
        if (controller.signal.aborted) return;
        dispatch({
          type: DOCUMENT_ACTION_TYPES.FETCH_SUCCESS,
          payload: { kbId, documents },
        });
      } catch (error) {
        if (controller.signal.aborted) return;
        log.error(t("document.error.fetch"), error);
        dispatch({
          type: DOCUMENT_ACTION_TYPES.ERROR,
          kbId,
          payload: t("document.error.load"),
        });
      } finally {
        if (requests.current.get(kbId) === controller) {
          requests.current.delete(kbId);
          dispatch({
            type: DOCUMENT_ACTION_TYPES.SET_LOADING_KB_ID,
            payload: { kbId, isLoading: false },
          });
        }
      }
    },
    [state.documentsMap, t]
  );

  // Upload documents to a knowledge base
  const uploadDocuments = useCallback(
    async (kbId: string, files: File[]) => {
      dispatch({ type: DOCUMENT_ACTION_TYPES.SET_UPLOADING, payload: true });

      try {
        const uploadResult = await knowledgeBaseService.uploadDocuments(
          kbId,
          files
        );

        // Set loading state before fetching latest documents
        dispatch({
          type: DOCUMENT_ACTION_TYPES.SET_LOADING_DOCUMENTS,
          payload: true,
        });

        try {
          const latestDocuments = await knowledgeBaseService.getAllFiles(kbId);
          dispatch({
            type: DOCUMENT_ACTION_TYPES.FETCH_SUCCESS,
            payload: { kbId, documents: latestDocuments },
          });
          window.dispatchEvent(
            new CustomEvent("documentsUpdated", {
              detail: { kbId, documents: latestDocuments },
            })
          );
        } catch (error) {
          log.error("Failed to refresh documents after upload", error);
        }

        // Clear upload files
        dispatch({ type: DOCUMENT_ACTION_TYPES.SET_UPLOAD_FILES, payload: [] });
        return uploadResult;
      } catch (error) {
        // A rejected upload can still have a durable FAILED lifecycle row;
        // refresh so the user can see its timestamp and reason immediately.
        try {
          const latestDocuments = await knowledgeBaseService.getAllFiles(kbId);
          dispatch({
            type: DOCUMENT_ACTION_TYPES.FETCH_SUCCESS,
            payload: { kbId, documents: latestDocuments },
          });
        } catch (refreshError) {
          log.error("Failed to refresh documents after upload error", refreshError);
        }
        dispatch({
          type: DOCUMENT_ACTION_TYPES.ERROR,
          payload: `${t("document.error.upload")}. ${t("document.error.retry")}`,
        });
        throw error;
      } finally {
        dispatch({ type: DOCUMENT_ACTION_TYPES.SET_UPLOADING, payload: false });
        dispatch({
          type: DOCUMENT_ACTION_TYPES.SET_LOADING_DOCUMENTS,
          payload: false,
        });
      }
    },
    [t]
  );

  // Delete a document
  const deleteDocument = useCallback(
    async (kbId: string, docId: string, fileId?: string) => {
      try {
        const status = await knowledgeBaseService.deleteDocument(
          docId,
          kbId,
          fileId
        );
        if (status === "success") {
          dispatch({
            type: DOCUMENT_ACTION_TYPES.DELETE_DOCUMENT,
            payload: { kbId, docId },
          });
        }
        return status;
      } catch (error) {
        log.error(t("document.error.delete"), error);
        dispatch({
          type: DOCUMENT_ACTION_TYPES.ERROR,
          payload: `${t("document.error.delete")}. ${t("document.error.retry")}`,
        });
        throw error;
      }
    },
    [t]
  );

  return (
    <DocumentContext.Provider
      value={{
        state,
        dispatch,
        clearDocuments,
        fetchDocuments,
        uploadDocuments,
        deleteDocument,
      }}
    >
      {children}
    </DocumentContext.Provider>
  );
};
