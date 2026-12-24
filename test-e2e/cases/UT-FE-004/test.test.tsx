// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import React from "react";
import { agentAutomationService } from "@/services/agentAutomationService";
import { getAutomationErrorMessage } from "@/features/agentAutomation/errorMessage";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import {
  buildCapacityPayload,
  emptyCapacityForm,
  validateCapacityForm,
} from "@/app/[locale]/models/components/model/ModelCapacityFields";
import {
  advancedSettingsValueFromRecord,
  buildInferenceParamsPayload,
} from "@/app/[locale]/models/components/model/ModelAdvancedSettings";
import { isValidMaxTokens, parseMaxTokens } from "@/app/[locale]/models/components/model/ModelMaxTokensInput";
import {
  canAnalyzeAutomationMessage,
  createPreparingAutomationMessage,
  resolveAutomationProposalMessage,
} from "@/features/agentAutomation/chatAdapter";
import { parseAutomationProposal } from "@/features/agentAutomation/parseProposal";
import { formValuesToProposalPatch } from "@/features/agentAutomation/scheduleForm";
import { isValidAgentDescription, isValidAgentDisplayName, isValidAgentName } from "@/hooks/agent/useSaveGuard";
import { canManageModels } from "@/lib/auth";
import {
  DEFAULT_MONITORING_DASHBOARD_ALLOWED_ROLES,
  canViewMonitoringDashboard,
} from "@/lib/monitoringAccess";
import { isEmbeddingModelCompatible, isMultimodalConstraintMismatch } from "@/lib/knowledgeBaseCompatibility";
import { detectProviderError, processProviderResponse } from "@/lib/providerError";
import {
  detectCsvDelimiter,
  getPreviewAccessReasonFromStatus,
  ignoreAbortError,
  parseCsvLine,
  updateChunkRangeState,
} from "@/lib/filePreviewUtils";
import {
  getMineCardMenuActions,
  isCancelableRepositoryStatus,
  isTakeDownableRepositoryStatus,
  pickLatestSharedVersionName,
} from "@/lib/agentRepositoryMine";
import {
  extractMcpErrorMessage,
  filterServiceCards,
  findMissingRequiredField,
  hasUnresolvedUrlTemplate,
  isValidPort,
  paginateItems,
} from "@/lib/mcpTools";
import { calculateConversationViewport } from "@/lib/conversationViewport";
import { shouldContinueConversationPageLoading } from "@/lib/conversationLoadPolicy";
import { extractMarkdownHeadings } from "@/components/common/markdownRenderer";
import { extractSkillInfoFromContent, isSkillMdFile, normalizeSkillFiles } from "@/lib/skillFileUtils";
import { getQuotaConflictTranslationKey, getQuotaExceededMessage, isQuotaExceededError } from "@/types/quota";
import { validateAidpFiles, validateFileType } from "@/services/uploadService";
import { getLocalFileDownloadUrl, getLocalFilePreviewUrl } from "@/services/storageService";
import { toApiError } from "@/services/api";
import { formatNotificationMessage } from "@/lib/notificationMessage";
import { buildRepositoryReviewDeepLink, parseReviewDeepLinkParams } from "@/lib/notificationNavigation";
import { parseSelection, serializeSelection } from "@/app/[locale]/agents/components/knowledge-base-search";
import { isNewAgentPaddingItem } from "@/types/agentRepository";
import { getToolParamOptions } from "@/const/agentConfig";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";


vi.mock("@/lib/auth", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/lib/auth")>(),
  fetchWithAuth: vi.fn(),
  getAuthHeaders: () => ({}),
}));

const t = ((key: string) => key) as any;

describe("D1 frontend functional components and state reducers", () => {
  it.each(["message", "detail"])("UT-FE-004 preserves the schedule reason from %s through localized feedback", async (key) => {
    const { fetchWithAuth } = await import("@/lib/auth");
    const details = { reason: "EXECUTION_TIME_PASSED", start_at: "2030-01-01T10:05:00+08:00" };
    vi.mocked(fetchWithAuth).mockResolvedValueOnce(new Response(JSON.stringify({
      [key]: { code: "AUTOMATION_SCHEDULE_INVALID", message: "internal diagnostic", details },
    }), { status: 400 }));
    const error = await agentAutomationService.confirmProposal(13).catch((cause: unknown) => cause);
    expect(error).toMatchObject({ code: "AUTOMATION_SCHEDULE_INVALID", details });
    expect(getAutomationErrorMessage(error, t, "fallback")).toBe("agentAutomation.errors.executionTimePassed");
  });

  it("UT-FE-004 parses automation proposals and rejects incomplete JSON", () => {
    const valid = { proposal_id: 1, task: { title: "daily" } };
    expect(parseAutomationProposal(JSON.stringify(valid))).toEqual(valid);
    expect(parseAutomationProposal('{"proposal_id":1}')).toBeNull();
    expect(parseAutomationProposal("not json")).toBeNull();
  });
});
