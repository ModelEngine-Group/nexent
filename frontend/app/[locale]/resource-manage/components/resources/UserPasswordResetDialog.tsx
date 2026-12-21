// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useState } from "react";
import { Alert, Button, Form, Input, Modal, Steps } from "antd";
import { Check, Copy, KeyRound, LockKeyhole, Shuffle } from "lucide-react";
import { useTranslation } from "react-i18next";

import { ErrorCode } from "@/const/errorCode";
import { ApiError } from "@/services/api";
import {
  generateResetPassword,
  resetUserPassword,
  verifyPasswordReset,
} from "@/services/userService";

import dialog from "./UserManagementDialog.module.css";
import PasswordVisibilityButton from "./PasswordVisibilityButton";

interface Props {
  userId: string;
  targetEmail: string;
  onClose: () => void;
}

const translation = "tenantResources.users.";

export default function UserPasswordResetDialog({
  userId,
  targetEmail,
  onClose,
}: Props) {
  const { t } = useTranslation("common");
  const [proof, setProof] = useState("");
  const [password, setPassword] = useState("");
  const [passwordVisible, setPasswordVisible] = useState(false);
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [finished, setFinished] = useState(false);
  const [copyStatus, setCopyStatus] = useState<
    "idle" | "copying" | "copied" | "failed"
  >("idle");
  const busy = submitting || generating;
  const copied = copyStatus === "copied";

  const showError = (cause: unknown) => {
    const messages: Record<string, string> = {
      [ErrorCode.INVALID_CREDENTIALS]:
        translation + "resetPasswordInvalidCredentials",
      [ErrorCode.PASSWORD_WEAK]: "profile.passwordWeak",
      [ErrorCode.PASSWORD_SAME_AS_OLD]: "profile.passwordSameAsOld",
      "110105": translation + "resetPasswordEnterprise",
    };
    const code = cause instanceof ApiError ? String(cause.code) : "";
    setError(t(messages[code] ?? translation + "resetPasswordFailed"));
  };

  const submit = async () => {
    if (busy || !password || finished) return;
    setSubmitting(true);
    setError("");
    try {
      if (proof) {
        setPassword(await resetUserPassword(userId, proof, password));
        setPasswordVisible(false);
        setProof("");
        setFinished(true);
      } else {
        const nextProof = await verifyPasswordReset(userId, password);
        setPassword("");
        setProof(nextProof);
      }
    } catch (cause) {
      showError(cause);
    } finally {
      setSubmitting(false);
    }
  };

  const generate = async () => {
    setError("");
    setGenerating(true);
    try {
      setPassword(await generateResetPassword(userId, proof));
      setPasswordVisible(false);
    } catch (cause) {
      showError(cause);
    } finally {
      setGenerating(false);
    }
  };

  const copyPassword = async () => {
    setCopyStatus("copying");
    try {
      await navigator.clipboard.writeText(password);
      setCopyStatus("copied");
    } catch {
      setCopyStatus("failed");
    }
  };

  return (
    <Modal
      open
      title={
        <>
          <span className="sr-only">
            {t(translation + "resetPasswordTitle", { name: targetEmail })}
          </span>
          <span aria-hidden className={dialog.heading}>
            <span className={dialog.headingIcon}>
              <KeyRound size={20} />
            </span>
            <span className={dialog.headingText}>
              <span className={dialog.headingTitle}>
                {t(translation + "resetPassword")}
              </span>
              <span className={dialog.headingSubtitle}>{targetEmail}</span>
            </span>
          </span>
        </>
      }
      width={520}
      centered
      className={dialog.modal}
      classNames={dialog}
      onOk={submit}
      onCancel={onClose}
      closable={!busy}
      keyboard={!busy}
      mask={{ closable: !busy }}
      confirmLoading={submitting}
      okButtonProps={{ disabled: !password || busy }}
      cancelButtonProps={{ disabled: busy }}
      okText={t("common.confirm")}
      cancelText={t("common.cancel")}
      footer={
        finished ? (
          <Button type="primary" onClick={onClose}>
            {t("common.close")}
          </Button>
        ) : undefined
      }
    >
      <div className={`${dialog.stack} ${dialog.resetStack}`}>
        <Steps
          className={dialog.resetSteps}
          size="small"
          responsive={false}
          current={finished ? 2 : proof ? 1 : 0}
          items={[
            { title: t(translation + "resetPasswordVerifyStep") },
            { title: t(translation + "resetPasswordSetStep") },
          ]}
        />
        {!proof && !finished && (
          <p className={dialog.resetHint}>
            {t(translation + "resetPasswordVerifyHint")}
          </p>
        )}
        {finished && (
          <Alert
            type="success"
            showIcon
            title={t(translation + "resetPasswordSuccess")}
          />
        )}
        <Form layout="vertical" size="large" onFinish={submit}>
          <Form.Item
            label={t(
              proof || finished
                ? "profile.newPassword"
                : translation + "resetPasswordLoginPassword"
            )}
            htmlFor="managed-password-reset"
            required={!finished}
            style={{ marginBottom: 0 }}
          >
            {proof || finished ? (
              <div className={dialog.resetEntry}>
                <Input
                  id="managed-password-reset"
                  type={passwordVisible ? "text" : "password"}
                  value={password}
                  readOnly={finished}
                  disabled={busy}
                  autoComplete="new-password"
                  aria-describedby={
                    proof ? "managed-password-reset-impact" : undefined
                  }
                  suffix={
                    <PasswordVisibilityButton
                      visible={passwordVisible}
                      disabled={busy}
                      onToggle={() => setPasswordVisible((current) => !current)}
                    />
                  }
                  onChange={(event) => setPassword(event.target.value)}
                />
                {finished ? (
                  <Button
                    size="large"
                    color={copied ? "green" : "primary"}
                    variant="filled"
                    className={copied ? dialog.resetCopied : undefined}
                    aria-label={t(
                      copied
                        ? "common.copied"
                        : translation + "resetPasswordCopy"
                    )}
                    icon={
                      copied ? (
                        <Check size={16} aria-hidden />
                      ) : (
                        <Copy size={16} aria-hidden />
                      )
                    }
                    loading={copyStatus === "copying"}
                    disabled={!password}
                    onClick={copyPassword}
                  >
                    <span className={dialog.resetCopyText} aria-hidden>
                      <span aria-hidden={copied}>
                        {t(translation + "resetPasswordCopy")}
                      </span>
                      <span aria-hidden={!copied}>{t("common.copied")}</span>
                    </span>
                  </Button>
                ) : (
                  <Button
                    size="large"
                    icon={<Shuffle size={16} aria-hidden />}
                    loading={generating}
                    disabled={submitting}
                    onClick={generate}
                  >
                    {t(translation + "resetPasswordGenerate")}
                  </Button>
                )}
              </div>
            ) : (
              <Input.Password
                id="managed-password-reset"
                value={password}
                prefix={
                  <LockKeyhole
                    size={16}
                    aria-hidden
                    className={dialog.resetInputIcon}
                  />
                }
                autoComplete="current-password"
                disabled={busy}
                onChange={(event) => setPassword(event.target.value)}
              />
            )}
          </Form.Item>
        </Form>
        {finished && (
          <span className="sr-only" role="status">
            {copied && t("common.copied")}
          </span>
        )}
        {copyStatus === "failed" && (
          <Alert
            type="error"
            showIcon
            title={t(translation + "resetPasswordCopyFailed")}
          />
        )}
        {proof && (
          <Alert
            id="managed-password-reset-impact"
            type="info"
            className={dialog.resetNotice}
            showIcon
            title={t(translation + "resetPasswordHint")}
          />
        )}
        {error && <Alert type="error" showIcon title={error} />}
      </div>
    </Modal>
  );
}
