// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { ReactNode } from "react";
import ResourcePanelTitle from "@/components/resource/ResourcePanelTitle";
import SkillTypeIcon from "./SkillTypeIcon";

export const skillChatDrawerSize = "min(1360px, 100vw)";
export const skillChatColumn =
  "flex min-h-[460px] min-w-0 flex-col p-3 lg:min-h-0 lg:w-[clamp(40%,100%_-_660px,45%)]";

export const skillDrawerHeader = {
  alignItems: "flex-start",
  paddingInlineEnd: 12,
} as const;

export default function SkillPanelTitle({
  name,
  title = name,
  subtitle,
  tags,
  icon,
}: {
  name: string;
  title?: string;
  subtitle?: ReactNode;
  tags?: string[];
  icon?: string | null;
}) {
  return (
    <ResourcePanelTitle
      title={title}
      icon={<SkillTypeIcon name={name} tags={tags} icon={icon} />}
      subtitle={subtitle}
    />
  );
}
