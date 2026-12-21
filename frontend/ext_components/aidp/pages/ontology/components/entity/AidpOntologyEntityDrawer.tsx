// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  App,
  Button,
  DatePicker,
  Drawer,
  Form,
  Input,
  Modal,
  Select,
} from "antd";
import {
  CloseCircleOutlined,
  DeleteOutlined,
  ExpandOutlined,
  DownOutlined,
  PlusOutlined,
  UpOutlined,
} from "@ant-design/icons";
import type { Dayjs } from "dayjs";

import {
  aidpRelationId,
  aidpRelationLinkId,
} from "@/ext_components/aidp/shared/utils/aidpRelationDisplay";
import { parseAidpDateTime } from "@/ext_components/aidp/shared/utils/aidpTime";
import { getAidpErrorMessage } from "@/ext_components/aidp/shared/utils/aidpErrorUtils";
import {
  ENTITY_API_NAME_MAX_CHARS,
  ENTITY_DESCRIPTION_MAX_BYTES,
  PROPERTY_MAX_BYTES,
  numericInputError,
  utf8ByteLength,
  ENTITY_NAME_MAX_BYTES,
  byteCountText,
  validateEntityDescription,
  validateEntityName,
} from "@/ext_components/aidp/shared/utils/aidpOntologyValidation";
import type {
  AidpOntologyEntity,
  AidpOntologyEntityProperty,
  AidpOntologyRelationAddition,
  AidpOntologyRelationEndpoint,
} from "@/ext_components/aidp/shared/types/ontology";
import aidpOntologyService from "@/ext_components/aidp/shared/services/aidpOntologyService";
import AidpOntologyFieldLabel from "@/ext_components/aidp/shared/components/AidpOntologyFieldLabel";
import drawerStyles from "@/ext_components/aidp/shared/styles/AidpOntologyDrawer.module.css";
import AidpEntityRelationSelect from "./AidpEntityRelationSelect";
import styles from "./AidpOntologyEntityDrawer.module.css";

interface AidpOntologyEntityDrawerProps {
  open: boolean;
  domainId: string;
  entity: AidpOntologyEntity | null;
  onClose: () => void;
  onSaved: () => void;
}

type PropertyDataType = "str" | "string" | "float" | "datetime" | "list[str]";

interface PropertyFormValue {
  originalApiName?: string;
  originalValue?: string;
  originalType?: PropertyDataType;
  display_name: string;
  api_name: string;
  data_type: PropertyDataType;
  value?: string | string[] | number | Dayjs | null;
  /** AIDP persists any string here and returns it verbatim. */
  range?: string;
}

interface EntityFormValues {
  display_name: string;
  api_name: string;
  description?: string;
  properties?: PropertyFormValue[];
  demo_parents?: string[];
  demo_synonyms?: string[];
  demo_children?: string[];
}

const PROPERTY_LIMIT = 32;
const RELATION_LIMIT = { parent: 9, synonym: 9, child: 100 } as const;

/** AIDP api_name rule: letter first, then letters/digits/underscores, no trailing underscore. */
const API_NAME_PATTERN = /^[A-Za-z](?:[A-Za-z0-9_]*[A-Za-z0-9])?$/;

type RelationLinkMap = Map<string, string>;

const buildRelationLinkMap = (
  values: AidpOntologyRelationEndpoint[] | undefined
): RelationLinkMap => {
  const links: RelationLinkMap = new Map();
  for (const value of values ?? []) {
    const entityId = aidpRelationId(value);
    const relationId = aidpRelationLinkId(value);
    if (entityId && relationId) links.set(entityId, relationId);
  }
  return links;
};

const buildRelationDelta = (
  selectedIds: string[],
  initialLinks: RelationLinkMap,
  makeAddition: (targetId: string) => AidpOntologyRelationAddition
) => {
  const selected = new Set(selectedIds);
  return {
    additions: selectedIds
      .filter((targetId) => !initialLinks.has(targetId))
      .map(makeAddition),
    removedRelationIds: Array.from(initialLinks.entries())
      .filter(([targetId]) => !selected.has(targetId))
      .map(([, relationId]) => relationId),
  };
};

const DATA_TYPE_OPTIONS: PropertyDataType[] = [
  "str",
  "float",
  "datetime",
  "list[str]",
];

