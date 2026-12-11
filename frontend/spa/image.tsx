// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { ImgHTMLAttributes } from "react";
import { withBasePath } from "@/lib/basePath";

export default function Image({
  src,
  alt,
  ...props
}: ImgHTMLAttributes<HTMLImageElement>) {
  return (
    <img
      {...props}
      alt={alt}
      src={
        typeof src === "string" && src.startsWith("/") && !src.startsWith("//")
          ? withBasePath(src)
          : src
      }
    />
  );
}
