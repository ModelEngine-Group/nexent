// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import knowledgeBaseService from "./knowledgeBaseService";

import { NON_TERMINAL_STATUSES } from "@/const/knowledgeBase";
import { Document, KnowledgeBase } from "@/types/knowledgeBase";
import { emitQuotaUsageChanged } from "@/lib/quotaEvents";
import log from "@/lib/logger";

class KnowledgeBasePollingService {
  private documentTimer: ReturnType<typeof setTimeout> | undefined;
  private documentController?: AbortController;
  private knowledgeBasePollingInterval: number = 1000; // 1 second
  private documentPollingInterval: number = 3000; // 3 seconds
  private maxKnowledgeBasePolls: number = 60; // Maximum 60 polling attempts
  private maxDocumentPolls: number = 200; // Maximum 200 polling attempts (10 minutes for long-running tasks)
  private activeKnowledgeBaseId: string | null = null; // Record current active knowledge base ID

  setActiveKnowledgeBase(kbId: string | null): void {
    if (kbId === this.activeKnowledgeBaseId) return;
    this.stopDocumentPolling();
    this.activeKnowledgeBaseId = kbId;
  }

  // Both a successful upload and reopening a pending list can request a poll.
  // An upload may finish after its detail page has already been closed.
  startDocumentStatusPolling(kbId: string): void {
    if (this.activeKnowledgeBaseId !== kbId || this.documentTimer !== undefined)
      return;

    const controller = new AbortController();
    this.documentController = controller;
    let attempts = 0;
    const schedule = () => {
      const delay =
        attempts >= this.maxDocumentPolls
          ? 10_000
          : this.documentPollingInterval;
      const timer = setTimeout(async () => {
        attempts++;
        try {
          const documents = await knowledgeBaseService.getAllFiles(
            kbId,
            undefined,
            controller.signal
          );
          // Leaving and reopening even the same KB invalidates this response.
          if (this.documentTimer !== timer) return;
          this.triggerDocumentsUpdate(kbId, documents);
          if (
            !documents.some((doc) => NON_TERMINAL_STATUSES.includes(doc.status))
          ) {
            this.stopDocumentPolling();
            this.triggerKnowledgeBaseListUpdate(true);
            emitQuotaUsageChanged();
            return;
          }
        } catch (error) {
          if (controller.signal.aborted) return;
          log.error(
            `Error polling knowledge base ${kbId} document status:`,
            error
          );
        }
        if (this.documentTimer === timer) schedule();
      }, delay);
      this.documentTimer = timer;
    };

    // The upload or the detail loader already requested the first snapshot.
    schedule();
  }

  stopDocumentPolling(kbId?: string): void {
    // A deletion receipt can arrive after the user opens another detail.
    if (kbId !== undefined && kbId !== this.activeKnowledgeBaseId) return;
    clearTimeout(this.documentTimer);
    this.documentTimer = undefined;
    this.documentController?.abort();
    this.documentController = undefined;
  }

  /**
   * Handle polling timeout - mark all processing documents as failed
   * @param kbId Knowledge base ID
   * @param timeoutType Type of timeout (for logging purposes)
   * @param callback Optional callback to update UI with modified documents
   */
  private async handlePollingTimeout(
    kbId: string,
    timeoutType: "document" | "knowledgeBase",
    callback?: (documents: Document[]) => void
  ): Promise<void> {
    try {
      log.log(
        `Handling ${timeoutType} polling timeout for knowledge base ${kbId}`
      );
      // Get current documents
      const documents = await knowledgeBaseService.getAllFiles(kbId);
      // Find all documents that are still in processing state
      const processingDocs = documents.filter((doc) =>
        NON_TERMINAL_STATUSES.includes(doc.status)
      );
      if (processingDocs.length > 0) {
        log.warn(
          `${timeoutType} polling timed out with ${processingDocs.length} documents still processing:`,
          processingDocs.map((doc) => ({ name: doc.name, status: doc.status }))
        );
        if (callback) {
          callback(documents);
        }
        this.triggerDocumentsUpdate(kbId, documents);
      } else {
        // Should forward documents to UI even if there is no processing document, prevent UI stuck
        this.triggerDocumentsUpdate(kbId, documents);
      }
    } catch (error) {
      log.error(
        `Error handling ${timeoutType} polling timeout for knowledge base ${kbId}:`,
        error
      );
      // Even if we can't get documents, we should still log the timeout
      if (timeoutType === "knowledgeBase") {
        log.warn(
          `Knowledge base ${kbId} polling timed out, but could not retrieve documents to update their status`
        );
      }
    }
  }

