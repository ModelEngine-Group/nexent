// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useEffect, useState } from "react";
import { App, Empty, Form, Input, Spin, Button, Modal, Radio } from "antd";
import { useQuery } from "@tanstack/react-query";
import {
  createHostedDraft,
  hostedCapability,
} from "@/services/hostedAgentService";
import { hostedAgentError } from "@/lib/hostedAgentError";
import { ExternalLink } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useTranslation } from "react-i18next";

import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { getTenantResourceLimitMessage } from "@/const/errorMessageI18n";
import {
  AGENT_DISPLAY_NAME_MAX_LENGTH,
  createAgentNameConflictValidator,
  isValidAgentDisplayName,
} from "@/hooks/agent/useSaveGuard";
import { updateAgentInfo } from "@/services/agentConfigService";

import { useAgentCreationTemplates } from "@/hooks/agent/useAgentCreationTemplates";

export interface CreatedAgentResult {
  agentId: number;
  displayName: string;
}

interface CreateAgentModalProps {
  open: boolean;
  onCancel: () => void;
  onCreated: (agent: CreatedAgentResult) => void | Promise<void>;
}

interface CreateAgentFormValues {
  displayName: string;
  executionMode?: "native" | "hosted";
  description?: string;
}

const CREATE_AGENT_MODAL_MAX_HEIGHT = 572;

