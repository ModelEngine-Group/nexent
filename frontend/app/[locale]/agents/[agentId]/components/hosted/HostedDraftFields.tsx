// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useEffect, useRef, useState } from "react";
import {
  Alert,
  Button,
  Card,
  Descriptions,
  Form,
  Input,
  Progress,
  Select,
  Space,
} from "antd";
import { Upload } from "lucide-react";
import { useTranslation } from "react-i18next";

import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { hostedAgentError } from "@/lib/hostedAgentError";
import { useGroupList } from "@/hooks/group/useGroupList";
import { useModelList } from "@/hooks/model/useModelList";
import {
  reserveHostedImage,
  uploadHostedImage,
} from "@/services/hostedAgentService";
import type {
  HostedArtifact,
  HostedConfig,
  HostedConfigInput,
} from "@/types/hostedAgent";

interface Props {
  config: HostedConfig;
  values: HostedConfigInput;
  artifact: HostedArtifact | null;
  onChange: (patch: Partial<HostedConfigInput>) => void;
  onArtifact: (artifact: HostedArtifact) => void;
  onUploading: (busy: boolean) => void;
  busy: boolean;
}

export default function HostedDraftFields({
  config,
  values,
  artifact,
  onChange,
  onArtifact,
  onUploading,
  busy,
}: Props) {
  const { t } = useTranslation("common");
  const { user, getAccessibleGroupIds } = useAuthorizationContext();
  const models = useModelList();
  const groups = useGroupList(user?.tenantId ?? null);
  const groupIds = new Set(getAccessibleGroupIds());
  const input = useRef<HTMLInputElement>(null);
  const controller = useRef<AbortController | null>(null);
  const [progress, setProgress] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [uploadName, setUploadName] = useState("");
  const [lastFile, setLastFile] = useState<File | null>(null);
  const reservation = useRef<{
    file: File;
    id: string;
    expires: number;
  } | null>(null);
  useEffect(() => () => controller.current?.abort(), []);

  async function upload(file: File) {
    if (controller.current || busy) return;
    setError(null);
    setLastFile(null);
    if (!file.name.toLowerCase().endsWith(".tar") || file.size === 0) {
      setError(t("hostedAgent.invalidArchive"));
      return;
    }
    setLastFile(file);
    const current = new AbortController();
    controller.current = current;
    onUploading(true);
    setProgress(0);
    setUploadName(file.name);
    try {
      if (
        reservation.current?.file !== file ||
        !(reservation.current.expires > Date.now())
      ) {
        const receipt = await reserveHostedImage(
          config.agent_id,
          file,
          current.signal
        );
        reservation.current = {
          file,
          id: receipt.upload_id,
          expires: Date.parse(receipt.expires_at),
        };
      }
      const result = await uploadHostedImage(
        config.agent_id,
        file,
        current.signal,
        setProgress,
        reservation.current.id
      );
      if (!current.signal.aborted) {
        reservation.current = null;
        setLastFile(null);
        onArtifact(result);
      }
    } catch (e) {
      if (!current.signal.aborted) setError(hostedAgentError(e, t));
    } finally {
      if (controller.current === current) {
        controller.current = null;
        setProgress(null);
        onUploading(false);
      }
    }
  }

  return (
    <Card title={t("hostedAgent.draft")}>
      <Form layout="vertical" component="div" disabled={busy}>
        <Form.Item label={t("agent.displayName")} required>
          <Input
            aria-label={t("agent.displayName")}
            value={values.name}
            maxLength={100}
            onChange={(e) => onChange({ name: e.target.value })}
          />
        </Form.Item>
        <Form.Item label={t("hostedAgent.description")}>
          <Input.TextArea
            aria-label={t("hostedAgent.description")}
            value={values.description}
            rows={2}
            maxLength={4096}
            onChange={(e) => onChange({ description: e.target.value })}
          />
        </Form.Item>
        <Form.Item
          label={t("hostedAgent.image")}
          required
          extra={t("hostedAgent.archiveHint")}
        >
          <input
            ref={input}
            type="file"
            accept=".tar"
            hidden
            aria-label={t("hostedAgent.upload")}
            onChange={(e) => {
              const file = e.target.files?.[0];
              e.target.value = "";
              if (file) void upload(file);
            }}
          />
          <Space wrap>
            <Button
              icon={<Upload size={16} />}
              disabled={busy || progress !== null}
              onClick={() => input.current?.click()}
            >
              {t("hostedAgent.upload")}
            </Button>
            {progress !== null && (
              <Button
                onClick={() => controller.current?.abort()}
                disabled={false}
              >
                {t("common.cancel")}
              </Button>
            )}
          </Space>
          {progress !== null && (
            <div role="status" aria-live="polite">
              <span>
                {uploadName} ·{" "}
                {t(
                  progress === 100
                    ? "hostedAgent.validating"
                    : "hostedAgent.uploading"
                )}
              </span>
              <Progress percent={progress} />
            </div>
          )}
          {error && (
            <Alert
              type="error"
              showIcon
              title={error}
              action={
                lastFile ? (
                  <Button
                    size="small"
                    disabled={busy}
                    onClick={() => void upload(lastFile)}
                  >
                    {t("hostedAgent.retryUpload")}
                  </Button>
                ) : undefined
              }
            />
          )}
          {artifact && (
            <Descriptions
              className="mt-3"
              size="small"
              column={1}
              items={[
                {
                  key: "file",
                  label: t("hostedAgent.archive"),
                  children: artifact.filename,
                },
                {
                  key: "image",
                  label: t("hostedAgent.imageId"),
                  children: (
                    <code className="break-all">{artifact.image_id}</code>
                  ),
                },
                {
                  key: "arch",
                  label: t("hostedAgent.architecture"),
                  children: artifact.architecture,
                },
                {
                  key: "contract",
                  label: t("hostedAgent.contract"),
                  children: artifact.declared_contract_version,
                },
              ]}
            />
          )}
        </Form.Item>
        <div className="grid gap-x-4 sm:grid-cols-2">
          <Form.Item label={t("hostedAgent.resources")}>
            <Select
              aria-label={t("hostedAgent.resources")}
              value={values.resource_profile}
              onChange={(resource_profile) => onChange({ resource_profile })}
              options={["small", "medium"].map((value) => ({
                value,
                label: t(`hostedAgent.profile.${value}`),
              }))}
            />
          </Form.Item>
          <Form.Item label={t("hostedAgent.model")}>
            <Select
              allowClear
              aria-label={t("hostedAgent.model")}
              loading={models.isLoading}
              placeholder={t("hostedAgent.imageModel")}
              value={values.model_id ?? undefined}
              onChange={(id) => onChange({ model_id: id ?? null })}
              options={models.availableLlmModels.map((model) => ({
                value: model.id,
                label: model.displayName || model.name,
              }))}
            />
          </Form.Item>
          <Form.Item label={t("hostedAgent.access")}>
            <Select
              aria-label={t("hostedAgent.access")}
              value={values.ingroup_permission}
              onChange={(permission) =>
                onChange({
                  ingroup_permission: permission,
                  ...(permission === "PRIVATE" ? { group_ids: [] } : {}),
                })
              }
              options={["PRIVATE", "READ_ONLY", "EDIT"].map((value) => ({
                value,
                label: t(`hostedAgent.scope.${value}`),
              }))}
            />
          </Form.Item>
          {values.ingroup_permission !== "PRIVATE" && (
            <Form.Item label={t("agent.deployment.groupIds")} required>
              <Select
                mode="multiple"
                aria-label={t("agent.deployment.groupIds")}
                value={values.group_ids}
                loading={groups.isLoading}
                onChange={(group_ids) => onChange({ group_ids })}
                options={(groups.data?.groups ?? [])
                  .filter((group) => groupIds.has(group.group_id))
                  .map((group) => ({
                    value: group.group_id,
                    label: group.group_name,
                  }))}
              />
            </Form.Item>
          )}
        </div>
      </Form>
    </Card>
  );
}
