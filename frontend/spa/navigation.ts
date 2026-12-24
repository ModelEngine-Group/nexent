// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useMemo } from "react";
import {
  matchPath,
  useLocation,
  useNavigate,
  useParams as useRouteParams,
  useSearchParams as useRouteSearch,
} from "react-router";
import { pageLoaders } from "virtual:nexent-pages";
import { withoutBasePath } from "@/lib/basePath";

export function useParams<
  T extends Record<string, string> = Record<string, string>,
>() {
  return useRouteParams() as T;
}

export function usePathname() {
  return useLocation().pathname;
}

export function useSearchParams() {
  return useRouteSearch()[0];
}

export function routeHref(href: string, locale: string) {
  if (!href.startsWith("/") || href.startsWith("//")) return href;
  const path = withoutBasePath(href);
  if (/^\/(en|zh)(?:[/?#]|$)/.test(path)) return path;
  return "/" + (locale === "en" ? "en" : "zh") + (path === "/" ? "" : path);
}

export function useRouter() {
  const navigate = useNavigate();
  const { locale = "zh" } = useParams();
  return useMemo(
    () => ({
      push(href: string) {
        void navigate(routeHref(href, locale));
      },
      replace(href: string) {
        void navigate(routeHref(href, locale), { replace: true });
      },
      back() {
        void navigate(-1);
      },
      prefetch(href: string) {
        const pathname = routeHref(href, locale).split(/[?#]/)[0];
        const route = Object.keys(pageLoaders).find((entry) =>
          matchPath("/" + locale + "/" + entry, pathname)
        );
        if (route !== undefined)
          void pageLoaders[route]().catch(() => undefined);
      },
    }),
    [navigate, locale]
  );
}
