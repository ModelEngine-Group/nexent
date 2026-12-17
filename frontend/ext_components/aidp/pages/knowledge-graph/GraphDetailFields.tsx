// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "antd";
import { CopyButton } from "@/components/common/copyButton";

export function ExpandableText({
  text,
  highlight,
}: {
  text: string;
  highlight?: string;
}) {
  const { t } = useTranslation();
  const [expanded, setExpanded] = useState(false);
  const index = highlight ? text.indexOf(highlight) : -1;
  const start = index > 80 ? index - 80 : 0;
  const offset =
    start > 0 && /[\uDC00-\uDFFF]/.test(text[start]) ? start - 1 : start;
  const preview = Array.from(text.slice(offset, offset + 322))
    .slice(0, 160)
    .join("");
  const clipped = preview.length < text.length;
  const display =
    clipped && !expanded
      ? (offset ? "…" : "") +
        preview +
        (offset + preview.length < text.length ? "…" : "")
      : text;
  const match = highlight ? display.indexOf(highlight) : -1;
  return (
    <div className="whitespace-pre-wrap text-sm leading-6 [overflow-wrap:anywhere]">
      {match >= 0 && highlight ? (
        <>
          {display.slice(0, match)}
          <mark>{highlight}</mark>
          {display.slice(match + highlight.length)}
        </>
      ) : (
        display
      )}
      {clipped && (
        <Button
          type="link"
          size="small"
          aria-expanded={expanded}
          onClick={() => setExpanded((value) => !value)}
        >
          {t(
            expanded
              ? "aidpKnowledge.graphCollapseText"
              : "aidpKnowledge.graphExpandText"
          )}
        </Button>
      )}
    </div>
  );
}

const isPresent = (value: unknown) =>
  value != null && value !== "" && (!Array.isArray(value) || value.length > 0);

interface TechnicalInfoProps {
  kind: "edge" | "node";
  id: string;
  properties: Record<string, unknown>;
  displayed: Set<string>;
  labels: Record<string, string>;
}

export function TechnicalInfo({
  kind,
  id,
  properties,
  displayed,
  labels,
}: TechnicalInfoProps) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const valueText = (value: unknown): string => {
    if (typeof value === "boolean")
      return t(value ? "common.yes" : "common.no");
    if (Array.isArray(value)) return value.map(valueText).join(", ");
    return typeof value === "object" ? JSON.stringify(value) : String(value);
  };
  return (
    <details
      className="border-t border-gray-100 pt-3"
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary className="cursor-pointer text-sm font-medium text-gray-600">
        {t("aidpKnowledge.graphTechnicalInfo")}
      </summary>
      {open && (
        <dl className="mt-2 space-y-2 text-xs [overflow-wrap:anywhere]">
          <div>
            <dt className="flex items-center justify-between text-gray-500">
              {t(
                kind === "node"
                  ? "aidpKnowledge.graphTechnicalNodeId"
                  : "aidpKnowledge.graphEdgeId"
              )}
              <CopyButton
                size="sm"
                content={id}
                tooltipText={{
                  copy: t(
                    kind === "node"
                      ? "aidpKnowledge.graphCopyNodeId"
                      : "aidpKnowledge.graphCopyEdgeId"
                  ),
                  copied: t("copyButton.copied"),
                }}
              />
            </dt>
            <dd className="font-mono leading-5">{id}</dd>
          </div>
          {Object.entries(properties)
            .filter(([key, value]) => !displayed.has(key) && isPresent(value))
            .map(([key, value]) => (
              <div key={key}>
                <dt className="mb-1 text-gray-500">
                  {Object.hasOwn(labels, key) ? labels[key] : key}
                </dt>
                <dd>
                  <ExpandableText text={valueText(value)} />
                </dd>
              </div>
            ))}
        </dl>
      )}
    </details>
  );
}
