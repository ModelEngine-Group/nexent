// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Form, Input, Modal, message } from "antd";
import {
  updateGroup,
  type Group,
  type UpdateGroupRequest,
} from "@/services/groupService";
import { groupNameRules, trimGroupName } from "@/hooks/group/groupNameRules";
import { getTenantResourceLimitMessage } from "@/const/errorMessageI18n";

interface GroupEditModalProps {
  group: Group | null;
  onClose: () => void;
  onUpdated: () => void;
}

/** Name/description editor; sibling duplicate-name checks run on the backend. */
export default function GroupEditModal({
  group,
  onClose,
  onUpdated,
}: GroupEditModalProps) {
  const { t } = useTranslation("common");
  const [form] = Form.useForm();
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (group) {
      form.setFieldsValue({
        name: group.group_name,
        description: group.group_description ?? "",
      });
    }
  }, [group, form]);

  const handleSubmit = async () => {
    if (!group) return;
    setSubmitting(true);
    try {
      const values = await form.validateFields();
      const payload: UpdateGroupRequest = {
        // The name is sent in the form the backend stores it.
        group_name: trimGroupName(values.name),
        group_description: values.description,
      };
      await updateGroup(group.group_id, payload);
      message.success(t("tenantResources.groups.updated"));
      onUpdated();
      onClose();
    } catch (error) {
      const errorMessage = error instanceof Error ? error.message : "";
      const limitMessage = getTenantResourceLimitMessage(error, t);
      if (/Group name '(.*)' already exists/i.test(errorMessage)) {
        message.error(t("tenantResources.groups.duplicateName"));
      } else if (limitMessage) {
        message.error(limitMessage);
      } else {
        message.error(errorMessage || t("tenantResources.groups.updateFailed"));
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal
      title={t("tenantResources.groups.editGroup")}
      open={group !== null}
      onOk={handleSubmit}
      onCancel={onClose}
      okText={t("common.confirm")}
      cancelText={t("common.cancel")}
      confirmLoading={submitting}
      destroyOnHidden
    >
      <Form layout="vertical" form={form}>
        <Form.Item
          name="name"
          label={t("tenantResources.groups.name")}
          rules={groupNameRules(t)}
        >
          <Input placeholder={t("tenantResources.groups.enterName")} />
        </Form.Item>
        <Form.Item name="description" label={t("common.description")}>
          <Input.TextArea
            placeholder={t("tenantResources.groups.enterDescription")}
            rows={3}
          />
        </Form.Item>
      </Form>
    </Modal>
  );
}
