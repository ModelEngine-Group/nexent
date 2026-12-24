// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useLayoutEffect, useRef, useState } from "react";
import { Alert, Button, Flex, Tag, Typography } from "antd";
import { ChevronDown, ChevronRight, GitBranch, Search } from "lucide-react";
import { useTranslation } from "react-i18next";
import { useToolDisplayNames } from "@/hooks/agent/useToolDisplayNames";
import { BodyCache, formatMetric } from "@/lib/trajectory";
import type {
  ToolArgumentRejection,
  TrajectoryNode,
  StepSearchOrigin,
} from "@/types/trajectory";
import { TrajectoryBody } from "./TrajectoryBody";
import { AgentVersion } from "./AgentVersion";
import {
  CopyTraceId,
  NodeIcon,
  TrajectoryStatus,
  agentCoreLabel,
  nodeDuration,
  nodeTime,
  trajectoryNodeName,
} from "./TrajectoryPresentation";

import { TraceActions } from "./ReplySelection";
import type { Source } from "@/types/evolution";

function RejectedToolCall({ rejection }: { rejection: ToolArgumentRejection }) {
  const { t } = useTranslation();
  const reason =
    rejection.reason === "arguments_required" &&
    rejection.missing_fields?.length
      ? t("trajectory.argumentRejection.missingFields", {
          fields: rejection.missing_fields.join(", "),
        })
      : t([
          `trajectory.argumentRejection.reason.${rejection.reason}`,
          "trajectory.argumentRejection.reason.arguments_schema_mismatch",
        ]);
  return (
    <div className="space-y-1 [overflow-wrap:anywhere]">
      <p>
        {rejection.reason.startsWith("action_")
          ? reason
          : t("trajectory.argumentRejection.notExecuted", { reason })}
      </p>
      <dl>
        {rejection.tool_name && (
          <div className="flex flex-wrap gap-x-2">
            <dt>{t("trajectory.kinds.tool")}</dt>
            <dd>
              <code>{rejection.tool_name}</code>
            </dd>
          </div>
        )}
        {rejection.request_id && (
          <div className="flex flex-wrap gap-x-2">
            <dt>{t("trajectory.argumentRejection.requestId")}</dt>
            <dd>
              <code>{rejection.request_id}</code>
            </dd>
          </div>
        )}
      </dl>
    </div>
  );
}

function isPreparation(node: TrajectoryNode) {
  return node.kind === "phase" && node.name === "agent.before_first_call";
}

function runtimeTimings(node: TrajectoryNode) {
  const timings = node.attributes["nexent.runtime.timings_ms"];
  if (!isPreparation(node) || !timings || typeof timings !== "object")
    return [];
  return [
    "initialize",
    "build",
    "context",
    "request",
    "separate",
    "other",
  ].flatMap((key) => {
    const value = (timings as Record<string, unknown>)[key];
    return typeof value === "number" && Number.isFinite(value) && value >= 0
      ? [{ key, value }]
      : [];
  });
}

function FailureDescription({ node }: { node: TrajectoryNode }) {
  const { t } = useTranslation();
  const preparation = isPreparation(node);
  const agent = node.kind === "agent" || preparation;
  const runId = node.attributes["nexent.agent_run_id"];
  const hasRunId = typeof runId === "string" && /^[0-9a-f]{32}$/.test(runId);
  const noCalls =
    preparation ||
    (agent && node.model_call_count === 0 && node.tool_call_count === 0);
  let reason = node.failure_reason?.trim();
  if (
    node.kind === "tool" &&
    (!reason || reason === "Exception" || reason === "builtins.Exception")
  ) {
    reason = hasRunId
      ? t("trajectory.toolFailureMissing")
      : t("trajectory.failureReasonMissing");
  } else if (agent && reason === "First turn preparation failed") {
    reason = t("trajectory.firstTurnPreparationMissing");
  } else if (agent && reason === "Agent runtime preparation failed") {
    reason = t("trajectory.runtimePreparationMissing");
  }
  return (
    <div className="space-y-1 [overflow-wrap:anywhere]">
      <div className="whitespace-pre-wrap">
        {reason ||
          t(
            noCalls
              ? "trajectory.agentFailureNoCalls"
              : "trajectory.failureReasonMissing"
          )}
      </div>
      {hasRunId && (
        <div className="flex flex-wrap items-center gap-x-2">
          <span>{t("trajectory.runId")}</span>
          <Typography.Text code copyable>
            {runId}
          </Typography.Text>
        </div>
      )}
    </div>
  );
}

