# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Guardrail action contracts exposed to the creator and accepted by saving."""

import ast
import re
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from contracts.nl2agent.configuration import GuardrailPatch, PermissionPatch
from contracts.system.tag import AuthenticatedCaller
from permission.authorization.grants import GrantScope, ResourceType, get_grant_config
from management.services.agent.nl2agent import configuration as service
from management.services.agent.nl2agent.tools import SAVE_CONFIGURATION_DESCRIPTION


@pytest.mark.parametrize("severity", ["block", "mask", "pass"])
async def test_guardrail_actions_save_and_preserve_unrequested_settings(mocker, severity):
    draft = {"verification_config": {
        "enabled": True, "max_final_rounds": 4,
        "guardrail_config": {"enabled": False, "rules": [
            {"name": "existing", "pattern": "old", "severity": "mask"},
        ]},
    }}
    mocker.patch.object(service, "_draft", return_value=draft)
    write = mocker.patch.object(service, "update_agent_draft_fields", return_value=1)
    fields = await service.save_configuration(AuthenticatedCaller("user", "tenant"), 1, "guardrails", {
        "enabled": True, "upsert_rules": [{"name": "pii", "pattern": "password", "severity": severity}],
    })
    assert fields == ["verification_config"]
    verification = write.call_args.args[2]["verification_config"]
    assert verification["enabled"] and verification["max_final_rounds"] == 4
    assert verification["guardrail_config"]["enabled"]
    assert verification["guardrail_config"]["rules"] == [
        {"name": "existing", "pattern": "old", "severity": "mask"},
        {"name": "pii", "pattern": "password", "severity": severity},
    ]


@pytest.mark.parametrize("extra", [
    {"severity": "error"}, {"severity": "high"}, {"action": "block"}, {"enabled": True},
])
async def test_invalid_guardrail_rule_never_reads_or_writes(mocker, extra):
    read = mocker.patch.object(service, "_draft")
    write = mocker.patch.object(service, "update_agent_draft_fields")
    with pytest.raises(ValidationError):
        await service.save_configuration(AuthenticatedCaller("user", "tenant"), 1, "guardrails", {
            "upsert_rules": [{"name": "pii", "pattern": "password", **extra}],
        })
    read.assert_not_called()
    write.assert_not_called()


def test_creator_contract_documents_actions_and_valid_examples():
    root = Path(__file__).resolve().parents[3]
    descriptions = [SAVE_CONFIGURATION_DESCRIPTION]
    for locale in ("zh", "en"):
        prompt = root / "sdk/nexent/core/prompts" / locale / "meta/nl2agent.yaml"
        descriptions.append(str(yaml.safe_load(prompt.read_text(encoding="utf-8"))))
    for description in descriptions:
        for token in ("block", "mask", "pass", "severity", "upsert_rules", "enabled", "error/high"):
            assert token in description
    example = SAVE_CONFIGURATION_DESCRIPTION.split("Example: ", 1)[1].split(". Only", 1)[0]
    call = ast.parse(f"save({example})", mode="eval").body
    arguments = {item.arg: ast.literal_eval(item.value) for item in call.keywords}
    assert arguments["section"] == "guardrails"
    validated = GuardrailPatch.model_validate(arguments["changes"])
    assert validated.enabled and validated.upsert_rules[0].severity == "block"


def _documented_permissions_line(locale):
    root = Path(__file__).resolve().parents[3]
    prompt = root / "sdk/nexent/core/prompts" / locale / "meta/nl2agent.yaml"
    documented = [
        line for line in prompt.read_text(encoding="utf-8").splitlines()
        if line.lstrip().startswith("- permissions")
    ]
    assert len(documented) == 1
    return documented[0]


def _documented_grant(shape):
    """Turn the documented ``{scope: "groups", items: [{group_id, action}]}`` into a real grant.

    A bare name in key position is the key itself; in value position it stands
    for a sample value of that key.
    """
    samples = {"group_id": 7, "action": "view"}

    def value(node):
        if isinstance(node, ast.Name):
            return samples[node.id]
        if isinstance(node, ast.Dict):
            return {key.id if isinstance(key, ast.Name) else value(key): value(item) for key, item in zip(node.keys, node.values)}
        if isinstance(node, ast.List):
            return [value(item) for item in node.elts]
        if isinstance(node, ast.Set):
            # ``{group_id, action}`` lists the keys of an item.
            return {item.id: samples[item.id] for item in node.elts}
        return ast.literal_eval(node)

    return value(ast.parse(shape, mode="eval").body)


@pytest.mark.parametrize("locale", ["zh", "en"])
def test_creator_contract_documents_the_grant_of_the_permissions_section(locale):
    """The permissions section names the fields the save contract accepts, and no legacy group column."""
    line = _documented_permissions_line(locale)
    shape = re.search(r'\{scope: "groups", items: \[\{group_id, action\}\]\}', line)
    assert shape, line
    # The documented shape carries exactly the keys the request contract accepts.
    patch = PermissionPatch.model_validate({"grant": _documented_grant(shape.group())})
    assert patch.grant.scope == GrantScope.GROUPS
    assert [(item.group_id, item.action) for item in patch.grant.items] == [(7, "view")]
    for field in ("is_main_agent", "is_a2a"):
        assert field in line
    for legacy in ("group_ids", "ingroup_permission"):
        assert legacy not in line
    # Every action of the Agent grant is documented, and no other one is offered.
    actions = {option.code.value for option in get_grant_config(ResourceType.AGENT).actions}
    assert set(re.findall(r"\b(view|edit|use)\b", line)) == actions


@pytest.mark.parametrize(
    "locale,removal,replacement",
    [
        ("en", "an empty items list removes every group grant", "Send the complete grant each time"),
        ("zh", "items 传空列表表示删除全部用户组授权", "每次提交完整授权，它会整体替换原有授权"),
    ],
)
def test_creator_contract_explains_that_a_grant_replaces_the_previous_one(locale, removal, replacement):
    """The Creator is told that a grant is sent whole, so it never sends a partial grant as an addition."""
    line = _documented_permissions_line(locale)

    assert removal in line
    assert replacement in line
