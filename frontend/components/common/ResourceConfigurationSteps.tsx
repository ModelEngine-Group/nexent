// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { Steps } from "antd";

export default function ResourceConfigurationSteps({
  current,
  configurationTitle,
  groupsTitle,
}: {
  current: number;
  configurationTitle: string;
  groupsTitle: string;
}) {
  return (
    <Steps
      className="relative shrink-0 !justify-between before:absolute before:inset-x-10 before:top-3 before:h-px before:bg-primary"
      classNames={{
        item: "!flex-none",
        itemRail: "!hidden",
        itemWrapper: "relative z-10 !gap-2 bg-background",
        itemTitle: "!text-sm",
      }}
      current={current}
      size="small"
      titlePlacement="vertical"
      responsive={false}
      items={[
        { title: configurationTitle },
        { title: groupsTitle },
      ]}
    />
  );
}
