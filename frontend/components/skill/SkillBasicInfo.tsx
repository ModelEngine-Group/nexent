// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { Form, Input } from "antd";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { TagDefinition } from "@/types/tagManagement";
import TagPicker from "@/components/tag/TagPicker";

export const skillInfoLayout = {
  layout: "horizontal",
  labelCol: { flex: "96px" },
  wrapperCol: { flex: "1 1 0" },
  labelAlign: "start",
  labelWrap: true,
  colon: false,
} as const;

export default function SkillBasicInfo({
  definitions,
  loading,
  lockName,
  children,
  compact = true,
}: {
  definitions: TagDefinition[];
  loading: boolean;
  lockName?: boolean;
  children?: ReactNode;
  compact?: boolean;
}) {
  const { t } = useTranslation("common");
  return (
    <div
      className={
        compact
          ? "mb-3 max-h-[55%] shrink-0 overflow-y-auto pb-3 [&_.ant-form-item-label]:!pb-0 [&_.ant-form-item]:!mb-3 [&_.ant-form-item-row]:!flex-nowrap"
          : undefined
      }
    >
      {compact && (
        <h3 className="mb-3 text-body-2 font-semibold">
          {t("resourceCenter.agentDetail.basicInfo")}
        </h3>
      )}
      <Form.Item
        name="name"
        label={t("skillManagement.form.name")}
        rules={[
          {
            required: true,
            whitespace: true,
            message: t("skillManagement.form.nameRequired"),
          },
        ]}
      >
        <Input disabled={lockName || undefined} />
      </Form.Item>
      <Form.Item
        name="description"
        label={t("skillManagement.form.description")}
        rules={[
          {
            required: true,
            whitespace: true,
            message: t("skillManagement.form.descriptionRequired"),
          },
          { max: 1000 },
        ]}
      >
        <Input.TextArea
          rows={3}
          maxLength={1000}
          showCount
          className="!resize-none"
        />
      </Form.Item>
      <Form.Item name="tag_value_ids" label={t("skillManagement.form.tags")}>
        <TagPicker definitions={definitions} loading={loading} />
      </Form.Item>
      {children}
    </div>
  );
}