const DATA_TYPE_LABEL_KEYS: Record<PropertyDataType, string> = {
  str: "aidpKnowledge.ontologyMetadataTypeText",
  string: "aidpKnowledge.ontologyMetadataTypeText",
  float: "aidpKnowledge.ontologyMetadataTypeNumber",
  datetime: "aidpKnowledge.ontologyMetadataTypeDate",
  "list[str]": "aidpKnowledge.ontologyEntityPropertyTypeMultiText",
};

const propertyValueToText = (
  value: string | string[] | number | Dayjs | null | undefined
): string => {
  if (value === null || value === undefined) return "";
  if (Array.isArray(value)) return value.join(", ");
  if (typeof value === "object" && "format" in value) {
    return value.format("YYYY-MM-DD HH:mm");
  }
  return String(value);
};

function toPropertyPayload(
  property: PropertyFormValue
): AidpOntologyEntityProperty {
  const range = property.range?.trim();
  return {
    api_name:
      property.api_name === property.originalApiName
        ? property.api_name
        : property.api_name.trim(),
    display_name: property.display_name.trim(),
    data_type: toDataType(property.data_type),
    value: propertyValueToText(property.value),
    ...(range ? { range } : {}),
  };
}

// Normalize the legacy "string" alias to the AIDP text option.
const toDataType = (value: unknown): PropertyDataType =>
  DATA_TYPE_OPTIONS.includes(value as PropertyDataType)
    ? (value as PropertyDataType)
    : "str";

const validApiName = (value = "") =>
  value.trim().length <= ENTITY_API_NAME_MAX_CHARS &&
  API_NAME_PATTERN.test(value.trim());

const validPropertyLabel = (value = "") =>
  !!value.trim() && utf8ByteLength(value.trim()) <= ENTITY_NAME_MAX_BYTES;
const validPropertyApiName = (value = "") =>
  /^[A-Za-z][A-Za-z0-9_]{0,63}$/.test(value.trim());

function propertyValueError(row: PropertyFormValue) {
  const text = propertyValueToText(row.value);
  if (
    !text ||
    (row.data_type === row.originalType && text === row.originalValue)
  )
    return null;
  if (utf8ByteLength(text) > PROPERTY_MAX_BYTES)
    return row.data_type === "list[str]"
      ? "aidpKnowledge.validation.listBytes"
      : "aidpKnowledge.validation.propertyBytes";
  if (row.data_type === "float") return numericInputError(text, "property");
  if (row.data_type === "datetime" && typeof row.value === "string")
    return "aidpKnowledge.validation.propertyDate";
  return null;
}
const validRange = (value = "") =>
  utf8ByteLength(value.trim()) <= PROPERTY_MAX_BYTES;

interface PropertyValueInputProps {
  dataType: PropertyDataType;
  value?: PropertyFormValue["value"];
  onChange?: (value: unknown) => void;
  id?: string;
  disabled?: boolean;
}

/** Value control follows the property data_type and forwards Form.Item props. */
const PropertyValueInput: React.FC<PropertyValueInputProps> = ({
  dataType,
  value,
  onChange,
  id,
  disabled,
}) => {
  const { t } = useTranslation();
  switch (dataType) {
    case "list[str]": {
      const listValue = Array.isArray(value)
        ? value
        : typeof value === "string" && value.trim()
          ? value
              .split(/[,，]/)
              .map((item) => item.trim())
              .filter(Boolean)
          : [];
      return (
        <Select
          id={id}
          disabled={disabled}
          mode="tags"
          tokenSeparators={[",", "，"]}
          value={listValue}
          onChange={onChange}
        />
      );
    }
    case "datetime": {
      const date = parseAidpDateTime(value);
      // Preserve legacy free-form dates without interpreting digit strings as epochs.
      if (
        typeof value === "string" &&
        value &&
        date?.format("YYYY-MM-DD HH:mm") !== value
      ) {
        return (
          <Input
            id={id}
            value={value}
            readOnly
            title={value}
            suffix={
              <Button
                size="small"
                type="text"
                disabled={disabled}
                aria-label={t("aidpKnowledge.clearPropertyValue")}
                icon={<CloseCircleOutlined />}
                onClick={() => onChange?.("")}
              />
            }
          />
        );
      }
      return (
        <DatePicker
          id={id}
          disabled={disabled}
          showTime={{ format: "HH:mm" }}
          format="YYYY-MM-DD HH:mm"
          inputReadOnly
          className={styles.valueControl}
          value={date}
          onChange={onChange}
        />
      );
    }
  }
  return (
    <Input
      id={id}
      disabled={disabled}
      inputMode={dataType === "float" ? "decimal" : undefined}
      value={propertyValueToText(value)}
      onChange={onChange}
    />
  );
};

