// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  lazy,
  Suspense,
  type ComponentType,
  type ComponentProps,
  type ReactNode,
} from "react";

// ComponentProps<C> keeps each caller's named or default component props after import.
// eslint-disable-next-line @typescript-eslint/no-explicit-any -- React's generic ComponentType constraint.
export default function dynamic<C extends ComponentType<any>>(
  load: () => Promise<{ default: C }>,
  options: { ssr?: boolean; loading?: () => ReactNode } = {}
): ComponentType<ComponentProps<C>> {
  const Component = lazy(load) as ComponentType<ComponentProps<C>>;
  return function LazyComponent(props: ComponentProps<C>) {
    return (
      <Suspense fallback={options.loading?.() ?? null}>
        <Component {...props} />
      </Suspense>
    );
  };
}
