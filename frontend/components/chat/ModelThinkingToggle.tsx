// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { Tooltip } from "antd";
import { useId, useState } from "react";
import { cn } from "@/lib/utils";
import { useTranslation } from "react-i18next";

export function ModelThinkingToggle({
  checked,
  disabled,
  unavailableReason,
  onChange,
}: {
  checked: boolean;
  disabled?: boolean;
  unavailableReason?: string;
  onChange: (value: boolean) => void;
}) {
  const { t } = useTranslation();
  const descriptionId = useId();
  const [showReason, setShowReason] = useState(false);
  return (
    <div className="flex items-center justify-between gap-3 py-1">
      <span className="text-sm">{t("chat.modelSelector.deepThinking")}</span>
      {unavailableReason && (
        <span id={descriptionId} className="sr-only">
          {unavailableReason}
        </span>
      )}
      <Tooltip
        title={unavailableReason}
        trigger="hover"
        open={Boolean(unavailableReason && showReason)}
        onOpenChange={setShowReason}
        styles={{ root: { pointerEvents: "none" } }}
      >
        <button
          type="button"
          role="switch"
          aria-label={t("chat.modelSelector.deepThinking")}
          aria-checked={checked}
          disabled={disabled && !unavailableReason}
          aria-disabled={unavailableReason ? true : undefined}
          aria-describedby={unavailableReason ? descriptionId : undefined}
          onClick={() => {
            if (unavailableReason) setShowReason(true);
            else if (!disabled) onChange(!checked);
          }}
          className={cn(
            "relative h-5 w-9 rounded-full transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary",
            checked ? "bg-primary" : "bg-muted-foreground/40"
          )}
        >
          <span
            className={cn(
              "absolute top-0.5 size-4 rounded-full bg-white shadow-sm transition-transform",
              checked ? "left-[18px]" : "left-0.5"
            )}
          />
        </button>
      </Tooltip>
    </div>
  );
}