function PropertyNote({
  id,
  value = "",
  onChange,
}: {
  id?: string;
  value?: string;
  onChange?: (value: string) => void;
}) {
  const { t } = useTranslation();
  const [draft, setDraft] = useState<string>();
  const label = t("aidpKnowledge.ontologyEntityPropertyRange");
  const invalid = !validRange(draft);
  return (
    <div className={styles.note}>
      <Input.TextArea
        rows={1}
        id={id}
        aria-label={label}
        title={value}
        value={value}
        onChange={(event) => onChange?.(event.target.value)}
      />
      <Button
        type="text"
        size="small"
        aria-label={t("aidpKnowledge.expandPropertyNote")}
        icon={<ExpandOutlined />}
        onClick={() => setDraft(value)}
      />
      <Modal
        title={label}
        open={draft !== undefined}
        onCancel={() => setDraft(undefined)}
        okButtonProps={{ disabled: invalid }}
        onOk={() => {
          onChange?.(draft ?? "");
          setDraft(undefined);
        }}
      >
        <Input.TextArea
          autoSize={{ minRows: 5, maxRows: 12 }}
          status={invalid ? "error" : undefined}
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
        />
        {invalid && (
          <div className={drawerStyles.error} role="alert">
            {t("aidpKnowledge.validation.propertyBytes")}
          </div>
        )}
      </Modal>
    </div>
  );
}

