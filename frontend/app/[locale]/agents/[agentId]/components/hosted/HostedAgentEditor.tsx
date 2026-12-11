// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useEffect, useRef, useState } from "react";
import {
  Alert,
  App,
  Button,
  Card,
  Descriptions,
  Empty,
  Form,
  Input,
  Space,
  Spin,
  Tag,
  Typography,
} from "antd";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, MessageSquare } from "lucide-react";
import { useTranslation } from "react-i18next";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { hostedAgentError } from "@/lib/hostedAgentError";
import { formatDateTime } from "@/lib/date";
import { safeUUID } from "@/lib/utils";
import { useConfirmModal } from "@/hooks/useConfirmModal";
import {
  getHostedConfig,
  getHostedDeployments,
  saveHostedConfig,
  submitHostedOperation,
} from "@/services/hostedAgentService";
import type { Agent } from "@/types/agentConfig";
import type {
  HostedAction,
  HostedArtifact,
  HostedConfigInput,
  HostedOperation,
  HostedOperationInput,
} from "@/types/hostedAgent";
import HostedDraftFields from "./HostedDraftFields";
import HostedTestOutput from "./HostedTestOutput";

const running = (op: HostedOperation) =>
  op.status === "pending" || op.status === "running";

function draftPayload(config: HostedConfigInput): HostedConfigInput {
  const {
    name,
    description,
    artifact_id,
    resource_profile,
    model_id,
    workspace_policy,
    ingroup_permission,
    group_ids,
    draft_revision,
  } = config;
  return {
    name,
    description,
    artifact_id,
    resource_profile,
    model_id,
    workspace_policy,
    ingroup_permission,
    group_ids,
    draft_revision,
  };
}

interface Props {
  agent: Agent;
  onBack: () => void;
  onChat: () => void;
}