export function TrajectoryNodeDetail({
  source,
  node,
  conversationId,
  cache,
  onParent,
  onLoaded,
  onInvalidated,
  onSearch,
  imported = false,
}: {
  node: TrajectoryNode;
  source?: Source;
  conversationId: string;
  cache: BodyCache;
  onParent: (id: string) => void;
  onLoaded: () => void;
  onInvalidated?: (error: unknown) => void;
  onSearch?: (origin: StepSearchOrigin) => void;
  imported?: boolean;
}) {
  const { t } = useTranslation();
  const resolveToolName = useToolDisplayNames(!imported);
  const container = useRef<HTMLDivElement>(null);
  const [info, setInfo] = useState(true);
  useLayoutEffect(() => {
    container.current?.style.removeProperty("--trajectory-mode-scroll-padding");
    container.current?.scrollTo?.(0, 0);
  }, [node.id]);
  const timings = runtimeTimings(node);
  const metrics = [
    ...(node.kind === "agent" || node.kind === "model"
      ? [
          [t("trajectory.inputTokens"), formatMetric(node.usage?.input, 0)],
          [t("trajectory.outputTokens"), formatMetric(node.usage?.output, 0)],
          [t("trajectory.totalTokens"), formatMetric(node.usage?.total, 0)],
        ]
      : []),
    [t("trajectory.duration"), nodeDuration(node.duration_ms)],
    ...(node.kind === "model"
      ? [
          [t("trajectory.ttft"), nodeDuration(node.ttft_ms)],
          [
            t("trajectory.throughput"),
            `${formatMetric(node.throughput)} Token/s`,
          ],
        ]
      : []),
    ...(node.kind === "agent"
      ? [
          [t("trajectory.modelCalls"), formatMetric(node.model_call_count, 0)],
          node.business_tool_call_count === undefined
            ? [t("trajectory.toolCalls"), formatMetric(node.tool_call_count, 0)]
            : [
                t("trajectory.businessToolCalls"),
                formatMetric(node.business_tool_call_count, 0),
              ],
        ]
      : []),
  ];
  const known = node.usage?.known;
  const input = node.usage?.input ?? known?.input;
  const output = node.usage?.output ?? known?.output;
  const failed = node.status === "failed" || node.status === "error";
  const rejection = node.tool_argument_rejection;
  const identifiers = [
    [
      "trajectory.argumentRejection.requestId",
      node.attributes["nexent.model.request_id"],
    ],
    [
      "trajectory.toolCallId",
      node.attributes["nexent.tool.local_call_id"] ??
        node.attributes["nexent.call_id"],
    ],
    [
      "trajectory.parentToolCallId",
      node.attributes["nexent.tool.parent_call_id"],
    ],
    [
      "trajectory.providerToolCallId",
      node.attributes["nexent.tool.provider_call_id"],
    ],
  ] as const;
  const preparation = isPreparation(node);
  const cleanup =
    node.kind === "phase" && node.name === "agent.after_last_call";
  const showFailure =
    failed &&
    (node.kind === "tool" ||
      node.kind === "model" ||
      node.kind === "agent" ||
      preparation);
  return (
    <div
      className="trajectory-node-detail"
      ref={container}
      onScroll={({ currentTarget: detail }) => {
        const padding = parseFloat(
          detail.style.getPropertyValue("--trajectory-mode-scroll-padding")
        );
        if (
          padding &&
          detail.scrollTop <=
            Math.max(0, detail.scrollHeight - detail.clientHeight - padding)
        ) {
          detail.style.removeProperty("--trajectory-mode-scroll-padding");
        }
      }}
    >
      <header className="trajectory-node-heading">
        <div className="trajectory-node-title">
          <NodeIcon kind={node.kind} name={node.name} large />
          <div className="min-w-0 flex-1">
            <div className="trajectory-node-title-row">
              <h2>{trajectoryNodeName(node, t, resolveToolName)}</h2>
              {node.round_no != null && (
                <span className="trajectory-round-label">
                  {t("trajectory.round", { number: node.round_no })}
                </span>
              )}
              <Tag>
                {t(`trajectory.kinds.${node.kind}`, {
                  defaultValue: node.kind,
                })}
              </Tag>
            </div>
            <div className="trajectory-node-id">
              <span>Trace ID</span>
              <code title={node.display_trace_id}>{node.display_trace_id}</code>
              <CopyTraceId value={node.display_trace_id} />
              {node.parent_id ? (
                <button
                  className="trajectory-parent-link"
                  onClick={() => onParent(node.parent_id!)}
                >
                  <GitBranch size={12} />
                  {t("trajectory.parent")}
                </button>
              ) : (
                <span className="trajectory-root-label">
                  {t("trajectory.rootNode")}
                </span>
              )}
            </div>
          </div>
        </div>
        <div className="trajectory-node-times">
          <TrajectoryStatus status={node.status} />
          <span>
            {t("trajectory.started")} <time>{nodeTime(node.started_at)}</time>
          </span>
          <span>
            {t("trajectory.finished")} <time>{nodeTime(node.finished_at)}</time>
          </span>
        </div>
      </header>
      {onSearch && node.search_target && (
        <Button
          className="self-start"
          icon={<Search size={14} />}
          onClick={() =>
            onSearch({
              target: node.search_target!,
              startedAt: node.started_at,
            })
          }
        >
          {t("trajectory.stepSearch.open")}
        </Button>
      )}
      {node.business_status === "failed" && !failed && (
        <Alert type="error" title={t("evolution.businessFailure")} />
      )}
      {node.recovered_by && (
        <Tag color="success">
          {t("evolution.diagnosis.recovered")} {node.recovered_by}
        </Tag>
      )}
      {node.parameters_changed && <Tag>{t("evolution.parametersChanged")}</Tag>}
      {node.result_changed && <Tag>{t("evolution.resultChanged")}</Tag>}
      {[node.input, node.output].some((b) => b.availability === "truncated") ||
      node.truncated?.length ? (
        <Alert type="warning" title={t("evolution.truncatedEvidence")} />
      ) : null}
      <section className="trajectory-node-summary">
        <div className="trajectory-node-metrics" data-kind={node.kind}>
          {metrics.map(([label, value]) => (
            <div
              key={label}
              title={
                label === t("trajectory.ttft") &&
                node.ttft_ms != null &&
                node.started_at
                  ? `${t("trajectory.firstTokenAt")}: ${nodeTime(new Date(Date.parse(node.started_at) + node.ttft_ms).toISOString())}`
                  : undefined
              }
            >
              <small>{label}</small>
              <strong>{value}</strong>
            </div>
          ))}
        </div>
        {timings.length > 0 && (
          <dl className="mt-3 grid grid-cols-[repeat(auto-fit,minmax(130px,1fr))] gap-3">
            {timings.map(({ key, value }) => (
              <div key={key}>
                <dt className="text-xs text-[var(--color-text-secondary)]">
                  {t(`trajectory.runtimeTiming.${key}`)}
                </dt>
                <dd className="mt-1 text-sm font-medium tabular-nums">
                  {nodeDuration(value)}
                </dd>
              </div>
            ))}
          </dl>
        )}
        {node.usage && !node.usage.complete && (
          <p className="text-xs text-amber-700">
            {t("trajectory.partialUsage")}
            {known &&
              ` · ${t("trajectory.knownTokens")}: ${formatMetric(known.total, 0)}`}
          </p>
        )}
        {(node.kind === "agent" || node.kind === "model") &&
          input != null &&
          output != null &&
          input + output > 0 && (
            <div
              className="trajectory-token-bar"
              title={`${input} / ${output}`}
            >
              <span style={{ width: `${(input / (input + output)) * 100}%` }} />
              <span />
            </div>
          )}
      </section>
      {(rejection || showFailure) && (
        <div className="mx-[18px] mt-3">
          <Alert
            type={failed ? "error" : "warning"}
            showIcon
            title={t(
              rejection
                ? rejection.reason.startsWith("action_")
                  ? "trajectory.actionRejected"
                  : "trajectory.argumentRejection.title"
                : "trajectory.failureReason"
            )}
            description={
              rejection ? (
                <RejectedToolCall rejection={rejection} />
              ) : (
                <FailureDescription node={node} />
              )
            }
          />
        </div>
      )}
      <section className="trajectory-execution-info">
        <button
          className="trajectory-section-title"
          aria-expanded={info}
          onClick={() => setInfo((value) => !value)}
        >
          {info ? <ChevronDown size={12} /> : <ChevronRight size={12} />}{" "}
          {t("trajectory.executionInfo")}
        </button>
        {info && (
          <dl className="trajectory-info">
            <div>
              <dt>{t("trajectory.users")}</dt>
              <dd>{node.user || node.user_id || "—"}</dd>
            </div>
            {node.kind === "agent" && (
              <div>
                <dt>{t("trajectory.agentVersion")}</dt>
                <dd>
                  <AgentVersion
                    version={node.agent_version_no}
                    name={node.agent_version_name}
                  />
                </dd>
              </div>
            )}
            {node.kind === "agent" && node.agent_version_name && (
              <div>
                <dt>{t("trajectory.versionName")}</dt>
                <dd>{node.agent_version_name || "—"}</dd>
              </div>
            )}
            {node.kind === "agent" && (
              <div>
                <dt>{t("trajectory.agentCore")}</dt>
                <dd>{agentCoreLabel(node) ?? t("trajectory.unknownCore")}</dd>
              </div>
            )}
            {node.kind === "agent" &&
              node.executor_call_count !== undefined && (
                <div>
                  <dt>{t("trajectory.executorCalls")}</dt>
                  <dd>{formatMetric(node.executor_call_count, 0)}</dd>
                </div>
              )}
            {identifiers.map(([key, value]) =>
              typeof value === "string" &&
              value &&
              value !== rejection?.request_id ? (
                <div key={key}>
                  <dt>{t(key)}</dt>
                  <dd title={value}>{value}</dd>
                </div>
              ) : null
            )}
            {node.kind === "tool" &&
              node.attributes["nexent.tool.result.is_error"] === true && (
                <div>
                  <dt>{t("trajectory.toolResult")}</dt>
                  <dd>{t("trajectory.toolReturnedError")}</dd>
                </div>
              )}
            <div>
              <dt>{t("trajectory.models")}</dt>
              <dd title={node.model || undefined}>{node.model || "—"}</dd>
            </div>
            <div>
              <dt>TraceID</dt>
              <dd title={node.display_trace_id}>{node.display_trace_id}</dd>
            </div>
            <div>
              <dt>{t("trajectory.directCalls")}</dt>
              <dd>{formatMetric(node.direct_child_count, 0)}</dd>
            </div>
          </dl>
        )}
      </section>
      {preparation || cleanup ? (
        <p className="mx-[18px] mt-3 text-sm text-[var(--color-text-secondary)]">
          {t(
            cleanup
              ? "trajectory.cleanupBoundary"
              : node.status === "completed"
                ? "trajectory.preparationBoundary"
                : "trajectory.preparationStopped"
          )}
        </p>
      ) : (
        (["input", "reasoning", "output"] as const)
          .filter(
            (slot) =>
              slot !== "reasoning" ||
              node.kind === "model" ||
              node.reasoning.availability !== "not_returned"
          )
          .map((slot) => (
            <TrajectoryBody
              key={`${node.id}:${slot}`}
              reference={node[slot]}
              slot={slot}
              model={node.kind === "model"}
              conversationId={conversationId}
              nodeId={node.id}
              cache={cache}
              onLoaded={onLoaded}
              onInvalidated={onInvalidated}
            />
          ))
      )}
      {source && (
        <Flex gap={8} className="my-3">
          <TraceActions sources={[source]} />
        </Flex>
      )}
    </div>
  );
}
