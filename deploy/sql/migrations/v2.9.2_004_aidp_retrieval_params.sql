-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- Add missing SDK descriptors without changing saved draft or published values.
UPDATE nexent.ag_tool_info_t
SET params = (COALESCE(params::jsonb, '[]'::jsonb) || '[
  {
    "name": "rerank_method",
    "type": "string",
    "description": "Fusion rerank methods: doc_name, ontology_entity_enhance, ontology_rule_enhance, pipe-separated",
    "description_zh": "本体增强检索方式：文件名、实体、规则，可用竖线分隔组合",
    "default": "",
    "optional": true
  }
]'::jsonb)::json
WHERE source = 'local'
  AND delete_flag = 'N'
  AND name IN ('aidp_search', 'ind_aidp_search')
  AND (params IS NULL OR jsonb_typeof(params::jsonb) = 'array')
  AND NOT (COALESCE(params::jsonb, '[]'::jsonb) @> '[{"name":"rerank_method"}]'::jsonb);

UPDATE nexent.ag_tool_info_t
SET params = (COALESCE(params::jsonb, '[]'::jsonb) || '[
  {
    "name": "with_logic_chain",
    "type": "boolean",
    "description": "Return the retrieval trace graph",
    "description_zh": "返回检索溯源子图",
    "default": false,
    "optional": true
  }
]'::jsonb)::json
WHERE source = 'local'
  AND delete_flag = 'N'
  AND name IN ('aidp_search', 'ind_aidp_search')
  AND (params IS NULL OR jsonb_typeof(params::jsonb) = 'array')
  AND NOT (COALESCE(params::jsonb, '[]'::jsonb) @> '[{"name":"with_logic_chain"}]'::jsonb);
