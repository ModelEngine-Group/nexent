// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { Collapse, type CollapseProps } from "antd";
import { Settings2 } from "lucide-react";
import { useTranslation } from "react-i18next";
import { ModelHttpConnectionSettings } from "./ModelHttpConnectionSettings";

/** Advanced HTTP connection settings for new and saved outlets. */
export function ModelRequestSettings({
  sslVerify,
  onSslVerifyChange,
  timeout,
  onTimeoutChange,
  pending,
  headers,
  onHeadersChange,
  onHeadersValidityChange,
  ...collapse
}: Pick<CollapseProps, "activeKey" | "onChange"> & {
  sslVerify: boolean;
  onSslVerifyChange: (verify: boolean) => void;
  timeout: number;
  onTimeoutChange: (value: number) => void;
  pending: boolean;
  headers?: Record<string, string | null>;
  onHeadersChange?: (value: Record<string, string | null>) => void;
  onHeadersValidityChange?: (valid: boolean) => void;
}) {
  const { t } = useTranslation();
  return (
    <Collapse
      {...collapse}
      ghost
      expandIconPlacement="end"
      className="border-t text-foreground [&_.ant-collapse-header]:!bg-transparent [&_.ant-collapse-header]:!px-0 [&_.ant-collapse-header]:!py-3 [&_.ant-collapse-header]:!shadow-none [&_.ant-collapse-body]:!px-0 [&_.ant-collapse-body]:!pt-0 [&_.ant-collapse-body]:!pb-0"
      items={[
        {
          key: "advanced",
          label: (
            <span className="flex items-center gap-2 text-xs text-foreground">
              <Settings2 size={14} />
              {t("modelProfile.advanced")}
              <span className="text-muted-foreground">
                {t("modelProfile.layout.advancedHint")}
              </span>
            </span>
          ),
          children: (
            <ModelHttpConnectionSettings
              sslVerify={sslVerify}
              onSslVerifyChange={onSslVerifyChange}
              timeout={timeout}
              onTimeoutChange={onTimeoutChange}
              headers={headers}
              onHeadersChange={onHeadersChange}
              onValidityChange={onHeadersValidityChange}
              pending={pending}
            />
          ),
        },
      ]}
    />
  );
}
