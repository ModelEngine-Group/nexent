// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { lazy, Suspense, useEffect } from "react";
import { createRoot } from "react-dom/client";
import {
  createBrowserRouter,
  Navigate,
  Outlet,
  RouterProvider,
  useLocation,
  useMatches,
  useParams,
} from "react-router";
import { ThemeProvider } from "next-themes";
import { pageLoaders } from "virtual:nexent-pages";
import { BASE_PATH } from "@/lib/basePath";
import I18nProviderWrapper from "@/components/providers/I18nProviderWrapper";
import { RootProvider } from "@/components/providers/rootProvider";
import { ClientLayout } from "@/app/layout.client";
import Loading from "@/app/loading";
import NotFoundPage from "@/app/not-found";
import { NotFoundRouteContext } from "@/lib/notFoundRoute";
import "@/styles/globals.css";
import "@/styles/react-markdown.css";
import "github-markdown-css/github-markdown.css";
import "katex/dist/katex.min.css";
import "react-pdf/dist/Page/TextLayer.css";
import "react-pdf/dist/Page/AnnotationLayer.css";

function Layout() {
  const { locale: routeLocale } = useParams();
  const hasSupportedLocale = routeLocale === "en" || routeLocale === "zh";
  const locale = routeLocale === "en" ? "en" : "zh";
  const matches = useMatches();
  const isNotFound =
    !hasSupportedLocale || matches.at(-1)?.id === "localized-not-found";
  const { pathname, search, hash } = useLocation();
  useEffect(() => {
    document.documentElement.lang = locale === "en" ? "en" : "zh";
  }, [locale]);
  const page = pathname.replace(/\/$/, "").slice(locale.length + 2);
  const alias =
    page === "agent-repository"
      ? "agent-space"
      : page === "aidp-knowledges"
        ? "knowledges"
        : null;
  // Resolve historical bookmarks before authorization chooses a landing page.
  if (!isNotFound && alias)
    return <Navigate replace to={`/${locale}/${alias}${search}${hash}`} />;
  return (
    <ThemeProvider
      attribute="class"
      defaultTheme="light"
      disableTransitionOnChange
    >
      <meta
        name="description"
        content={
          locale === "en"
            ? "A powerful AI agent platform for intelligent conversations and automation"
            : "一个强大的 AI 智能体平台，支持智能对话与流程自动化"
        }
      />
      <I18nProviderWrapper locale={locale}>
        <NotFoundRouteContext.Provider value={isNotFound}>
          <RootProvider>
            <ClientLayout>
              <Suspense fallback={<Loading />}>
                {hasSupportedLocale ? <Outlet /> : <NotFoundPage />}
              </Suspense>
            </ClientLayout>
          </RootProvider>
        </NotFoundRouteContext.Provider>
      </I18nProviderWrapper>
    </ThemeProvider>
  );
}

const pages = Object.entries(pageLoaders).map(([path, load]) => {
  const Page = lazy(load);
  return path
    ? { path, element: <Page /> }
    : { index: true as const, element: <Page /> };
});
const router = createBrowserRouter(
  [
    {
      path: ":locale",
      element: <Layout />,
      children: [
        ...pages,
        { id: "localized-not-found", path: "*", element: <NotFoundPage /> },
      ],
    },
    { path: "*", element: <Layout /> },
  ],
  { basename: BASE_PATH || "/" }
);
createRoot(document.getElementById("root")!).render(
  <RouterProvider router={router} />
);
