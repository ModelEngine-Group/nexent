# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit tests for conversation knowledge-scope models."""

import pytest
from pydantic import ValidationError

from contracts.knowledge.scope import AidpKnowledgeScopeRequest, AidpMetadataFilterRequest, ConversationKnowledgeScopeRequest, ConversationKnowledgeScopeUpdateRequest, LocalKnowledgeScopeRequest


def test_local_norm_indent_deduplicate_and_reject():
    assert LocalKnowledgeScopeRequest.parse_obj(
        {"mode": "override", "knowledge_ids": [" 1 ", "1", "2"]}
    ).knowledge_ids == ["1", "2"]

    with pytest.raises(ValidationError):
        LocalKnowledgeScopeRequest.parse_obj(
            {"mode": "override", "knowledge_ids": ["", "1"]}
        )
    with pytest.raises(ValidationError):
        LocalKnowledgeScopeRequest.parse_obj(
            {"mode": "override", "knowledge_ids": ["x" * 33]}
        )


def test_local_override_requires_at_least_one_id():
    with pytest.raises(ValidationError):
        LocalKnowledgeScopeRequest.parse_obj({"mode": "override"})

    scope = LocalKnowledgeScopeRequest.parse_obj(
        {"mode": "override", "knowledge_ids": ["kb-1"]}
    )
    assert scope.mode == "override"


def test_local_non_override_rejects_ids():
    with pytest.raises(ValidationError):
        LocalKnowledgeScopeRequest.parse_obj(
            {"mode": "inherit", "knowledge_ids": ["kb-1"]}
        )
    with pytest.raises(ValidationError):
        LocalKnowledgeScopeRequest.parse_obj(
            {"mode": "disabled", "knowledge_ids": ["kb-1"]}
        )


def test_aidp_scope_normalization_and_validation():
    assert AidpKnowledgeScopeRequest.parse_obj(
        {"mode": "override", "kds_ids": [" k1 ", "k1", "k2"]}
    ).kds_ids == ["k1", "k2"]

    with pytest.raises(ValidationError):
        AidpKnowledgeScopeRequest.parse_obj(
            {"mode": "override", "kds_ids": [""]}
        )
    with pytest.raises(ValidationError):
        AidpKnowledgeScopeRequest.parse_obj(
            {"mode": "override", "kds_ids": ["x" * 257]}
        )
    with pytest.raises(ValidationError):
        AidpKnowledgeScopeRequest.parse_obj({"mode": "override"})
    with pytest.raises(ValidationError):
        AidpKnowledgeScopeRequest.parse_obj(
            {"mode": "inherit", "kds_ids": ["k1"]}
        )

    scope = AidpKnowledgeScopeRequest.parse_obj(
        {"mode": "override", "kds_ids": ["k1"]}
    )
    assert scope.mode == "override"
    assert scope.kds_ids == ["k1"]


def test_conversation_scope_rejects_wrong_version():
    with pytest.raises(ValidationError):
        ConversationKnowledgeScopeRequest.parse_obj({"schema_version": 4})


def test_conversation_scope_accepts_metadata_filter():
    scope = ConversationKnowledgeScopeRequest.parse_obj(
        {
            "schema_version": 1,
            "aidp": {
                "mode": "inherit",
                "metadata_filter": {
                    "enabled": True,
                    "match": "any",
                    "conditions": [
                        {"operator": "contains", "value": "合同"},
                        {"operator": "is", "value": "预算.xlsx"},
                    ],
                },
            },
        }
    )

    assert scope.schema_version == 1
    assert scope.aidp.metadata_filter.enabled is True
    assert scope.aidp.metadata_filter.match == "any"
    assert [item.value for item in scope.aidp.metadata_filter.conditions] == [
        "合同",
        "预算.xlsx",
    ]


def test_metadata_filter_rejects_disabled_or_empty_mode():
    with pytest.raises(ValidationError):
        AidpKnowledgeScopeRequest.parse_obj(
            {
                "mode": "disabled",
                "metadata_filter": {
                    "enabled": True,
                    "conditions": [
                        {"operator": "contains", "value": "合同"}
                    ],
                },
            }
        )
    with pytest.raises(ValidationError):
        AidpKnowledgeScopeRequest.parse_obj(
            {"metadata_filter": {"enabled": True}}
        )


