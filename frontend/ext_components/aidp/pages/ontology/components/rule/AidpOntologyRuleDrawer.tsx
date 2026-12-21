// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { useQuery } from "@tanstack/react-query";
import {
  App,
  Button,
  DatePicker,
  Drawer,
  Form,
  Input,
  Radio,
  Select,
  Skeleton,
  Switch,
  Tooltip,
} from "antd";
import {
  DeleteOutlined,
  PlusOutlined,
  QuestionCircleOutlined,
} from "@ant-design/icons";
import dayjs, { type Dayjs } from "dayjs";

import { useAidpQueryScope } from "@/ext_components/aidp/shared/hooks/useAidpQueryScope";
import { getAidpErrorMessage } from "@/ext_components/aidp/shared/utils/aidpErrorUtils";
import aidpOntologyService from "@/ext_components/aidp/shared/services/aidpOntologyService";
import { useAidpMetadataFields } from "@/ext_components/aidp/shared/hooks/useAidpMetadataFields";
import AidpOntologyFieldLabel from "@/ext_components/aidp/shared/components/AidpOntologyFieldLabel";
import {
  ruleOperatorLabel,
  NO_VALUE_OPERATORS,
} from "@/ext_components/aidp/shared/utils/aidpOntologyRule";
import {
  parseAidpMetadataDate,
  metadataDateSeconds,
  formatAidpMetadataDate,
  metadataDatePickerProps,
} from "@/ext_components/aidp/shared/utils/aidpMetadataDate";
import {
  RULE_DESCRIPTION_MAX_BYTES,
  RULE_NAME_MAX_BYTES,
  byteCountText,
  numericInputError,
  metadataTextTooLong,
  METADATA_VALUE_MAX_BYTES,
  utf8ByteLength,
  validateRuleDescription,
  validateRuleName,
} from "@/ext_components/aidp/shared/utils/aidpOntologyValidation";
import type {
  AidpOntologyRuleActionValue,
  AidpOntologyRuleCondition,
  AidpOntologyRuleConditionGroup,
  AidpOntologyRulePayload,
  AidpRuleEffectMode,
  AidpRuleFieldTransform,
  AidpRuleLogicalOperator,
} from "@/ext_components/aidp/shared/types/ontology";
import drawerStyles from "@/ext_components/aidp/shared/styles/AidpOntologyDrawer.module.css";
import styles from "./AidpOntologyRuleDrawer.module.css";

interface AidpOntologyRuleDrawerProps {
  open: boolean;
  domainId: string;
  ruleId: string | null;
  onClose: () => void;
  onSaved: () => void;
}

type FieldType = "string" | "number" | "date";
type ConditionValue = string | number | Dayjs | null | undefined;

interface ConditionFormValue {
  field: string;
  field_type: FieldType;
  operator: string;
  value?: ConditionValue;
}

interface RuleFormValues {
  name: string;
  description?: string;
  enabled: boolean;
  logical_operator: AidpRuleLogicalOperator;
  conditions: ConditionFormValue[];
  action_source: "coefficient" | "field";
  effect_mode: AidpRuleEffectMode;
  coefficient?: number | string;
  field?: string;
  field_scale?: number | string;
  field_transform?: AidpRuleFieldTransform;
  range_start?: number | string | Dayjs;
  range_end?: number | string | Dayjs;
}

const CONDITION_LIMIT = 10;

const OPERATORS_BY_TYPE: Record<FieldType, string[]> = {
  string: [
    "is",
    "is not",
    "start with",
    "end with",
    "in",
    "not_in",
    "exists",
    "not_exists",
  ],
  number: ["=", "!=", ">", "<", ">=", "<="],
  date: ["is", "is not", "before", "after", "exists", "not_exists"],
};

const numericError = (value: unknown) =>
  dayjs.isDayjs(value)
    ? value.isValid()
      ? null
      : "aidpKnowledge.validation.number"
    : numericInputError(String(value ?? ""));

