// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { AidpOntologyRelationEndpoint } from "../types/ontology";

export const aidpRelationName = (value: AidpOntologyRelationEndpoint): string =>
  value.display_name || value.api_name || "—";

export const aidpRelationId = (value: AidpOntologyRelationEndpoint): string =>
  String(value.entity_id);

export const aidpRelationLinkId = (
  value: AidpOntologyRelationEndpoint
): string => String(value.relation_id);
