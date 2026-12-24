// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { Button, Tooltip } from "antd";
import { ListChecks } from "lucide-react";
import { useTranslation } from "react-i18next";

export function IncludeDescendantsButton({
  disabled,
  onSelect,
}: {
  disabled?: boolean;
  onSelect: () => void;
}) {
  const { t } = useTranslation("common");
  const label = t("resourceGrant.includeDescendants");

  return (
    <span className="inline-flex shrink-0 align-middle group-hover/grant:opacity-100 focus-within:opacity-100 [@media(hover:hover)]:opacity-0">
      <Tooltip title={label} trigger={["hover", "focus"]}>
        <Button
          type="text"
          size="small"
          aria-label={label}
          icon={<ListChecks size={16} aria-hidden />}
          disabled={disabled}
          onClick={(event) => {
            event.stopPropagation();
            onSelect();
          }}
        />
      </Tooltip>
    </span>
  );
}
