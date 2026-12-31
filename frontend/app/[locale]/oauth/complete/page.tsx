// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useEffect, useState } from "react";
import { useParams } from "next/navigation";
import { useTranslation } from "react-i18next";
import { Alert, Button, Card, Spin } from "antd";

import { useAuthenticationContext } from "@/components/providers/AuthenticationProvider";
import { useDeployment } from "@/components/providers/deploymentProvider";
import { withBasePath } from "@/lib/basePath";
import { oauthService } from "@/services/oauthService";

export default function OAuthCompletePage() {
  const params = useParams<{ locale: string }>();
  const locale = params?.locale === "en" ? "en" : "zh";
  const { t } = useTranslation("common");
  const { openRegisterModal } = useAuthenticationContext();
  const { invitationState } = useDeployment();
  const [status, setStatus] = useState<"loading" | "ready" | "expired">(
    "loading"
  );

  useEffect(() => {
    // "unknown" keeps waiting for the deployment config; only an explicit
    // "enabled" state proceeds with the pending OAuth completion.
    if (invitationState !== "enabled") return;

    let mounted = true;

    oauthService.getPendingOAuth().then((pending) => {
      if (!mounted) return;

      if (!pending) {
        setStatus("expired");
        return;
      }

      openRegisterModal({
        mode: "oauth_complete",
        email: pending.provider_email || "",
        emailReadOnly: !pending.email_required,
      });
      setStatus("ready");
    });

    return () => {
      mounted = false;
    };
  }, [openRegisterModal, invitationState]);

  // Derived during render: show the notice only when the deployment
  // explicitly disabled invitation registration; "unknown" keeps waiting.
  if (invitationState === "disabled") {
    return (
      <div className="min-h-full w-full flex items-center justify-center px-4 py-8">
        <Card className="w-full max-w-md">
          <Alert
            type="warning"
            showIcon
            title={t("auth.registrationDisabled")}
          />
          <Button
            className="mt-6 w-full"
            type="primary"
            href={withBasePath(`/${locale}`)}
          >
            {t("auth.oauthBackHome")}
          </Button>
        </Card>
      </div>
    );
  }

  if (status === "expired") {
    return (
      <div className="min-h-full w-full flex items-center justify-center px-4 py-8">
        <Card className="w-full max-w-md">
          <Alert
            type="warning"
            showIcon
            title={t("auth.oauthPendingExpired")}
          />
          <Button
            className="mt-6 w-full"
            type="primary"
            href={withBasePath(`/${locale}`)}
          >
            {t("auth.oauthBackHome")}
          </Button>
        </Card>
      </div>
    );
  }

  if (status === "ready") {
    return null;
  }

  return (
    <div className="min-h-full w-full flex flex-col items-center justify-center gap-3 px-4 py-8">
      <Spin />
    </div>
  );
}
