// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Button, Drawer } from "antd";
import drawerStyles from "@/ext_components/aidp/shared/styles/AidpOntologyDrawer.module.css";

interface Props {
  title: string;
  open: boolean;
  busy?: boolean;
  disabled?: boolean;
  wide?: boolean;
  onClose: () => void;
  onSubmit: () => void;
  submitLabel: string;
  children: ReactNode;
}

export function TripleDrawer({
  title,
  open,
  busy,
  disabled,
  wide,
  onClose,
  onSubmit,
  submitLabel,
  children,
}: Props) {
  const { t } = useTranslation();
  return (
    <Drawer
      title={title}
      rootClassName={drawerStyles.drawer}
      open={open}
      size={wide ? "large" : 560}
      destroyOnHidden
      mask={{ closable: false }}
      closable={busy ? false : { placement: "end" }}
      keyboard={!busy}
      onClose={onClose}
      footer={
        <div className="flex h-8 items-center justify-end gap-4">
          <Button disabled={busy} onClick={onClose}>
            {t("common.cancel")}
          </Button>
          <Button
            type="primary"
            loading={busy}
            disabled={disabled || busy}
            onClick={onSubmit}
          >
            {submitLabel}
          </Button>
        </div>
      }
    >
      {children}
    </Drawer>
  );
}