  /**
   * Poll to check if knowledge base is ready (exists and stats updated).
   * @param kbName Knowledge base name
   * @param originalDocumentCount The document count before upload (for incremental upload)
   * @param expectedIncrement The number of new files uploaded
   */
  pollForKnowledgeBaseReady(
    kbId: string,
    kbName: string,
    originalDocumentCount: number = 0,
    expectedIncrement: number = 0
  ): Promise<KnowledgeBase> {
    return new Promise(async (resolve, reject) => {
      let count = 0;
      const checkForStats = async () => {
        try {
          const result = await knowledgeBaseService.getKnowledgeBasesInfo(true);
          const kbs = result.knowledgeBases;
          const kb = kbs.find((k) => k.id === kbId || k.name === kbName);

          // Check if KB exists and its stats are populated
          if (kb) {
            log.log(`Knowledge base ${kbName} detected.`);
            this.triggerKnowledgeBaseListUpdate(true);
            resolve(kb);
            return;
          }

          count++;
          if (count < this.maxKnowledgeBasePolls) {
            log.log(
              `Knowledge base ${kbName} not ready yet, continue waiting...`
            );
            setTimeout(checkForStats, this.knowledgeBasePollingInterval);
          } else {
            log.error(
              `Knowledge base ${kbName} readiness check timed out after ${this.maxKnowledgeBasePolls} attempts.`
            );

            // Handle knowledge base polling timeout - mark related tasks as failed
            await this.handlePollingTimeout(kbId, "knowledgeBase");
            // Push documents to UI
            try {
              const documents = await knowledgeBaseService.getAllFiles(kbId);
              this.triggerDocumentsUpdate(kbId, documents);
            } catch (e) {
              // Ignore error
            }

            reject(new Error(`创建知识库 ${kbName} 超时失败。`));
          }
        } catch (error) {
          log.error(`Failed to get stats for knowledge base ${kbName}:`, error);
          count++;
          if (count < this.maxKnowledgeBasePolls) {
            setTimeout(checkForStats, this.knowledgeBasePollingInterval);
          } else {
            // Handle knowledge base polling timeout on error as well
            await this.handlePollingTimeout(kbId, "knowledgeBase");
            // Push documents to UI
            try {
              const documents = await knowledgeBaseService.getAllFiles(kbId);
              this.triggerDocumentsUpdate(kbId, documents);
            } catch (e) {
              // Ignore error
            }
            reject(new Error(`获取知识库 ${kbName} 状态失败。`));
          }
        }
      };
      checkForStats();
    });
  }

  // Simplified method for new knowledge base creation workflow
  async handleNewKnowledgeBaseCreation(
    kbId: string,
    kbName: string,
    originalDocumentCount: number = 0,
    expectedIncrement: number = 0,
    callback: (kb: KnowledgeBase) => void
  ) {
    // Start document polling
    this.startDocumentStatusPolling(kbId);
    try {
      // Start knowledge base polling parallelly
      const populatedKB = await this.pollForKnowledgeBaseReady(
        kbId,
        kbName,
        originalDocumentCount,
        expectedIncrement
      );
      // callback with populated knowledge base when everything is ready
      callback(populatedKB);
    } catch (error) {
      log.error(
        `Failed to handle new knowledge base creation for ${kbName}:`,
        error
      );
      throw error;
    }
  }

  // Trigger knowledge base list update (optionally force refresh)
  triggerKnowledgeBaseListUpdate(forceRefresh: boolean = false): void {
    // Trigger custom event to notify knowledge base list update
    window.dispatchEvent(
      new CustomEvent("knowledgeBaseDataUpdated", {
        detail: { forceRefresh },
      })
    );
  }

  // Trigger document list update - only update documents for specified knowledge base
  triggerDocumentsUpdate(kbId: string, documents: Document[]): void {
    // If there is an active knowledge base and update knowledge base doesn't match active one, ignore this update
    if (this.activeKnowledgeBaseId !== kbId) {
      return;
    }

    window.dispatchEvent(
      new CustomEvent("documentsUpdated", {
        detail: {
          kbId,
          documents,
        },
      })
    );
  }
}

// Export singleton instance
const knowledgeBasePollingService = new KnowledgeBasePollingService();
export default knowledgeBasePollingService;
