// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useEffect, useState } from "react";
import { Alert, Button, Space, Typography } from "antd";
import { useTranslation } from "react-i18next";

import { hostedAgentError } from "@/lib/hostedAgentError";
import { API_ENDPOINTS } from "@/services/api";
import { stopHostedTest } from "@/services/hostedAgentService";
import type { HostedTestEvent } from "@/types/hostedAgent";

interface Props {
  agentId: number;
  runId: string;
  active: boolean;
}

export default function HostedTestOutput({ agentId, runId, active }: Props) {
  const { t } = useTranslation("common");
  const [events, setEvents] = useState<HostedTestEvent[]>([]);
  const [retry, setRetry] = useState(0);
  const [status, setStatus] = useState<"open" | "interrupted" | "settled">(
    "open"
  );
  const [stopping, setStopping] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    const source = new EventSource(
      API_ENDPOINTS.hostedAgent.testEvents(agentId, runId)
    );
    let lastSeq = -1;
    source.onopen = () => setStatus("open");
    source.onmessage = (e) => {
      let item: HostedTestEvent;
      try {
        item = JSON.parse(e.data);
      } catch {
        source.close();
        setStatus("interrupted");
        return;
      }
      if (
        !item ||
        !Number.isSafeInteger(item.seq) ||
        typeof item.content !== "string" ||
        !["text", "tool", "terminal", "error"].includes(item.type)
      ) {
        source.close();
        setStatus("interrupted");
        return;
      }
      if (item.seq <= lastSeq) return;
      lastSeq = item.seq;
      setEvents((previous) => [...previous, item]);
      if (item.type === "terminal" || item.type === "error") {
        source.close();
        setStatus("settled");
      }
    };
    source.onerror = () => setStatus("interrupted");
    return () => source.close();
  }, [agentId, runId, retry]);
  const stop = async () => {
    setStopping(true);
    setError("");
    try {
      await stopHostedTest(agentId, runId);
    } catch (e) {
      setStopping(false);
      setError(hostedAgentError(e, t));
    }
  };
  return (
    <div aria-label={t("hostedAgent.testOutput")} className="mt-3 space-y-2">
      <Space wrap>
        <Typography.Text strong>{t("hostedAgent.testOutput")}</Typography.Text>
        {active && status !== "settled" && (
          <Button size="small" disabled={stopping} onClick={() => void stop()}>
            {t(stopping ? "hostedAgent.stopping" : "hostedAgent.stopTest")}
          </Button>
        )}
      </Space>
      <div
        role="log"
        aria-live="polite"
        className="max-h-72 space-y-1 overflow-auto whitespace-pre-wrap break-words"
      >
        {events.map((event) => (
          <div key={event.seq}>
            {event.type === "tool" && (
              <Typography.Text type="secondary">
                {t("hostedAgent.tool")} ·{" "}
              </Typography.Text>
            )}
            {event.content}
          </div>
        ))}
      </div>
      {status === "interrupted" && (
        <Alert
          type="warning"
          title={t("hostedAgent.disconnected")}
          action={
            <Button
              size="small"
              onClick={() => {
                setEvents([]);
                setError("");
                setStatus("open");
                setRetry((value) => value + 1);
              }}
            >
              {t("common.retry")}
            </Button>
          }
        />
      )}
      {error && <Alert type="error" title={error} />}
    </div>
  );
}