function conditionValueError(
  type: FieldType,
  operator: string,
  value: unknown
) {
  if (NO_VALUE_OPERATORS.has(operator)) return null;
  if (type === "number")
    return numericInputError(String(value ?? ""), "metadata");
  if (type === "date")
    return parseAidpMetadataDate(value)
      ? null
      : "chat.knowledgeScope.filterDateInvalid";
  if (!String(value ?? "").trim())
    return "aidpKnowledge.ontologyRulesValueRequired";
  return metadataTextTooLong(String(value))
    ? "aidpKnowledge.validation.textBytes"
    : null;
}

const rangeNumber = (value: unknown) =>
  dayjs.isDayjs(value) ? metadataDateSeconds(value) : Number(value);

const buildPayload = (values: RuleFormValues): AidpOntologyRulePayload => {
  const conditions: AidpOntologyRuleCondition[] = values.conditions.map(
    (condition) => ({
      field: condition.field?.trim() ?? "",
      operator: condition.operator,
      value: NO_VALUE_OPERATORS.has(condition.operator)
        ? ""
        : condition.value === undefined || condition.value === null
          ? ""
          : condition.field_type === "date"
            ? formatAidpMetadataDate(condition.value)
            : condition.field_type === "number"
              ? Number(condition.value)
              : String(condition.value).trim(),
    })
  );
  const group: AidpOntologyRuleConditionGroup = {
    logical_operator: values.logical_operator,
    conditions,
  };
  const actionValue: AidpOntologyRuleActionValue =
    values.action_source === "field"
      ? {
          effect_mode: values.effect_mode,
          field: values.field?.trim() || null,
          field_scale: Number(values.field_scale),
          field_transform: values.field_transform ?? "none",
          ...(values.field_transform === "linear"
            ? {
                field_range: [
                  rangeNumber(values.range_start),
                  rangeNumber(values.range_end),
                ] as [number, number],
              }
            : {}),
        }
      : {
          effect_mode: values.effect_mode,
          coefficient: Number(values.coefficient),
        };
  return {
    name: values.name?.trim() ?? "",
    description: (values.description ?? "").trim(),
    enabled: values.enabled,
    condition: { type: "json", value: group },
    action: { type: "json", value: actionValue },
  };
};

interface ConditionValueInputProps {
  name: number;
  fieldType: FieldType;
  value?: unknown;
  onChange?: (value: unknown) => void;
}

/** Value control depends on the field type and forwards Form.Item props. */
const ConditionValueInput: React.FC<ConditionValueInputProps> = ({
  name,
  fieldType,
  value,
  onChange,
}) => {
  const { t } = useTranslation();
  const operator = Form.useWatch(["conditions", name, "operator"]) as
    | string
    | undefined;
  if (operator && NO_VALUE_OPERATORS.has(operator)) return null;
  if (fieldType === "date") {
    return (
      <DatePicker
        {...metadataDatePickerProps}
        className={styles.fullWidth}
        value={
          value === null || value === undefined || value === ""
            ? null
            : parseAidpMetadataDate(value)
        }
        onChange={onChange}
      />
    );
  }
  return (
    <Input
      showCount={
        fieldType === "string" && {
          formatter: ({ value }) =>
            byteCountText(
              value,
              METADATA_VALUE_MAX_BYTES,
              t("aidpKnowledge.ontologyBytesUnit")
            ),
        }
      }
      inputMode={fieldType === "number" ? "decimal" : undefined}
      value={value === null || value === undefined ? "" : String(value)}
      onChange={onChange}
    />
  );
};

const question = (text: string) => (
  <Tooltip title={text}>
    <QuestionCircleOutlined className={styles.questionIcon} />
  </Tooltip>
);

