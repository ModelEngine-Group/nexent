// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useState } from "react";
import { useTranslation } from "react-i18next";
import { Button, Tag, message } from "antd";
import { Copy, CheckCircle, Info } from "lucide-react";
import { buildA2AUrls, buildCopyAriaLabel } from "@/lib/agentUsageGuide";
import { copyToClipboard } from "@/lib/clipboard";

interface A2ASupportedInterface {
  protocolBinding?: string;
  url?: string;
  protocolVersion?: string;
}

interface A2AServerSettingsPanelProps {
  endpointId?: string;
  supportedInterfaces?: A2ASupportedInterface[];
}

export default function A2AServerSettingsPanel({
  endpointId,
  supportedInterfaces,
}: A2AServerSettingsPanelProps) {
  const { t } = useTranslation("common");
  const [messageApi, contextHolder] = message.useMessage();

  const [copiedField, setCopiedField] = useState<string | null>(null);

  const urls = endpointId && typeof window !== "undefined"
    ? buildA2AUrls(window.location.origin, endpointId)
    : null;
  const bindings = supportedInterfaces?.map((iface) =>
    iface.protocolBinding?.toLowerCase()
  );
  const hasRest = bindings?.some(
    (binding) => binding === "http+json" || binding === "httprest"
  );
  const hasRpc = bindings?.some(
    (binding) => binding === "jsonrpc" || binding === "json-rpc"
  );

  const handleCopy = async (text: string, field: string) => {
    try {
      await copyToClipboard(text);
      setCopiedField(field);
      messageApi.success(t("common.copied"));
      setTimeout(() => setCopiedField(null), 2000);
    } catch {
      messageApi.error(t("agentUsageGuide.copyFailed"));
    }
  };

  const CopyButton = ({
    text,
    field,
    label,
  }: {
    text: string;
    field: string;
    label: string;
  }) => (
    <Button
      type="text"
      size="small"
      aria-label={buildCopyAriaLabel(t("common.copy"), label)}
      icon={
        copiedField === field ? (
          <CheckCircle size={14} aria-hidden />
        ) : (
          <Copy size={14} aria-hidden />
        )
      }
      onClick={() => handleCopy(text, field)}
    />
  );

  return (
    <>
      {contextHolder}
      <div className="space-y-4">

        <p className="text-sm text-gray-500">
          {t("a2a.server.previewDescription")}
        </p>

        {/* Endpoint Info Preview */}
        {endpointId && urls ? (
          <div className="bg-gray-50 rounded p-4 space-y-3 min-w-0">
            {/* Endpoint ID */}
            <div className="flex flex-col sm:flex-row sm:items-start gap-2">
              <div className="sm:w-[150px] sm:flex-shrink-0 flex items-center justify-between">
                <span className="text-sm text-gray-600">{t("a2a.server.endpointId")}</span>
                <CopyButton
                  text={endpointId}
                  field="endpointId"
                  label={t("a2a.server.endpointId")}
                />
              </div>
              <code className="text-xs bg-gray-100 px-2 py-1 rounded break-all">{endpointId}</code>
            </div>

            {/* Agent Card URL */}
            <div className="flex flex-col sm:flex-row sm:items-start gap-2">
              <div className="sm:w-[150px] sm:flex-shrink-0 flex items-center justify-between">
                <span className="text-sm text-gray-600">{t("a2a.server.agentCardUrl")}</span>
                <CopyButton
                  text={urls.agentCard}
                  field="agentCardUrl"
                  label={t("a2a.server.agentCardUrl")}
                />
              </div>
              <div className="flex flex-col gap-1 min-w-0 w-full">
                <code className="text-xs bg-gray-100 px-2 py-1 rounded break-all">{urls.agentCard}</code>
              </div>
            </div>

            {/* Protocol Version */}
            <div className="flex flex-col sm:flex-row sm:items-start gap-2">
              <div className="sm:w-[150px] sm:flex-shrink-0 text-sm text-gray-600">{t("a2a.server.protocolVersion")}</div>
              <Tag color="green">1.0</Tag>
            </div>

            {/* REST Endpoints */}
            {hasRest && (
              <div className="flex flex-col sm:flex-row sm:items-start gap-2">
                <div className="sm:w-[150px] sm:flex-shrink-0 text-sm text-gray-600">{t("a2a.server.restEndpoints")}</div>
                <div className="flex flex-col gap-1 text-xs min-w-0">
                  <div><Tag color="blue">POST</Tag> <code className="break-all">{urls.send}</code></div>
                  <div><Tag color="blue">POST</Tag> <code className="break-all">{urls.stream}</code></div>
                  <div><Tag color="green">GET</Tag> <code className="break-all">{urls.task}</code></div>
                </div>
              </div>
            )}

            {/* JSON-RPC Methods */}
            {hasRpc && (
              <div className="flex flex-col sm:flex-row sm:items-start gap-2">
                <div className="sm:w-[150px] sm:flex-shrink-0 text-sm text-gray-600">JSON-RPC</div>
                <div className="flex flex-col gap-1 text-xs min-w-0">
                  <div>
                    <Tag color="purple">POST</Tag>
                    <span className="text-gray-500 ml-1">{t("a2a.server.sameUrl")}:</span>
                    <code className="break-all ml-1">{urls.rpc}</code>
                  </div>
                  <div className="ml-6 text-gray-600">
                    <div>• SendMessage: method="SendMessage"</div>
                    <div>• SendStreamingMessage: method="SendStreamingMessage"</div>
                    <div>• GetTask: method="GetTask"</div>
                  </div>
                </div>
              </div>
            )}
          </div>
        ) : (
          <div className="text-sm text-gray-500 p-4 bg-gray-50 rounded">
            {t("a2a.server.noAgentCard")}
          </div>
        )}

        {/* Usage Note */}
        <div className="text-xs text-gray-500 p-3 bg-blue-50 rounded border border-blue-100">
          <div className="flex items-start gap-2">
            <Info
              size={14}
              className="mt-0.5 flex-shrink-0 text-blue-500"
              aria-hidden
            />
            <div>
              <p className="font-medium text-blue-700 mb-1">
                {t("a2a.server.usageTitle", { defaultValue: "How to use these endpoints" })}
              </p>
              <p>{t("agent.publication.a2aHelp")}</p>
            </div>
          </div>
        </div>
      </div>
    </>
  );
}