def test_metadata_filter_trims_conditions_and_deduplicates():
    filter_value = AidpMetadataFilterRequest.parse_obj(
        {
            "enabled": True,
            "conditions": [
                {"operator": "contains", "value": " 合同 "},
                {"operator": "contains", "value": "合同"},
                {"operator": "starts_with", "value": "预算"},
                {"operator": "ends_with", "value": "xlsx"},
            ],
        }
    )

    assert [item.value for item in filter_value.conditions] == [
        "合同",
        "预算",
        "xlsx",
    ]
    assert [item.operator for item in filter_value.conditions] == [
        "contains",
        "starts_with",
        "ends_with",
    ]


def test_metadata_filter_clears_conditions_when_disabled():
    filter_value = AidpMetadataFilterRequest.parse_obj(
        {
            "enabled": False,
            "conditions": [{"operator": "contains", "value": "合同"}],
        }
    )

    assert filter_value.conditions == []


def test_metadata_filter_rejects_too_many_conditions_or_long_values():
    with pytest.raises(ValidationError):
        AidpMetadataFilterRequest.parse_obj(
            {
                "enabled": True,
                "conditions": [
                    {"operator": "contains", "value": f"file-{index}"}
                    for index in range(21)
                ],
            }
        )
    with pytest.raises(ValidationError):
        AidpMetadataFilterRequest.parse_obj(
            {
                "enabled": True,
                "conditions": [{"operator": "contains", "value": "x" * 257}],
            }
        )


def test_metadata_filter_rejects_unknown_operator():
    with pytest.raises(ValidationError):
        AidpMetadataFilterRequest.parse_obj(
            {
                "enabled": True,
                "conditions": [{"operator": "matches", "value": "合同"}],
            }
        )


@pytest.mark.parametrize("condition", [
    {"field_name": "area", "value": "west"},
    {"field_type": "string", "value": "west"},
    {"field_name": "original_file_name", "field_type": "string", "value": "x"},
    {"field_name": "area", "field_type": "number", "operator": "contains", "value": "1"},
    {"field_name": "count", "field_type": "number", "operator": "=", "value": "NaN"},
    {"field_name": "count", "field_type": "number", "operator": "=", "value": "1e500"},
    {"field_name": "date", "field_type": "date", "operator": "after", "value": "2026-02-29"},
    {"field_name": "date", "field_type": "date", "operator": "after", "value": "20260301"},
])
def test_invalid_ontology_conditions_never_become_filename_filters(condition):
    with pytest.raises(ValidationError):
        AidpMetadataFilterRequest(enabled=True, conditions=[{"operator": "is", **condition}])


def test_metadata_name_byte_limit_matches_agentos():
    from agentos.protocol import ScopedSharedAidpMetadataFilter

    for model in (AidpMetadataFilterRequest, ScopedSharedAidpMetadataFilter):
        for name in ("a" * 64, "中" * 21 + "a"):
            item = {"field_name": name, "field_type": "string", "operator": "is", "value": "x"}
            assert model(enabled=True, conditions=[item]).conditions[0].field_name == name
            with pytest.raises(ValidationError):
                model(enabled=True, conditions=[{**item, "field_name": name + "a"}])


def test_named_conditions_round_trip_through_signed_options_and_fusion_payload():
    from agentos.protocol import ScopedSharedAidpMetadataFilter
    from nexent.core.ext_components.aidp.metadata_filter import build_metadata_condition, normalize_metadata_filter

    conditions = [
        {"operator": "contains", "value": "west"},
        {"field_name": "area", "field_type": "string", "operator": "contains", "value": "west"},
        {"field_name": "告警次数", "field_type": "number", "operator": "=", "value": "0"},
        {"field_name": "day", "field_type": "date", "operator": "after", "value": "2026-12-18"},
    ]
    value = AidpMetadataFilterRequest(enabled=True, match="any", conditions=conditions * 2).model_dump()
    assert value["conditions"] == conditions
    assert ScopedSharedAidpMetadataFilter.model_validate(value).model_dump() == value
    assert build_metadata_condition(normalize_metadata_filter(value)) == {
        "logical_operator": "or",
        "conditions": [
            {"name": "original_file_name", "comparison_operator": "contains", "value": "west"},
            {"name": "area", "comparison_operator": "contains", "value": "west"},
            {"name": "告警次数", "comparison_operator": "=", "value": 0},
            {"name": "day", "comparison_operator": "after", "value": "2026-12-18"},
        ],
    }


