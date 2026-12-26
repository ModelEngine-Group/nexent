// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import i18n from "i18next";

import { STATUS_CODES } from "@/const/auth";
import { ErrorCode } from "@/const/errorCode";
import {
  PASSWORD_CHANGE_REQUIRED,
  redirectToRequiredPasswordChange,
} from "@/lib/passwordChange";
import { withBasePath } from "@/lib/basePath";
import { handleSessionExpired } from "@/lib/session";
import log from "@/lib/logger";
import type { AgentRepositoryListingListParams } from "@/types/agentRepository";
import type {
  MyEditableSkillListParams,
  SkillRepositoryListingListParams,
} from "@/types/skillRepository";
import type { NotificationListParams } from "@/types/notification";

export const API_BASE_URL = withBasePath("/api");

export const API_ENDPOINTS = {
  resourceReviews: {
    list: (query: {
      type: string;
      status: string;
      search: string;
      page: number;
      page_size: number;
    }) => {
      const params = new URLSearchParams({
        type: query.type,
        status: query.status,
        search: query.search,
        page: String(query.page),
        page_size: String(query.page_size),
      });
      return `${API_BASE_URL}/reviews?${params.toString()}`;
    },
    submit: `${API_BASE_URL}/reviews`,
    detail: (id: string) => `${API_BASE_URL}/reviews/${encodeURIComponent(id)}`,
    legacyDetail: (type: string, id: string) =>
      `${API_BASE_URL}/reviews/${encodeURIComponent(type)}/${encodeURIComponent(id)}`,
    decision: (id: string) =>
      `${API_BASE_URL}/reviews/${encodeURIComponent(id)}/decision`,
  },
  systemConfigurations: `${API_BASE_URL}/system_configurations`,
  sandboxNetworkAllowlist: `${API_BASE_URL}/system_configurations/sandbox_network_allowlist`,
  resourceDenylist: {
    global: `${API_BASE_URL}/system_configurations/resource_denylist`,
    tenant: `${API_BASE_URL}/tenant_config/resource_denylist`,
  },
  evolution: {
    analyze: API_BASE_URL + "/attribution/analyze",
    diagnosisHistory: API_BASE_URL + "/attribution/history",
    tasks: (params?: object) => {
      const query = new URLSearchParams();
      Object.entries(params || {}).forEach(([key, value]) => {
        if (value != null && value !== "") query.set(key, String(value));
      });
      return (
        API_BASE_URL +
        "/evolution/tasks" +
        (query.size ? "?" + query.toString() : "")
      );
    },
    onlineRequests: API_BASE_URL + "/evolution/online-requests",
    preview: API_BASE_URL + "/evolution/tasks/preview",
    task: (id: number, action?: string) =>
      API_BASE_URL + "/evolution/tasks/" + id + (action ? "/" + action : ""),
    candidate: (id: number, action?: string) =>
      API_BASE_URL +
      "/evolution/candidates/" +
      id +
      (action ? "/" + action : ""),
  },
  trajectory: {
    searchSteps: `${API_BASE_URL}/trajectory/steps/search`,
    records: `${API_BASE_URL}/trajectory/records`,
    importArchive: `${API_BASE_URL}/trajectory/import`,
    imports: `${API_BASE_URL}/trajectory/imports`,
    savedImport: (id: string) =>
      `${API_BASE_URL}/trajectory/imports/${encodeURIComponent(id)}`,
    exportArchive: (id: string) =>
      `${API_BASE_URL}/trajectory/conversations/${encodeURIComponent(id)}/export`,
    conversation: (id: string) =>
      `${API_BASE_URL}/trajectory/conversations/${encodeURIComponent(id)}`,
    snapshot: (id: string) =>
      `${API_BASE_URL}/trajectory/conversations/${encodeURIComponent(id)}/snapshot`,
    content: (id: string, contentId: string) =>
      `${API_BASE_URL}/trajectory/conversations/${encodeURIComponent(id)}/contents/${encodeURIComponent(contentId)}`,
    cleanup: `${API_BASE_URL}/trajectory/cleanup`,
    cleanupSchedule: `${API_BASE_URL}/trajectory/cleanup/schedule`,
  },
  operations: {
    authorization: `${API_BASE_URL}/ops/authorization`,
    scope: `${API_BASE_URL}/ops/scope`,
    resources: `${API_BASE_URL}/ops/resources`,
    tokenUsageUsers: `${API_BASE_URL}/ops/v1/monitoring/token-usage/users`,
    compactionSummary: `${API_BASE_URL}/ops/v1/monitoring/compaction/summary`,
    latencyPercentiles: `${API_BASE_URL}/ops/v1/monitoring/latency-percentiles`,
    agentMonitoringList: `${API_BASE_URL}/ops/v1/monitoring/agents`,
    agentMonitoringSummary: `${API_BASE_URL}/ops/v1/monitoring/agents/summary`,
    agentMonitoringTrends: `${API_BASE_URL}/ops/v1/monitoring/agents/trends`,
    agentMonitoringRankings: `${API_BASE_URL}/ops/v1/monitoring/agents/rankings`,
    modelMonitoringTrends: `${API_BASE_URL}/ops/v1/monitoring/models/trends`,
    modelMonitoringList: `${API_BASE_URL}/ops/v1/monitoring/models`,
    modelMonitoringSummary: `${API_BASE_URL}/ops/v1/monitoring/models/summary`,
    skillMonitoringSummary: `${API_BASE_URL}/ops/v1/monitoring/skills/summary`,
    skillMonitoringTrends: `${API_BASE_URL}/ops/v1/monitoring/skills/trends`,
    skillMonitoringList: `${API_BASE_URL}/ops/v1/monitoring/skills`,
    skillMonitoringRankings: `${API_BASE_URL}/ops/v1/monitoring/skills/rankings`,
    mcpMonitoringCatalog: `${API_BASE_URL}/ops/v1/monitoring/mcp-tools/catalog`,
    mcpMonitoringSummary: `${API_BASE_URL}/ops/v1/monitoring/mcp-tools/summary`,
    mcpMonitoringTrends: `${API_BASE_URL}/ops/v1/monitoring/mcp-tools/trends`,
    mcpMonitoringList: `${API_BASE_URL}/ops/v1/monitoring/mcp-tools`,
    mcpMonitoringRankings: `${API_BASE_URL}/ops/v1/monitoring/mcp-tools/rankings`,
    mcpMonitoringOverview: `${API_BASE_URL}/ops/v1/monitoring/mcp-tools/overview`,
  },
  skillTagAssignmentsBatch: `${API_BASE_URL}/tag-libraries/assignments/skill/batch_read`,
  knowledgeTagAssignmentsBatch: `${API_BASE_URL}/tag-libraries/assignments/knowledge_base/batch_read`,
  agentTagAssignmentsBatch: `${API_BASE_URL}/tag-libraries/assignments/agent/batch_read`,
  toolTagAssignmentsBatch: `${API_BASE_URL}/tag-libraries/assignments/tool/batch_read`,
  user: {
    signup: `${API_BASE_URL}/user/signup`,
    signin: `${API_BASE_URL}/user/signin`,
    refreshToken: `${API_BASE_URL}/user/refresh_token`,
    logout: `${API_BASE_URL}/user/logout`,
    session: `${API_BASE_URL}/user/session`,
    currentUserId: `${API_BASE_URL}/user/current_user_id`,
    currentUserInfo: `${API_BASE_URL}/user/current_user_info`,
    serviceHealth: `${API_BASE_URL}/user/service_health`,
    revoke: `${API_BASE_URL}/user/revoke`,
    tokens: `${API_BASE_URL}/user/tokens`,
    deleteToken: (tokenId: number) => `${API_BASE_URL}/user/tokens/${tokenId}`,
    updatePassword: `${API_BASE_URL}/user/password`,
    updateUsername: `${API_BASE_URL}/user/username`,
  },
  oauth: {
    config: `${API_BASE_URL}/user/oauth/config`,
    providers: `${API_BASE_URL}/user/oauth/providers`,
    authorize: `${API_BASE_URL}/user/oauth/authorize`,
    link: `${API_BASE_URL}/user/oauth/link`,
    pending: `${API_BASE_URL}/user/oauth/pending`,
    complete: `${API_BASE_URL}/user/oauth/complete`,
    accounts: `${API_BASE_URL}/user/oauth/accounts`,
    unlink: (provider: string) =>
      `${API_BASE_URL}/user/oauth/accounts/${provider}`,
  },
  cas: {
    config: `${API_BASE_URL}/user/cas/config`,
    login: `${API_BASE_URL}/user/cas/login`,
    renew: `${API_BASE_URL}/user/cas/renew`,
  },
  conversation: {
    onlineEvolution: (id: number) =>
      API_BASE_URL + "/conversations/" + id + "/online-evolution",
    creatorHistories: `${API_BASE_URL}/conversation/creator_histories`,
    modelSelection: (conversationId: number) =>
      `${API_BASE_URL}/conversation/${conversationId}/model_preferences`,
    modelPreferences: (conversationId: number, modelId: number) =>
      `${API_BASE_URL}/conversation/${conversationId}/model_preferences/${modelId}`,
    list: `${API_BASE_URL}/conversation/list`,
    agentGroups: `${API_BASE_URL}/conversation/agent_groups`,
    agentGroupConversations: (groupKey: string) =>
      `${API_BASE_URL}/conversation/agent_groups/${encodeURIComponent(groupKey)}/conversations`,
    agentGroupConversationIds: (agentId: number) =>
      `${API_BASE_URL}/conversation/agent_groups/${agentId}/conversation_ids`,
    workbenchPins: `${API_BASE_URL}/conversation/workbench_pins`,
    workbenchPin: (id: number) =>
      `${API_BASE_URL}/conversation/${id}/workbench_pin`,
    create: `${API_BASE_URL}/conversation/create`,
    save: `${API_BASE_URL}/conversation/save`,
    rename: `${API_BASE_URL}/conversation/rename`,
    branch: `${API_BASE_URL}/conversation/branch`,
    detail: (id: number) => `${API_BASE_URL}/conversation/${id}`,
    historyPage: (
      id: number,
      turnLimit: number,
      cursor?: string,
      newerCursor?: string
    ) => {
      const query = new URLSearchParams({ turn_limit: String(turnLimit) });
      if (cursor) query.set("cursor", cursor);
      if (newerCursor) query.set("newer_cursor", newerCursor);
      return `${API_BASE_URL}/conversation/${id}?${query.toString()}`;
    },
    historyWindow: (id: number, messageId: number) =>
      `${API_BASE_URL}/conversation/${id}?around_message_id=${messageId}`,
    questions: (id: number, cursor?: string) =>
      `${API_BASE_URL}/conversation/${id}/questions${cursor ? `?cursor=${encodeURIComponent(cursor)}` : ""}`,
    questionPreview: (id: number, messageId: number) =>
      `${API_BASE_URL}/conversation/${id}/questions/${messageId}/preview`,
    target: (id: number) => `${API_BASE_URL}/conversation/${id}/target`,
    knowledgeScope: (id: number) =>
      `${API_BASE_URL}/conversation/${id}/knowledge-scope`,
    workbenchConfig: (id: number) =>
      `${API_BASE_URL}/conversation/${id}/workbench-config`,
    delete: (id: number) => `${API_BASE_URL}/conversation/${id}`,
    batchDelete: `${API_BASE_URL}/conversation/batch-delete`,
    generateTitle: `${API_BASE_URL}/conversation/generate_title`,
    // TODO: Remove this endpoint
    sources: `${API_BASE_URL}/conversation/sources`,
    opinion: `${API_BASE_URL}/conversation/message/update_opinion`,
    messageId: `${API_BASE_URL}/conversation/message/id`,
  },
  share: {
    createConversation: (conversationId: number) =>
      `${API_BASE_URL}/share/conversation/${conversationId}`,
    detail: (shareId: string) => `${API_BASE_URL}/share/${shareId}`,
    assetPreview: (shareId: string, assetId: string, filename?: string) => {
      const queryParams = new URLSearchParams();
      if (filename) queryParams.append("filename", filename);
      const suffix = queryParams.toString() ? `?${queryParams.toString()}` : "";
      return `${API_BASE_URL}/share/${shareId}/assets/${assetId}/preview${suffix}`;
    },
    assetDownload: (shareId: string, assetId: string, filename?: string) => {
      const queryParams = new URLSearchParams();
      if (filename) queryParams.append("filename", filename);
      const suffix = queryParams.toString() ? `?${queryParams.toString()}` : "";
      return `${API_BASE_URL}/share/${shareId}/assets/${assetId}/download${suffix}`;
    },
  },
  agent: {
    run: `${API_BASE_URL}/agent/run`,
    firstSubmission: `${API_BASE_URL}/agent/run/submission`,
    nl2agentRun: `${API_BASE_URL}/agent/nl2agent/run`,
    nl2agentResourceInstallations: `${API_BASE_URL}/agent/nl2agent/resource_installations`,
    nl2agentResourceInstallationAttempts: `${API_BASE_URL}/agent/nl2agent/resource_installation_attempts`,
    nl2agentResourceLinks: `${API_BASE_URL}/agent/nl2agent/resource_links`,
    nl2agentKnowledgeRecommendations: `${API_BASE_URL}/agent/nl2agent/knowledge_recommendations`,
    update: `${API_BASE_URL}/agent/update`,
    list: `${API_BASE_URL}/agent/list`,
    listPage: `${API_BASE_URL}/agent/list/page`,
    publishedList: `${API_BASE_URL}/agent/published_list`,
    collaboratorCandidates: `${API_BASE_URL}/agent/collaborator_candidates`,
    publishedDiscovery: `${API_BASE_URL}/agent/published_list/page`,
    publishedDetail: (agentId: number) =>
      `${API_BASE_URL}/agent/${agentId}/published`,
    delete: `${API_BASE_URL}/agent`,
    stop: (runId: string | number) =>
      `${API_BASE_URL}/agent/stop/${encodeURIComponent(String(runId))}`,
    export: `${API_BASE_URL}/agent/export`,
    import: `${API_BASE_URL}/agent/import`,
    checkSkills: `${API_BASE_URL}/agent/check_skills`,
    checkNameBatch: `${API_BASE_URL}/agent/check_name`,
    regenerateNameBatch: `${API_BASE_URL}/agent/regenerate_name`,
    searchInfo: `${API_BASE_URL}/agent/search_info`,
    callRelationship: `${API_BASE_URL}/agent/call_relationship`,
    byName: (agentName: string) =>
      `${API_BASE_URL}/agent/by-name/${encodeURIComponent(agentName)}`,
    knowledgeCapabilities: (agentId: number) =>
      `${API_BASE_URL}/agent/${agentId}/knowledge-capabilities`,
    workbenchBootstrap: `${API_BASE_URL}/agent/workbench/bootstrap`,
    workbenchPreview: `${API_BASE_URL}/agent/workbench/capabilities/preview`,
    clearNew: (agentId: string | number) =>
      `${API_BASE_URL}/agent/clear_new/${agentId}`,
    publish: (agentId: number) => `${API_BASE_URL}/agent/${agentId}/publish`,
    icon: (agentId: number, revision?: string | null) =>
      `${API_BASE_URL}/agent/${agentId}/icon${revision ? `?v=${encodeURIComponent(revision)}` : ""}`,
    versions: {
      resources: (agentId: number) =>
        `${API_BASE_URL}/agent/${agentId}/resource-versions`,
      version: (agentId: number, versionNo: number) =>
        `${API_BASE_URL}/agent/${agentId}/versions/${versionNo}`,
      detail: (agentId: number, versionNo: number) =>
        `${API_BASE_URL}/agent/${agentId}/versions/${versionNo}/detail`,
      list: (agentId: number) => `${API_BASE_URL}/agent/${agentId}/versions`,
      current: (agentId: number) =>
        `${API_BASE_URL}/agent/${agentId}/current_version`,
      rollback: (agentId: number, versionNo: number) =>
        `${API_BASE_URL}/agent/${agentId}/versions/${versionNo}/rollback`,
      compare: (agentId: number) =>
        `${API_BASE_URL}/agent/${agentId}/versions/compare`,
      delete: (agentId: number, versionNo: number) =>
        `${API_BASE_URL}/agent/${agentId}/versions/${versionNo}`,
      update: (agentId: number, versionNo: number) =>
        `${API_BASE_URL}/agent/${agentId}/versions/${versionNo}`,
    },
  },
  agentAutomation: {
    list: `${API_BASE_URL}/agent/automations`,
    detail: (taskId: number) => `${API_BASE_URL}/agent/automations/${taskId}`,
    update: (taskId: number) => `${API_BASE_URL}/agent/automations/${taskId}`,
    delete: (taskId: number) => `${API_BASE_URL}/agent/automations/${taskId}`,
    pause: (taskId: number) =>
      `${API_BASE_URL}/agent/automations/${taskId}/pause`,
    resume: (taskId: number) =>
      `${API_BASE_URL}/agent/automations/${taskId}/resume`,
    run: (taskId: number) => `${API_BASE_URL}/agent/automations/${taskId}/run`,
    runs: (taskId: number) =>
      `${API_BASE_URL}/agent/automations/${taskId}/runs`,
    runResult: (runId: number) =>
      `${API_BASE_URL}/agent/automations/runs/${runId}/result`,
    cancelRun: (runId: number) =>
      `${API_BASE_URL}/agent/automations/runs/${runId}/cancel`,
    deleteRun: (runId: number) =>
      `${API_BASE_URL}/agent/automations/runs/${runId}`,
    proposals: `${API_BASE_URL}/agent/automations/proposals`,
    updateProposal: (proposalId: number) =>
      `${API_BASE_URL}/agent/automations/proposals/${proposalId}`,
    confirmProposal: (proposalId: number) =>
      `${API_BASE_URL}/agent/automations/proposals/${proposalId}/confirm`,
    conversation: (conversationId: number) =>
      `${API_BASE_URL}/conversation/${conversationId}/automation`,
  },
  tool: {
    list: `${API_BASE_URL}/tool/list`,
    update: `${API_BASE_URL}/tool/update`,
    search: `${API_BASE_URL}/tool/search`,
    knowledgeOptions: `${API_BASE_URL}/tool/knowledge-options`,
    updateTool: `${API_BASE_URL}/tool/scan_tool`,
    validate: `${API_BASE_URL}/tool/validate`,
    loadConfig: (toolId: number) =>
      `${API_BASE_URL}/tool/load_config/${toolId}`,
    // OpenAPI Service APIs
    openapiService: `${API_BASE_URL}/tool/openapi_service`,
    openapiServices: `${API_BASE_URL}/tool/openapi_services`,
    deleteOpenapiService: (serviceName: string) =>
      `${API_BASE_URL}/tool/openapi_service/${encodeURIComponent(serviceName)}`,
    labels: `${API_BASE_URL}/tool/labels`,
    updateLabels: `${API_BASE_URL}/tool/labels`,
    displayText: `${API_BASE_URL}/tool/display_text`,
    managedDisplayText: `${API_BASE_URL}/tool/managed_display_text`,
  },
  evaluationSets: {
    tracePreview: API_BASE_URL + "/evaluation-sets/trace-preview",
    traceImport: API_BASE_URL + "/evaluation-sets/trace-import",
    list: `${API_BASE_URL}/evaluation-sets`,
    config: `${API_BASE_URL}/evaluation-sets/config`,
    detail: (id: number) => `${API_BASE_URL}/evaluation-sets/${id}`,
    cases: (id: number) => `${API_BASE_URL}/evaluation-sets/${id}/cases`,
    case: (id: number, caseId: number) =>
      `${API_BASE_URL}/evaluation-sets/${id}/cases/${caseId}`,
    casesBatchDelete: (id: number) =>
      `${API_BASE_URL}/evaluation-sets/${id}/cases/batch-delete`,
    generateCases: `${API_BASE_URL}/evaluation-sets/generate-cases-async`,
    upload: `${API_BASE_URL}/evaluation-sets/upload`,
    template: `${API_BASE_URL}/evaluation-sets/template`,
    export: (id: number) => `${API_BASE_URL}/evaluation-sets/${id}/export`,
    delete: (id: number) => `${API_BASE_URL}/evaluation-sets/${id}`,
  },
  evaluators: {
    list: `${API_BASE_URL}/evaluators`,
    create: `${API_BASE_URL}/evaluators`,
    detail: (id: number) => `${API_BASE_URL}/evaluators/${id}`,
    delete: (id: number) => `${API_BASE_URL}/evaluators/${id}`,
    publish: (id: number) => `${API_BASE_URL}/evaluators/${id}/publish`,
    export: `${API_BASE_URL}/evaluators/export`,
    import: `${API_BASE_URL}/evaluators/import`,
    generate: `${API_BASE_URL}/evaluators/generate`,
    versions: (id: number) => `${API_BASE_URL}/evaluators/${id}/versions`,
    version: (id: number, versionId: number) =>
      `${API_BASE_URL}/evaluators/${id}/versions/${versionId}`,
    restoreVersion: (id: number, versionId: number) =>
      `${API_BASE_URL}/evaluators/${id}/versions/${versionId}/restore`,
  },
  agentEvaluations: {
    create: `${API_BASE_URL}/agent-evaluations`,
    list: `${API_BASE_URL}/agent-evaluations`,
    trialRun: `${API_BASE_URL}/agent-evaluations/trial-run`,
    detail: (id: number) => `${API_BASE_URL}/agent-evaluations/${id}`,
    cases: (id: string | number) =>
      `${API_BASE_URL}/agent-evaluations/${id}/cases`,
    stats: (id: string | number) =>
      `${API_BASE_URL}/agent-evaluations/${id}/stats`,
    analyze: (id: string | number) =>
      `${API_BASE_URL}/agent-evaluations/${id}/analyze`,
    annotationSchemas: (id: string | number) =>
      `${API_BASE_URL}/agent-evaluations/${id}/annotation-schemas`,
    report: (id: number) => `${API_BASE_URL}/agent-evaluations/${id}/report`,
    delete: (id: number) => `${API_BASE_URL}/agent-evaluations/${id}`,
  },
  evaluationAnnotations: {
    schemas: `${API_BASE_URL}/evaluation-annotations/schemas`,
    schema: (schemaId: number) =>
      `${API_BASE_URL}/evaluation-annotations/schemas/${schemaId}`,
    annotations: (id: string | number) =>
      `${API_BASE_URL}/evaluation-annotations/${id}/annotations`,
    annotationStats: (id: string | number) =>
      `${API_BASE_URL}/evaluation-annotations/${id}/annotation-stats`,
  },
  stt: {
    ws: `${API_BASE_URL}/voice/stt/ws`,
  },
  tts: {
    ws: `${API_BASE_URL}/voice/tts/ws`,
  },
  storage: {
    knowledgeContent: `${API_BASE_URL}/file/knowledge/content`,
    upload: `${API_BASE_URL}/file/storage`,
    files: `${API_BASE_URL}/file/storage`,
    file: (
      objectName: string,
      download: string = "ignore",
      filename?: string
    ) => {
      const queryParams = new URLSearchParams();
      queryParams.append("download", download);
      if (filename) queryParams.append("filename", filename);
      return `${API_BASE_URL}/file/download/${objectName}?${queryParams.toString()}`;
    },
    preview: (objectName: string, filename?: string) => {
      const queryParams = new URLSearchParams();
      if (filename) queryParams.append("filename", filename);
      const queryString = queryParams.toString();
      const suffix = queryString ? `?${queryString}` : "";
      return `${API_BASE_URL}/file/preview/${objectName}${suffix}`;
    },
    datamateDownload: (params: {
      url?: string;
      baseUrl?: string;
      datasetId?: string;
      fileId?: string;
      filename?: string;
    }) => {
      const queryParams = new URLSearchParams();
      if (params.url) queryParams.append("url", params.url);
      if (params.baseUrl) queryParams.append("base_url", params.baseUrl);
      if (params.datasetId) queryParams.append("dataset_id", params.datasetId);
      if (params.fileId) queryParams.append("file_id", params.fileId);
      if (params.filename) queryParams.append("filename", params.filename);
      return `${API_BASE_URL}/file/datamate/download?${queryParams.toString()}`;
    },
    delete: (objectName: string) =>
      `${API_BASE_URL}/file/storage/${objectName}`,
    preprocess: `${API_BASE_URL}/file/preprocess`,
  },
  proxy: {
    image: (url: string, format: string = "stream") =>
      `${API_BASE_URL}/image?url=${encodeURIComponent(url)}&format=${format}`,
  },
  model: {
    // Model lists
    officialModelList: `${API_BASE_URL}/model/list`, // ModelEngine models are also in this list
    customModelList: `${API_BASE_URL}/model/list`,

    // Custom model service
    customModelCreate: `${API_BASE_URL}/model/create`,
    customModelCreateProvider: `${API_BASE_URL}/model/provider/create`,
    customModelBatchCreate: `${API_BASE_URL}/model/provider/batch_create`,
    customModelBackfillDefaults: `${API_BASE_URL}/model/backfill_defaults`,
    getProviderSelectedModalList: `${API_BASE_URL}/model/provider/list`,
    customModelDelete: (displayName: string) =>
      `${API_BASE_URL}/model/delete?display_name=${encodeURIComponent(
        displayName
      )}`,
    customModelHealthcheck: (displayName: string, modelType: string) =>
      `${API_BASE_URL}/model/healthcheck?display_name=${encodeURIComponent(
        displayName
      )}&model_type=${encodeURIComponent(modelType)}`,
    verifyModelConfig: `${API_BASE_URL}/model/temporary_healthcheck`,
    suggestCapacity: `${API_BASE_URL}/model/suggest-capacity`,
    capacityCoverage: `${API_BASE_URL}/model/capacity-coverage`,
    updateSingleModel: (displayName: string) =>
      `${API_BASE_URL}/model/update?display_name=${encodeURIComponent(displayName)}`,
    updateBatchModel: `${API_BASE_URL}/model/batch_update`,
    // LLM model list for generation
    llmModelList: `${API_BASE_URL}/model/llm_list`,
    // Manage tenant model operations
    manageModelList: `${API_BASE_URL}/model/manage/list`,
    manageModelCreate: `${API_BASE_URL}/model/manage/create`,
    manageModelBatchCreate: `${API_BASE_URL}/model/manage/batch_create`,
    manageModelHealthcheck: `${API_BASE_URL}/model/manage/healthcheck`,
    manageModelUpdate: (displayName: string) =>
      `${API_BASE_URL}/model/manage/update?display_name=${encodeURIComponent(displayName)}`,
    manageModelDelete: (displayName: string) =>
      `${API_BASE_URL}/model/manage/delete?display_name=${encodeURIComponent(displayName)}`,
    manageProviderModelList: `${API_BASE_URL}/model/manage/provider/list`,
    manageProviderModelCreate: `${API_BASE_URL}/model/manage/provider/create`,
    // Preset Model Catalog (预置模型目录)
    catalogAll: `${API_BASE_URL}/model/catalog/all`,
    modelProfiles: (
      params: {
        query?: string;
        family?: string;
        page?: number;
        page_size?: number;
      } = {}
    ) => {
      const search = new URLSearchParams();
      Object.entries(params).forEach(([key, value]) => {
        if (value !== undefined) search.set(key, String(value));
      });
      return `${API_BASE_URL}/model/model_profiles?${search.toString()}`;
    },
    providerProfiles: (
      params: { query?: string; page?: number; page_size?: number } = {}
    ) => {
      const search = new URLSearchParams();
      Object.entries(params).forEach(([key, value]) => {
        if (value !== undefined) search.set(key, String(value));
      });
      return `${API_BASE_URL}/model/provider_profiles?${search.toString()}`;
    },
    profileProtocols: `${API_BASE_URL}/model/profile_protocols`,
    profilePreviews: `${API_BASE_URL}/model/profile_previews`,
    outlets: `${API_BASE_URL}/model/outlets`,
    outletMigrationReviews: (modelId: number) =>
      `${API_BASE_URL}/model/outlets/${modelId}/migration_reviews`,
    outletValidations: `${API_BASE_URL}/model/outlet_validations`,
    outlet: (modelId: number) => `${API_BASE_URL}/model/outlets/${modelId}`,
    catalogProviders: `${API_BASE_URL}/model/catalog/providers`,
    catalogProviderModels: (provider: string, modelType?: string) => {
      const base = `${API_BASE_URL}/model/catalog/${encodeURIComponent(provider)}/models`;
      return modelType
        ? `${base}?model_type=${encodeURIComponent(modelType)}`
        : base;
    },
    catalogModelProfile: (provider: string, modelName: string) =>
      `${API_BASE_URL}/model/catalog/${encodeURIComponent(provider)}/${encodeURIComponent(modelName)}`,
    // v2.6.0: fixed inference field specs by model type (advanced settings)
    catalogInferenceFieldSpecs: `${API_BASE_URL}/model/catalog/inference_field_specs`,
  },
  knowledgeBase: {
    // Elasticsearch service
    health: `${API_BASE_URL}/indices/health`,
    summaryFrequencyOptions: `${API_BASE_URL}/indices/summary_frequency_options`,
    indices: `${API_BASE_URL}/indices`,
    activeDeletions: `${API_BASE_URL}/indices?deletion_status_only=true`,
    checkName: `${API_BASE_URL}/indices/check_exist`,
    boundAgents: (indexName: string) =>
      `${API_BASE_URL}/indices/${encodeURIComponent(indexName)}/bound_agents`,
    listFiles: (indexName: string) =>
      `${API_BASE_URL}/indices/${indexName}/files`,
    indexDetail: (indexName: string) => `${API_BASE_URL}/indices/${indexName}`,
    deletionStatus: (indexName: string, knowledgeId: number) =>
      `${API_BASE_URL}/indices/${encodeURIComponent(indexName)}/deletion?knowledge_id=${knowledgeId}`,
    chunks: (indexName: string) =>
      `${API_BASE_URL}/indices/${indexName}/chunks`,
    chunk: (indexName: string) => `${API_BASE_URL}/indices/${indexName}/chunk`,
    chunkDetail: (indexName: string, chunkId: string) =>
      `${API_BASE_URL}/indices/${indexName}/chunk/${chunkId}`,
    // Update knowledge base info
    updateIndex: (indexName: string) => `${API_BASE_URL}/indices/${indexName}`,
    searchHybrid: `${API_BASE_URL}/indices/search/hybrid`,
    summary: (indexName: string) =>
      `${API_BASE_URL}/summary/${indexName}/auto_summary`,
    changeSummary: (indexName: string) =>
      `${API_BASE_URL}/summary/${indexName}/summary`,
    getSummary: (indexName: string) =>
      `${API_BASE_URL}/summary/${indexName}/summary`,
    updateSummaryFrequency: (indexName: string) =>
      `${API_BASE_URL}/indices/${indexName}/summary_frequency`,

    // File upload service
    upload: `${API_BASE_URL}/file/upload`,
    process: `${API_BASE_URL}/file/process`,
    // Error info service
    getErrorInfo: (indexName: string, pathOrUrl: string, fileId?: string) => {
      const query = new URLSearchParams({ path_or_url: pathOrUrl });
      if (fileId) query.set("file_id", fileId);
      return `${API_BASE_URL}/indices/${encodeURIComponent(indexName)}/documents/error-info?${query}`;
    },
    // Embedding model status and configuration
    embeddingModelStatus: (indexName: string) =>
      `${API_BASE_URL}/indices/${indexName}/embedding-model-status`,
    updateEmbeddingModel: (indexName: string) =>
      `${API_BASE_URL}/indices/${indexName}/embedding-model`,
  },
  dify: {
    datasets: `${API_BASE_URL}/dify/datasets`,
  },
  ragflow: {
    datasets: `${API_BASE_URL}/ragflow/datasets`,
  },
  idata: {
    knowledgeSpaces: `${API_BASE_URL}/idata/knowledge-space`,
    datasets: `${API_BASE_URL}/idata/datasets`,
  },
  datamate: {
    syncDatamateKnowledges: `${API_BASE_URL}/datamate/sync_datamate_knowledges`,
    testConnection: `${API_BASE_URL}/datamate/test_connection`,
    files: (knowledgeBaseId: string) =>
      `${API_BASE_URL}/datamate/${knowledgeBaseId}/files`,
  },
  haotian: {
    knowledgeSets: `${API_BASE_URL}/haotian/knowledge-sets`,
    testConnection: `${API_BASE_URL}/haotian/test-connection`,
  },
  aidp: {
    knowledgeBases: `${API_BASE_URL}/aidp/knowledge-bases`,
    knowledgeBasesAll: `${API_BASE_URL}/aidp/knowledge-bases-all`,
  },
  independentAidp: {
    knowledgeBases: `${API_BASE_URL}/ind-aidp/knowledge-bases/list`,
  },
  aidpMgmt: {
    boundAgents: (id: string) =>
      `${API_BASE_URL}/aidp-mgmt/knowledge-bases/${encodeURIComponent(id)}/bound_agents`,
    knowledgeBases: `${API_BASE_URL}/aidp-mgmt/knowledge-bases`,
    kbCount: `${API_BASE_URL}/aidp-mgmt/knowledge-bases/count`,
    kbBatchRead: `${API_BASE_URL}/aidp-mgmt/knowledge-bases/batch-read`,
    kbDetail: (id: string) => `${API_BASE_URL}/aidp-mgmt/knowledge-bases/${id}`,
    kbDocuments: (id: string) =>
      `${API_BASE_URL}/aidp-mgmt/knowledge-bases/${id}/documents`,
    kbFiles: (id: string) =>
      `${API_BASE_URL}/aidp-mgmt/knowledge-bases/${id}/files`,
    /** One folder level: direct folders + server-paginated files. */
    kbFolderTree: (id: string) =>
      `${API_BASE_URL}/aidp-mgmt/knowledge-bases/${id}/folders/tree`,
    kbFolders: (id: string) =>
      `${API_BASE_URL}/aidp-mgmt/knowledge-bases/${id}/folders`,
    kbFolderMove: (id: string) =>
      `${API_BASE_URL}/aidp-mgmt/knowledge-bases/${id}/folders/move`,
    kbFileMove: (id: string) =>
      `${API_BASE_URL}/aidp-mgmt/knowledge-bases/${id}/files/move`,
    kbUploadTasks: (id: string) =>
      `${API_BASE_URL}/aidp-mgmt/knowledge-bases/${id}/upload-tasks`,
    retryKbUploadTasks: (id: string) =>
      `${API_BASE_URL}/aidp-mgmt/knowledge-bases/${id}/upload-tasks/retry`,
    removeKbDocuments: (id: string) =>
      `${API_BASE_URL}/aidp-mgmt/knowledge-bases/${id}/documents/remove`,
    downloadKbDocument: (id: string) =>
      `${API_BASE_URL}/aidp-mgmt/knowledge-bases/${id}/documents/download`,
    /** GET endpoint that streams one AIDP document for preview. AIDP serves
     *  the original bytes for docx/xlsx/pptx/pdf/txt and a PDF conversion for
     *  every other format, and reports the served name in `X-File-Name`. */
    previewKbDocument: (id: string, fileUuid: string) =>
      `${API_BASE_URL}/aidp-mgmt/knowledge-bases/${id}/documents/${encodeURIComponent(fileUuid)}/preview`,
    models: `${API_BASE_URL}/aidp-mgmt/models`,
    graphTemplate: `${API_BASE_URL}/aidp-mgmt/knowledge-bases/graph-template`,
    kbGraphTriples: (id: string) =>
      `${API_BASE_URL}/aidp-mgmt/knowledge-bases/${encodeURIComponent(id)}/graph/triples`,
    kbGraphTriplesExport: (id: string) =>
      `${API_BASE_URL}/aidp-mgmt/knowledge-bases/${encodeURIComponent(id)}/graph/triples/export`,
    kbGraphTriplesPreview: (id: string) =>
      `${API_BASE_URL}/aidp-mgmt/knowledge-bases/${encodeURIComponent(id)}/graph/triples/preview`,
    kbGraphTriplesQuery: (id: string) =>
      `${API_BASE_URL}/aidp-mgmt/knowledge-bases/${encodeURIComponent(id)}/graph/triples/query`,
    kbGraphTriplesDelete: (id: string) =>
      `${API_BASE_URL}/aidp-mgmt/knowledge-bases/${encodeURIComponent(id)}/graph/triples/delete`,
    kbGraphAliasMapping: (id: string) =>
      `${API_BASE_URL}/aidp-mgmt/knowledge-bases/${encodeURIComponent(id)}/graph/alias-mappings`,
    /** PATCH endpoint for the per-KB in-group permission. */
    kbPermission: (id: string) =>
      `${API_BASE_URL}/aidp-mgmt/aidp-permissions/${id}`,
    /** Semantic chunks of one ingested file: list, add, read, edit, remove. */
    kbChunks: (id: string) =>
      `${API_BASE_URL}/aidp-mgmt/knowledge-bases/${id}/chunks`,
    /** FusionSearch-backed chunk content search scoped to one file. */
    kbChunkSearch: (id: string) =>
      `${API_BASE_URL}/aidp-mgmt/knowledge-bases/${id}/chunks/search`,
    kbChunkDetail: (id: string, chunkId: number | string) =>
      `${API_BASE_URL}/aidp-mgmt/knowledge-bases/${id}/chunks/${encodeURIComponent(String(chunkId))}`,
    /** Image chunk's picture bytes via AIDP ViewImage (READ). */
    kbChunkImage: (id: string, fileId: string) =>
      `${API_BASE_URL}/aidp-mgmt/knowledge-bases/${id}/images/${encodeURIComponent(fileId)}`,
    /** DELETE with a `chunk_ids` JSON body; AIDP answers 204 No Content. */
    removeKbChunks: (id: string) =>
      `${API_BASE_URL}/aidp-mgmt/knowledge-bases/${id}/chunks`,
    /** Batch user-metadata/tag edit; sync caps chunk_id_list at 300 ids. */
    batchUpdateKbChunks: (id: string) =>
      `${API_BASE_URL}/aidp-mgmt/knowledge-bases/${id}/chunks/batch-metadata`,
    /** One file's AIDP summary (READ). */
    kbFileSummary: (id: string, fileUuid: string) =>
      `${API_BASE_URL}/aidp-mgmt/knowledge-bases/${id}/documents/${encodeURIComponent(fileUuid)}/summary`,
    ontology: {
      domains: `${API_BASE_URL}/aidp-mgmt/ontology/domains`,
      domain: (id: string) =>
        `${API_BASE_URL}/aidp-mgmt/ontology/domains/${encodeURIComponent(id)}`,
      entities: (domainId: string) =>
        `${API_BASE_URL}/aidp-mgmt/ontology/domains/${encodeURIComponent(domainId)}/entities`,
      entity: (domainId: string, entityId: string) =>
        `${API_BASE_URL}/aidp-mgmt/ontology/domains/${encodeURIComponent(domainId)}/entities/${encodeURIComponent(entityId)}`,
      bindings: (domainId: string) =>
        `${API_BASE_URL}/aidp-mgmt/ontology/domains/${encodeURIComponent(domainId)}/bindings`,
      // AIDP has no BindingId: a row is addressed by (domain_id, kds_id).
      unbind: (domainId: string, kdsId: string) =>
        `${API_BASE_URL}/aidp-mgmt/ontology/domains/${encodeURIComponent(domainId)}/bindings/${encodeURIComponent(kdsId)}`,
      tasks: `${API_BASE_URL}/aidp-mgmt/ontology/tasks`,
      metadataFields: (domainId: string) =>
        `${API_BASE_URL}/aidp-mgmt/ontology/domains/${encodeURIComponent(domainId)}/metadata-fields`,
      metadataField: (domainId: string, fieldRef: string | number) =>
        `${API_BASE_URL}/aidp-mgmt/ontology/domains/${encodeURIComponent(domainId)}/metadata-fields/${encodeURIComponent(fieldRef)}`,
      metadataBatchUnbindSync: (domainId: string) =>
        `${API_BASE_URL}/aidp-mgmt/ontology/domains/${encodeURIComponent(domainId)}/metadata/batch-unbind-sync`,
      chunkMetadataExport: (domainId: string) =>
        `${API_BASE_URL}/aidp-mgmt/ontology/domains/${encodeURIComponent(domainId)}/chunks/metadata/export`,
      chunkMetadataImport: (domainId: string) =>
        `${API_BASE_URL}/aidp-mgmt/ontology/domains/${encodeURIComponent(domainId)}/chunks/metadata/import`,
      tagSync: `${API_BASE_URL}/aidp-mgmt/ontology/tags/sync`,
      rules: (domainId: string) =>
        `${API_BASE_URL}/aidp-mgmt/ontology/domains/${encodeURIComponent(domainId)}/rules`,
      ruleCount: (domainId: string) =>
        `${API_BASE_URL}/aidp-mgmt/ontology/domains/${encodeURIComponent(domainId)}/rules/count`,
      rule: (domainId: string, ruleId: string) =>
        `${API_BASE_URL}/aidp-mgmt/ontology/domains/${encodeURIComponent(domainId)}/rules/${encodeURIComponent(ruleId)}`,
      export: (domainId: string) =>
        `${API_BASE_URL}/aidp-mgmt/ontology/domains/${encodeURIComponent(domainId)}/export`,
      import: (domainId: string) =>
        `${API_BASE_URL}/aidp-mgmt/ontology/domains/${encodeURIComponent(domainId)}/import`,
    },
    /** Shared AIDP sensitive word dictionary, fixed to the upstream `aidp` namespace. */
    sensitiveWords: (kdsId: string) =>
      `${API_BASE_URL}/aidp-mgmt/knowledge-bases/${encodeURIComponent(kdsId)}/sensitive-words`,
    sensitiveWord: (kdsId: string, id: string) =>
      `${API_BASE_URL}/aidp-mgmt/knowledge-bases/${encodeURIComponent(kdsId)}/sensitive-words/${encodeURIComponent(id)}`,
  },
  config: {
    frontend: `${API_BASE_URL}/frontend-config`,
    save: `${API_BASE_URL}/config/save_config`,
    load: `${API_BASE_URL}/config/load_config`,
    saveDataMateUrl: `${API_BASE_URL}/config/save_datamate_url`,
    projectConfig: `${API_BASE_URL}/config/project-config`,
  },
  tenantConfig: {
    loadKnowledgeList: `${API_BASE_URL}/tenant_config/load_knowledge_list`,
    updateKnowledgeList: `${API_BASE_URL}/tenant_config/update_knowledge_list`,
    deploymentVersion: `${API_BASE_URL}/tenant_config/deployment_version`,
  },
  mcp: {
    tools: `${API_BASE_URL}/mcp/tools`,
    add: `${API_BASE_URL}/mcp/add`,
    update: `${API_BASE_URL}/mcp/update`,
    delete: (mcpId: number) => `${API_BASE_URL}/mcp/${mcpId}`,
    list: `${API_BASE_URL}/mcp/list`,
    healthcheck: `${API_BASE_URL}/mcp/healthcheck`,
    addFromConfig: `${API_BASE_URL}/mcp/add-from-config`,
    addFromConfigStream: `${API_BASE_URL}/mcp/add-from-config/stream`,
    uploadImage: `${API_BASE_URL}/mcp/upload-image`,
    uploadImageStream: `${API_BASE_URL}/mcp/upload-image/stream`,
    containers: `${API_BASE_URL}/mcp/containers`,
    containerLogs: (containerId: string) =>
      `${API_BASE_URL}/mcp/container/${containerId}/logs`,
    deleteContainer: (containerId: string) =>
      `${API_BASE_URL}/mcp/container/${containerId}`,
    record: (mcpId: number) => `${API_BASE_URL}/mcp/record/${mcpId}`,
    refreshTools: `${API_BASE_URL}/mcp/refresh-tools`,
    portCheck: `${API_BASE_URL}/mcp/port/check`,
    portSuggest: `${API_BASE_URL}/mcp/port/suggest`,
    enable: `${API_BASE_URL}/mcp/enable`,
    disable: `${API_BASE_URL}/mcp/disable`,
    testConnection: `${API_BASE_URL}/mcp/test-connection`,
  },
  // A2A Client endpoints
  a2a: {
    // External agent discovery
    discoverUrl: `${API_BASE_URL}/a2a/client/discover/url`,
    discoverNacos: `${API_BASE_URL}/a2a/client/discover/nacos`,
    // External agent management
    agents: `${API_BASE_URL}/a2a/client/agents`,
    agent: (agentId: string) => `${API_BASE_URL}/a2a/client/agents/${agentId}`,
    agentRefresh: (agentId: string) =>
      `${API_BASE_URL}/a2a/client/agents/${agentId}/refresh`,
    agentProtocol: (agentId: string) =>
      `${API_BASE_URL}/a2a/client/agents/${agentId}/protocol`,
    agentSecurityCredentials: (agentId: string) =>
      `${API_BASE_URL}/a2a/client/agents/${agentId}/security-credentials`,
    // External agent relations
    relations: `${API_BASE_URL}/a2a/client/relations`,
    relation: (localAgentId: number, externalAgentId: number) =>
      `${API_BASE_URL}/a2a/client/relations?local_agent_id=${localAgentId}&external_agent_id=${externalAgentId}`,
    subAgents: (localAgentId: number) =>
      `${API_BASE_URL}/a2a/client/sub-agents/${localAgentId}`,
    externalRelations: (localAgentId: number) =>
      `${API_BASE_URL}/a2a/client/relations/${localAgentId}`,
    // Nacos config management
    nacosConfigs: `${API_BASE_URL}/a2a/client/nacos-configs`,
    nacosConfig: (configId: string) =>
      `${API_BASE_URL}/a2a/client/nacos-configs/${configId}`,
    nacosTestConnection: `${API_BASE_URL}/a2a/client/nacos-configs/test-connection`,
    // A2A Server management
    serverAgents: `${API_BASE_URL}/a2a/management/agents`,
    serverAgent: (agentId: number) =>
      `${API_BASE_URL}/a2a/management/agents/${agentId}`,
    serverAgentEnable: (agentId: number) =>
      `${API_BASE_URL}/a2a/management/agents/${agentId}/enable`,
    serverAgentDisable: (agentId: number) =>
      `${API_BASE_URL}/a2a/management/agents/${agentId}/disable`,
    serverAgentSettings: (agentId: number) =>
      `${API_BASE_URL}/a2a/management/agents/${agentId}/settings`,
    agentChat: (agentId: string) =>
      `${API_BASE_URL}/a2a/client/agents/${agentId}/chat`,
  },
  skills: {
    versions: (id: number, version?: number) =>
      `${API_BASE_URL}/skills/${id}/versions${version ? `?version_id=${version}` : ""}`,
    list: `${API_BASE_URL}/skills`,
    official: `${API_BASE_URL}/skills/official`,
    upload: `${API_BASE_URL}/skills/upload`,
    get: (skillName: string) => `${API_BASE_URL}/skills/${skillName}`,
    getById: (skillId: number) => `${API_BASE_URL}/skills/${skillId}`,
    exportById: (skillId: number) => `${API_BASE_URL}/skills/${skillId}/export`,
    update: (skillName: string) => `${API_BASE_URL}/skills/${skillName}`,
    updateById: (skillId: number) => `${API_BASE_URL}/skills/${skillId}`,
    updateUpload: (skillName: string) =>
      `${API_BASE_URL}/skills/${skillName}/upload`,
    delete: (skillName: string) => `${API_BASE_URL}/skills/${skillName}`,
    deleteFile: (skillName: string, filePath: string) =>
      `${API_BASE_URL}/skills/${skillName}/files/${filePath}`,
    files: (skillName: string) => `${API_BASE_URL}/skills/${skillName}/files`,
    fileContent: (skillName: string, filePath: string) => {
      const encodedPath = filePath.split("/").map(encodeURIComponent).join("/");
      return `${API_BASE_URL}/skills/${skillName}/files/${encodedPath}`;
    },
    instance: `${API_BASE_URL}/skills/instance`,
    instanceList: `${API_BASE_URL}/skills/instance/list`,
    instanceUpdate: `${API_BASE_URL}/skills/instance/update`,
    scan: `${API_BASE_URL}/skills/scan_skill`,
    create: `${API_BASE_URL}/skills`,
    nl2skillRun: `${API_BASE_URL}/skills/nl2skill/run`,
    install: `${API_BASE_URL}/skills/install`,
  },
  mcpTools: {
    // Community endpoints remain under /mcp-tools prefix
    communityList: `${API_BASE_URL}/mcp-tools/community/list`,
    communityPublish: `${API_BASE_URL}/mcp-tools/community/publish`,
    communityUpdate: `${API_BASE_URL}/mcp-tools/community/update`,
    communityDelete: `${API_BASE_URL}/mcp-tools/community/delete`,
    batchDelete: `${API_BASE_URL}/mcp-tools/batch_delete`,
    communityStatus: (id: number) =>
      `${API_BASE_URL}/mcp-tools/community/${id}/status`,
    communityMine: `${API_BASE_URL}/mcp-tools/community/mine`,
    communityDownload: (marketId: number) =>
      `${API_BASE_URL}/mcp-tools/community/${marketId}/download`,
  },
  memory: {
    // ---------------- Memory configuration ----------------
    config: {
      load: `${API_BASE_URL}/memory/config/load`,
      embeddingStatus: `${API_BASE_URL}/memory/config/embedding-status`,
      tenantSwitch: `${API_BASE_URL}/memory/config/tenant-switch`,
      set: `${API_BASE_URL}/memory/config/set`,
      disableAgentAdd: `${API_BASE_URL}/memory/config/disable_agent`,
      disableAgentRemove: (agentId: string | number) =>
        `${API_BASE_URL}/memory/config/disable_agent/${agentId}`,
      disableUserAgentAdd: `${API_BASE_URL}/memory/config/disable_useragent`,
      disableUserAgentRemove: (agentId: string | number) =>
        `${API_BASE_URL}/memory/config/disable_useragent/${agentId}`,
    },

    // ---------------- Memory record management ----------------
    records: {
      list: `${API_BASE_URL}/memory/records`,
      create: `${API_BASE_URL}/memory/records`,
      update: (memoryId: string | number) =>
        `${API_BASE_URL}/memory/records/${memoryId}`,
      delete: (memoryId: string | number) =>
        `${API_BASE_URL}/memory/records/${memoryId}`,
    },
    longTerm: {
      active: (scope: "tenant" | "user") =>
        `${API_BASE_URL}/memory/long-term/${scope}`,
      draft: (scope: "tenant" | "user") =>
        `${API_BASE_URL}/memory/long-term/${scope}/draft`,
      publishDraft: (scope: "tenant" | "user") =>
        `${API_BASE_URL}/memory/long-term/${scope}/draft/publish`,
      versions: (scope: "tenant" | "user") =>
        `${API_BASE_URL}/memory/long-term/${scope}/versions`,
      detail: (scope: "tenant" | "user", versionId: number) =>
        `${API_BASE_URL}/memory/long-term/${scope}/versions/${versionId}`,
      activate: (scope: "tenant" | "user", versionId: number) =>
        `${API_BASE_URL}/memory/long-term/${scope}/versions/${versionId}/activate`,
    },

    // ---------------- Memory CRUD ----------------
    entry: {
      add: `${API_BASE_URL}/memory/add`,
      search: `${API_BASE_URL}/memory/search`,
      list: `${API_BASE_URL}/memory/list`,
      delete: (memoryId: string | number) =>
        `${API_BASE_URL}/memory/delete/${memoryId}`,
      clear: `${API_BASE_URL}/memory/clear`,
    },
    dreaming: {
      parameters: `${API_BASE_URL}/memory/dreaming/parameters`,
      schedule: `${API_BASE_URL}/memory/dreaming/schedule`,
      run: `${API_BASE_URL}/memory/dreaming/run`,
      audits: `${API_BASE_URL}/memory/dreaming/audit`,
    },
  },
  agentRepository: {
    listings: (params?: AgentRepositoryListingListParams) => {
      const queryParams = new URLSearchParams();
      if (params?.ownership) queryParams.append("ownership", params.ownership);
      if (params?.status) queryParams.append("status", params.status);
      if (params?.agent_id != null) {
        queryParams.append("agent_id", String(params.agent_id));
      }
      if (params?.page != null) {
        queryParams.append("page", String(params.page));
      }
      if (params?.page_size != null) {
        queryParams.append("page_size", String(params.page_size));
      }
      if (params?.search?.trim()) {
        queryParams.append("search", params.search.trim());
      }
      if (params?.search_tag_predicates?.length) {
        queryParams.append(
          "search_tag_predicates",
          JSON.stringify(params.search_tag_predicates)
        );
      }
      if (params?.tag_predicates?.length) {
        queryParams.append(
          "tag_predicates",
          JSON.stringify(params.tag_predicates)
        );
      }
      if (params?.sort_by_published_time)
        queryParams.append("sort_by_published_time", "true");
      if (params?.sort_by_downloads)
        queryParams.append("sort_by_downloads", "true");
      if (params?.sort_by_update_time) {
        queryParams.append("sort_by_update_time", "true");
      }
      const queryString = queryParams.toString();
      return `${API_BASE_URL}/repository/agent${queryString ? `?${queryString}` : ""}`;
    },
    detail: (agentRepositoryId: number) =>
      `${API_BASE_URL}/repository/agent/${agentRepositoryId}`,
    official: `${API_BASE_URL}/repository/agent/official`,
    officialInstall: `${API_BASE_URL}/repository/agent/official/install`,
    officialManagement: `${API_BASE_URL}/repository/agent/official/management`,
    officialManagementItem: (agentRepositoryId: number) =>
      `${API_BASE_URL}/repository/agent/official/management/${agentRepositoryId}`,
    importPrecheck: (agentRepositoryId: number) =>
      `${API_BASE_URL}/repository/agent/${agentRepositoryId}/import_precheck`,
    import: (agentRepositoryId: number) =>
      `${API_BASE_URL}/repository/agent/${agentRepositoryId}/import`,
    updateStatus: (agentRepositoryId: number) =>
      `${API_BASE_URL}/repository/agent/${agentRepositoryId}/status`,
    createListing: (agentId: number, versionNo: number) =>
      `${API_BASE_URL}/repository/agent/${agentId}/versions/${versionNo}`,
    icon: (agentId: number, versionNo: number) =>
      `${API_BASE_URL}/repository/agent/${agentId}/versions/${versionNo}/icon`,
  },
  skillRepository: {
    deleteLocal: (skillId: number) =>
      `${API_BASE_URL}/repository/skill/local/${skillId}`,
    uninstallCopy: (repositoryId: number, skillId: number) =>
      `${API_BASE_URL}/repository/skill/${repositoryId}/installations/${skillId}`,

    listings: (params?: SkillRepositoryListingListParams) => {
      const queryParams = new URLSearchParams();
      if (params?.ownership) queryParams.append("ownership", params.ownership);
      if (params?.status) queryParams.append("status", params.status);
      if (params?.skill_id != null) {
        queryParams.append("skill_id", String(params.skill_id));
      }
      if (params?.category_id != null) {
        queryParams.append("category_id", String(params.category_id));
      }
      if (params?.page != null) {
        queryParams.append("page", String(params.page));
      }
      if (params?.page_size != null) {
        queryParams.append("page_size", String(params.page_size));
      }
      if (params?.search?.trim()) {
        queryParams.append("search", params.search.trim());
      }
      if (params?.tag_predicates?.length) {
        queryParams.append(
          "tag_predicates",
          JSON.stringify(params.tag_predicates)
        );
      }
      if (params?.sort_by_published_time)
        queryParams.append("sort_by_published_time", "true");
      if (params?.sort_by_update_time) {
        queryParams.append("sort_by_update_time", "true");
      }
      if (params?.include_installations)
        queryParams.append("include_installations", "true");
      const queryString = queryParams.toString();
      return `${API_BASE_URL}/repository/skill${queryString ? `?${queryString}` : ""}`;
    },
    mineSkills: (params?: MyEditableSkillListParams) => {
      const queryParams = new URLSearchParams();
      if (params?.ownership) {
        queryParams.append("ownership", params.ownership);
      }
      if (params?.page != null) {
        queryParams.append("page", String(params.page));
      }
      if (params?.page_size != null) {
        queryParams.append("page_size", String(params.page_size));
      }
      if (params?.search?.trim()) {
        queryParams.append("search", params.search.trim());
      }
      if (params?.new_skill_padding) {
        queryParams.append("new_skill_padding", "true");
      }
      if (params?.tag_predicates?.length) {
        queryParams.append(
          "tag_predicates",
          JSON.stringify(params.tag_predicates)
        );
      }
      const queryString = queryParams.toString();
      return `${API_BASE_URL}/repository/skill/mine${queryString ? `?${queryString}` : ""}`;
    },
    mineSkillCounts: `${API_BASE_URL}/repository/skill/mine/counts`,
    detail: (skillRepositoryId: number) =>
      `${API_BASE_URL}/repository/skill/${skillRepositoryId}`,
    install: (skillRepositoryId: number) =>
      `${API_BASE_URL}/repository/skill/${skillRepositoryId}/install`,
    updateStatus: (skillRepositoryId: number) =>
      `${API_BASE_URL}/repository/skill/${skillRepositoryId}/status`,
    createListing: (skillId: number) =>
      `${API_BASE_URL}/repository/skill/${skillId}`,
  },
  tenant: {
    list: `${API_BASE_URL}/tenants/tenant-list`,
    create: `${API_BASE_URL}/tenants`,
    detail: (tenantId: string) => `${API_BASE_URL}/tenants/${tenantId}`,
    update: (tenantId: string) => `${API_BASE_URL}/tenants/${tenantId}`,
    delete: (tenantId: string) => `${API_BASE_URL}/tenants/${tenantId}`,
  },
  // Quota management endpoints
  quota: {
    // Tenant-level quota
    config: (tenantId: string) => `${API_BASE_URL}/tenants/${tenantId}/quota`,
    usage: (tenantId: string) =>
      `${API_BASE_URL}/tenants/${tenantId}/quota/usage`,
    // Platform-level quota (SU/ASSET_OWNER/SPEED only)
    platformOverview: `${API_BASE_URL}/platform/quota/overview`,
    platformCapacity: `${API_BASE_URL}/platform/quota/capacity`,
    platformTenantQuota: (tenantId: string) =>
      `${API_BASE_URL}/platform/quota/tenants/${tenantId}`,
    // Personal KB capacity (ADMIN/SU)
    personalUsers: `${API_BASE_URL}/capacity/personal/users`,
    personalUserKbs: (userId: string) =>
      `${API_BASE_URL}/capacity/personal/users/${userId}/kbs`,
    personalUserQuota: (userId: string) =>
      `${API_BASE_URL}/capacity/personal/users/${userId}/quota`,
    personalDefaultQuota: `${API_BASE_URL}/capacity/personal/default-quota`,
    personalSummary: `${API_BASE_URL}/capacity/personal/summary`,
    personalSelf: `${API_BASE_URL}/capacity/personal/me`,
  },
  users: {
    batchDelete: `${API_BASE_URL}/users/batch-delete`,
    batchDeletePreview: `${API_BASE_URL}/users/batch-delete/preview`,
    importWorkbook: (tenantId: string, path: string) =>
      `${API_BASE_URL}/users/import/${path}?tenant_id=${encodeURIComponent(tenantId)}`,
    passwordReset: (userId: string, step?: "verify" | "generate") =>
      `${API_BASE_URL}/users/${encodeURIComponent(userId)}/password-reset${step ? `/${step}` : ""}`,
    assignableRoles: (userId: string) =>
      `${API_BASE_URL}/users/${encodeURIComponent(userId)}/assignable_roles`,
    list: `${API_BASE_URL}/users/list`,
    detail: (userId: string) => `${API_BASE_URL}/users/${userId}`,
    update: (userId: string) => `${API_BASE_URL}/users/${userId}`,
    delete: (userId: string) => `${API_BASE_URL}/users/${userId}`,
  },
  apiKeys: {
    list: `${API_BASE_URL}/api-keys`,
    refresh: `${API_BASE_URL}/api-keys/refresh`,
    revoke: `${API_BASE_URL}/api-keys`,
  },
  groups: {
    create: `${API_BASE_URL}/groups`,
    list: `${API_BASE_URL}/groups/list`,
    tree: `${API_BASE_URL}/groups/tree`,
    detail: (groupId: number) => `${API_BASE_URL}/groups/${groupId}`,
    update: (groupId: number) => `${API_BASE_URL}/groups/${groupId}`,
    delete: (groupId: number) => `${API_BASE_URL}/groups/${groupId}`,
    move: (groupId: number) => `${API_BASE_URL}/groups/${groupId}/parent`,
    batchDelete: `${API_BASE_URL}/groups/batch/delete`,
    deleteImpact: `${API_BASE_URL}/groups/delete-impact`,
    batchMove: `${API_BASE_URL}/groups/batch/parent`,
    batchAddMembers: `${API_BASE_URL}/groups/members/batch`,
    // Group members
    members: (groupId: number) => `${API_BASE_URL}/groups/${groupId}/members`,
    addMember: (groupId: number) => `${API_BASE_URL}/groups/${groupId}/members`,
    removeMember: (groupId: number, userId: string) =>
      `${API_BASE_URL}/groups/${groupId}/members/${userId}`,
    batchRemoveMembers: (groupId: number) =>
      `${API_BASE_URL}/groups/${groupId}/members/batch/delete`,
    default: (tenantId: string) =>
      `${API_BASE_URL}/groups/tenants/${tenantId}/default`,
  },
  grants: {
    config: (type: string) =>
      `${API_BASE_URL}/grant/config?${new URLSearchParams({ resource_type: type })}`,
    list: (type: string, id: string, tenantId?: string) =>
      `${API_BASE_URL}/grant/list?${new URLSearchParams({
        resource_type: type, resource_id: id, ...(tenantId && { tenant_id: tenantId }),
      })}`,
    byGroup: (tenantId: string, groupId: number) =>
      `${API_BASE_URL}/grant/list_by_group?${new URLSearchParams({ tenant_id: tenantId, group_id: String(groupId) })}`,
  },
  invitations: {
    list: `${API_BASE_URL}/invitations/list`,
    create: `${API_BASE_URL}/invitations`,
    update: (invitationCode: string) =>
      `${API_BASE_URL}/invitations/${invitationCode}`,
    delete: (invitationCode: string) =>
      `${API_BASE_URL}/invitations/${invitationCode}`,
    check: (invitationCode: string) =>
      `${API_BASE_URL}/invitations/${invitationCode}/check`,
  },
  role: {
    list: `${API_BASE_URL}/roles/list`,
    create: `${API_BASE_URL}/roles`,
    options: `${API_BASE_URL}/roles/options`,
    detail: (roleId: string) =>
      `${API_BASE_URL}/roles/${encodeURIComponent(roleId)}`,
    update: (roleId: string) =>
      `${API_BASE_URL}/roles/${encodeURIComponent(roleId)}`,
    users: (roleId: string) =>
      `${API_BASE_URL}/roles/${encodeURIComponent(roleId)}/users`,
  },
  permissionCatalog: `${API_BASE_URL}/permission/catalog`,
  monitoring: {
    status: `${API_BASE_URL}/monitoring/status`,
  },
  notifications: {
    list: (params?: NotificationListParams) => {
      const queryParams = new URLSearchParams();
      if (params?.only_unread) {
        queryParams.append("only_unread", "true");
      }
      if (params?.page != null) {
        queryParams.append("page", String(params.page));
      }
      if (params?.page_size != null) {
        queryParams.append("page_size", String(params.page_size));
      }
      const queryString = queryParams.toString();
      return `${API_BASE_URL}/notifications${queryString ? `?${queryString}` : ""}`;
    },
    markRead: `${API_BASE_URL}/notifications/read`,
  },
};