const AidpOntologyRuleDrawer: React.FC<AidpOntologyRuleDrawerProps> = ({
  open,
  domainId,
  ruleId,
  onClose,
  onSaved,
}) => {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const scope = useAidpQueryScope();
  const [form] = Form.useForm<RuleFormValues>();
  const [saving, setSaving] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const actionSource = Form.useWatch("action_source", form);
  const transform = Form.useWatch("field_transform", form);
  const scaleField = Form.useWatch("field", form);

  const detailQuery = useQuery({
    queryKey: [...scope.key, "ontology-rule", domainId, ruleId],
    queryFn: () => aidpOntologyService.getRule(domainId, ruleId as string),
    enabled: scope.enabled && open && !!ruleId,
    staleTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    retry: false,
  });
  const metadataQuery = useAidpMetadataFields(open ? domainId : null, {
    refetchOnReconnect: false,
  });
  const fieldOptions = useMemo(
    () =>
      (metadataQuery.data?.value ?? []).map((field) => ({
        value: "metadata_json." + field.field_name,
        label: field.field_name,
        fieldType: field.field_type,
      })),
    [metadataQuery.data]
  );
  const fieldTypeByName = useMemo(
    () => new Map(fieldOptions.map((field) => [field.value, field.fieldType])),
    [fieldOptions]
  );
  const scaleFieldOptions = fieldOptions.filter(
    ({ fieldType }) => fieldType === "number" || fieldType === "date"
  );

  const rule = detailQuery.data;
  const editing = !!ruleId;

  const initialValues = useMemo<RuleFormValues>(() => {
    if (!rule) {
      return {
        name: "",
        description: "",
        enabled: true,
        logical_operator: "and",
        conditions: [
          {
            field: "",
            field_type: "string",
            operator: "is",
            value: "",
          },
        ],
        action_source: "coefficient",
        effect_mode: "add",
        coefficient: 0.1,
        field_transform: "linear",
      };
    }
    const action = rule.action?.value;
    const derived = !!action?.field;
    const rangeFieldType = action?.field
      ? fieldTypeByName.get(action.field)
      : undefined;
    return {
      name: rule.name,
      description: rule.description,
      enabled: rule.enabled,
      logical_operator: rule.condition?.value?.logical_operator ?? "and",
      conditions: (rule.condition?.value?.conditions ?? []).map(
        (condition) => ({
          field: condition.field,
          field_type: fieldTypeByName.get(condition.field) ?? "string",
          operator: condition.operator,
          value: condition.value ?? "",
        })
      ),
      action_source: derived ? "field" : "coefficient",
      effect_mode: action?.effect_mode ?? "add",
      coefficient: action?.coefficient ?? 0.1,
      field: action?.field ?? undefined,
      field_scale: action?.field_scale ?? undefined,
      field_transform: action?.field_transform ?? "linear",
      range_start:
        rangeFieldType === "date"
          ? (parseAidpMetadataDate(action?.field_range?.[0]) ?? undefined)
          : action?.field_range?.[0],
      range_end:
        rangeFieldType === "date"
          ? (parseAidpMetadataDate(action?.field_range?.[1]) ?? undefined)
          : action?.field_range?.[1],
    };
  }, [fieldTypeByName, rule]);

  const handleSubmit = async () => {
    if (invalid) return;
    let values: RuleFormValues;
    try {
      values = await form.validateFields();
    } catch {
      return;
    }
    for (const condition of values.conditions) {
      const fieldType = fieldTypeByName.get(condition.field);
      if (!fieldType) {
        message.error(t("aidpKnowledge.ontologyRulesFieldInvalid"));
        return;
      }
      if (!OPERATORS_BY_TYPE[fieldType].includes(condition.operator)) {
        message.error(t("aidpKnowledge.ontologyRulesOperatorInvalid"));
        return;
      }
    }

    setSaving(true);
    setErrorMessage(null);
    try {
      const payload = buildPayload(values);
      if (ruleId) {
        await aidpOntologyService.updateRule(domainId, ruleId, payload);
        message.success(t("aidpKnowledge.ontologyRulesSaved"));
      } else {
        await aidpOntologyService.createRule(domainId, payload);
        message.success(t("aidpKnowledge.ontologyRulesCreated"));
      }
      onSaved();
    } catch (error) {
      setErrorMessage(
        getAidpErrorMessage(
          error,
          t,
          editing
            ? t("aidpKnowledge.ontologyRulesUpdateFailed")
            : t("aidpKnowledge.ontologyRulesCreateFailed")
        )
      );
    } finally {
      setSaving(false);
    }
  };

  const scaleFieldType = fieldTypeByName.get(scaleField ?? "") ?? "number";
  const draft = Form.useWatch([], form) as RuleFormValues | undefined;
  const validConditions =
    draft?.conditions?.length &&
    draft.conditions.every((row) => {
      const type = fieldTypeByName.get(row.field);
      return (
        type &&
        OPERATORS_BY_TYPE[type].includes(row.operator) &&
        !conditionValueError(type, row.operator, row.value)
      );
    });
  const validAction =
    actionSource === "field"
      ? scaleField &&
        transform &&
        !numericError(draft?.field_scale) &&
        (transform !== "linear" ||
          (!numericError(draft?.range_start) &&
            !numericError(draft?.range_end) &&
            rangeNumber(draft?.range_end) > rangeNumber(draft?.range_start)))
      : !numericError(draft?.coefficient);
  const payload = draft?.conditions ? buildPayload(draft) : null;
  const conditionBytes = payload
    ? utf8ByteLength(JSON.stringify(payload.condition))
    : 0;
  const actionBytes = payload
    ? utf8ByteLength(JSON.stringify(payload.action))
    : 0;
  const conditionTooLong = conditionBytes > 10240;
  const actionTooLong = actionBytes > 1024;
  const invalid =
    conditionTooLong ||
    actionTooLong ||
    !!validateRuleName(draft?.name ?? "", t) ||
    !!validateRuleDescription(draft?.description ?? "", t) ||
    !validConditions ||
    !validAction;
  const numericRule = {
    validator: async (_rule: unknown, value: unknown) => {
      const error = numericError(value);
      if (error) throw new Error(t(error));
    },
  };
  const rangeRequired =
    scaleFieldType === "date"
      ? { required: true, message: t("common.required") }
      : numericRule;
  // Wait for fresh values on open and keep the draft intact on reconnect.
  const loading =
    detailQuery.fetchStatus !== "idle" || metadataQuery.fetchStatus !== "idle";
  const loadError = detailQuery.error || metadataQuery.error;
  return (
    <Drawer
      rootClassName={drawerStyles.drawer}
      open={open}
      width={720}
      onClose={onClose}
      afterOpenChange={(visible) => {
        if (visible) setErrorMessage(null);
      }}
      destroyOnHidden
      title={
        <span className={styles.drawerTitle}>
          {editing
            ? t("aidpKnowledge.ontologyRulesEditTitle")
            : t("aidpKnowledge.ontologyRulesCreateTitle")}
          {question(t("aidpKnowledge.ontologyRulesTitleHint"))}
        </span>
      }
      footer={
        <div className={drawerStyles.footer}>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button
            type="primary"
            loading={saving}
            disabled={loading || !!loadError || invalid}
            onClick={() => void handleSubmit()}
          >
            {t("common.confirm")}
          </Button>
        </div>
      }
    >
      {loading ? (
        <Skeleton active paragraph={{ rows: 5 }} />
      ) : loadError ? (
        <div className={drawerStyles.error} role="alert">
          {getAidpErrorMessage(
            loadError,
            t,
            t("aidpKnowledge.ontologyRulesLoadFailed")
          ) || t("aidpKnowledge.ontologyRulesLoadFailed")}
        </div>
      ) : (
        <Form<RuleFormValues>
          clearOnDestroy
          form={form}
          layout="vertical"
          className={drawerStyles.form}
          initialValues={initialValues}
        >
          <Form.Item
            name="name"
            required
            label={
              <span className={styles.labelWithQuestion}>
                {t("aidpKnowledge.ontologyRulesName")}
                {question(t("aidpKnowledge.ontologyRulesNameHint"))}
              </span>
            }
            rules={[
              {
                validator: async (_rule, value: string) => {
                  const error = validateRuleName(value ?? "", t);
                  if (error) throw new Error(error);
                },
              },
            ]}
          >
            <Input
              showCount={{
                formatter: ({ value }) =>
                  byteCountText(
                    String(value ?? "").trim(),
                    RULE_NAME_MAX_BYTES,
                    t("aidpKnowledge.ontologyBytesUnit")
                  ),
              }}
            />
          </Form.Item>
          <Form.Item
            name="description"
            label={
              <AidpOntologyFieldLabel
                label={t("aidpKnowledge.ontologyRulesDescription")}
                help={t("aidpKnowledge.ontologyRulesDescriptionHint")}
              />
            }
            rules={[
              {
                validator: async (_rule, value: string) => {
                  const error = validateRuleDescription(value ?? "", t);
                  if (error) throw new Error(error);
                },
              },
            ]}
          >
            <Input.TextArea
              autoSize={{ minRows: 3, maxRows: 6 }}
              showCount={{
                formatter: ({ value }) =>
                  byteCountText(
                    String(value ?? "").trim(),
                    RULE_DESCRIPTION_MAX_BYTES,
                    t("aidpKnowledge.ontologyBytesUnit")
                  ),
              }}
            />
          </Form.Item>
          <Form.Item
            name="enabled"
            label={
              <span className={styles.labelWithQuestion}>
                {t("aidpKnowledge.ontologyRulesEnabled")}
                {question(t("aidpKnowledge.ontologyRulesEnabledHint"))}
              </span>
            }
            valuePropName="checked"
          >
            <Switch />
          </Form.Item>

          <section className={styles.section}>
            <div className={styles.sectionTitle}>
              {t("aidpKnowledge.ontologyRulesFilterRules")}
              {question(t("aidpKnowledge.ontologyRulesFilterHint"))}
            </div>
            <div className={styles.conditionHeader}>
              <span>
                {t("aidpKnowledge.ontologyRulesMetadataName")}
                <em className={styles.requiredMark}>*</em>
                {question(t("aidpKnowledge.ontologyRulesConditionFieldHelp"))}
              </span>
              <span>
                {t("aidpKnowledge.ontologyRulesOperatorColumn")}
                <em className={styles.requiredMark}>*</em>
                {question(t("aidpKnowledge.ontologyRulesOperatorHelp"))}
              </span>
              <span>
                {t("aidpKnowledge.ontologyRulesValueColumn")}
                {question(t("aidpKnowledge.ontologyRulesConditionValueHelp"))}
              </span>
              <span aria-hidden="true" />
            </div>
            <Form.List name="conditions">
              {(fields, { add, remove }) => (
                <Form.Item noStyle shouldUpdate>
                  {() => (
                    <div className={styles.conditionList}>
                      {fields.map((field) => {
                        const fieldType =
                          (form.getFieldValue([
                            "conditions",
                            field.name,
                            "field_type",
                          ]) as FieldType | undefined) ?? "string";
                        return (
                          <div key={field.key} className={styles.conditionRow}>
                            <Form.Item
                              {...field}
                              name={[field.name, "field"]}
                              rules={[{ required: true, whitespace: true }]}
                              className={styles.conditionField}
                            >
                              <Select
                                showSearch={{ optionFilterProp: "label" }}
                                options={fieldOptions}
                                onChange={(value: string) => {
                                  const nextType =
                                    fieldTypeByName.get(value) ?? "string";
                                  form.setFieldValue(
                                    ["conditions", field.name, "field_type"],
                                    nextType
                                  );
                                  form.setFieldValue(
                                    ["conditions", field.name, "operator"],
                                    OPERATORS_BY_TYPE[nextType][0]
                                  );
                                  form.setFieldValue(
                                    ["conditions", field.name, "value"],
                                    undefined
                                  );
                                }}
                              />
                            </Form.Item>
                            <Form.Item
                              {...field}
                              name={[field.name, "field_type"]}
                              hidden
                            >
                              <Input />
                            </Form.Item>
                            <Form.Item
                              {...field}
                              name={[field.name, "operator"]}
                              rules={[{ required: true }]}
                              className={styles.conditionOperator}
                            >
                              <Select
                                options={OPERATORS_BY_TYPE[fieldType].map(
                                  (operator) => ({
                                    value: operator,
                                    label: ruleOperatorLabel(operator, t),
                                  })
                                )}
                              />
                            </Form.Item>
                            <Form.Item
                              {...field}
                              name={[field.name, "value"]}
                              dependencies={[
                                ["conditions", field.name, "operator"],
                              ]}
                              rules={[
                                {
                                  validator: async (_, value) => {
                                    const operator = form.getFieldValue([
                                      "conditions",
                                      field.name,
                                      "operator",
                                    ]);
                                    const error = conditionValueError(
                                      fieldType,
                                      operator,
                                      value
                                    );
                                    if (error) throw new Error(t(error));
                                  },
                                },
                              ]}
                              className={styles.conditionValue}
                            >
                              <ConditionValueInput
                                name={field.name}
                                fieldType={fieldType}
                              />
                            </Form.Item>
                            <Button
                              type="text"
                              aria-label={t(
                                "aidpKnowledge.ontologyRulesRemoveCondition"
                              )}
                              icon={<DeleteOutlined />}
                              disabled={fields.length <= 1}
                              onClick={() => remove(field.name)}
                            />
                          </div>
                        );
                      })}
                      <Button
                        type="link"
                        className={styles.addCondition}
                        icon={<PlusOutlined />}
                        disabled={fields.length >= CONDITION_LIMIT}
                        onClick={() =>
                          add({
                            field: "",
                            field_type: "string",
                            operator: "is",
                            value: "",
                          })
                        }
                      >
                        {t("aidpKnowledge.ontologyRulesAddCondition")} (
                        {fields.length}/{CONDITION_LIMIT})
                      </Button>
                    </div>
                  )}
                </Form.Item>
              )}
            </Form.List>
            {conditionTooLong && (
              <div role="alert" className={drawerStyles.error}>
                {t("aidpKnowledge.validation.ruleConditionsSize", {
                  count: conditionBytes,
                })}
              </div>
            )}
            <Form.Item
              name="logical_operator"
              required
              label={
                <AidpOntologyFieldLabel
                  label={t("aidpKnowledge.ontologyRulesLogicalOperator")}
                  help={t("aidpKnowledge.ontologyRulesLogicalOperatorHint")}
                />
              }
              className={styles.logicalOperator}
            >
              <Radio.Group>
                <Radio value="and">
                  {t("aidpKnowledge.ontologyRulesAndShort")}
                </Radio>
                <Radio value="or">
                  {t("aidpKnowledge.ontologyRulesOrShort")}
                </Radio>
              </Radio.Group>
            </Form.Item>
          </section>

          <section className={styles.section}>
            <div className={styles.sectionTitle}>
              {t("aidpKnowledge.ontologyRulesScoringTitle")}
              {question(t("aidpKnowledge.ontologyRulesScoringHint"))}
            </div>
            <Form.Item
              name="action_source"
              required
              label={
                <AidpOntologyFieldLabel
                  label={t("aidpKnowledge.ontologyRulesActionCoefficient")}
                  help={t("aidpKnowledge.ontologyRulesActionCoefficientHint")}
                />
              }
            >
              <Radio.Group>
                <Radio value="coefficient">
                  {t("aidpKnowledge.ontologyRulesFixedValue")}
                </Radio>
                <Radio value="field">
                  {t("aidpKnowledge.ontologyRulesDynamicScale")}
                </Radio>
              </Radio.Group>
            </Form.Item>
            <Form.Item
              name="effect_mode"
              required
              label={
                <AidpOntologyFieldLabel
                  label={t("aidpKnowledge.ontologyRulesAggregation")}
                  help={t("aidpKnowledge.ontologyRulesAggregationHint")}
                />
              }
            >
              <Radio.Group>
                <Radio value="add">
                  {t("aidpKnowledge.ontologyRulesAddShort")}
                </Radio>
                <Radio value="multiply">
                  {t("aidpKnowledge.ontologyRulesMultiplyShort")}
                </Radio>
              </Radio.Group>
            </Form.Item>

            {actionSource === "field" ? (
              <>
                <Form.Item
                  name="field"
                  label={
                    <AidpOntologyFieldLabel
                      label={t("aidpKnowledge.ontologyRulesScaleMetadata")}
                      help={t("aidpKnowledge.ontologyRulesScaleMetadataHint")}
                    />
                  }
                  rules={[{ required: true }]}
                >
                  <Select
                    showSearch={{ optionFilterProp: "label" }}
                    options={scaleFieldOptions}
                    onChange={() => {
                      form.setFieldsValue({
                        range_start: undefined,
                        range_end: undefined,
                      });
                    }}
                  />
                </Form.Item>
                <Form.Item
                  name="field_transform"
                  label={
                    <AidpOntologyFieldLabel
                      label={t("aidpKnowledge.ontologyRulesScaleMethod")}
                      help={t("aidpKnowledge.ontologyRulesScaleMethodHint")}
                    />
                  }
                  rules={[{ required: true }]}
                >
                  <Radio.Group>
                    <Radio value="linear">
                      {t("aidpKnowledge.ontologyRulesLinear")}
                    </Radio>
                    <Radio value="log">
                      {t("aidpKnowledge.ontologyRulesLog")}
                    </Radio>
                  </Radio.Group>
                </Form.Item>
                <Form.Item
                  name="field_scale"
                  label={
                    <AidpOntologyFieldLabel
                      label={t("aidpKnowledge.ontologyRulesScaleCoefficient")}
                      help={t(
                        "aidpKnowledge.ontologyRulesScaleCoefficientHint"
                      )}
                    />
                  }
                  required
                  rules={[numericRule]}
                >
                  <Input inputMode="decimal" className={styles.fullWidth} />
                </Form.Item>
                {transform === "linear" && (
                  <div className={styles.rangeBlock}>
                    <AidpOntologyFieldLabel
                      label={t("aidpKnowledge.ontologyRulesLinearRange")}
                      help={t("aidpKnowledge.ontologyRulesLinearRangeHint")}
                    />
                    <div className={styles.rangeRow}>
                      <Form.Item
                        name="range_start"
                        rules={[rangeRequired]}
                        label={t("aidpKnowledge.ontologyRulesRangeMin")}
                        className={styles.rangeItem}
                      >
                        {scaleFieldType === "date" ? (
                          <DatePicker
                            {...metadataDatePickerProps}
                            className={styles.fullWidth}
                          />
                        ) : (
                          <Input
                            inputMode="decimal"
                            className={styles.fullWidth}
                          />
                        )}
                      </Form.Item>
                      <Form.Item
                        name="range_end"
                        validateFirst
                        dependencies={["range_start"]}
                        rules={[
                          rangeRequired,
                          ({ getFieldValue }) => ({
                            async validator(_, maximum) {
                              const minimum = getFieldValue("range_start");
                              if (
                                minimum != null &&
                                maximum != null &&
                                rangeNumber(maximum) <= rangeNumber(minimum)
                              ) {
                                throw new Error(
                                  t("aidpKnowledge.ontologyRulesRangeOrder")
                                );
                              }
                            },
                          }),
                        ]}
                        label={t("aidpKnowledge.ontologyRulesRangeMax")}
                        className={styles.rangeItem}
                      >
                        {scaleFieldType === "date" ? (
                          <DatePicker
                            {...metadataDatePickerProps}
                            className={styles.fullWidth}
                          />
                        ) : (
                          <Input
                            inputMode="decimal"
                            className={styles.fullWidth}
                          />
                        )}
                      </Form.Item>
                    </div>
                  </div>
                )}
              </>
            ) : (
              <Form.Item
                name="coefficient"
                label={
                  <AidpOntologyFieldLabel
                    label={t("aidpKnowledge.ontologyRulesCoefficient")}
                    help={t("aidpKnowledge.ontologyRulesCoefficientHint")}
                  />
                }
                required
                rules={[numericRule]}
              >
                <Input inputMode="decimal" className={styles.fullWidth} />
              </Form.Item>
            )}
            {actionTooLong && (
              <div role="alert" className={drawerStyles.error}>
                {t("aidpKnowledge.validation.ruleActionSize", {
                  count: actionBytes,
                })}
              </div>
            )}
          </section>

          {errorMessage && (
            <div className={drawerStyles.error} role="alert">
              {errorMessage}
            </div>
          )}
        </Form>
      )}
    </Drawer>
  );
};

export default AidpOntologyRuleDrawer;