const AidpOntologyEntityDrawer: React.FC<AidpOntologyEntityDrawerProps> = ({
  open,
  domainId,
  entity,
  onClose,
  onSaved,
}) => {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const [form] = Form.useForm<EntityFormValues>();
  const [saving, setSaving] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [panelExpanded, setPanelExpanded] = useState<boolean>();
  const propertiesOpen = panelExpanded ?? !!entity?.properties?.length;
  const [apiNameTouched, setApiNameTouched] = useState(!!entity);
  const editing = !!entity;

  const kind = entity?.kind ?? "entity";
  const displayName = Form.useWatch("display_name", form) as string | undefined;

  const apiName = Form.useWatch("api_name", form);
  const description = Form.useWatch("description", form);
  const properties = Form.useWatch("properties", { form, preserve: true }) as
    | PropertyFormValue[]
    | undefined;
  const parents = Form.useWatch("demo_parents", form);
  const children = Form.useWatch("demo_children", form);
  const seenApiNames = new Set<string>();
  const propertyErrors = (properties ?? []).map((row) => {
    const name = row.api_name?.trim();
    const duplicate = !editing && seenApiNames.has(name);
    seenApiNames.add(name);
    const valueError = propertyValueError(row);
    return {
      display_name:
        !validPropertyLabel(row.display_name) &&
        t("aidpKnowledge.validation.propertyLabel"),
      api_name:
        row.api_name !== row.originalApiName && !validPropertyApiName(name)
          ? t("aidpKnowledge.validation.propertyName")
          : duplicate && t("aidpKnowledge.validation.propertyDuplicate"),
      value: valueError && t(valueError),
      range:
        !validRange(row.range) && t("aidpKnowledge.validation.propertyBytes"),
    };
  });
  const propertiesInvalid = propertyErrors.some((errors) =>
    Object.values(errors).some(Boolean)
  );
  const showProperties = propertiesOpen || propertiesInvalid;
  const propertyFeedback = (
    index: number,
    key: keyof (typeof propertyErrors)[number]
  ) => {
    // Form.Item owns required feedback on blur. Other errors stay live.
    if (
      (key === "display_name" || key === "api_name") &&
      !properties?.[index]?.[key]
    )
      return {};
    const error = propertyErrors[index]?.[key];
    return error ? { validateStatus: "error" as const, help: error } : {};
  };
  const invalid =
    !!validateEntityName(displayName ?? "", t) ||
    (!editing && !validApiName(apiName)) ||
    !!validateEntityDescription(description ?? "", t) ||
    propertiesInvalid ||
    parents?.some((id) => children?.includes(id));

  const handleClose = () => {
    setErrorMessage(null);
    setSaving(false);
    setPanelExpanded(undefined);
    setApiNameTouched(false);
    onClose();
  };

  const initialParentLinks = useMemo(
    () => buildRelationLinkMap(entity?.parent_entities),
    [entity?.parent_entities]
  );
  const initialChildLinks = useMemo(
    () => buildRelationLinkMap(entity?.child_entities),
    [entity?.child_entities]
  );
  const initialSynonymLinks = useMemo(
    () => buildRelationLinkMap(entity?.synonym_entities),
    [entity?.synonym_entities]
  );

  const relationConflictRule = (peer: "demo_parents" | "demo_children") => ({
    validator: async (_rule: unknown, value?: string[]) => {
      const selected = (value ?? []).filter(Boolean);
      const other = (form.getFieldValue(peer) ?? []) as string[];
      if (selected.some((item) => other.includes(item))) {
        throw new Error(t("aidpKnowledge.ontologyEntityRelationConflict"));
      }
    },
  });

  const initialProperties = useMemo<PropertyFormValue[]>(
    () =>
      (entity?.properties ?? []).map((property) => ({
        // Keep the original identifier with its row when earlier rows are removed.
        originalApiName: property.api_name,
        originalValue: property.value,
        originalType: toDataType(property.data_type),
        display_name: property.display_name || property.api_name,
        api_name: property.api_name,
        data_type: toDataType(property.data_type),
        value: property.value ?? "",
        range: property.range ?? "",
      })),
    [entity?.properties]
  );

  // Reset the form on every open; the antd form store survives the Drawer remount.
  useEffect(() => {
    if (!open) return;
    form.resetFields();
    form.setFieldsValue({
      display_name: entity?.display_name ?? "",
      api_name: entity?.api_name ?? "",
      description: entity?.description ?? "",
      properties: initialProperties,
      demo_parents: (entity?.parent_entities ?? [])
        .map((item) => aidpRelationId(item))
        .filter(Boolean),
      demo_synonyms: (entity?.synonym_entities ?? [])
        .map((item) => aidpRelationId(item))
        .filter(Boolean),
      demo_children: (entity?.child_entities ?? [])
        .map((item) => aidpRelationId(item))
        .filter(Boolean),
    });
  }, [entity, form, initialProperties, open]);

  // Fill the API name from the display name while the user has not edited it.
  // Chinese names cannot be transliterated here, so they stay manual.
  useEffect(() => {
    if (editing || apiNameTouched) return;
    const raw = (displayName ?? "").trim();
    if (!raw || /[^\x00-\x7F]/.test(raw)) return;
    let slug = raw
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^_+|_+$/g, "");
    if (!/^[a-z]/.test(slug)) slug = `entity_${slug}`;
    slug = slug.slice(0, ENTITY_API_NAME_MAX_CHARS).replace(/_+$/g, "");
    if (slug) form.setFieldsValue({ api_name: slug });
  }, [apiNameTouched, displayName, editing, form]);

  const handleSubmit = async () => {
    if (invalid) return;
    let values: EntityFormValues;
    try {
      values = await form.validateFields();
    } catch {
      return;
    }
    const displayNameValue = values.display_name.trim();
    const apiNameValue = values.api_name.trim();
    const properties = (values.properties ?? []).map(toPropertyPayload);
    const parentIds = (values.demo_parents ?? []).filter(Boolean);
    const synonymIds = (values.demo_synonyms ?? []).filter(Boolean);
    const childIds = (values.demo_children ?? []).filter(Boolean);

    setSaving(true);
    setErrorMessage(null);
    try {
      if (entity?.entity_id) {
        const entityId = entity.entity_id;
        const parentDelta = buildRelationDelta(
          parentIds,
          initialParentLinks,
          (targetId) => ({
            relation: "is-a",
            source_id: entityId,
            object_id: targetId,
          })
        );
        const childDelta = buildRelationDelta(
          childIds,
          initialChildLinks,
          (targetId) => ({
            relation: "is-a",
            source_id: targetId,
            object_id: entityId,
          })
        );
        const synonymDelta = buildRelationDelta(
          synonymIds,
          initialSynonymLinks,
          (targetId) => ({
            relation: "is",
            source_id: entityId,
            object_id: targetId,
          })
        );
        const relationAdditions = [
          ...parentDelta.additions,
          ...childDelta.additions,
          ...synonymDelta.additions,
        ];
        const removedRelationIds = Array.from(
          new Set([
            ...parentDelta.removedRelationIds,
            ...childDelta.removedRelationIds,
            ...synonymDelta.removedRelationIds,
          ])
        );
        const updated = await aidpOntologyService.updateEntity(
          domainId,
          entityId,
          {
            display_name: displayNameValue,
            description: values.description?.trim() ?? "",
            ...(JSON.stringify(properties) !==
            JSON.stringify(initialProperties.map(toPropertyPayload))
              ? { properties }
              : {}),
            ...(relationAdditions.length
              ? { relation_additions: relationAdditions }
              : {}),
            ...(removedRelationIds.length
              ? { removed_relation_ids: removedRelationIds }
              : {}),
          }
        );
        if (updated.relation_error) {
          const reason =
            updated.relation_error === "ENTITY_RELATION_WRITEBACK_FAILED"
              ? t("aidpKnowledge.ontologyEntityRelationWritebackFailed")
              : updated.relation_error;
          message.warning(
            t("aidpKnowledge.ontologyEntityRelationPartial", { reason })
          );
        } else {
          message.success(t("aidpKnowledge.ontologyEntityUpdated"));
        }
      } else {
        const created = await aidpOntologyService.createEntity(domainId, {
          api_name: apiNameValue,
          display_name: displayNameValue,
          description: values.description?.trim() ?? "",
          properties,
          ...(parentIds.length ? { parent_entities: parentIds } : {}),
          ...(synonymIds.length ? { synonym_entities: synonymIds } : {}),
          ...(childIds.length ? { child_entities: childIds } : {}),
        });
        if (created.relation_error) {
          const reason =
            created.relation_error === "ENTITY_RELATION_WRITEBACK_FAILED"
              ? t("aidpKnowledge.ontologyEntityRelationWritebackFailed")
              : created.relation_error;
          message.warning(
            t("aidpKnowledge.ontologyEntityRelationPartial", { reason })
          );
        } else {
          message.success(t("aidpKnowledge.ontologyEntityCreated"));
        }
      }
      setPanelExpanded(undefined);
      onSaved();
    } catch (error) {
      setErrorMessage(
        getAidpErrorMessage(
          error,
          t,
          editing
            ? t("aidpKnowledge.ontologyEntityUpdateFailed")
            : t("aidpKnowledge.ontologyEntityCreateFailed")
        )
      );
    } finally {
      setSaving(false);
    }
  };

  return (
    <Drawer
      rootClassName={drawerStyles.drawer}
      open={open}
      width={800}
      onClose={handleClose}
      destroyOnHidden
      title={
        editing
          ? t("aidpKnowledge.ontologyEntityEditTitle")
          : t("aidpKnowledge.ontologyEntityCreateTitle")
      }
      footer={
        <div className={drawerStyles.footer}>
          <Button onClick={handleClose}>{t("common.cancel")}</Button>
          <Button
            type="primary"
            loading={saving}
            disabled={invalid}
            onClick={() => void handleSubmit()}
          >
            {t("common.confirm")}
          </Button>
        </div>
      }
    >
      <Form
        key={open ? `open-${entity?.entity_id ?? "new"}` : "closed"}
        form={form}
        layout="vertical"
        className={drawerStyles.form}
        initialValues={{
          display_name: entity?.display_name ?? "",
          api_name: entity?.api_name ?? "",
          description: entity?.description ?? "",
          properties: initialProperties,
          demo_parents: (entity?.parent_entities ?? [])
            .map((item) => aidpRelationId(item))
            .filter(Boolean),
          demo_synonyms: (entity?.synonym_entities ?? [])
            .map((item) => aidpRelationId(item))
            .filter(Boolean),
          demo_children: (entity?.child_entities ?? [])
            .map((item) => aidpRelationId(item))
            .filter(Boolean),
        }}
      >
        <Form.Item
          name="display_name"
          required
          label={
            <AidpOntologyFieldLabel
              label={t("aidpKnowledge.ontologyEntityNameLabel")}
              help={t("aidpKnowledge.ontologyEntityNameHelp")}
            />
          }
          rules={[
            {
              validator: async (_rule, value: string) => {
                const error = validateEntityName(value ?? "", t);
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
                  ENTITY_NAME_MAX_BYTES,
                  t("aidpKnowledge.ontologyBytesUnit")
                ),
            }}
          />
        </Form.Item>

        <Form.Item
          name="api_name"
          required
          label={
            <AidpOntologyFieldLabel
              label={t("aidpKnowledge.ontologyEntityApiName")}
              help={t("aidpKnowledge.ontologyEntityApiNameHint")}
            />
          }
          rules={[
            {
              validator: async (_rule, value: string) => {
                if (!editing && !validApiName(value)) {
                  throw new Error(
                    t("aidpKnowledge.ontologyEntityApiNameInvalid")
                  );
                }
              },
            },
          ]}
        >
          <Input
            readOnly={editing}
            className={editing ? styles.readonlyName : undefined}
            showCount={{
              formatter: ({ value }) =>
                t("aidpKnowledge.entityIdentifierCount", {
                  count: value.trim().length,
                }),
            }}
            onChange={() => setApiNameTouched(true)}
          />
        </Form.Item>

        <Form.Item
          name="description"
          label={
            <AidpOntologyFieldLabel
              label={t("aidpKnowledge.ontologyEntityDescription")}
              help={t("aidpKnowledge.ontologyEntityDescriptionHelp")}
            />
          }
          rules={[
            {
              validator: async (_rule, value: string) => {
                const error = validateEntityDescription(value ?? "", t);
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
                  ENTITY_DESCRIPTION_MAX_BYTES,
                  t("aidpKnowledge.ontologyBytesUnit")
                ),
            }}
          />
        </Form.Item>

        {kind === "entity" && (
          <section className={styles.relationPanel}>
            <div className={styles.sectionTitle}>
              {t("aidpKnowledge.ontologyEntityRelations")}
            </div>
            <Form.Item
              name="demo_parents"
              label={
                <AidpOntologyFieldLabel
                  label={t("aidpKnowledge.ontologyEntityParent")}
                  help={t("aidpKnowledge.ontologyEntityParentHelp")}
                />
              }
              dependencies={["demo_children"]}
              rules={[relationConflictRule("demo_children")]}
            >
              <AidpEntityRelationSelect
                domainId={domainId}
                entity={entity}
                initialRelations={entity?.parent_entities}
                maxCount={RELATION_LIMIT.parent}
                excludeId={entity?.type_id}
              />
            </Form.Item>
            <Form.Item
              name="demo_synonyms"
              label={
                <AidpOntologyFieldLabel
                  label={t("aidpKnowledge.ontologyEntitySynonym")}
                  help={t("aidpKnowledge.ontologyEntitySynonymHelp")}
                />
              }
            >
              <AidpEntityRelationSelect
                domainId={domainId}
                entity={entity}
                initialRelations={entity?.synonym_entities}
                maxCount={RELATION_LIMIT.synonym}
              />
            </Form.Item>
            <Form.Item
              name="demo_children"
              label={
                <AidpOntologyFieldLabel
                  label={t("aidpKnowledge.ontologyEntityChild")}
                  help={t("aidpKnowledge.ontologyEntityChildHelp")}
                />
              }
              dependencies={["demo_parents"]}
              rules={[relationConflictRule("demo_parents")]}
            >
              <AidpEntityRelationSelect
                domainId={domainId}
                entity={entity}
                initialRelations={entity?.child_entities}
                maxCount={RELATION_LIMIT.child}
              />
            </Form.Item>
          </section>
        )}

        <section className={styles.propertyPanel}>
          <button
            type="button"
            className={styles.propertyToggle}
            aria-expanded={showProperties}
            onClick={() => setPanelExpanded(!propertiesOpen)}
          >
            <AidpOntologyFieldLabel
              label={t("aidpKnowledge.ontologyEntityPropertiesOptional")}
              help={t("aidpKnowledge.ontologyEntityPropertiesHelp")}
            />
            {showProperties ? <UpOutlined /> : <DownOutlined />}
          </button>
          <Form.List name="properties">
            {(fields, { add, remove }) => (
              <div className={styles.propertyList} hidden={!showProperties}>
                {fields.length > 0 && (
                  <div className={styles.propertyHeader}>
                    <span>
                      <AidpOntologyFieldLabel
                        required
                        label={t("aidpKnowledge.ontologyEntityPropertyName")}
                        help={t("aidpKnowledge.ontologyEntityPropertyNameHelp")}
                      />
                    </span>
                    <span>
                      <AidpOntologyFieldLabel
                        required
                        label={t("aidpKnowledge.ontologyEntityApiName")}
                        help={t("aidpKnowledge.ontologyPropertyApiNameHint")}
                      />
                    </span>
                    <span>
                      <AidpOntologyFieldLabel
                        required
                        label={t("aidpKnowledge.ontologyEntityPropertyType")}
                        help={t("aidpKnowledge.ontologyEntityPropertyTypeHelp")}
                      />
                    </span>
                    <span>
                      <AidpOntologyFieldLabel
                        label={t("aidpKnowledge.ontologyEntityPropertyValue")}
                        help={t(
                          "aidpKnowledge.ontologyEntityPropertyValueHelp"
                        )}
                      />
                    </span>
                    <span>
                      <AidpOntologyFieldLabel
                        label={t("aidpKnowledge.ontologyEntityPropertyRange")}
                        help={t(
                          "aidpKnowledge.ontologyEntityPropertyRangeHelp"
                        )}
                      />
                    </span>
                    <span aria-hidden="true" />
                  </div>
                )}
                {fields.map((field) => (
                  <div key={field.key} className={styles.propertyRow}>
                    <Form.Item
                      {...field}
                      name={[field.name, "display_name"]}
                      {...propertyFeedback(field.name, "display_name")}
                      validateTrigger={["onBlur", "onChange"]}
                      rules={[
                        {
                          required: true,
                          message: t("aidpKnowledge.validation.propertyLabel"),
                        },
                      ]}
                      className={styles.propertyDense}
                    >
                      <Input
                        aria-label={t(
                          "aidpKnowledge.ontologyEntityPropertyName"
                        )}
                      />
                    </Form.Item>
                    <Form.Item
                      {...field}
                      name={[field.name, "api_name"]}
                      {...propertyFeedback(field.name, "api_name")}
                      validateTrigger={["onBlur", "onChange"]}
                      rules={[
                        {
                          required: true,
                          message: t("aidpKnowledge.validation.propertyName"),
                        },
                      ]}
                      className={styles.propertyDense}
                    >
                      <Input
                        aria-label={t("aidpKnowledge.ontologyEntityApiName")}
                      />
                    </Form.Item>
                    <Form.Item
                      {...field}
                      name={[field.name, "data_type"]}
                      className={styles.propertyDense}
                    >
                      <Select
                        onChange={() =>
                          form.setFieldValue(
                            ["properties", field.name, "value"],
                            ""
                          )
                        }
                        options={DATA_TYPE_OPTIONS.map((value) => ({
                          value,
                          label: t(DATA_TYPE_LABEL_KEYS[value]),
                        }))}
                      />
                    </Form.Item>
                    <Form.Item
                      {...field}
                      name={[field.name, "value"]}
                      {...propertyFeedback(field.name, "value")}
                      className={styles.propertyDense}
                    >
                      <PropertyValueInput
                        dataType={properties?.[field.name]?.data_type ?? "str"}
                      />
                    </Form.Item>
                    <Form.Item
                      {...field}
                      name={[field.name, "range"]}
                      {...propertyFeedback(field.name, "range")}
                      className={styles.propertyDense}
                    >
                      <PropertyNote />
                    </Form.Item>
                    <Button
                      type="text"
                      aria-label={t("aidpKnowledge.ontologyRemoveProperty")}
                      icon={<DeleteOutlined />}
                      onClick={() => remove(field.name)}
                    />
                  </div>
                ))}
                <Button
                  type="link"
                  className={styles.addProperty}
                  icon={<PlusOutlined />}
                  disabled={fields.length >= PROPERTY_LIMIT}
                  onClick={() =>
                    add({
                      display_name: "",
                      api_name: "",
                      data_type: "str",
                      value: "",
                      range: "",
                    })
                  }
                >
                  {t("aidpKnowledge.ontologyEntityAddProperty")} (
                  {fields.length}/{PROPERTY_LIMIT})
                </Button>
              </div>
            )}
          </Form.List>
        </section>
        {errorMessage && (
          <div className={drawerStyles.error} role="alert">
            {errorMessage}
          </div>
        )}
      </Form>
    </Drawer>
  );
};

export default AidpOntologyEntityDrawer;
