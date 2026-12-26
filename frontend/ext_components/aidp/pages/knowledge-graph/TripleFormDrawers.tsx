// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Alert, Descriptions, Form, Input, type FormInstance } from "antd";

import type {
  AidpGraphAliasTriple,
  AidpGraphMappingRecord,
  AidpGraphTerminologyTriple,
} from "@/ext_components/aidp/shared/types/graph";
import drawerStyles from "@/ext_components/aidp/shared/styles/AidpOntologyDrawer.module.css";
import { TripleDrawer } from "./TripleDrawer";
import { isMappingConfirmed } from "./utils/mappingConfirm";

interface DrawerProps<T> {
  open: boolean;
  busy: boolean;
  disabled: boolean;
  onClose: () => void;
  onSubmit: (value: T) => void;
}

function TripleFormDrawer({
  form,
  valid,
  children,
  onSubmit,
  ...drawer
}: DrawerProps<void> & {
  form: FormInstance;
  valid: boolean;
  title: string;
  submitLabel: string;
  children: ReactNode;
}) {
  const disabled = drawer.busy || drawer.disabled || !valid;
  return (
    <Form
      form={form}
      component={false}
      layout="vertical"
      preserve={false}
      disabled={drawer.busy || drawer.disabled}
      onFinish={() => {
        if (!disabled) onSubmit();
      }}
    >
      <TripleDrawer {...drawer} disabled={disabled} onSubmit={form.submit}>
        <div className={drawerStyles.form}>{children}</div>
      </TripleDrawer>
    </Form>
  );
}

function TripleField({
  name,
  label,
  tooltip,
  placeholder,
  input,
  error,
  onPressEnter,
}: {
  name: string;
  label: string;
  tooltip: string;
  placeholder: string;
  input?: string;
  error?: string;
  onPressEnter?: () => void;
}) {
  const help = input === undefined ? undefined : error;
  return (
    <Form.Item
      name={name}
      label={label}
      tooltip={tooltip}
      required
      validateStatus={help ? "error" : undefined}
      help={help && <span>{help}</span>}
    >
      <Input
        aria-invalid={!!help}
        placeholder={placeholder}
        onPressEnter={onPressEnter}
      />
    </Form.Item>
  );
}

export function AddTerminologyDrawer({
  onSubmit,
  ...drawer
}: DrawerProps<AidpGraphTerminologyTriple>) {
  const { t } = useTranslation();
  const [form] = Form.useForm<{
    source: string;
    relation: string;
    target: string;
  }>();
  const source = Form.useWatch("source", form)?.trim();
  const relation = Form.useWatch("relation", form)?.trim();
  const target = Form.useWatch("target", form)?.trim();
  const sourceError = source
    ? undefined
    : t("aidpKnowledge.graphSourceRequired");
  const relationError = !relation
    ? t("aidpKnowledge.graphRelationRequired")
    : relation === "alias_of"
      ? t("aidpKnowledge.graphRelationAliasError")
      : undefined;
  const targetError = !target
    ? t("aidpKnowledge.graphTargetRequired")
    : target === source
      ? t("aidpKnowledge.graphSelfLoopError")
      : undefined;

  return (
    <TripleFormDrawer
      {...drawer}
      form={form}
      title={t("aidpKnowledge.graphAddTermTitle")}
      submitLabel={t("aidpKnowledge.graphAdd")}
      valid={!sourceError && !relationError && !targetError}
      onSubmit={() =>
        onSubmit({
          source: { term: source },
          relation,
          target: { term: target },
        })
      }
    >
      <TripleField
        name="source"
        label={t("aidpKnowledge.graphTripleSourceTerm")}
        tooltip={t("aidpKnowledge.graphSourceHint")}
        placeholder={t("aidpKnowledge.graphSourceExample")}
        input={source}
        error={sourceError}
      />
      <TripleField
        name="relation"
        label={t("aidpKnowledge.graphTripleRelation")}
        tooltip={t("aidpKnowledge.graphRelationHint")}
        placeholder={t("aidpKnowledge.graphRelationExample")}
        input={relation}
        error={relationError}
      />
      <TripleField
        name="target"
        label={t("aidpKnowledge.graphTripleTargetTerm")}
        tooltip={t("aidpKnowledge.graphTargetHint")}
        placeholder={t("aidpKnowledge.graphTargetExample")}
        input={target}
        error={targetError}
      />
    </TripleFormDrawer>
  );
}

