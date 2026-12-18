// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useTranslation } from "react-i18next";
import { Alert, Descriptions, Form, Input } from "antd";

import type {
  AidpGraphAliasTriple,
  AidpGraphMappingRecord,
  AidpGraphTerminologyTriple,
} from "@/ext_components/aidp/shared/types/graph";
import drawerStyles from "@/ext_components/aidp/shared/styles/AidpOntologyDrawer.module.css";
import { TripleDrawer } from "./TripleDrawer";

interface DrawerProps<T> {
  open: boolean;
  busy: boolean;
  disabled: boolean;
  onClose: () => void;
  onSubmit: (value: T) => void;
}

interface TerminologyFields {
  source: string;
  relation: string;
  target: string;
  groupId?: string;
}

export function AddTerminologyDrawer({
  onSubmit,
  ...drawer
}: DrawerProps<AidpGraphTerminologyTriple>) {
  const { t } = useTranslation();
  const [form] = Form.useForm<TerminologyFields>();
  return (
    <TripleDrawer
      {...drawer}
      title={t("aidpKnowledge.graphAddTermTitle")}
      submitLabel={t("aidpKnowledge.graphAdd")}
      onSubmit={form.submit}
    >
      <Form
        className={drawerStyles.form}
        form={form}
        layout="vertical"
        clearOnDestroy
        disabled={drawer.busy || drawer.disabled}
        onFinish={({ source, relation, target, groupId }) =>
          onSubmit({
            source: { term: source.trim() },
            relation: relation.trim(),
            target: { term: target.trim() },
            ...(groupId?.trim() ? { group_id: groupId.trim() } : {}),
          })
        }
      >
        <div className="mb-5">
          <Alert
            type="info"
            showIcon
            title={t("aidpKnowledge.graphTerminologyScopeNote")}
          />
        </div>
        <Form.Item
          name="source"
          label={t("aidpKnowledge.graphTripleSourceTerm")}
          rules={[
            {
              required: true,
              whitespace: true,
              message: t("aidpKnowledge.graphSourceRequired"),
            },
          ]}
        >
          <Input
            maxLength={200}
            placeholder={t("aidpKnowledge.graphSourceExample")}
          />
        </Form.Item>
        <Form.Item
          name="relation"
          label={t("aidpKnowledge.graphTripleRelation")}
          rules={[
            {
              required: true,
              whitespace: true,
              message: t("aidpKnowledge.graphRelationRequired"),
            },
            {
              validator: async (_, value?: string) => {
                if (value?.trim() === "alias_of") {
                  throw new Error(t("aidpKnowledge.graphRelationAliasError"));
                }
              },
            },
          ]}
        >
          <Input
            maxLength={200}
            placeholder={t("aidpKnowledge.graphRelationExample")}
          />
        </Form.Item>
        <Form.Item
          name="target"
          label={t("aidpKnowledge.graphTripleTargetTerm")}
          dependencies={["source"]}
          rules={[
            {
              required: true,
              whitespace: true,
              message: t("aidpKnowledge.graphTargetRequired"),
            },
            ({ getFieldValue }) => ({
              validator: async (_, value?: string) => {
                if (
                  value?.trim() &&
                  value.trim() === getFieldValue("source")?.trim()
                ) {
                  throw new Error(t("aidpKnowledge.graphSelfLoopError"));
                }
              },
            }),
          ]}
        >
          <Input
            maxLength={200}
            placeholder={t("aidpKnowledge.graphTargetExample")}
          />
        </Form.Item>
        <Form.Item name="groupId" label={t("aidpKnowledge.graphTripleGroupId")}>
          <Input
            maxLength={200}
            placeholder={t("aidpKnowledge.graphGroupHint")}
          />
        </Form.Item>
      </Form>
    </TripleDrawer>
  );
}

export function AddMappingDrawer({
  onSubmit,
  ...drawer
}: DrawerProps<AidpGraphAliasTriple>) {
  const { t } = useTranslation();
  const [form] = Form.useForm<{ alias: string; standard: string }>();
  return (
    <TripleDrawer
      {...drawer}
      title={t("aidpKnowledge.graphAddMappingTitle")}
      submitLabel={t("aidpKnowledge.graphAdd")}
      onSubmit={form.submit}
    >
      <Form
        className={drawerStyles.form}
        form={form}
        layout="vertical"
        clearOnDestroy
        disabled={drawer.busy || drawer.disabled}
        onFinish={({ alias, standard }) =>
          onSubmit({
            source: { term: standard.trim() },
            target: { alias: alias.trim() },
          })
        }
      >
        <div className="mb-5">
          <Alert
            type="info"
            showIcon
            title={t("aidpKnowledge.graphMappingScopeNote")}
          />
        </div>
        <Form.Item
          name="alias"
          label={t("aidpKnowledge.graphMappingEntity")}
          rules={[
            {
              required: true,
              whitespace: true,
              message: t("aidpKnowledge.graphAliasRequired"),
            },
          ]}
        >
          <Input
            maxLength={200}
            placeholder={t("aidpKnowledge.graphAliasExample")}
          />
        </Form.Item>
        <Form.Item
          name="standard"
          label={t("aidpKnowledge.graphMappingStandard")}
          extra={t("aidpKnowledge.graphAliasStandardHint")}
          dependencies={["alias"]}
          rules={[
            {
              required: true,
              whitespace: true,
              message: t("aidpKnowledge.graphStandardRequired"),
            },
            ({ getFieldValue }) => ({
              validator: async (_, value?: string) => {
                if (
                  value?.trim() &&
                  value.trim() === getFieldValue("alias")?.trim()
                ) {
                  throw new Error(t("aidpKnowledge.graphAliasSameError"));
                }
              },
            }),
          ]}
        >
          <Input
            maxLength={200}
            placeholder={t("aidpKnowledge.graphSourceExample")}
          />
        </Form.Item>
      </Form>
    </TripleDrawer>
  );
}

export function EditMappingDrawer({
  mapping,
  onSubmit,
  ...drawer
}: DrawerProps<string> & { mapping: AidpGraphMappingRecord | null }) {
  const { t } = useTranslation();
  const [form] = Form.useForm<{ standard: string }>();
  const standard = Form.useWatch("standard", form)?.trim() ?? "";
  const error = !standard
    ? t("aidpKnowledge.graphNewStandardRequired")
    : standard === mapping?.standard
      ? t("aidpKnowledge.graphUnchangedStandard")
      : standard === mapping?.entity
        ? t("aidpKnowledge.graphAliasSameError")
        : undefined;

  return (
    <TripleDrawer
      {...drawer}
      title={t("aidpKnowledge.graphEditMapping")}
      submitLabel={t("common.save")}
      disabled={drawer.disabled || !!error}
      onSubmit={form.submit}
    >
      <div className="mb-5 break-words">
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
      <Form
        className={drawerStyles.form}
        form={form}
        layout="vertical"
        clearOnDestroy
        disabled={drawer.busy || drawer.disabled}
        onFinish={() => {
          if (!error && !drawer.disabled && !drawer.busy) onSubmit(standard);
        }}
      >
        <Form.Item
          name="standard"
          label={t("aidpKnowledge.graphNewStandardLabel")}
          required
          validateStatus={error ? "error" : undefined}
          help={error}
          extra={t("aidpKnowledge.graphAliasStandardHint")}
        >
          <Input
            maxLength={200}
            aria-invalid={!!error}
            placeholder={t("aidpKnowledge.graphNewStandard")}
          />
        </Form.Item>
      </Form>
    </TripleDrawer>
  );
}
