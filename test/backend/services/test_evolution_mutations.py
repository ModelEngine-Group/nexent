# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
from types import SimpleNamespace as Row

import pytest

from contracts.errors.exceptions import AppException
from management.services.evolution.mutations import check_approval, revise_content


def test_revision_preserves_field_and_parent():
    change = dict(
        component="tool_config",
        field_path="params.top_k",
        binding_id=2,
        before=1,
        after=2,
        type="integer",
        min=1,
        max=5,
    )
    delta, changes = revise_content(change, [change], 3)
    assert delta["before"] == 2 and changes[0]["before"] == 1
    assert changes[0]["after"] == 3 and change["after"] == 2
    with pytest.raises(AppException):
        revise_content(change, [change], True)


def test_only_complete_validated_candidate_is_approvable():
    row = Row(result="ACCEPTED")
    c = Row(validation={"destination": {"agent_id": 9}, "full": {"report_evaluation_id": 1}})
    check_approval(row, c, {"agent_id": 9})
    for target in ({"agent_id": 7}, None):
        with pytest.raises(AppException):
            check_approval(row, c, target)
    row.result = "REJECTED"
    with pytest.raises(AppException):
        check_approval(row, c, {"agent_id": 9})


def test_scripted_revision_reopens_complete_bundle_without_expanding_permission():
    text = dict(name="fee", description="Fee", content="Calculate fee")
    path = "scripts/main.py"
    script = "import argparse, json\np=argparse.ArgumentParser()\np.add_argument('--data')\nprint(json.loads(p.parse_args().data))"
    bundle = dict(text, content='<use_script path="scripts/main.py" /> Run with --data', files={path: script})
    plain = dict(component="new_skill", before=None, after=text)
    with pytest.raises(AppException):
        revise_content(plain, [plain], bundle)
    delta = dict(plain, after=bundle)
    for bad in (text, dict(bundle, content="no file"), dict(bundle, files={"../test.py": script})):
        with pytest.raises(AppException):
            revise_content(delta, [delta], bad)
    new = dict(bundle, files={path: script + "\nprint(3)"})
    change, updated = revise_content(delta, [delta], new)
    assert change["before"] == bundle and updated == [dict(delta, after=new)]


@pytest.mark.parametrize("body", [
    "print(50)",
    "print(json.loads('{}'))",
    "args = p.parse_args()\nprint(json.loads('{}'))",
    "args = p.parse_args()\nprint(args.data)",
])
def test_script_draft_must_parse_data_as_json(body):
    from contracts.evolution_skill import check_script

    prefix = "import argparse, json\np = argparse.ArgumentParser()\np.add_argument('--data')\n"
    with pytest.raises(ValueError, match="invalid_script_cli"):
        check_script("scripts/fee.py", prefix + body, new=True)
    check_script("scripts/fee.py", prefix + body)
    check_script("scripts/fee.py", prefix + "args = p.parse_args()\nprint(json.loads(args.data))", new=True)
    check_script("scripts/fee.py", prefix.replace("'--data'", "'--data', type=json.loads")
                 + "print(p.parse_args().data)", new=True)