export function AddMappingDrawer({
  onSubmit,
  ...drawer
}: DrawerProps<AidpGraphAliasTriple>) {
  const { t } = useTranslation();
  const [form] = Form.useForm<{ alias: string; standard: string }>();
  const alias = Form.useWatch("alias", form)?.trim();
  const standard = Form.useWatch("standard", form)?.trim();
  const aliasError = alias ? undefined : t("aidpKnowledge.graphAliasRequired");
  const standardError = !standard
    ? t("aidpKnowledge.graphStandardRequired")
    : standard === alias
      ? t("aidpKnowledge.graphAliasSameError")
      : undefined;

  return (
    <TripleFormDrawer
      {...drawer}
      form={form}
      title={t("aidpKnowledge.graphAddMappingTitle")}
      submitLabel={t("aidpKnowledge.graphAdd")}
      valid={!aliasError && !standardError}
      onSubmit={() =>
        onSubmit({ source: { term: standard }, target: { alias } })
      }
    >
      <TripleField
        name="alias"
        label={t("aidpKnowledge.graphMappingEntity")}
        tooltip={t("aidpKnowledge.graphAliasHint")}
        placeholder={t("aidpKnowledge.graphAliasExample")}
        input={alias}
        error={aliasError}
      />
      <TripleField
        name="standard"
        label={t("aidpKnowledge.graphMappingStandard")}
        tooltip={t("aidpKnowledge.graphAliasStandardHint")}
        placeholder={t("aidpKnowledge.graphSourceExample")}
        input={standard}
        error={standardError}
      />
    </TripleFormDrawer>
  );
}

export function EditMappingDrawer({
  mapping,
  onSubmit,
  ...drawer
}: DrawerProps<string> & { mapping: AidpGraphMappingRecord | null }) {
  const { t } = useTranslation();
  const [form] = Form.useForm<{ standard: string }>();
  const standard = Form.useWatch("standard", form)?.trim();
  const error = !standard
    ? t("aidpKnowledge.graphNewStandardRequired")
    : standard === mapping?.standard
      ? t("aidpKnowledge.graphUnchangedStandard")
      : standard === mapping?.entity
        ? t("aidpKnowledge.graphAliasSameError")
        : undefined;

  return (
    <TripleFormDrawer
      {...drawer}
      form={form}
      title={t("aidpKnowledge.graphEditMapping")}
      submitLabel={t("common.save")}
      valid={!error}
      onSubmit={() => onSubmit(standard)}
    >
      <div className="mb-5 flex flex-col gap-4 break-words">
        {mapping && !isMappingConfirmed(mapping) && (
          <Alert
            type="warning"
            showIcon
            title={t("aidpKnowledge.graphEditUnconfirmedHint")}
          />
        )}
        <Descriptions
          size="small"
          column={1}
          colon={false}
          styles={{ label: { width: 116 } }}
          items={[
            {
              key: "alias",
              label: t("aidpKnowledge.graphMappingEntity"),
              children: mapping?.entity,
            },
            {
              key: "standard",
              label: t("aidpKnowledge.graphCurrentStandard"),
              children: mapping?.standard,
            },
          ]}
        />
      </div>
      <TripleField
        name="standard"
        label={t("aidpKnowledge.graphNewStandardLabel")}
        tooltip={t("aidpKnowledge.graphNewStandardHint")}
        placeholder={t("aidpKnowledge.graphNewStandard")}
        input={standard}
        error={error}
        onPressEnter={form.submit}
      />
    </TripleFormDrawer>
  );
}
