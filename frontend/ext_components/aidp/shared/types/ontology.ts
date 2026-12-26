// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

/** Contracts for the AIDP ontology and Metadata management pages. */

export type AidpOntologyKind = "type" | "entity";

export interface AidpOntologyDomain {
  domain_id: string;
  name: string;
  description: string;
  /** Trusted count of knowledge bases bound to this domain; 0 is a real value. */
  bound_kb_count: number | null;
  /** Optional AIDP extensions; null/undefined means the list did not return it. */
  metadata_count?: number | null;
  entity_count?: number | null;
  rule_count?: number | null;
  create_time?: string | number | null;
  update_time?: string | number | null;
}

export interface AidpOntologyDomainListResponse {
  value: AidpOntologyDomain[];
  total_count: number;
  has_more: boolean;
}

export interface AidpOntologyEntityProperty {
  api_name: string;
  display_name?: string;
  /** AIDP storage type: str/string/float/datetime/list[str]. */
  data_type?: string;
  /** AIDP persists any string range and returns it verbatim. */
  range?: string | null;
  value?: string;
}

export interface AidpOntologyRelationEndpoint {
  entity_id: string | null;
  api_name?: string | null;
  display_name?: string | null;
  /** Edge id returned by AIDP; needed to delete this relation. */
  relation_id?: string | null;
  kind?: string | null;
}

export interface AidpOntologyEntity {
  entity_id: string | null;
  api_name: string;
  display_name: string;
  description: string;
  kind: AidpOntologyKind | null;
  type_id?: string | null;
  properties: AidpOntologyEntityProperty[];
  primary_properties: string[];
  parent_entities: AidpOntologyRelationEndpoint[];
  synonym_entities: AidpOntologyRelationEndpoint[];
  child_entities?: AidpOntologyRelationEndpoint[];
  /** Optional AIDP audit values; absent fields render as an em dash. */
  create_time?: string | number | null;
  update_time?: string | number | null;
  /** Create/update: entity saved but some relation writes failed. */
  relation_error?: string | null;
}

/** Single-entity GET returns editable fields. Links and kind belong to the list. */
export type AidpOntologyEntityDetail = Pick<
  AidpOntologyEntity,
  | "entity_id"
  | "api_name"
  | "display_name"
  | "description"
  | "properties"
  | "create_time"
  | "update_time"
>;

export interface AidpOntologyEntityListResponse {
  value: AidpOntologyEntity[];
  total_count: number;
  has_more: boolean;
}

export interface AidpOntologyEntityCreatePayload {
  api_name: string;
  display_name?: string;
  description?: string;
  properties?: AidpOntologyEntityProperty[];
  /** Parent/child/synonym entity ids; the BFF writes them as Relations. */
  parent_entities?: string[];
  synonym_entities?: string[];
  child_entities?: string[];
}

export interface AidpOntologyRelationAddition {
  relation: "is" | "is-a";
  source_id: string;
  object_id: string;
}

export interface AidpOntologyEntityUpdatePayload {
  display_name?: string;
  description?: string;
  properties?: AidpOntologyEntityProperty[];
  /** Only the edges added by this edit. */
  relation_additions?: AidpOntologyRelationAddition[];
  /** Relation ids removed by this edit. */
  removed_relation_ids?: string[];
}

export interface AidpOntologyBinding {
  od_id: string;
  od_name?: string | null;
  kds_id: string;
  kds_name?: string | null;
  description?: string | null;
}

export interface AidpOntologyBindingListResponse {
  value: AidpOntologyBinding[];
  total_count: number;
  has_more: boolean;
}

export type AidpMetadataFieldType = "string" | "number" | "date";

export interface AidpOntologyMetadataField {
  /** AIDP MetadataId; absent on older responses, which blocks ID-based writes. */
  id?: string | number | null;
  field_name: string;
  field_type: AidpMetadataFieldType;
  column_index?: number | null;
}

export interface AidpOntologyMetadataUnbindSyncResult {
  cleared_rows?: number;
  failed_kds?: string[];
  failed_unbind?: unknown[];
  od_id?: string | number;
  partial_failure?: boolean;
  results?: unknown[];
  status?: string;
  succeeded_unbind?: number;
  total_unbind?: number;
}

