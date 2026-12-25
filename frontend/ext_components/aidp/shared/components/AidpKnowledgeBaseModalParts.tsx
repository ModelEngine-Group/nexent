// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import React from "react";
import { Button, Form, Input } from "antd";
import type { TFunction } from "i18next";

import {
  kbNameRule,
  kbDescriptionRule,
} from "@/ext_components/aidp/shared/utils/aidpKnowledgeValidation";

export const AIDP_MODAL_STYLES = {
  container: { overflow: "hidden", borderRadius: 16, padding: 0 },
  body: { padding: 0 },
  footer: {
    margin: 0,
    padding: "12px 20px 16px",
    borderTop: "1px solid #f0f0f0",
  },
};

interface AidpModalHeaderProps {
  title: string;
  subtitle?: string;
}

export const AidpKnowledgeBaseModalHeader: React.FC<AidpModalHeaderProps> = ({
  title,
  subtitle,
}) => (
  <div
    className="border-b border-gray-200"
    style={{ padding: "24px 24px 20px" }}
  >
    <h2 className="text-xl font-semibold tracking-tight text-gray-900">
      {title}
    </h2>
    {subtitle && <p className="mt-1 text-sm text-gray-500">{subtitle}</p>}
  </div>
);

interface AidpModalFooterProps {
  onCancel: () => void;
  onSubmit: () => void;
  loading: boolean;
  submitDisabled?: boolean;
  cancelText: string;
  submitText: string;
}

export const AidpKnowledgeBaseModalFooter: React.FC<AidpModalFooterProps> = ({
  onCancel,
  onSubmit,
  loading,
  submitDisabled = false,
  cancelText,
  submitText,
}) => (
  <div className="flex justify-end gap-3">
    <Button onClick={onCancel} disabled={loading}>
      {cancelText}
    </Button>
    <Button
      type="primary"
      loading={loading}
      disabled={submitDisabled}
      onClick={onSubmit}
    >
      {submitText}
    </Button>
  </div>
);

interface AidpKnowledgeBaseBasicFieldsProps {
  originalName?: string;
  originalDescription?: string;
  t: TFunction;
}

export const AidpKnowledgeBaseBasicFields: React.FC<
  AidpKnowledgeBaseBasicFieldsProps
> = ({ t, originalName, originalDescription }) => (
  <>
    <Form.Item
      name="name"
      label={t("aidpKnowledge.kbName")}
      required
      rules={[kbNameRule(t, originalName)]}
    >
      <Input placeholder={t("aidpKnowledge.kbNamePlaceholder")} />
    </Form.Item>
    <Form.Item
      name="description"
      required
      rules={[kbDescriptionRule(t, false, originalDescription)]}
      label={t("aidpKnowledge.kbDescription")}
    >
      <Input.TextArea
        rows={3}
        placeholder={t("aidpKnowledge.kbDescriptionPlaceholder")}
      />
    </Form.Item>
  </>
);