// Common error handling
export class ApiError extends Error {
  constructor(
    public code: string | number,
    message: string,
    public details?: Record<string, unknown> | null,
    // Raw parsed error body, kept for endpoints with structured rejection
    // payloads (e.g. group delete HAS_CHILDREN / HAS_MEMBERS).
    public payload?: Record<string, unknown> | null
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export const toApiError = (
  error: unknown,
  fallbackMessage = "Request failed"
): ApiError => {
  if (error instanceof ApiError) return error;
  if (error instanceof Error)
    return new ApiError("request_failed", error.message);
  return new ApiError("request_failed", fallbackMessage);
};

// API request interceptor
export const fetchWithErrorHandling = async (
  url: string,
  options: RequestInit = {}
) => {
  try {
    const headers = new Headers(options.headers);
    if (!headers.has("Accept-Language")) {
      headers.set("Accept-Language", i18n.language || "zh-CN");
    }
    const response = await fetch(url, { ...options, headers });

    // Handle HTTP errors
    if (!response.ok) {
      // Try to parse JSON response for business error code first
      let errorCode: string | number = response.status;
      let errorMessage = `Request failed: ${response.status}`;
      let errorDetails: Record<string, unknown> | null | undefined;
      let errorPayload: Record<string, unknown> | null | undefined;
      const errorText = await response.text();

      try {
        const errorData = JSON.parse(errorText);
        errorPayload = errorData;
        const errorDetail =
          errorData?.detail && typeof errorData.detail === "object"
            ? errorData.detail
            : errorData?.message && typeof errorData.message === "object"
              ? errorData.message
              : errorData;
        if (errorDetail?.code) {
          errorCode = errorDetail.code;
          errorMessage = errorDetail.message || errorMessage;
          errorDetails =
            errorDetail.details ??
            (typeof errorDetail.field === "string"
              ? { field: errorDetail.field }
              : undefined);
        } else if (Array.isArray(errorData?.detail)) {
          errorMessage = "Validation failed";
          errorDetails = {
            field_errors: errorData.detail.map(
              (item: { loc?: unknown[]; msg?: string }) => ({
                field: Array.isArray(item.loc)
                  ? String(item.loc.at(-1) ?? "")
                  : "",
                message: item.msg || "Invalid value",
              })
            ),
          };
        } else if (typeof errorData?.detail === "string") {
          errorMessage = errorData.detail;
        } else if (typeof errorData?.message === "string") {
          errorMessage = errorData.message;
        } else if (typeof errorDetail?.message === "string") {
          // Domain endpoints such as tag management wrap their conflicts as
          // {"message": {message, details}}; without this branch the raw JSON
          // body leaks into the toast instead of the readable text.
          errorMessage = errorDetail.message;
        } else {
          errorMessage = errorText || errorMessage;
        }
      } catch {
        // Not JSON, use text as message
        errorMessage = errorText || errorMessage;
      }

      if (errorCode === PASSWORD_CHANGE_REQUIRED) {
        redirectToRequiredPasswordChange();
        throw new ApiError(errorCode, errorMessage, errorDetails);
      }

      // Check if it's a session expiration error based on business error code
      // TOKEN_EXPIRED = "000203", TOKEN_INVALID = "000204"
      const errorCodeStr = String(errorCode);
      if (
        errorCodeStr === ErrorCode.TOKEN_EXPIRED ||
        errorCodeStr === ErrorCode.TOKEN_INVALID
      ) {
        handleSessionExpired();
        throw new ApiError(errorCode, errorMessage, errorDetails);
      }

      // Handle HTTP 401 - trigger session expired modal for all unauthorized errors
      if (response.status === 401) {
        handleSessionExpired();
        throw new ApiError(errorCode, errorMessage, errorDetails);
      }

      // Handle custom 499 error code (client closed connection)
      if (response.status === 499) {
        handleSessionExpired();
        throw new ApiError(
          ErrorCode.TOKEN_EXPIRED,
          "Connection disconnected, session may have expired"
        );
      }

      // Preserve the tenant storage quota error so upload callers can present
      // the correct recovery action instead of treating it as a per-file limit.
      if (response.status === 413) {
        try {
          const errorData = JSON.parse(errorText);
          if (errorData?.error === "TenantStorageFull") {
            throw new ApiError(
              413,
              errorData.message || "Tenant storage limit reached",
              errorData
            );
          }
        } catch (error) {
          if (error instanceof ApiError) {
            throw error;
          }
        }
        // Preserve structured FILE_TOO_LARGE responses so upload callers can
        // display the configured limit from details.limit_mb.
        throw new ApiError(
          errorCode,
          errorMessage || "File size exceeds limit.",
          errorDetails
        );
      }

      throw new ApiError(errorCode, errorMessage, errorDetails, errorPayload);
    }

    return response;
  } catch (error) {
    // Handle network errors
    if (error instanceof TypeError && error.message.includes("NetworkError")) {
      log.error("Network error:", error);
      throw new ApiError(
        STATUS_CODES.SERVER_ERROR,
        "Network connection error, please check your network connection"
      );
    }

    // Handle connection reset errors
    if (
      error instanceof TypeError &&
      error.message.includes("Failed to fetch")
    ) {
      log.error("Connection error:", error);

      // For user management related requests, it might be login expiration
      if (
        url.includes("/user/session") ||
        url.includes("/user/current_user_id")
      ) {
        handleSessionExpired();
        throw new ApiError(
          STATUS_CODES.TOKEN_EXPIRED,
          "Connection disconnected, session may have expired"
        );
      } else {
        throw new ApiError(
          STATUS_CODES.SERVER_ERROR,
          "Server connection error, please try again later"
        );
      }
    }

    // Re-throw other errors
    throw error;
  }
};

// Add global interface extensions for TypeScript
declare global {
  interface Window {
    __isHandlingSessionExpired?: boolean;
  }
}
