// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import React from "react";
import { QuestionCircleOutlined } from "@ant-design/icons";
import { Button, Form, Input, Select, Tooltip } from "antd";
import {
  kbNameRule,
  kbDescriptionRule,
} from "@/ext_components/aidp/shared/utils/aidpKnowledgeValidation";
import type { TFunction } from "i18next";

import type { AidpGroupOption } from "@/ext_components/aidp/shared/hooks/useAidpGroupOptions";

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

interface AidpPermissionFieldsProps {
  t: TFunction;
  groupOptions: AidpGroupOption[];
  ingroupPermission?: string;
  showSearch?: boolean;
  groupsLoading?: boolean;
  groupsUnavailable?: boolean;
}

const hasRequiredGroupIds = (permission: string, value: unknown) =>
  permission === "PRIVATE" || (Array.isArray(value) && value.length > 0);

export const AidpKnowledgeBasePermissionFields: React.FC<
  AidpPermissionFieldsProps
> = ({
  t,
  groupOptions,
  ingroupPermission,
  showSearch = false,
  groupsLoading = false,
  groupsUnavailable = false,
}) => (
  <>
    <Form.Item
      name="ingroup_permission"
      label={
        <span className="inline-flex items-center">
          {t("aidpKnowledge.createIngroupPermission")}
          <Tooltip title={t("aidpKnowledge.createIngroupPermissionHint")}>
            <QuestionCircleOutlined
              className="ml-1 cursor-help text-gray-400"
              aria-label={t("aidpKnowledge.createIngroupPermissionHint")}
            />
          </Tooltip>
        </span>
      }
      rules={[
        {
          required: true,
          message: t("aidpKnowledge.createIngroupPermissionRequired"),
        },
      ]}
    >
      <Select
        options={[
          {
            value: "EDIT",
            label: t("aidpKnowledge.createIngroupPermissionEdit"),
          },
          {
            value: "READ_ONLY",
            label: t("aidpKnowledge.createIngroupPermissionRead"),
          },
          {
            value: "PRIVATE",
            label: t("aidpKnowledge.createIngroupPermissionPrivate"),
          },
        ]}
      />
    </Form.Item>
    <Form.Item
      name="group_ids"
      label={t("aidpKnowledge.createAccessGroups")}
      required={ingroupPermission !== "PRIVATE"}
      dependencies={["ingroup_permission"]}
      rules={[
        ({ getFieldValue }) => ({
          validator(_rule, value) {
            const permission =
              getFieldValue("ingroup_permission") || "READ_ONLY";
            return hasRequiredGroupIds(permission, value)
              ? Promise.resolve()
              : Promise.reject(
                  new Error(t("aidpKnowledge.createAccessGroupsRequired"))
                );
          },
        }),
      ]}
    >
      <Select
        mode="multiple"
        showSearch={showSearch ? { optionFilterProp: "label" } : undefined}
        placeholder={t("aidpKnowledge.createAccessGroupsPlaceholder")}
        loading={groupsLoading}
        disabled={
          ingroupPermission === "PRIVATE" || groupsLoading || groupsUnavailable
        }
        options={groupOptions}
      />
    </Form.Item>
  </>
);