export interface AidpOntologyMetadataFieldListResponse {
  value: AidpOntologyMetadataField[];
  total_count: number;
  /** Total before the search filter, used for the field-limit gate. */
  all_count?: number;
  has_more: boolean;
  limit: number;
}

export type AidpRuleLogicalOperator = "and" | "or";
export type AidpRuleEffectMode = "multiply" | "add";
export type AidpRuleFieldTransform = "none" | "linear" | "log";

export interface AidpOntologyRuleCondition {
  field: string;
  operator: string;
  value?: string | number | null;
}

export interface AidpOntologyRuleConditionGroup {
  logical_operator: AidpRuleLogicalOperator;
  conditions: AidpOntologyRuleCondition[];
}

export interface AidpOntologyRuleActionValue {
  effect_mode: AidpRuleEffectMode;
  coefficient?: number | null;
  field?: string | null;
  field_scale?: number | null;
  field_transform?: AidpRuleFieldTransform | null;
  field_range?: [number, number] | null;
}

export interface AidpOntologyRuleJsonEnvelope<T> {
  type: "json";
  value: T;
}

export interface AidpOntologyRule {
  rule_id: string;
  name: string;
  description: string;
  enabled: boolean;
  condition: AidpOntologyRuleJsonEnvelope<AidpOntologyRuleConditionGroup>;
  action: AidpOntologyRuleJsonEnvelope<AidpOntologyRuleActionValue>;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface AidpOntologyRuleListResponse {
  value: AidpOntologyRule[];
  total_count: number;
  has_more: boolean;
  total_reliable: boolean;
}

export interface AidpOntologyRulePayload {
  name: string;
  description: string;
  enabled: boolean;
  condition: AidpOntologyRuleJsonEnvelope<AidpOntologyRuleConditionGroup>;
  action: AidpOntologyRuleJsonEnvelope<AidpOntologyRuleActionValue>;
}

export interface AidpOntologyTask {
  task_id: string | null;
  task_type: string | null;
  status: string | null;
  progress: number | null;
  description: string;
  error_message:
    | string
    | {
        code?: number | string;
        message?: string | null;
        detail?: unknown;
      }
    | null;
  start_time: number | string | null;
  end_time: number | string | null;
}

export interface AidpOntologyTaskListResponse {
  value: AidpOntologyTask[];
  total_count: number;
  task_count: number | null;
  has_more: boolean;
  total_reliable: boolean;
}

export interface AidpOntologyExportPayload {
  include_properties: boolean;
  include_relations: boolean;
  kind: AidpOntologyKind | null;
}

export interface AidpOntologyAsyncAcknowledgment {
  accepted: true;
  task_id: string | null;
  status?: string | null;
}

export interface AidpOntologyImportError {
  index: number | null;
  type: string | null;
  api_name: string | null;
  field?: string;
  /** Stable reason code; the browser translates it before showing the issue. */
  reason?: string;
  /** Interpolation values for the translated reason. */
  params?: Record<string, unknown>;
  /** English fallback for callers that cannot translate the reason. */
  message: string;
}

export interface AidpOntologyImportCounts {
  type_count: number;
  entity_count: number;
  relation_count: number;
}

export interface AidpOntologySyncImportResult {
  accepted: false;
  imported_count: number;
  skipped_count: number;
  failed_count: number;
  relation_imported: number;
  relation_failed: number;
  first_error?: unknown;
  errors: AidpOntologyImportError[];
  counts: AidpOntologyImportCounts;
}

export interface AidpOntologySyncExportResult {
  accepted: false;
  domain_name: string;
  data: Record<string, unknown>;
  filename: string;
}

export type AidpOntologyImportResult =
  | AidpOntologySyncImportResult
  | (AidpOntologyAsyncAcknowledgment & { counts: AidpOntologyImportCounts });

export type AidpOntologyExportResult =
  | AidpOntologySyncExportResult
  | AidpOntologyAsyncAcknowledgment;

/** Client-side preview of an uploaded export file, computed before submit. */
export interface AidpOntologyImportPreview {
  fileName: string;
  domainKey: string | null;
  targetDomainName: string;
  typeCount: number;
  entityCount: number;
  relationCount: number;
  errors: Array<{ field: string; message: string }>;
}

/** Raw JSON value accepted from an exported ontology file. */
export type AidpOntologyJsonDocument = Record<string, unknown>;
