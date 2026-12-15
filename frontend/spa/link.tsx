// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { ComponentProps } from "react";
import { Link as RouterLink } from "react-router";
import { routeHref, useParams } from "./navigation";

type Props = ComponentProps<"a"> & { href: string; prefetch?: boolean };

export default function Link({ href, prefetch, ...props }: Props) {
  const { locale = "zh" } = useParams();
  return (
    <RouterLink
      {...props}
      to={routeHref(href, locale)}
      prefetch={prefetch === false ? "none" : "intent"}
    />
  );
}
