// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Alert, App, Button, Modal, Spin, Tabs, Typography } from "antd";
import { Copy, ExternalLink } from "lucide-react";
import { useTranslation } from "react-i18next";
import A2AServerSettingsPanel from "@/components/agent/A2AServerSettingsPanel";
import {
  buildAgentShareUrl,
  buildNorthboundDocsUrl,
  buildNorthboundCurl,
  buildNorthboundRunUrl,
  buildUserApiKeyPath,
  getAgentUsageGuideAccess,
  getA2AGuideState,
} from "@/lib/agentUsageGuide";
import { a2aClientService } from "@/services/a2aService";
import { withBasePath } from "@/lib/basePath";
import { fetchPublishedAgentList } from "@/services/agentConfigService";
import { configService } from "@/services/configService";
import type { Agent } from "@/types/agentConfig";
import type { MyEditableAgentItem } from "@/types/agentRepository";

interface AgentUsageGuideModalProps {
  agent: MyEditableAgentItem | null;
  locale: string;
  open: boolean;
  canAccessApiKeys?: boolean;
  onClose: () => void;
}

export function AgentUsageGuideModal({
  agent,
  locale,
  open,
  canAccessApiKeys = true,
  onClose,
}: AgentUsageGuideModalProps) {
  const { t } = useTranslation("common");
  const { message } = App.useApp();
  const [activeTab, setActiveTab] = useState("share");
  const agentId = agent?.agent_id;
  const agentName = agent?.name?.trim() || "agent";
  const { canOpen } = getAgentUsageGuideAccess({
    currentVersionNo: agent?.current_version_no,
  });

  useEffect(() => {
    if (open) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- Preserve the existing modal reset when its external open state changes.
      setActiveTab("share");
    }
  }, [agentId, open]);

  const frontendConfigQuery = useQuery({
    queryKey: ["frontend-config"],
    queryFn: () => configService.fetchRuntimeFrontendConfig(),
    enabled: open && activeTab === "northbound",
  });
  const a2aQuery = useQuery({
    queryKey: ["a2aServerSettings", agentId],
    queryFn: () => a2aClientService.getServerSettings(agentId!),
    enabled: open && activeTab === "a2a" && agentId != null,
  });
  const publishedAgentsQuery = useQuery({
    queryKey: ["publishedAgentsList"],
    queryFn: fetchPublishedAgentList,
    enabled: open && activeTab === "northbound" && agentId != null,
  });
  const publishedAgent = publishedAgentsQuery.data?.data?.find(
    (candidate: Agent) => candidate.id === String(agentId)
  );

  const shareUrl = useMemo(() => {
    if (!open || !canOpen || agentId == null || typeof window === "undefined") {
      return "";
    }
    return buildAgentShareUrl(window.location.origin, locale, agentId);
  }, [agentId, canOpen, locale, open]);
  const northboundUrl = buildNorthboundRunUrl(
    frontendConfigQuery.data?.northboundBaseUrl
  );
  const northboundCurl = buildNorthboundCurl(
    publishedAgent?.name?.trim() || agentName,
    northboundUrl
  );
  const a2aGuideState = getA2AGuideState({
    isLoading: a2aQuery.isLoading,
    isError: a2aQuery.isError,
    isEnabled: Boolean(
      a2aQuery.data?.success && a2aQuery.data.data?.is_enabled
    ),
  });
  const copy = async (value: string) => {
    try {
      await navigator.clipboard.writeText(value);
      message.success(t("common.copied"));
    } catch {
      message.error(t("agentUsageGuide.copyFailed"));
    }
  };

  return (
    <Modal
      title={t("agentUsageGuide.title", { name: agent?.name })}
      open={open}
      onCancel={onClose}
      footer={null}
      destroyOnHidden
      mask={{ closable: true }}
      width={760}
    >
      <div
        data-testid="agent-usage-guide-content"
        data-stable-height="true"
        className="min-h-[420px] max-h-[420px] overflow-y-auto pr-1"
      >
        <Tabs
          activeKey={activeTab}
          onChange={setActiveTab}
          items={[
            {
              key: "share",
              label: t("agentUsageGuide.tabs.share"),
              children:
                canOpen && shareUrl ? (
                  <div className="space-y-4">
                    <Alert
                      type="info"
                      showIcon
                      message={t("agentUsageGuide.share.notice")}
                    />
                    <div className="pt-2">
                      <Typography.Paragraph
                        copyable={{ text: shareUrl }}
                        className="mb-0 break-all rounded bg-slate-50 p-3"
                      >
                        {shareUrl}
                      </Typography.Paragraph>
                      <div className="mt-3 flex flex-wrap gap-2">
                        <Button
                          icon={<Copy className="size-4" aria-hidden />}
                          onClick={() => copy(shareUrl)}
                        >
                          {t("common.copy")}
                        </Button>
                        <Button
                          icon={<ExternalLink className="size-4" aria-hidden />}
                          onClick={() => {
                            window.location.assign(shareUrl);
                          }}
                        >
                          {t("agentUsageGuide.share.open")}
                        </Button>
                      </div>
                    </div>
                  </div>
                ) : (
                  <Alert
                    type="info"
                    showIcon
                    message={t("agentUsageGuide.share.unavailable")}
                  />
                ),
            },
            {
              key: "northbound",
              label: t("agentUsageGuide.tabs.northbound"),
              children: (
                <div className="space-y-4">
                  <ol className="list-decimal space-y-1 pl-5 text-sm">
                    <li>
                      {canAccessApiKeys ? (
                        <a
                          className="text-primary hover:underline"
                          href={withBasePath(buildUserApiKeyPath(locale))}
                          target="_blank"
                          rel="noopener noreferrer"
                        >
                          {t("agentUsageGuide.northbound.stepKey")}
                        </a>
                      ) : (
                        t("agentUsageGuide.northbound.stepKey")
                      )}
                    </li>
                    <li>{t("agentUsageGuide.northbound.stepCall")}</li>
                    <li>{t("agentUsageGuide.northbound.stepResult")}</li>
                  </ol>
                  {frontendConfigQuery.isLoading ? (
                    <Spin />
                  ) : frontendConfigQuery.isError ? (
                    <Button onClick={() => frontendConfigQuery.refetch()}>
                      {t("common.retry")}
                    </Button>
                  ) : (
                    <div
                      data-testid="northbound-curl-example"
                      className="relative rounded bg-slate-950 p-3 text-slate-100"
                    >
                      <Button
                        size="small"
                        className="absolute right-2 top-2"
                        style={{
                          position: "absolute",
                          right: 8,
                          top: 8,
                          color: "#f8fafc",
                          backgroundColor: "#1e293b",
                          borderColor: "#475569",
                        }}
                        icon={<Copy className="size-4" aria-hidden />}
                        onClick={() => copy(northboundCurl)}
                      >
                        {t("common.copy")}
                      </Button>
                      <pre className="m-0 overflow-x-auto whitespace-pre-wrap pr-16 font-mono text-xs leading-5 text-slate-100">
                        <code>{northboundCurl}</code>
                      </pre>
                    </div>
                  )}
                  <Alert
                    type="info"
                    showIcon
                    message={t("agentUsageGuide.northbound.keyNotice")}
                  />
                  <div className="pt-2">
                    <a
                      href={buildNorthboundDocsUrl(locale)}
                      target="_blank"
                      rel="noopener noreferrer"
                    >
                      {t("agentUsageGuide.northbound.docs")}{" "}
                      <ExternalLink className="inline size-3" aria-hidden />
                    </a>
                  </div>
                </div>
              ),
            },
            {
              key: "a2a",
              label: t("agentUsageGuide.tabs.a2a"),
              children:
                a2aGuideState === "loading" ? (
                  <Spin />
                ) : a2aGuideState === "error" ? (
                  <Button onClick={() => a2aQuery.refetch()}>
                    {t("common.retry")}
                  </Button>
                ) : a2aGuideState === "enabled" ? (
                  <A2AServerSettingsPanel
                    endpointId={a2aQuery.data!.data!.endpoint_id}
                    supportedInterfaces={
                      a2aQuery.data!.data!.supported_interfaces
                    }
                  />
                ) : (
                  <Alert
                    type="info"
                    showIcon
                    message={t("agentUsageGuide.a2a.notEnabled")}
                  />
                ),
            },
          ]}
        />
      </div>
    </Modal>
  );
}