export default function HostedAgentEditor({ agent, onBack, onChat }: Props) {
  const { t } = useTranslation("common");
  const { user } = useAuthorizationContext();
  const { message } = App.useApp();
  const { confirm } = useConfirmModal();
  const queryClient = useQueryClient();
  const id = Number(agent.id);
  const editable = agent.permission !== "READ_ONLY";
  const scope = ["hostedAgent", user?.tenantId, user?.id, id];
  const configKey = [...scope, "config"];
  const deploymentsKey = [...scope, "deployments"];

  const config = useQuery({
    queryKey: configKey,
    queryFn: ({ signal }) => getHostedConfig(id, signal),
    enabled: editable,
    retry: false,
  });
  const deployments = useQuery({
    queryKey: deploymentsKey,
    queryFn: ({ signal }) => getHostedDeployments(id, signal),
    enabled: editable,
    retry: false,
    refetchInterval: (q) => {
      if (q.state.data?.operations.some(running)) return 1500;
      return q.state.data?.items.length ? 30_000 : false;
    },
  });
  const [draft, setDraft] = useState<HostedConfigInput | null>(null);
  const [uploaded, setUploaded] = useState<HostedArtifact | null>(null);
  const [uploading, setUploading] = useState(false);
  const [prompt, setPrompt] = useState("");
  const [versionName, setVersionName] = useState("");
  const [releaseNote, setReleaseNote] = useState("");
  const [selectedTest, setSelectedTest] = useState<string | null>(null);
  const [submitted, setSubmitted] = useState<HostedOperation | null>(null);
  const [actionError, setActionError] = useState("");
  const previousKey = useRef<{ body: string; key: string } | null>(null);
  const actionLock = useRef(false);
  const latest = config.data;
  const values = draft ?? latest;
  const operations = deployments.data?.operations ?? [];
  const receipt =
    submitted &&
    (operations.find((op) => op.operation_id === submitted.operation_id) ??
      submitted);
  const seenTerminal = useRef<string | null>(null);
  const activeTest =
    selectedTest ??
    operations.find((op) => op.action === "test" && running(op))?.test_run_id ??
    null;

  async function refresh() {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: configKey }),
      queryClient.invalidateQueries({ queryKey: deploymentsKey }),
      queryClient.invalidateQueries({ queryKey: ["agents"] }),
      queryClient.invalidateQueries({ queryKey: ["publishedAgentsList"] }),
    ]);
  }

  const save = useMutation({
    mutationFn: (input: HostedConfigInput) => saveHostedConfig(id, input),
    onSuccess: async (saved) => {
      queryClient.setQueryData(configKey, saved);
      setDraft(null);
      setUploaded(null);
      setActionError("");
      message.success(t("hostedAgent.saved"));
      await queryClient.invalidateQueries({ queryKey: ["agents"] });
    },
    onError: (error) => setActionError(hostedAgentError(error, t)),
  });
  const submit = useMutation({
    mutationFn: ({
      input,
      key,
    }: {
      input: HostedOperationInput;
      key: string;
    }) => submitHostedOperation(id, input, key),
    onSuccess: async (op, input) => {
      previousKey.current = null;
      setSubmitted(op);
      if (input.input.action === "test" && op.test_run_id)
        setSelectedTest(op.test_run_id);
      // Seed the receipt so polling starts even while the operation list catches up.
      queryClient.setQueryData<
        Awaited<ReturnType<typeof getHostedDeployments>>
      >(deploymentsKey, (current) => ({
        items: current?.items ?? [],
        operations: [
          op,
          ...(current?.operations ?? []).filter(
            (item) => item.operation_id !== op.operation_id
          ),
        ],
      }));
      await refresh();
    },
    onError: (error) => setActionError(hostedAgentError(error, t)),
    onSettled: () => {
      actionLock.current = false;
    },
  });

  function change(patch: Partial<HostedConfigInput>) {
    if (!latest) return;
    setDraft((current) => ({ ...draftPayload(current ?? latest), ...patch }));
  }
  function act(action: HostedAction, version?: number) {
    if (!latest || actionLock.current || draft || uploading) return;
    const input: HostedOperationInput = {
      action,
      draft_revision: latest.draft_revision,
    };
    if (action === "test") input.prompt = prompt.trim();
    if (version !== undefined) input.target_version_no = version;
    if (action === "publish") {
      if (versionName.trim()) input.version_name = versionName.trim();
      if (releaseNote.trim()) input.release_note = releaseNote.trim();
    }
    const body = JSON.stringify(input);
    if (previousKey.current?.body !== body)
      previousKey.current = { body, key: safeUUID() };
    actionLock.current = true;
    setActionError("");
    submit.mutate({ input, key: previousKey.current.key });
  }
  function versionAction(action: HostedAction, version: number) {
    if (action === "stop" || action === "rollback") {
      confirm({
        title: t(`hostedAgent.action.${action}`),
        content: t(`hostedAgent.confirm.${action}`, { version }),
        danger: action === "stop",
        onOk: () => act(action, version),
      });
    } else act(action, version);
  }

  const latestTerminal = operations.find((op) => !running(op));
  // Notifications and other tabs can change the current release independently of this form.
  const terminalId = latestTerminal?.operation_id;
  useEffect(() => {
    if (!terminalId || seenTerminal.current === terminalId) return;
    seenTerminal.current = terminalId;
    void queryClient.invalidateQueries({
      queryKey: ["hostedAgent", user?.tenantId, user?.id, id, "config"],
    });
    void queryClient.invalidateQueries({ queryKey: ["agents"] });
    void queryClient.invalidateQueries({ queryKey: ["publishedAgentsList"] });
  }, [terminalId, queryClient, id, user?.tenantId, user?.id]);

  const busy = submit.isPending || save.isPending || operations.some(running);
  const canAct = Boolean(latest?.artifact_id) && !busy && !draft && !uploading;
  const currentVersion =
    latest?.current_version_no ?? agent.current_version_no ?? 0;
  return (
    <main className="h-full overflow-auto bg-[var(--navigation-surface)]">
      <div className="mx-auto flex max-w-5xl flex-col gap-4 p-4 md:p-6">
        <header className="flex flex-wrap items-center justify-between gap-3">
          <Space>
            <Button
              type="text"
              icon={<ArrowLeft size={18} />}
              aria-label={t("common.back")}
              onClick={onBack}
            />
            <Typography.Title level={3} className="!m-0">
              {latest?.name || agent.display_name || agent.name}
            </Typography.Title>
            <Tag>{t("hostedAgent.title")}</Tag>
          </Space>
          {currentVersion > 0 && (
            <Button onClick={onChat} icon={<MessageSquare size={16} />}>
              {t("hostedAgent.chat")}
            </Button>
          )}
        </header>
        {!editable && (
          <Typography.Paragraph>{agent.description}</Typography.Paragraph>
        )}
        {editable && config.isPending && (
          <Spin aria-label={t("common.loading")} />
        )}
        {config.isError && (
          <Alert
            type="error"
            showIcon
            title={hostedAgentError(config.error, t)}
            action={
              <Button onClick={() => void config.refetch()}>
                {t("common.retry")}
              </Button>
            }
          />
        )}
        {editable && latest && values && (
          <>
            <HostedDraftFields
              config={latest}
              values={values}
              busy={busy}
              artifact={uploaded ?? latest.artifact}
              onChange={change}
              onUploading={setUploading}
              onArtifact={(artifact) => {
                setUploaded(artifact);
                change({ artifact_id: artifact.artifact_id });
              }}
            />
            <Space wrap>
              <Button
                type="primary"
                disabled={
                  !draft ||
                  uploading ||
                  busy ||
                  !values.artifact_id ||
                  !values.name.trim() ||
                  (values.ingroup_permission !== "PRIVATE" &&
                    !values.group_ids.length)
                }
                loading={save.isPending}
                onClick={() =>
                  save.mutate({
                    ...draftPayload(values),
                    name: values.name.trim(),
                  })
                }
              >
                {t("common.save")}
              </Button>
              {draft && (
                <Button
                  disabled={busy || uploading}
                  onClick={() => {
                    setDraft(null);
                    setUploaded(null);
                    setActionError("");
                    void config.refetch();
                  }}
                >
                  {t("hostedAgent.discard")}
                </Button>
              )}
            </Space>
            {draft && draft.draft_revision !== latest.draft_revision && (
              <Alert type="warning" title={t("hostedAgent.draftConflict")} />
            )}
            {actionError && (
              <Alert
                type="error"
                showIcon
                title={actionError}
                action={
                  <Button size="small" onClick={() => void refresh()}>
                    {t("hostedAgent.refresh")}
                  </Button>
                }
              />
            )}
            <Card title={t("hostedAgent.test")}>
              <Form.Item label={t("hostedAgent.testPrompt")}>
                <Input.TextArea
                  aria-label={t("hostedAgent.testPrompt")}
                  value={prompt}
                  rows={2}
                  onChange={(e) => setPrompt(e.target.value)}
                />
              </Form.Item>
              <Button
                disabled={!canAct || !prompt.trim()}
                onClick={() => act("test")}
              >
                {t("hostedAgent.action.test")}
              </Button>
              {activeTest && (
                <HostedTestOutput
                  key={activeTest}
                  agentId={id}
                  runId={activeTest}
                  active={operations.some(
                    (op) => op.test_run_id === activeTest && running(op)
                  )}
                />
              )}
            </Card>
            <Card title={t("hostedAgent.versions")}>
              <Space wrap>
                <Input
                  aria-label={t("hostedAgent.versionName")}
                  placeholder={t("hostedAgent.versionName")}
                  maxLength={100}
                  value={versionName}
                  onChange={(e) => setVersionName(e.target.value)}
                />
                <Input
                  aria-label={t("hostedAgent.releaseNote")}
                  placeholder={t("hostedAgent.releaseNote")}
                  maxLength={4096}
                  value={releaseNote}
                  onChange={(e) => setReleaseNote(e.target.value)}
                />
                <Button
                  type="primary"
                  disabled={!canAct}
                  onClick={() => act("publish")}
                >
                  {t("hostedAgent.action.publish")}
                </Button>
              </Space>
              {deployments.isError && (
                <Alert
                  type="error"
                  title={hostedAgentError(deployments.error, t)}
                  action={
                    <Button onClick={() => void deployments.refetch()}>
                      {t("common.retry")}
                    </Button>
                  }
                />
              )}
              {deployments.isPending && <Spin />}
              {!deployments.isPending &&
                deployments.data?.items.length === 0 && (
                  <Empty
                    image={Empty.PRESENTED_IMAGE_SIMPLE}
                    description={t("hostedAgent.noVersions")}
                  />
                )}
              {deployments.data?.items.map((item) => (
                <div
                  key={item.deployment_id}
                  role="group"
                  aria-label={"v" + item.version_no}
                  className="my-3 flex flex-wrap items-center justify-between gap-2 border-t pt-3"
                >
                  <Space wrap>
                    <Typography.Text strong>v{item.version_no}</Typography.Text>
                    {item.version_no === currentVersion && (
                      <Tag color="blue">{t("hostedAgent.current")}</Tag>
                    )}
                    {t(`hostedAgent.status.${item.status}`, {
                      defaultValue: item.status,
                    })}
                    <code className="break-all">{item.image_id}</code>
                  </Space>
                  <Space>
                    {item.version_no !== currentVersion && (
                      <Button
                        disabled={!canAct}
                        onClick={() =>
                          versionAction("rollback", item.version_no)
                        }
                      >
                        {t("hostedAgent.action.rollback")}
                      </Button>
                    )}
                    {item.status === "stopped" ? (
                      <Button
                        disabled={busy || !!draft || uploading}
                        onClick={() => versionAction("start", item.version_no)}
                      >
                        {t("hostedAgent.action.start")}
                      </Button>
                    ) : (
                      <Button
                        disabled={busy || !!draft || uploading}
                        onClick={() => versionAction("stop", item.version_no)}
                      >
                        {t("hostedAgent.action.stop")}
                      </Button>
                    )}
                  </Space>
                  <Descriptions
                    size="small"
                    className="w-full"
                    column={{ xs: 1, sm: 2, md: 2 }}
                    items={[
                      {
                        key: "health",
                        label: t("hostedAgent.health"),
                        children: t(
                          `hostedAgent.healthState.${item.health ?? "unknown"}`
                        ),
                      },
                      {
                        key: "checked",
                        label: t("hostedAgent.checkedAt"),
                        children: formatDateTime(item.checked_at) ?? "—",
                      },
                      {
                        key: "contract",
                        label: t("hostedAgent.verifiedContract"),
                        children: item.verified_contract_version ?? "—",
                      },
                      {
                        key: "sessions",
                        label: t("hostedAgent.sessionCount"),
                        children: item.session_count ?? "—",
                      },
                    ]}
                  />
                </div>
              ))}
            </Card>
            {(operations.length > 0 || receipt) && (
              <Card title={t("hostedAgent.operations")}>
                <div aria-live="polite" className="space-y-2">
                  {(operations.length
                    ? operations
                    : receipt
                      ? [receipt]
                      : []
                  ).map((op) => (
                    <div
                      key={op.operation_id}
                      className="flex flex-wrap items-center gap-2"
                    >
                      <Typography.Text>
                        {t(`hostedAgent.action.${op.action}`)}
                      </Typography.Text>
                      <Tag>{t(`hostedAgent.status.${op.status}`)}</Tag>
                      {op.version_no != null && (
                        <Typography.Text>v{op.version_no}</Typography.Text>
                      )}
                      {op.error && (
                        <Typography.Text type="danger">
                          {hostedAgentError(op.error, t)}
                        </Typography.Text>
                      )}
                      {op.test_run_id && (
                        <Button
                          size="small"
                          onClick={() => setSelectedTest(op.test_run_id!)}
                        >
                          {t("hostedAgent.testOutput")}
                        </Button>
                      )}
                    </div>
                  ))}
                </div>
              </Card>
            )}
          </>
        )}
      </div>
    </main>
  );
}
