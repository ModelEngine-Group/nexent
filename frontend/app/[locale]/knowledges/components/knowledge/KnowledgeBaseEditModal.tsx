// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useState, useRef } from "react";
import { useTranslation } from "react-i18next";
import { Button, Modal, Form, Input, message } from "antd";
import { ResourceGrantField } from "@/components/common/resource-grant/ResourceGrantField";
import { usePermission } from "@/hooks/permission/usePermission";
import knowledgeBaseService from "@/services/knowledgeBaseService";
import knowledgeBasePollingService from "@/services/knowledgeBasePollingService";
import { checkKnowledgeBaseName } from "@/services/uploadService";
import { NAME_CHECK_STATUS } from "@/const/agentConfig";
import { KnowledgeBase } from "@/types/knowledgeBase";

interface KnowledgeBaseEditModalProps {
  open: boolean;
  knowledgeBase: KnowledgeBase | null;
  tenantId: string | null;
  onCancel: () => void;
  onSuccess: (updatedKnowledgeBase: KnowledgeBase) => void;
}

export function KnowledgeBaseEditModal({
  open,
  knowledgeBase,
  tenantId,
  onCancel,
  onSuccess,
}: KnowledgeBaseEditModalProps) {
  const { t } = useTranslation("common");
  const { can } = usePermission();
  const readOnly = knowledgeBase?.permission === "READ_ONLY" || !can("kb:update");
  const [form] = Form.useForm();

  // Name validation state
  const [nameError, setNameError] = useState<string | null>(null);

  // Store original name for comparison
  const originalNameRef = useRef<string>("");

  // Reset form and states when knowledge base changes
  React.useEffect(() => {
    if (knowledgeBase && open) {
      form.setFieldsValue({ knowledge_name: knowledgeBase.name });
      // Store original name for comparison
      originalNameRef.current = knowledgeBase.name;
      // Reset error state
      setNameError(null);
    }
  }, [knowledgeBase, open, form]);

  // Check if name is valid (only when submitting)
  const checkNameValidation = async (name: string): Promise<boolean> => {
    // Allow if name is same as original
    if (name === originalNameRef.current) {
      setNameError(null);
      return true;
    }

    try {
      const result = await checkKnowledgeBaseName(name, t);
      if (result.status === NAME_CHECK_STATUS.AVAILABLE) {
        setNameError(null);
        return true;
      } else {
        setNameError(t("tenantResources.knowledgeBase.nameExists"));
        return false;
      }
    } catch (error) {
      setNameError(t("tenantResources.knowledgeBase.nameCheckFailed"));
      return false;
    }
  };

  // Handle form submission
  const handleSubmit = async () => {
    try {
      const values = await form.validateFields();

      if (!knowledgeBase || readOnly) return;

      // Check name duplication on submit
      const isNameValid = await checkNameValidation(values.knowledge_name);
      if (!isNameValid) {
        return; // Error message is displayed via Form.Item help
      }

      await knowledgeBaseService.updateKnowledgeBase(knowledgeBase.id, {
        knowledge_name: values.knowledge_name,
      });

      message.success(t("tenantResources.knowledgeBase.updated"));

      // Construct updated knowledge base object with new values
      const updatedKnowledgeBase: KnowledgeBase = {
        ...knowledgeBase,
        name: values.knowledge_name,
      };

      // Trigger knowledge base list refresh to seamlessly update UI
      knowledgeBasePollingService.triggerKnowledgeBaseListUpdate(true);

      onSuccess(updatedKnowledgeBase);
      onCancel();
    } catch (error: any) {
      if (error.errorFields) {
        return; // Form validation error
      }
      message.error(
        error.message || t("tenantResources.knowledgeBase.updateFailed")
      );
    }
  };

  return (
    <Modal
      title={t(readOnly ? "resourceGrant.view" : "tenantResources.knowledgeBase.edit")}
      open={open}
      onOk={handleSubmit}
      onCancel={onCancel}
      okText={t("common.confirm")}
      cancelText={t("common.cancel")}
      width={500}
      destroyOnHidden
      footer={readOnly ? <Button onClick={onCancel}>{t("common.close")}</Button> : undefined}
    >
      <Form form={form} layout="vertical">
        <Form.Item
          name="knowledge_name"
          label={t("common.name")}
          validateStatus={nameError ? "error" : undefined}
          help={nameError || undefined}
          rules={[
            {
              required: true,
              message: t("tenantResources.knowledgeBase.nameRequired"),
            },
          ]}
        >
          <Input readOnly={readOnly} placeholder={t("tenantResources.knowledgeBase.enterName")} />
        </Form.Item>

        {readOnly && open && knowledgeBase && (
          <ResourceGrantField
            key={knowledgeBase.id}
            resourceType="kb"
            resourceId={knowledgeBase.id}
            tenantId={knowledgeBase.tenant_id ?? tenantId}
            help={t("resourceGrant.knowledgeHelp")}
          />
        )}
      </Form>
    </Modal>
  );
}