export default function CreateAgentModal({
  open,
  onCancel,
  onCreated,
}: CreateAgentModalProps) {
  const { t } = useTranslation("common");
  const { user } = useAuthorizationContext();
  const { message } = App.useApp();
  const params = useParams<{ locale?: string }>();
  const [form] = Form.useForm<CreateAgentFormValues>();
  const [selectedTemplateId, setSelectedTemplateId] = useState<string | null>(
    null
  );
  const [isSubmitting, setIsSubmitting] = useState(false);
  const capability = useQuery({
    queryKey: ["hostedAgentCapability", user?.tenantId, user?.id],
    queryFn: ({ signal }) => hostedCapability(signal),
    enabled: open && Boolean(user?.id),
    retry: false,
  });
  const canHost = capability.data?.hosted_agents_enabled === true;
  const selectedMode = Form.useWatch("executionMode", form);
  const isHosted = canHost && selectedMode === "hosted";
  const templatesQuery = useAgentCreationTemplates(open && !isHosted);
  const templates = templatesQuery.isError ? [] : (templatesQuery.data ?? []);

  useEffect(() => {
    if (open) {
      form.resetFields();
    }
  }, [form, open]);

  if (!open && selectedTemplateId !== null) setSelectedTemplateId(null);

  const selectedTemplate = templates.find(
    (template) => template.id === selectedTemplateId
  );

  const handleSubmit = async () => {
    if (isSubmitting) return;

    try {
      const values = await form.validateFields();
      setIsSubmitting(true);

      if (isHosted) {
        try {
          const draft = await createHostedDraft(
            values.displayName.trim(),
            values.description?.trim() ?? ""
          );
          await onCreated({
            agentId: draft.agent_id,
            displayName: values.displayName.trim(),
          });
          setSelectedTemplateId(null);
        } catch (error) {
          message.error(hostedAgentError(error,t));
        }
        return;
      }
      const result = await updateAgentInfo({
        display_name: values.displayName.trim(),
        description: selectedTemplate?.description ?? "",
        author: user?.email || "",
        max_steps: 15,
        is_main_agent: true,
        provide_run_summary: false,
        enabled: true,
      });

      if (!result.success || !result.data?.agent_id) {
        message.error(
          getTenantResourceLimitMessage(result.error, t) ||
            result.message ||
            t("businessLogic.config.error.saveFailed")
        );
        return;
      }

      await onCreated({
        agentId: Number(result.data.agent_id),
        displayName: values.displayName.trim(),
      });
      setSelectedTemplateId(null);
    } finally {
      setIsSubmitting(false);
    }
  };

  const resetModalState = () => {
    setSelectedTemplateId(null);
    setIsSubmitting(false);
  };

  const handleCancel = () => {
    resetModalState();
    onCancel();
  };

  const handleTemplateClick = (templateId: string) => {
    setSelectedTemplateId((currentId) =>
      currentId === templateId ? null : templateId
    );
  };

  const locale = params.locale || "zh";

  return (
    <Modal
      open={open}
      width={560}
      centered
      styles={{
        container: {
          maxHeight: CREATE_AGENT_MODAL_MAX_HEIGHT,
          display: "flex",
          flexDirection: "column",
          overflow: "hidden",
        },
        body: { minHeight: 0, overflow: "hidden" },
      }}
      title={t("chat.agentLanding.createAgent")}
      closable={{ "aria-label": t("agentConfig.createModal.close") }}
      footer={null}
      onCancel={handleCancel}
    >
      <Form
        form={form}
        layout="vertical"
        preserve={false}
        initialValues={{ executionMode: "native" }}
        onFinish={() => void handleSubmit()}
        className="!m-0"
      >
        {canHost && (
          <Form.Item
            name="executionMode"
            label={t("hostedAgent.executionMode")}
          >
            <Radio.Group
              options={[
                { value: "native", label: t("hostedAgent.native") },
                { value: "hosted", label: t("hostedAgent.title") },
              ]}
            />
          </Form.Item>
        )}
        {isHosted && (
          <Form.Item name="description" label={t("hostedAgent.description")}>
            <Input.TextArea rows={2} maxLength={1024} />
          </Form.Item>
        )}
        <div className="flex items-start gap-4">
          <Form.Item
            name="displayName"
            label={t("agent.displayName")}
            validateTrigger={["onChange", "onBlur"]}
            className="!mb-0 min-w-0 flex-1"
            rules={[
              {
                required: true,
                whitespace: true,
                message: t("agent.validation.displayNameRequired"),
              },
              {
                validator: (_, value: string) =>
                  !value || isValidAgentDisplayName(value)
                    ? Promise.resolve()
                    : Promise.reject(
                        new Error(
                          t("agent.validation.displayNameMaxLength", {
                            max: AGENT_DISPLAY_NAME_MAX_LENGTH,
                          })
                        )
                      ),
              },
              {
                ...createAgentNameConflictValidator(t, "display_name"),
                validateTrigger: "onBlur",
              },
            ]}
          >
            <Input
              autoFocus
              maxLength={AGENT_DISPLAY_NAME_MAX_LENGTH}
              placeholder={t("agentConfig.createModal.namePlaceholder")}
              className="!h-8 !rounded-[4px] !border-[#c9c9c9] !px-3 !py-[5px] !text-[14px] !leading-[22px] ![letter-spacing:0px]"
            />
          </Form.Item>
          <Button
            type="primary"
            htmlType="submit"
            aria-label={t("agentConfig.createModal.submit")}
            loading={isSubmitting}
            className="!mt-[30px] !mb-0"
          >
            {t("agentConfig.createModal.submit")}
          </Button>
        </div>
      </Form>

      {!isHosted && (
        <>
          <div className="mt-4 flex items-center gap-1 text-[14px] ![letter-spacing:0px] leading-[22px]">
            <span className="text-[#191919]">
              {t("agentConfig.createModal.template.create")}
            </span>
            <Link
              href={`/${locale}/resource-space?tab=agent`}
              className="inline-flex items-center gap-1 ![letter-spacing:0px] text-[#2673e5]"
            >
              {t("agentConfig.createModal.template.repository")}
              <ExternalLink aria-hidden="true" size={14} strokeWidth={1.75} />
            </Link>
          </div>

          <div
            data-template-list
            className="mt-4 min-h-0 max-h-[368px] flex-1 overflow-x-hidden overflow-y-auto"
          >
            {templatesQuery.isLoading ? (
              <div role="status" className="flex justify-center py-8">
                <Spin aria-label={t("common.loading")} />
              </div>
            ) : templatesQuery.isError ? (
              <div
                role="alert"
                className="flex flex-col items-center gap-3 py-6"
              >
                <span>{t("agentConfig.createModal.templates.loadFailed")}</span>
                <Button
                  aria-label={t("common.retry")}
                  disabled={templatesQuery.isFetching}
                  onClick={() => void templatesQuery.refetch()}
                >
                  {t("common.retry")}
                </Button>
              </div>
            ) : templates.length === 0 ? (
              <Empty
                image={Empty.PRESENTED_IMAGE_SIMPLE}
                description={t("agentConfig.createModal.templates.empty")}
              />
            ) : (
              <div className="grid grid-cols-2 gap-4">
                {templates.map((template) => {
                  const isSelected = selectedTemplateId === template.id;

                  return (
                    <button
                      key={template.id}
                      type="button"
                      aria-pressed={isSelected}
                      onClick={() => handleTemplateClick(template.id)}
                      className={`!m-0 flex h-[112px] w-full flex-col items-start justify-start rounded-lg border border-solid bg-white p-3 text-left ![letter-spacing:0px] transition-colors ${
                        isSelected
                          ? "!border-[#2673e5]"
                          : "!border-[#c9c9c9] hover:!border-[#2673e5]"
                      }`}
                    >
                      <div className="flex w-full items-center gap-2">
                        <span
                          aria-hidden="true"
                          data-template-icon
                          className={`mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[10px] leading-none text-white bg-[#2673e5]`}
                        >
                          ✦
                        </span>
                        <span className="min-w-0 flex-1 truncate text-[14px] font-medium leading-[22px] text-[#191919]">
                          {template.display_name || template.name}
                        </span>
                        {template.tags?.[0] ? (
                          <span
                            className="max-w-[35%] shrink-0 truncate rounded-[4px] bg-[rgba(25,25,25,0.05)] px-1 text-[12px] leading-[18px] text-[#393939]"
                            title={template.tags[0]}
                          >
                            {template.tags[0]}
                          </span>
                        ) : null}
                      </div>
                      <span
                        data-template-description
                        className="mt-2 line-clamp-2 w-full text-[12px] leading-[18px] text-[#777]"
                      >
                        {template.description}
                      </span>
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        </>
      )}
    </Modal>
  );
}
