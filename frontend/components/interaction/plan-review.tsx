// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useTranslation } from "react-i18next";

import type { ReviewPlan } from "@/types/planning";

export function PlanReview({ plan }: { plan: ReviewPlan }) {
  const { t } = useTranslation();
  return (
    <section className="space-y-2">
      <h3 className="font-medium">{plan.title}</h3>
      <ol className="list-decimal space-y-2 pl-5">
        {plan.steps.map((step) => (
          <li key={step.id}>
            <p className="font-medium">
              {step.title}
              {step.status && step.status !== "pending" && (
                <span className="ml-2 text-sm">
                  {t(`planningReview.status.${step.status}`)}
                </span>
              )}
            </p>
            <p className="whitespace-pre-wrap">{step.description}</p>
          </li>
        ))}
      </ol>
    </section>
  );
}
