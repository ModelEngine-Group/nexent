// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { Button } from "antd";
import { Eye, EyeOff } from "lucide-react";
import { useTranslation } from "react-i18next";

interface Props {
  visible: boolean;
  disabled?: boolean;
  onToggle: () => void;
}

export default function PasswordVisibilityButton({
  visible,
  disabled,
  onToggle,
}: Props) {
  const { t } = useTranslation("common");
  const label = t(visible ? "common.hidePassword" : "common.showPassword");
  const Icon = visible ? EyeOff : Eye;

  return (
    <Button
      type="text"
      size="small"
      htmlType="button"
      aria-label={label}
      title={label}
      disabled={disabled}
      className="!shrink-0 !text-[var(--color-icon-secondary)]"
      icon={<Icon size={16} aria-hidden />}
      onClick={onToggle}
    />
  );
}
