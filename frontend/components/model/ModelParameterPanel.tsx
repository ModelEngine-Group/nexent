// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import type { ReactNode } from "react";
import {
  BrainCircuit,
  Braces,
  Layers,
  RotateCcw,
  SlidersHorizontal,
  Wrench,
} from "lucide-react";
import { useTranslation } from "react-i18next";
import { Button } from "antd";

/** Shared by onboarding, batch configuration, and saved outlet editing. */
export function ModelParameterPanel({
  source,
  hasModel,
  pending,
  onReset,
  sampling,
  thinking,
  tools,
  capacity,
  requestParameters,
}: {
  source?: string;
  hasModel: boolean;
  pending: boolean;
  onReset?: () => void;
  sampling: ReactNode;
  thinking: ReactNode;
  tools?: ReactNode;
  capacity: ReactNode;
  requestParameters: ReactNode;
}) {
  const { t } = useTranslation();
  return (
    <section
      aria-label={t("modelProfile.modelParameters")}
      className="min-w-0 space-y-5 border-t p-6 lg:border-l lg:border-t-0"
    >
      <h3 className="text-sm font-semibold">
        {t("modelProfile.modelParameters")}
      </h3>
      {!hasModel ? (
        <div className="flex items-start gap-2 text-xs text-muted-foreground">
          <SlidersHorizontal className="size-4 shrink-0" aria-hidden="true" />
          <div className="space-y-1">
            <p className="font-medium text-foreground">
              {t("modelProfile.layout.emptyTitle")}
            </p>
            <p>{t("modelProfile.layout.emptyDescription")}</p>
          </div>
        </div>
      ) : (
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <span className="min-w-0 break-words text-muted-foreground">
            {t("modelProfile.layout.source")}{" "}
            <span className="font-medium text-foreground">
              {source ?? t("modelProfile.otherProfile")}
            </span>
          </span>
          {onReset && (
            <Button
              className="!h-auto !border-0 !bg-transparent !p-0 !text-xs !shadow-none"
              icon={<RotateCcw size={12} />}
              disabled={pending}
              onClick={onReset}
            >
              {t("modelProfile.layout.reset")}
            </Button>
          )}
        </div>
      )}
      {(
        [
          ["samplingGroup", SlidersHorizontal, hasModel && sampling],
          ["thinkingGroup", BrainCircuit, hasModel && thinking],
          ["toolsGroup", Wrench, hasModel && tools],
          ["capacityGroup", Layers, hasModel && capacity],
          ["extraParameters", Braces, hasModel && requestParameters],
        ] as const
      )
        .filter(([, , content]) => content != null && content !== false)
        .map(([key, Icon, content]) => (
          <section key={key} aria-label={t(`modelProfile.${key}`)}>
            <h4 className="mb-2 flex items-center gap-2 text-sm font-medium">
              <Icon size={16} className="shrink-0 text-primary" aria-hidden="true" />
              {t(`modelProfile.${key}`)}
            </h4>
            {content}
          </section>
        ))}
    </section>
  );
}
