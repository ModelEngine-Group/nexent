// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { Button } from "antd";
import { ArrowLeft, Bot, Globe, Home, MessagesSquare, Zap } from "lucide-react";
import { usePathname, useRouter } from "next/navigation";
import { useTranslation } from "react-i18next";

import { useAuthenticationContext } from "@/components/providers/AuthenticationProvider";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { useDeployment } from "@/components/providers/deploymentProvider";

const destinations = [
  { path: "/workbench", label: "sidebar.agentWorkbench", Icon: Zap },
  { path: "/newchat", label: "sidebar.startChat", Icon: MessagesSquare },
  { path: "/agents", label: "sidebar.agentConfig", Icon: Bot },
  { path: "/resource-space", label: "sidebar.resourceSpace", Icon: Globe },
] as const;

export default function NotFoundPage() {
  const { t } = useTranslation("common");
  const pathname = usePathname();
  const router = useRouter();
  const { isAuthenticated, isAuthChecking } = useAuthenticationContext();
  const { canAccessRoute, isAuthzReady, isLoading, error } =
    useAuthorizationContext();
  const { enableAgentWorkbench } = useDeployment();
  const available =
    isAuthenticated && !isAuthChecking && isAuthzReady && !isLoading && !error
      ? destinations.filter(
          ({ path }) =>
            (path !== "/workbench" || enableAgentWorkbench) && canAccessRoute(path)
        )
      : [];

  const goBack = () => {
    if (window.history.state?.idx > 0) router.back();
    else router.replace("/");
  };

  return (
    <main className="flex min-h-full items-center justify-center bg-[var(--color-bg-2)] px-4 py-10 text-center text-[var(--color-text-primary)] sm:px-8">
      <div className="w-full max-w-xl">
        <div
          aria-hidden="true"
          className="text-[clamp(4.5rem,14vw,7rem)] font-bold leading-none tracking-tight text-[var(--color-info-subtle)]"
        >
          404
        </div>
        <h1 className="mt-8 text-2xl font-semibold">
          {t("page.notFound.title")}
        </h1>
        <p className="mt-3 text-sm text-[var(--color-text-secondary)]">
          {t("page.notFound.description")}
        </p>
        <code className="mt-3 inline-block max-w-full break-all rounded border border-[var(--color-border-separator)] bg-[var(--color-bg-1)] px-2.5 py-1 text-xs text-[var(--color-text-secondary)]">
          {pathname}
        </code>

        <div className="mt-9 flex flex-wrap justify-center gap-3">
          <Button
            type="primary"
            icon={<Home size={16} />}
            onClick={() => router.push("/")}
          >
            {t("page.notFound.home")}
          </Button>
          <Button icon={<ArrowLeft size={16} />} onClick={goBack}>
            {t("page.notFound.back")}
          </Button>
        </div>

        {available.length > 0 && (
          <section
            aria-labelledby="not-found-links"
            className="mt-9 border-t border-[var(--color-border-separator)] pt-5"
          >
            <h2
              id="not-found-links"
              className="text-sm font-normal text-[var(--color-text-secondary)]"
            >
              {t("page.notFound.destinations")}
            </h2>
            <div className="mt-3 flex flex-wrap justify-center gap-2">
              {available.map(({ path, label, Icon }) => (
                <Button
                  key={path}
                  className="!h-10 !px-2.5"
                  icon={<Icon aria-hidden="true" size={16} />}
                  onClick={() => router.push(path)}
                >
                  {t(label)}
                </Button>
              ))}
            </div>
          </section>
        )}
      </div>
    </main>
  );
}