@pytest.mark.parametrize(("kind", "op", "value", "wire_op", "wire_value"), [
    ("string", "not_contains", "B", "not contains", "B"),
    ("string", "is_not", "a", "is not", "a"),
    ("string", "starts_with", "a", "start with", "a"),
    ("string", "ends_with", "B", "end with", "B"),
    ("string", "in", ["A", " B "], "in", ["A", "B"]),
    ("string", "not_in", ["A"], "not in", ["A"]),
    ("date", "before", "2026-12-02", "before", "2026-12-02"),
    ("date", "after", "2026-12-19 10:30:15", "after", "2026-12-19 10:30:15"),
    ("number", "=", "+9007199254740993", "=", 9007199254740993),
    ("number", ">", "+1.25", ">", 1.25),
    *[("number", op, "-3.5", op, -3.5) for op in ("=", "!=", "<", "<=", ">", ">=")],
    *[(kind, op, None, op.replace("_", " "), None)
      for kind in ("string", "number", "date") for op in ("empty", "not_empty")],
])
def test_metadata_operator_wire_contract(kind, op, value, wire_op, wire_value):
    from agentos.protocol import ScopedSharedAidpMetadataFilter
    from nexent.core.ext_components.aidp.metadata_filter import build_metadata_condition, normalize_metadata_filter

    condition = {"field_name": "字段", "field_type": kind, "operator": op}
    expected = {"name": "字段", "comparison_operator": wire_op}
    if value is not None:
        condition["value"] = value
        expected["value"] = wire_value
    request = AidpMetadataFilterRequest(enabled=True, conditions=[condition, condition])
    signed = ScopedSharedAidpMetadataFilter.model_validate(request.model_dump())
    assert build_metadata_condition(normalize_metadata_filter(signed.model_dump())) == {
        "logical_operator": "and", "conditions": [expected],
    }


@pytest.mark.parametrize(("kind", "op", "value"), [
    ("string", "in", []), ("string", "not_in", ["a", " "]), ("string", "in", "a,b"),
    ("string", "is", None), ("string", "empty", "x"), ("string", "is", ["x"]),
    ("number", "is", "3"), ("number", "in", ["1"]), ("number", "=", "abc"),
    ("number", "=", "1e500"), ("number", "≥", "2"), ("date", "=", "2026-02-01"),
    ("date", "after", "2026-02-29"), ("date", "before", "1796054400000"),
    ("date", "after", "2026-12-19 10:30:15+08:00"),
    ("number", "=", "0.1234567890123456789"),
])
def test_invalid_filter_values_rejected_before_search(kind, op, value):
    from agentos.protocol import ScopedSharedAidpMetadataFilter
    from nexent.core.ext_components.aidp.metadata_filter import normalize_metadata_filter

    item = {"field_name": "field", "field_type": kind, "operator": op, "value": value}
    request = {"enabled": True, "conditions": [item]}
    with pytest.raises(ValidationError):
        AidpMetadataFilterRequest.model_validate(request)
    with pytest.raises(ValidationError):
        ScopedSharedAidpMetadataFilter.model_validate(request)
    with pytest.raises(ValueError):
        normalize_metadata_filter(request)


def test_unknown_groups_and_fixed_fields_cannot_bypass_filter_contract():
    from nexent.core.ext_components.aidp.metadata_filter import normalize_metadata_filter

    filename = {"operator": "contains", "value": "a"}
    for extra in [
        {"condition_groups": [filename], "conditions": [filename]},
        {"conditions": [{**filename, "conditions": [filename]}]},
        {"conditions": [{**filename, "field_type": "string", "field_name": "uploader"}]},
    ]:
        request = {"enabled": True, **extra}
        with pytest.raises(ValidationError):
            AidpMetadataFilterRequest.model_validate(request)
        with pytest.raises(ValueError):
            normalize_metadata_filter(request)
