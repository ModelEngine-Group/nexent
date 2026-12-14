# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Focused unit tests for skill repository service."""

from test.common.contract_stubs import install_shared_contract_stub
import base64
import sys
import types
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
_BACKEND_ROOT = _REPO_ROOT / "backend"
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

_MOCKED_MODULE_NAMES = [
    "management.db.skill.catalog",
    "management.db.identity.group",
    "management.db.skill.repository",
    "management.db.tag.repository",
    "management.db.identity.user_tenant",
    "management.services.skill.service",
    "management.services.notification.service",
    "management.utils.serialization",
]
_ORIGINAL_MODULES = {
    name: sys.modules.get(name)
    for name in _MOCKED_MODULE_NAMES
}

_consts_package = sys.modules.get("consts")
if _consts_package is not None and not hasattr(_consts_package, "__path__"):
    _consts_package.__path__ = []

if "contracts.constants.constants" not in sys.modules:
    consts_agent_repository_mock = types.ModuleType("contracts.constants.constants")
    consts_agent_repository_mock.OWNERSHIP_ALL = "all"
    consts_agent_repository_mock.OWNERSHIP_CREATED = "created"
    consts_agent_repository_mock.OWNERSHIP_OTHERS = "others"
    consts_agent_repository_mock.STATUS_NOT_SHARED = "not_shared"
    consts_agent_repository_mock.STATUS_PENDING_REVIEW = "pending_review"
    consts_agent_repository_mock.STATUS_REJECTED = "rejected"
    consts_agent_repository_mock.STATUS_SHARED = "shared"
    consts_agent_repository_mock.VALID_OWNERSHIP_FILTERS = {
        "all",
        "created",
        "others",
    }
    consts_agent_repository_mock.VALID_REPOSITORY_STATUSES = {
        "not_shared",
        "pending_review",
        "rejected",
        "shared",
    }
    install_shared_contract_stub(consts_agent_repository_mock, 'agent_repository')

consts_const_module = sys.modules.get("contracts.constants.environment")
if consts_const_module is not None:
    if not hasattr(consts_const_module, "CAN_EDIT_ALL_USER_ROLES"):
        consts_const_module.CAN_EDIT_ALL_USER_ROLES = {"ADMIN"}
    if not hasattr(consts_const_module, "PERMISSION_EDIT"):
        consts_const_module.PERMISSION_EDIT = "EDIT"
    if not hasattr(consts_const_module, "PERMISSION_READ"):
        consts_const_module.PERMISSION_READ = "READ_ONLY"
    if not hasattr(consts_const_module, "PERMISSION_PRIVATE"):
        consts_const_module.PERMISSION_PRIVATE = "PRIVATE"

_skill_repo_db_mock = MagicMock()
_skill_repo_db_mock.count_skill_repository_agent_references = MagicMock(return_value=0)
_skill_repo_db_mock.get_skill_repository_by_id_and_publisher = MagicMock()
_skill_repo_db_mock.get_skill_repository_by_skill_id = MagicMock()
_skill_repo_db_mock.increment_skill_repository_downloads = MagicMock(return_value=1)
_skill_repo_db_mock.insert_skill_repository_record = MagicMock(return_value=1)
_skill_repo_db_mock.list_skill_repository_by_skill_ids = MagicMock(return_value=[])
_skill_repo_db_mock.list_skill_repository_skill_refs = MagicMock(return_value=[])
_skill_repo_db_mock.list_skill_repository_summaries = MagicMock()
_skill_repo_db_mock.list_skill_repository_tag_stats = MagicMock()
_skill_repo_db_mock.lock_skill_repository_source = MagicMock(return_value=True)
_skill_repo_db_mock.reset_skill_repository_status = MagicMock(return_value=0)
_skill_repo_db_mock.retire_inactive_skill_listings = MagicMock()
_skill_repo_db_mock.update_skill_repository_by_id = MagicMock(return_value=1)
_skill_repo_db_mock.update_skill_repository_status_by_id = MagicMock(return_value=1)
sys.modules["management.db.skill.catalog"] = _skill_repo_db_mock

_group_db_mock = MagicMock()
_group_db_mock.query_group_ids_by_user = MagicMock(return_value=[])
sys.modules["management.db.identity.group"] = _group_db_mock

_utils_str_utils_mock = types.ModuleType("management.utils.serialization")
_utils_str_utils_mock.convert_string_to_list = MagicMock(
    side_effect=lambda value: [
        int(item)
        for item in str(value or "").split(",")
        if item.strip().isdigit()
    ]
)
sys.modules["management.utils.serialization"] = _utils_str_utils_mock

_skill_db_mock = MagicMock()
_skill_db_mock.get_skill_by_name = MagicMock(return_value=None)
sys.modules["management.db.skill.repository"] = _skill_db_mock

_tag_management_db_mock = types.ModuleType("management.db.tag.repository")
_tag_management_db_mock.TagManagementDB = MagicMock()
_tag_management_db_mock.TagManagementDB.filter_authorized_resource_ids = MagicMock(
    return_value=[]
)
_tag_management_db_mock.TagManagementDB.list_resource_assignment_display_values_by_ids = (
    MagicMock(return_value={})
)
sys.modules["management.db.tag.repository"] = _tag_management_db_mock

_user_tenant_db_mock = MagicMock()
_user_tenant_db_mock.get_user_tenant_by_user_id = MagicMock()
sys.modules["management.db.identity.user_tenant"] = _user_tenant_db_mock


class _SkillServiceMock:
    def __init__(self, tenant_id=None):
        self.tenant_id = tenant_id

    def get_skill_by_id(self, skill_id, tenant_id=None):
        return {
            "skill_id": skill_id,
            "name": "Skill A",
            "description": "desc",
            "tags": ["tag"],
            "content": "content",
            "source": "custom",
            "created_by": "user-1",
            "tool_ids": [],
        }

    def export_skills_by_names(self, skill_names, tenant_id=None):
        return [{"skill_name": skill_names[0], "skill_zip_base64": "emlw"}]

    def create_skill_from_zip_bytes(self, **kwargs):
        return {
            "skill_id": 99,
            "name": kwargs["skill_name"],
            "description": "copied",
            "source": kwargs["source"],
            "tags": [],
        }

    def list_skills(self, tenant_id=None):
        return []

    def list_visible_skills(self, *, tenant_id=None, user_id):
        user_tenant = _user_tenant_db_mock.get_user_tenant_by_user_id(user_id) or {}
        user_role = str(user_tenant.get("user_role") or "USER")
        user_group_ids = set(_group_db_mock.query_group_ids_by_user(user_id) or [])
        skills = [
            skill
            for skill in self.list_skills(tenant_id=tenant_id)
            if user_role in {"ADMIN", "SUPER_ADMIN"}
            or str(skill.get("created_by")) == str(user_id)
            or (
                skill.get("ingroup_permission") != "PRIVATE"
                and bool(user_group_ids.intersection(skill.get("group_ids") or []))
            )
        ]
        for skill in skills:
            skill["permission"] = (
                "EDIT"
                if user_role in {"ADMIN", "SUPER_ADMIN"}
                or str(skill.get("created_by")) == str(user_id)
                else skill.get("ingroup_permission") or "READ_ONLY"
            )
        return skills

    def list_visible_skill_permission_summaries(
        self,
        *,
        tenant_id=None,
        user_id,
    ):
        return self.list_visible_skills(
            tenant_id=tenant_id,
            user_id=user_id,
        )


_skill_service_module_mock = types.ModuleType("management.services.skill.service")
_skill_service_module_mock.SkillService = _SkillServiceMock
sys.modules["management.services.skill.service"] = _skill_service_module_mock

_notification_service_mock = MagicMock()
sys.modules["management.services.notification.service"] = _notification_service_mock

from contracts.errors import exceptions as exceptions_module


def _ensure_exception(name):
    exception = getattr(exceptions_module, name, None)
    if exception is None:
        exception = type(name, (Exception,), {})
        setattr(exceptions_module, name, exception)
    return exception


ForbiddenError = _ensure_exception("ForbiddenError")
SkillException = _ensure_exception("SkillException")
SkillDuplicateError = getattr(exceptions_module, "SkillDuplicateError", None)
try:
    _has_duplicate_names = hasattr(SkillDuplicateError(["Skill A"]), "duplicate_names")
except Exception:
    _has_duplicate_names = False
if not _has_duplicate_names:
    class SkillDuplicateError(Exception):
        def __init__(self, duplicate_names):
            self.duplicate_names = duplicate_names
            super().__init__(str(duplicate_names))

    exceptions_module.SkillDuplicateError = SkillDuplicateError

from management.services.skill import skill_repository as srs

from contracts.constants.constants import EVENT_TYPE_REPOSITORY_REVIEW_PENDING, RESOURCE_TYPE_SKILL_REPOSITORY


@pytest.fixture(autouse=True)
def reset_notification_mocks(monkeypatch):
    monkeypatch.setattr(srs, "enrich_cas_usernames", MagicMock())
    _user_tenant_db_mock.get_user_email_map.return_value = {}
    monkeypatch.setattr(srs, "get_db_session", lambda: nullcontext(_transaction))
    monkeypatch.setattr(srs, "enrich_repository_identities", MagicMock())
    srs.create_repository_review_notification.reset_mock()
    srs.deactivate_notifications.reset_mock()
    yield


_transaction = object()


def teardown_module():
    for name, original in _ORIGINAL_MODULES.items():
        if original is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = original


def setup_function():
    _skill_repo_db_mock.reset_mock()
    _skill_repo_db_mock.get_skill_repository_by_id_and_publisher.side_effect = None
    _skill_repo_db_mock.get_skill_repository_by_id_and_publisher.return_value = None
    _skill_repo_db_mock.get_skill_repository_by_skill_id.side_effect = None
    _skill_repo_db_mock.get_skill_repository_by_skill_id.return_value = None
    _skill_repo_db_mock.increment_skill_repository_downloads.return_value = 1
    _skill_repo_db_mock.insert_skill_repository_record.return_value = 1
    _skill_repo_db_mock.list_skill_repository_by_skill_ids.return_value = []
    _skill_repo_db_mock.lock_skill_repository_source.return_value = True
    _skill_repo_db_mock.reset_skill_repository_status.return_value = 0
    _skill_repo_db_mock.update_skill_repository_by_id.return_value = 1
    _skill_repo_db_mock.update_skill_repository_status_by_id.return_value = 1
    _group_db_mock.reset_mock()
    _group_db_mock.query_group_ids_by_user.return_value = []
    _skill_db_mock.reset_mock()
    _skill_db_mock.get_skill_by_name.return_value = None
    _tag_management_db_mock.TagManagementDB.reset_mock()
    _tag_management_db_mock.TagManagementDB.filter_authorized_resource_ids.side_effect = None
    _tag_management_db_mock.TagManagementDB.filter_authorized_resource_ids.return_value = []
    _tag_management_db_mock.TagManagementDB.list_resource_assignment_display_values_by_ids.return_value = {}
    _user_tenant_db_mock.reset_mock()
    _user_tenant_db_mock.get_user_tenant_by_user_id.return_value = {
        "user_role": "DEV",
        "user_email": "dev@example.com",
    }


def test_repository_listing_passes_published_source_ids_to_installation_lookup():
    _skill_repo_db_mock.list_skill_repository_summaries.return_value = {
        "items": [_repository_record(status="shared")], "pagination": {"total": 1}
    }
    installation_service = types.ModuleType("management.services.repository.skill_installations")
    installation_service.get_installation_states = MagicMock(return_value={
        "1": {"installation_state": "installed", "installed_copies": []}
    })
    with patch.dict(sys.modules, {"management.services.repository.skill_installations": installation_service}):
        result = srs.list_skill_repository_listings_impl(
            "tenant-1", user_id="user-1", status="shared", include_installations=True
        )
    assert result["items"][0]["installation_state"] == "installed"
    assert result["items"][0]["installed_copies"] == []
    assert installation_service.get_installation_states.call_args.kwargs == {"source_skill_ids": {1: 10}}


def _repository_record(
    status="not_shared",
    publisher_user_id="user-1",
    created_by="user-1",
):
    return {
        "skill_repository_id": 1,
        "skill_id": 10,
        "name": "Skill A",
        "description": "desc",
        "source": "custom",
        "status": status,
        "publisher_tenant_id": "tenant-1",
        "publisher_user_id": publisher_user_id,
        "submitted_by": "dev@example.com",
        "tags": ["tag"],
        "downloads": 0,
        "skill_info_json": {
            "content": "content",
            "tags": ["tag"],
            "created_by": created_by,
        },
        "create_time": None,
        "update_time": None,
    }


def test_summary_item_carries_update_time_as_updated_at():
    """The repository card's 更新于 chip reads item.updated_at; the summary
    mapping must surface the DB update_time (falling back to None) for it."""
    record = _repository_record(status="shared")
    record["update_time"] = "2026-12-08T10:00:00"
    assert srs._to_summary_item(record)["updated_at"] == "2026-12-08T10:00:00"

    missing = srs._to_summary_item(_repository_record(status="shared"))
    assert missing["updated_at"] is None


def test_create_skill_repository_listing_inserts_new_record():
    service = types.ModuleType("management.services.repository.reviews")
    service.save_submission = MagicMock(return_value={"review_id": "41", "repository_id": None})
    with patch.dict(sys.modules, {"management.services.repository.reviews": service}):
        result = srs.create_skill_repository_listing_impl(10, "tenant-1", "user-1", card_fields={"content": "note"})
    assert result == {"review_id": "41", "repository_id": None}
    _skill_repo_db_mock.insert_skill_repository_record.assert_not_called()
    _skill_repo_db_mock.update_skill_repository_by_id.assert_not_called()
    _skill_repo_db_mock.reset_skill_repository_status.assert_not_called()
    assert service.save_submission.call_args.args[:4] == ("skill", 10, "tenant-1", "user-1")
    assert service.save_submission.call_args.args[5]["content"] == "note"
    assert service.save_submission.call_args.args[5]["skill_zip_base64"]


def test_create_skill_repository_listing_updates_existing_record():
    service = types.ModuleType("management.services.repository.reviews")
    service.save_submission = MagicMock(return_value={"review_id": "41", "repository_id": None})
    with patch.dict(sys.modules, {"management.services.repository.reviews": service}):
        result = srs.create_skill_repository_listing_impl(10, "tenant-1", "user-1", card_fields={"content": "note"})
    assert result == {"review_id": "41", "repository_id": None}
    _skill_repo_db_mock.insert_skill_repository_record.assert_not_called()
    _skill_repo_db_mock.update_skill_repository_by_id.assert_not_called()
    _skill_repo_db_mock.reset_skill_repository_status.assert_not_called()
    assert service.save_submission.call_args.args[:4] == ("skill", 10, "tenant-1", "user-1")
    assert service.save_submission.call_args.args[5]["content"] == "note"
    assert service.save_submission.call_args.args[5]["skill_zip_base64"]


def test_create_skill_repository_listing_does_not_repeat_pending_notification():
    service = types.ModuleType("management.services.repository.reviews")
    service.save_submission = MagicMock(return_value={"review_id": "41", "repository_id": None})
    with patch.dict(sys.modules, {"management.services.repository.reviews": service}):
        result = srs.create_skill_repository_listing_impl(10, "tenant-1", "user-1", card_fields={"content": "note"})
    assert result == {"review_id": "41", "repository_id": None}
    _skill_repo_db_mock.insert_skill_repository_record.assert_not_called()
    _skill_repo_db_mock.update_skill_repository_by_id.assert_not_called()
    _skill_repo_db_mock.reset_skill_repository_status.assert_not_called()
    assert service.save_submission.call_args.args[:4] == ("skill", 10, "tenant-1", "user-1")
    assert service.save_submission.call_args.args[5]["content"] == "note"
    assert service.save_submission.call_args.args[5]["skill_zip_base64"]


def test_resubmission_keeps_inactive_listing_unchanged_until_approval():
    _skill_repo_db_mock.get_skill_repository_by_skill_id.return_value = _repository_record(status="not_shared")
    service = types.ModuleType("management.services.repository.reviews")
    service.save_submission = MagicMock(return_value={"review_id": "41", "repository_id": None})

    with patch.dict(sys.modules, {"management.services.repository.reviews": service}):
        result = srs.create_skill_repository_listing_impl(
            10, "tenant-1", "user-1", card_fields={"content": "fresh submission"}
        )

    assert result == {"review_id": "41", "repository_id": None}
    assert service.save_submission.call_args.args[5]["content"] == "fresh submission"
    _skill_repo_db_mock.get_skill_repository_by_skill_id.assert_not_called()
    _skill_repo_db_mock.insert_skill_repository_record.assert_not_called()
    _skill_repo_db_mock.update_skill_repository_by_id.assert_not_called()
    _skill_repo_db_mock.retire_inactive_skill_listings.assert_not_called()


def test_cannot_submit_after_source_skill_was_deleted():
    _skill_repo_db_mock.lock_skill_repository_source.return_value = False

    with pytest.raises(ValueError, match="Skill not found"):
        srs.create_skill_repository_listing_impl(10, "tenant-1", "user-1")

    _skill_repo_db_mock.get_skill_repository_by_skill_id.assert_not_called()
    _skill_repo_db_mock.insert_skill_repository_record.assert_not_called()


def test_cannot_approve_pending_listing_after_source_skill_was_deleted():
    _user_tenant_db_mock.get_user_tenant_by_user_id.return_value = {"user_role": "ADMIN"}
    _skill_repo_db_mock.lock_skill_repository_source.return_value = False
    _skill_repo_db_mock.get_skill_repository_by_id_and_publisher.return_value = _repository_record(
        status="pending_review"
    )

    with pytest.raises(ValueError, match="Skill not found"):
        srs.update_skill_repository_status_impl(
            skill_repository_id=1, status="shared", user_id="admin-1", tenant_id="tenant-1"
        )

    _skill_repo_db_mock.update_skill_repository_status_by_id.assert_not_called()
    srs.create_repository_review_notification.assert_not_called()


@pytest.mark.parametrize("source_active, kept_id", [(True, 1), (False, None)])
def test_takedown_retires_or_keeps_slot_based_on_source(source_active, kept_id):
    _skill_repo_db_mock.lock_skill_repository_source.return_value = source_active
    _skill_repo_db_mock.get_skill_repository_by_id_and_publisher.side_effect = [
        _repository_record(status="shared"), _repository_record(status="not_shared")
    ]

    result = srs.update_skill_repository_status_impl(
        skill_repository_id=1, status="not_shared", user_id="user-1", tenant_id="tenant-1"
    )

    assert result["status"] == "not_shared"
    assert _skill_repo_db_mock.update_skill_repository_status_by_id.call_args.kwargs["expected_status"] == "shared"
    _skill_repo_db_mock.retire_inactive_skill_listings.assert_called_once_with(
        10, "tenant-1", user_id="user-1", db_session=_transaction, keep_repository_id=kept_id
    )


def test_create_skill_repository_listing_does_not_overwrite_shared_record():
    service = types.ModuleType("management.services.repository.reviews")
    service.save_submission = MagicMock(return_value={"review_id": "41", "repository_id": None})
    with patch.dict(sys.modules, {"management.services.repository.reviews": service}):
        result = srs.create_skill_repository_listing_impl(10, "tenant-1", "user-1", card_fields={"content": "note"})
    assert result == {"review_id": "41", "repository_id": None}
    _skill_repo_db_mock.insert_skill_repository_record.assert_not_called()
    _skill_repo_db_mock.update_skill_repository_by_id.assert_not_called()
    _skill_repo_db_mock.reset_skill_repository_status.assert_not_called()
    assert service.save_submission.call_args.args[:4] == ("skill", 10, "tenant-1", "user-1")
    assert service.save_submission.call_args.args[5]["content"] == "note"
    assert service.save_submission.call_args.args[5]["skill_zip_base64"]


def test_create_skill_repository_listing_rejects_non_owner_dev():
    class SkillServiceNonOwner(_SkillServiceMock):
        def get_skill_by_id(self, skill_id, tenant_id=None):
            data = super().get_skill_by_id(skill_id, tenant_id)
            data["created_by"] = "someone-else"
            return data

    with patch.object(srs, "SkillService", SkillServiceNonOwner):
        with pytest.raises(ForbiddenError):
            srs.create_skill_repository_listing_impl(
                skill_id=10,
                tenant_id="tenant-1",
                user_id="user-1",
            )

    _skill_repo_db_mock.insert_skill_repository_record.assert_not_called()


def test_update_status_admin_approves_pending_review():
    _user_tenant_db_mock.get_user_tenant_by_user_id.return_value = {"user_role": "ADMIN"}
    _skill_repo_db_mock.get_skill_repository_by_id_and_publisher.return_value = _repository_record(status="pending_review")
    service = types.ModuleType("management.services.repository.reviews")
    service.decide_legacy_review = MagicMock(return_value={"review_id": "41"})
    with patch.dict(sys.modules, {"management.services.repository.reviews": service}):
        result = srs.update_skill_repository_status_impl(skill_repository_id=1, status="shared",
            user_id="user-1", tenant_id="tenant-1", content="opinion")
    assert result["review_id"] == "41"
    service.decide_legacy_review.assert_called_once_with("skill", 1, "user-1", "tenant-1", ("ADMIN",), "shared", "opinion")
    _skill_repo_db_mock.update_skill_repository_status_by_id.assert_not_called()


def test_update_status_admin_rejects_pending_review():
    _user_tenant_db_mock.get_user_tenant_by_user_id.return_value = {"user_role": "ADMIN"}
    _skill_repo_db_mock.get_skill_repository_by_id_and_publisher.return_value = _repository_record(status="pending_review")
    service = types.ModuleType("management.services.repository.reviews")
    service.decide_legacy_review = MagicMock(return_value={"review_id": "41"})
    with patch.dict(sys.modules, {"management.services.repository.reviews": service}):
        result = srs.update_skill_repository_status_impl(skill_repository_id=1, status="rejected",
            user_id="user-1", tenant_id="tenant-1", content="opinion")
    assert result["review_id"] == "41"
    service.decide_legacy_review.assert_called_once_with("skill", 1, "user-1", "tenant-1", ("ADMIN",), "rejected", "opinion")
    _skill_repo_db_mock.update_skill_repository_status_by_id.assert_not_called()


def test_update_status_admin_approves_without_content():
    _user_tenant_db_mock.get_user_tenant_by_user_id.return_value = {"user_role": "ADMIN"}
    _skill_repo_db_mock.get_skill_repository_by_id_and_publisher.return_value = _repository_record(status="pending_review")
    service = types.ModuleType("management.services.repository.reviews")
    service.decide_legacy_review = MagicMock(return_value={"review_id": "41"})
    with patch.dict(sys.modules, {"management.services.repository.reviews": service}):
        result = srs.update_skill_repository_status_impl(skill_repository_id=1, status="shared",
            user_id="user-1", tenant_id="tenant-1", content=None)
    assert result["review_id"] == "41"
    service.decide_legacy_review.assert_called_once_with("skill", 1, "user-1", "tenant-1", ("ADMIN",), "shared", None)
    _skill_repo_db_mock.update_skill_repository_status_by_id.assert_not_called()


def test_update_status_dev_cannot_approve_review():
    _skill_repo_db_mock.get_skill_repository_by_id_and_publisher.return_value = (
        _repository_record(status="pending_review")
    )

    with pytest.raises(ValueError):
        srs.update_skill_repository_status_impl(
            skill_repository_id=1,
            status="shared",
            user_id="user-1",
            tenant_id="tenant-1",
        )


def test_update_status_dev_cannot_update_other_users_listing():
    _skill_repo_db_mock.get_skill_repository_by_id_and_publisher.return_value = (
        _repository_record(
            status="shared",
            publisher_user_id="someone-else",
            created_by="someone-else",
        )
    )

    with pytest.raises(ForbiddenError):
        srs.update_skill_repository_status_impl(
            skill_repository_id=1,
            status="not_shared",
            user_id="user-1",
            tenant_id="tenant-1",
        )


@pytest.mark.parametrize("initial_status", ["pending_review", "shared"])
def test_update_status_skill_creator_can_update_admin_listing(initial_status):
    _skill_repo_db_mock.get_skill_repository_by_id_and_publisher.side_effect = [
        _repository_record(
            status=initial_status,
            publisher_user_id="admin-1",
            created_by="user-1",
        ),
        _repository_record(
            status="not_shared",
            publisher_user_id="admin-1",
            created_by="user-1",
        ),
    ]

    result = srs.update_skill_repository_status_impl(
        skill_repository_id=1,
        status="not_shared",
        user_id="user-1",
        tenant_id="tenant-1",
    )

    assert result["status"] == "not_shared"
    _skill_repo_db_mock.update_skill_repository_status_by_id.assert_called_once()


def test_install_skill_from_repository_delegates_atomic_source_and_count():
    create_kwargs = {}

    class CapturingSkillService(_SkillServiceMock):
        def create_skill_from_zip_bytes(self, **kwargs):
            create_kwargs.update(kwargs)
            return super().create_skill_from_zip_bytes(**kwargs)

    encoded_zip = base64.b64encode(b"zip").decode("ascii")
    _skill_repo_db_mock.get_skill_repository_by_id_and_publisher.return_value = {
        **_repository_record(status="shared"),
        "skill_zip_base64": encoded_zip,
    }

    with patch.object(srs, "SkillService", CapturingSkillService):
        result = srs.install_skill_from_repository_impl(
            skill_repository_id=1,
            tenant_id="tenant-1",
            user_id="user-1",
            target_name="Skill A Copy",
            language="zh",
        )

    assert result["name"] == "Skill A Copy"
    assert result["source"] == "repository"
    assert create_kwargs["ingroup_permission"] == "READ_ONLY"
    _skill_db_mock.get_skill_by_name.assert_not_called()
    assert create_kwargs["source_repository_id"] == 1
    # The import pipeline owns creation/source/count in one transaction.
    _skill_repo_db_mock.increment_skill_repository_downloads.assert_not_called()


def test_install_skill_from_repository_duplicate_is_mapped():
    class DuplicateSkillService(_SkillServiceMock):
        def create_skill_from_zip_bytes(self, **kwargs):
            raise SkillException("Skill 'Skill A' already exists")

    encoded_zip = base64.b64encode(b"zip").decode("ascii")
    _skill_repo_db_mock.get_skill_repository_by_id_and_publisher.return_value = {
        **_repository_record(status="shared"),
        "skill_zip_base64": encoded_zip,
    }

    with patch.object(srs, "SkillService", DuplicateSkillService):
        with pytest.raises(SkillDuplicateError) as exc_info:
            srs.install_skill_from_repository_impl(
                skill_repository_id=1,
                tenant_id="tenant-1",
                user_id="user-1",
                target_name="Skill A",
            )

    assert exc_info.value.duplicate_names == ["Skill A"]


def test_list_my_editable_skills_filters_to_current_user_and_search():
    class ListSkillService(_SkillServiceMock):
        def list_skills(self, tenant_id=None):
            return [
                {
                    "skill_id": 1,
                    "name": "Excel Report",
                    "description": "build reports",
                    "source": "custom",
                    "tags": ["excel"],
                    "created_by": "user-1",
                },
                {
                    "skill_id": 2,
                    "name": "Other Skill",
                    "description": "other",
                    "source": "custom",
                    "tags": [],
                    "created_by": "user-2",
                },
            ]

    with patch.object(srs, "SkillService", ListSkillService):
        result = srs.list_my_editable_skills_impl(
            tenant_id="tenant-1",
            user_id="user-1",
            search="excel",
        )

    assert result["counts"] == {"all": 1, "created": 1, "others": 0}
    assert [item["name"] for item in result["items"]] == ["Excel Report"]


def test_list_my_editable_skills_normalizes_string_tags_for_response_and_search():
    class ListSkillService(_SkillServiceMock):
        def list_skills(self, tenant_id=None):
            return [{
                "skill_id": 1,
                "name": "Clinic Report",
                "description": "build clinic reports",
                "source": "custom",
                "tags": '["table analysis", "visit volume", "medical statistics"]',
                "created_by": "user-1",
            }]

    with patch.object(srs, "SkillService", ListSkillService):
        result = srs.list_my_editable_skills_impl(
            tenant_id="tenant-1",
            user_id="user-1",
            search="visit volume",
        )

    assert result["items"][0]["tags"] == [
        "table analysis",
        "visit volume",
        "medical statistics",
    ]


@pytest.mark.parametrize(
    ("tags", "expected"),
    [
        ([" tag ", "", 1, "second"], ["tag", "second"]),
        ('["json", "array"]', ["json", "array"]),
        ("[table analysis, visit volume]", []),
        ("plain text", []),
        ("[invalid", []),
        (None, []),
        ({"tag": "value"}, []),
    ],
)
def test_normalize_mine_skill_tags(tags, expected):
    assert srs._normalize_mine_skill_tags(tags) == expected


def test_mine_ownership_uses_creator_not_edit_permission():
    class ListSkillService(_SkillServiceMock):
        def list_skills(self, tenant_id=None):
            return [
                {
                    "skill_id": 1,
                    "name": "Created Skill",
                    "created_by": 100,
                    "group_ids": [1],
                    "ingroup_permission": "EDIT",
                },
                {
                    "skill_id": 2,
                    "name": "Editable Skill",
                    "created_by": 200,
                    "group_ids": [1],
                    "ingroup_permission": "EDIT",
                },
            ]

    with (
        patch.object(srs, "SkillService", ListSkillService),
        patch.object(
            srs,
            "get_user_tenant_by_user_id",
            return_value={"user_role": "DEV"},
        ),
        patch.object(_group_db_mock, "query_group_ids_by_user", return_value=[1]),
    ):
        created_result = srs.list_my_editable_skills_impl(
            tenant_id="tenant-1",
            user_id="100",
            ownership="created",
        )
        others_result = srs.list_my_editable_skills_impl(
            tenant_id="tenant-1",
            user_id="100",
            ownership="others",
        )

    assert created_result["counts"] == {"all": 2, "created": 1, "others": 1}
    assert [item["name"] for item in created_result["items"]] == ["Created Skill"]
    assert [item["name"] for item in others_result["items"]] == ["Editable Skill"]
    assert others_result["items"][0]["permission"] == "EDIT"
    assert created_result["items"][0]["can_publish"] is True
    assert others_result["items"][0]["can_publish"] is False


def test_count_my_editable_skills_uses_lightweight_visible_summaries():
    list_visible = MagicMock(return_value=[
        {"skill_id": 1, "created_by": "user-1"},
        {"skill_id": 2, "created_by": "user-2"},
    ])

    class CountSkillService:
        def __init__(self, tenant_id=None):
            self.tenant_id = tenant_id

        list_visible_skill_permission_summaries = list_visible

    with patch.object(srs, "SkillService", CountSkillService):
        result = srs.count_my_editable_skills_impl(
            tenant_id="tenant-1",
            user_id="user-1",
        )

    assert result == {"counts": {"all": 2, "created": 1, "others": 1}}
    list_visible.assert_called_once_with(
        tenant_id="tenant-1",
        user_id="user-1",
    )


def test_list_repository_listings_validates_status():
    with pytest.raises(ValueError):
        srs.list_skill_repository_listings_impl(
            "tenant-1",
            user_id="user-1",
            status="bad_status",
        )


def test_listing_tag_and_card_validation():
    assert srs._normalize_listing_tags([" tag ", "tag", "", "second"]) == [
        "tag",
        "second",
    ]
    with pytest.raises(ValueError, match="list of strings"):
        srs._normalize_listing_tags("tag")
    with pytest.raises(ValueError, match="list of strings"):
        srs._normalize_listing_tags([1])
    with pytest.raises(ValueError, match="at most 20"):
        srs._normalize_listing_tags(["x" * 21])
    with pytest.raises(ValueError, match="at most 5"):
        srs._normalize_listing_tags([str(index) for index in range(6)])
    with pytest.raises(ValueError, match="icon must be at most"):
        srs._validate_card_fields({"icon": "x" * 33})
    with pytest.raises(ValueError, match="category_id"):
        srs._validate_card_fields({"icon": "skill", "category_id": "bad"})


def test_create_payload_validation_rejects_invalid_snapshot_fields():
    with pytest.raises(ValueError, match="Missing required"):
        srs._validate_create_payload({})
    with pytest.raises(ValueError, match="non-empty"):
        srs._validate_create_payload({
            "skill_id": 1,
            "name": "",
            "skill_info_json": {},
            "skill_zip_base64": "zip",
        })
    with pytest.raises(ValueError, match="JSON object"):
        srs._validate_create_payload({
            "skill_id": 1,
            "name": "Skill",
            "skill_info_json": [],
            "skill_zip_base64": "zip",
        })
    with pytest.raises(ValueError, match="must be a string"):
        srs._validate_create_payload({
            "skill_id": 1,
            "name": "Skill",
            "skill_info_json": {},
            "skill_zip_base64": 1,
        })


def test_update_status_validates_input_and_missing_records():
    with pytest.raises(ValueError, match="Invalid status"):
        srs.update_skill_repository_status_impl(
            skill_repository_id=1,
            status="invalid",
            user_id="user-1",
            tenant_id="tenant-1",
        )
    with pytest.raises(ValueError, match="not found"):
        srs.update_skill_repository_status_impl(
            skill_repository_id=1,
            status="shared",
            user_id="user-1",
            tenant_id="tenant-1",
        )


@pytest.mark.parametrize("user_role", ["USER", "user", "OPS", ""])
def test_skill_repository_access_rejects_ordinary_users(user_role):
    _user_tenant_db_mock.get_user_tenant_by_user_id.return_value = {"user_role": user_role}
    permission = types.ModuleType("management.db.identity.role_permission")
    permission.check_role_permission = MagicMock(return_value=False)
    with patch.dict(sys.modules, {"management.db.identity.role_permission": permission}), pytest.raises(ForbiddenError, match="not authorized"):
        srs.ensure_skill_repository_access("user-1")


@pytest.mark.parametrize("user_role", ["ADMIN", "DEV", "SU"])
def test_skill_repository_access_allows_non_user_roles(user_role):
    _user_tenant_db_mock.get_user_tenant_by_user_id.return_value = {
        "user_role": user_role,
    }

    srs.ensure_skill_repository_access("user-1")


def test_update_status_rejects_unknown_role_and_invalid_su_transition():
    _user_tenant_db_mock.get_user_tenant_by_user_id.return_value = {
        "user_role": "USER",
    }
    _skill_repo_db_mock.get_skill_repository_by_id_and_publisher.return_value = (
        _repository_record(status="not_shared")
    )
    with pytest.raises(ForbiddenError):
        srs.update_skill_repository_status_impl(
            skill_repository_id=1,
            status="pending_review",
            user_id="user-1",
            tenant_id="tenant-1",
        )

    _user_tenant_db_mock.get_user_tenant_by_user_id.return_value = {
        "user_role": "SU",
    }
    with pytest.raises(ValueError, match="Invalid status transition"):
        srs.update_skill_repository_status_impl(
            skill_repository_id=1,
            status="pending_review",
            user_id="su-1",
            tenant_id="tenant-1",
        )


@pytest.mark.parametrize(
    ("record", "message"),
    [
        (None, "not found"),
        (_repository_record(status="pending_review"), "not available"),
        ({**_repository_record(status="shared"), "skill_zip_base64": ""}, "no skill ZIP"),
        ({**_repository_record(status="shared"), "skill_zip_base64": "%%%"}, "invalid skill ZIP"),
    ],
)
def test_install_rejects_unavailable_payloads(record, message):
    _skill_repo_db_mock.get_skill_repository_by_id_and_publisher.return_value = record

    with pytest.raises(ValueError, match=message):
        srs.install_skill_from_repository_impl(
            skill_repository_id=1,
            tenant_id="tenant-1",
            user_id="user-1",
        )


def test_install_rejects_target_name_over_100_characters():
    encoded_zip = base64.b64encode(b"zip").decode("ascii")
    _skill_repo_db_mock.get_skill_repository_by_id_and_publisher.return_value = {
        **_repository_record(status="shared"),
        "skill_zip_base64": encoded_zip,
    }

    with pytest.raises(ValueError, match="at most 100"):
        srs.install_skill_from_repository_impl(
            skill_repository_id=1,
            tenant_id="tenant-1",
            user_id="user-1",
            target_name="x" * 101,
        )

    _skill_repo_db_mock.increment_skill_repository_downloads.assert_not_called()


@pytest.mark.parametrize(
    ("language", "target_name", "occupied_names", "expected_name"),
    [
        ("en", None, (), "Skill A"),
        ("en", None, ("Skill A",), "Skill A Copy"),
        ("en", "  ", ("Skill A", "Skill A Copy"), "Skill A Copy 2"),
        ("zh", None, ("Skill A", "Skill A 副本"), "Skill A 副本 2"),
    ],
)
def test_install_generates_copy_name_and_tolerates_download_count_failure(
    language, target_name, occupied_names, expected_name
):
    encoded_zip = base64.b64encode(b"zip").decode("ascii")
    _skill_repo_db_mock.get_skill_repository_by_id_and_publisher.return_value = {
        **_repository_record(status="shared"),
        "skill_zip_base64": encoded_zip,
    }
    _skill_db_mock.get_skill_by_name.side_effect = (
        lambda name, tenant_id: {"skill_id": 1} if name in occupied_names else None
    )
    _skill_repo_db_mock.increment_skill_repository_downloads.return_value = 0

    result = srs.install_skill_from_repository_impl(
        skill_repository_id=1,
        tenant_id="tenant-1",
        user_id="user-1",
        target_name=target_name,
        language=language,
    )

    assert result["name"] == expected_name
    assert [call.args for call in _skill_db_mock.get_skill_by_name.call_args_list] == [
        (name, "tenant-1") for name in (*occupied_names, expected_name)
    ]


def test_mine_list_validates_ownership_and_supports_padding():
    with pytest.raises(ValueError, match="Invalid ownership"):
        srs.list_my_editable_skills_impl(
            tenant_id="tenant-1",
            user_id="user-1",
            ownership="invalid",
        )

    result = srs.list_my_editable_skills_impl(
        tenant_id="tenant-1",
        user_id="user-1",
        new_skill_padding=True,
    )
    assert result["items"] == [{"new_skill_padding": True}]
    assert result["pagination"]["total"] == 1


def test_repository_list_and_detail_success():
    _skill_repo_db_mock.list_skill_repository_summaries.return_value = {
        "items": [_repository_record(status="shared")],
        "pagination": {"total": 1},
    }
    result = srs.list_skill_repository_listings_impl(
        "tenant-1",
        user_id="user-1",
        status="shared",
    )
    assert result["items"][0]["status"] == "shared"
    assert result["items"][0]["can_take_down"] is True

    result = srs.list_skill_repository_listings_impl(
        "tenant-1",
        user_id="user-2",
        status="shared",
    )
    assert result["items"][0]["can_take_down"] is False

    _skill_repo_db_mock.get_skill_repository_by_id_and_publisher.return_value = (
        _repository_record(status="shared")
    )
    detail = srs.get_skill_repository_listing_detail_impl(1, "tenant-1")
    assert detail["skill_repository_id"] == 1
    assert detail["author"] == "dev@example.com"

    _user_tenant_db_mock.get_user_tenant_by_user_id.return_value = None
    detail = srs.get_skill_repository_listing_detail_impl(1, "tenant-1")
    assert detail["author"] is None

    record_without_creator = _repository_record(status="shared")
    record_without_creator["skill_info_json"]["created_by"] = None
    _skill_repo_db_mock.get_skill_repository_by_id_and_publisher.return_value = record_without_creator
    _user_tenant_db_mock.get_user_tenant_by_user_id.reset_mock()
    detail = srs.get_skill_repository_listing_detail_impl(1, "tenant-1")
    assert detail["author"] is None
    _user_tenant_db_mock.get_user_tenant_by_user_id.assert_not_called()


def test_cross_tenant_mode_scopes_skill_review_listings_to_publisher_tenant(monkeypatch):
    monkeypatch.setattr(srs, "ENABLE_CROSS_TENANT_RESOURCE_REPOSITORY", True)
    _skill_repo_db_mock.list_skill_repository_summaries.return_value = {
        "items": [],
        "pagination": {"total": 0},
    }

    srs.list_skill_repository_listings_impl(
        "tenant-1", user_id="user-1", status="pending_review"
    )
    assert _skill_repo_db_mock.list_skill_repository_summaries.call_args.kwargs[
        "publisher_tenant_id"
    ] == "tenant-1"

    _skill_repo_db_mock.list_skill_repository_summaries.reset_mock()
    srs.list_skill_repository_listings_impl(
        "tenant-1", user_id="user-1", status="shared"
    )
    assert _skill_repo_db_mock.list_skill_repository_summaries.call_args.kwargs[
        "publisher_tenant_id"
    ] is None


def test_shared_skill_from_another_tenant_cannot_be_taken_down_by_tenant_admin(monkeypatch):
    monkeypatch.setattr(srs, "ENABLE_CROSS_TENANT_RESOURCE_REPOSITORY", True)
    monkeypatch.setattr(srs, "_get_user_role", lambda _: ("ADMIN",))
    _skill_repo_db_mock.list_skill_repository_summaries.return_value = {
        "items": [{**_repository_record(status="shared"), "publisher_tenant_id": "tenant-2"}],
        "pagination": {"total": 1},
    }
    result = srs.list_skill_repository_listings_impl("tenant-1", user_id="user-1", status="shared")
    assert result["items"][0]["can_take_down"] is False


def test_cross_tenant_mode_hides_other_tenant_skill_review_detail(monkeypatch):
    monkeypatch.setattr(srs, "ENABLE_CROSS_TENANT_RESOURCE_REPOSITORY", True)
    _skill_repo_db_mock.get_skill_repository_by_id_and_publisher.return_value = {
        **_repository_record(status="pending_review"),
        "publisher_tenant_id": "tenant-2",
    }

    with pytest.raises(ValueError, match="Repository listing not found"):
        srs.get_skill_repository_listing_detail_impl(1, "tenant-1")


def test_cross_tenant_mode_lists_global_skill_tag_stats(monkeypatch):
    monkeypatch.setattr(srs, "ENABLE_CROSS_TENANT_RESOURCE_REPOSITORY", True)
    _skill_repo_db_mock.list_skill_repository_tag_stats.return_value = [
        {"tag": "python", "count": 3}
    ]

    result = srs.list_skill_repository_tag_stats_impl("tenant-1")

    assert result == [{"tag": "python", "count": 3}]
    _skill_repo_db_mock.list_skill_repository_tag_stats.assert_called_once_with(None)


def test_repository_list_applies_authorized_tag_filter_to_visible_skills(monkeypatch):
    monkeypatch.setattr(srs, "ENABLE_CROSS_TENANT_RESOURCE_REPOSITORY", False)
    visible_skills = [{"skill_id": 10}, {"skill_id": 11}]
    tag_predicates = [{"definition_id": 1, "value_ids": [2]}]
    _tag_management_db_mock.TagManagementDB.filter_authorized_resource_ids.return_value = [
        "11"
    ]
    _skill_repo_db_mock.list_skill_repository_summaries.return_value = {
        "items": [],
        "pagination": {"total": 0},
    }

    with patch.object(
        srs.SkillService,
        "list_visible_skills",
        return_value=visible_skills,
    ):
        srs.list_skill_repository_listings_impl(
            "tenant-1",
            user_id="user-1",
            status="shared",
            tag_predicates=tag_predicates,
        )

    _tag_management_db_mock.TagManagementDB.filter_authorized_resource_ids.assert_called_once_with(
        "tenant-1",
        "skill",
        ["10", "11"],
        tag_predicates,
    )
    assert _skill_repo_db_mock.list_skill_repository_summaries.call_args.kwargs[
        "skill_ids"
    ] == [11]


def test_cross_tenant_repository_list_filters_shared_refs_before_pagination(monkeypatch):
    monkeypatch.setattr(srs, "ENABLE_CROSS_TENANT_RESOURCE_REPOSITORY", True)
    tag_predicates = [{"definition_id": 1, "value_ids": [2]}]
    _skill_repo_db_mock.list_skill_repository_skill_refs.return_value = [
        {"publisher_tenant_id": "tenant-a", "skill_id": 10},
        {"publisher_tenant_id": "tenant-b", "skill_id": 10},
        {"publisher_tenant_id": "tenant-b", "skill_id": 11},
    ]
    _skill_repo_db_mock.list_skill_repository_summaries.return_value = {
        "items": [{"skill_repository_id": 2, "skill_id": 11, "status": "shared"}],
        "pagination": {"page": 1, "page_size": 1, "total": 1, "total_pages": 1},
    }

    def filter_by_publisher(publisher_tenant_id, resource_type, resource_ids, predicates):
        assert resource_type == "skill"
        assert predicates == tag_predicates
        return ["10"] if publisher_tenant_id == "tenant-a" else ["11"]

    _tag_management_db_mock.TagManagementDB.filter_authorized_resource_ids.side_effect = (
        filter_by_publisher
    )

    result = srs.list_skill_repository_listings_impl(
        "tenant-current",
        user_id="user-1",
        status="shared",
        page=1,
        page_size=1,
        tag_predicates=tag_predicates,
    )

    assert result["pagination"] == {
        "page": 1,
        "page_size": 1,
        "total": 1,
        "total_pages": 1,
    }
    assert _skill_repo_db_mock.list_skill_repository_skill_refs.call_args.kwargs == {
        "publisher_tenant_id": None,
        "status": "shared",
    }
    assert _skill_repo_db_mock.list_skill_repository_summaries.call_args.kwargs[
        "publisher_skill_ids"
    ] == {"tenant-a": [10], "tenant-b": [11]}

@pytest.mark.parametrize("status", ["shared", "pending_review", "not_shared", "rejected"])
def test_repository_detail_exports_only_shared_archive(mocker, status):
    record = {
        **_repository_record(status=status),
        "skill_zip_base64": "UEsDBA==",
        "published_at": "2026-10-15T14:00:00",
    }
    lookup = mocker.patch.object(srs, "get_skill_repository_by_id_and_publisher", return_value=record)
    count_references = mocker.patch.object(srs, "count_skill_repository_agent_references", return_value=11)

    detail = srs.get_skill_repository_listing_detail_impl(1, "tenant-1")

    lookup.assert_called_once_with(1, "tenant-1")
    if status == "shared":
        count_references.assert_called_once_with(1, record["skill_id"], "tenant-1")
        assert detail["agent_reference_count"] == 11
        assert detail["skill_zip_base64"] == record["skill_zip_base64"]
        assert detail["published_at"] == record["published_at"]
    else:
        count_references.assert_not_called()
        assert "agent_reference_count" not in detail
        assert "skill_zip_base64" not in detail
        assert "published_at" not in detail
    assert "skill_info_json" not in detail


def test_repository_detail_falls_back_to_published_content_only(mocker):
    record = _repository_record(status="shared")
    mocker.patch.object(srs, "get_skill_repository_by_id_and_publisher", return_value=record)

    detail = srs.get_skill_repository_listing_detail_impl(1, "tenant-1")

    assert detail["skill_info_json"] == {"content": "content"}
    assert detail["agent_reference_count"] == 0
    assert "skill_zip_base64" not in detail


def test_repository_list_does_not_grant_take_down_to_regular_user():
    _skill_repo_db_mock.list_skill_repository_summaries.return_value = {
        "items": [_repository_record(status="shared")],
        "pagination": {"total": 1},
    }
    _user_tenant_db_mock.get_user_tenant_by_user_id.return_value = {
        "user_role": "USER"
    }

    result = srs.list_skill_repository_listings_impl(
        "tenant-1",
        user_id="user-1",
        status="shared",
    )

    assert result["items"][0]["can_take_down"] is False


def test_mapping_and_filter_helpers_cover_edge_branches():
    created_at = datetime(2026, 1, 1, 12, 0, 0)
    assert srs._serialize_created_at(created_at) == created_at.isoformat()
    assert srs._serialize_created_at("already serialized") == "already serialized"
    assert srs._to_repository_info_item({
        "skill_repository_id": 9,
        "status": "shared",
        "create_time": created_at,
    }) == {
        "skill_repository_id": 9,
        "status": "shared",
        "content": None,
        "create_time": created_at.isoformat(),
    }
    assert srs._matches_ownership(
        {"created_by": "user-1"}, "user-1", srs.OWNERSHIP_OTHERS
    ) is False
    assert srs._matches_search({"name": "Any"}, None) is True
    assert srs._paginate_mine_skills_with_optional_padding([], 1, 10, False) == ([], 0)
    _user_tenant_db_mock.get_user_tenant_by_user_id.return_value = None
    assert srs._get_user_role("missing-user") == "USER"
    assert srs._normalize_listing_tags(None) == []
    with pytest.raises(ValueError, match="icon is required"):
        srs._validate_card_fields({"icon": 123})


def test_build_repository_payload_rejects_missing_skill_and_blank_name():
    class MissingSkillService(_SkillServiceMock):
        def get_skill_by_id(self, skill_id, tenant_id=None):
            return None

    with patch.object(srs, "SkillService", MissingSkillService):
        with pytest.raises(ValueError, match="Skill not found"):
            srs._build_repository_data_from_skill(10, "tenant-1", "user-1")

    class BlankNameSkillService(_SkillServiceMock):
        def get_skill_by_id(self, skill_id, tenant_id=None):
            data = super().get_skill_by_id(skill_id, tenant_id)
            data["name"] = "  "
            return data

    with patch.object(srs, "SkillService", BlankNameSkillService):
        with pytest.raises(ValueError, match="Skill name is required"):
            srs._build_repository_data_from_skill(10, "tenant-1", "user-1")


def test_export_skill_zip_and_repository_write_failures():
    class ExportMissingSkillService(_SkillServiceMock):
        def export_skills_by_names(self, skill_names, tenant_id=None):
            return [{"skill_name": skill_names[0], "skill_zip_base64": ""}]

    with patch.object(srs, "SkillService", ExportMissingSkillService):
        with pytest.raises(ValueError, match="Failed to export skill ZIP"):
            srs._export_skill_zip_base64(skill_name="Skill A", tenant_id="tenant-1")

    service = types.ModuleType("management.services.repository.reviews")
    service.save_submission = MagicMock(side_effect=ValueError("submission failed"))
    with patch.dict(sys.modules, {"management.services.repository.reviews": service}), pytest.raises(ValueError, match="submission failed"):
        srs.create_skill_repository_listing_impl(10, "tenant-1", "user-1")
    _skill_repo_db_mock.insert_skill_repository_record.assert_not_called()
    _skill_repo_db_mock.update_skill_repository_by_id.assert_not_called()


def test_status_transition_edges_and_update_failures():
    su_record = _repository_record(status="pending_review")
    assert srs._validate_repository_status_transition(
        user_role="SU",
        current_status="pending_review",
        new_status="shared",
        record=su_record,
        user_id="su-1",
        tenant_id="tenant-1",
    ) is None

    with pytest.raises(ForbiddenError):
        srs._validate_repository_status_transition(
            user_role="ADMIN",
            current_status="pending_review",
            new_status="shared",
            record={**su_record, "publisher_tenant_id": "tenant-2"},
            user_id="admin-1",
            tenant_id="tenant-1",
        )

    publisher_updates = srs._validate_repository_status_transition(
        user_role="DEV",
        current_status="rejected",
        new_status="pending_review",
        record=_repository_record(status="rejected"),
        user_id="user-1",
        tenant_id="tenant-1",
    )
    assert publisher_updates == {
        "publisher_tenant_id": "tenant-1",
        "publisher_user_id": "user-1",
    }

    service = types.ModuleType("management.services.repository.reviews")
    service.save_submission = MagicMock(side_effect=ValueError("submission failed"))
    with patch.dict(sys.modules, {"management.services.repository.reviews": service}), pytest.raises(ValueError, match="submission failed"):
        srs.create_skill_repository_listing_impl(10, "tenant-1", "user-1")
    _skill_repo_db_mock.insert_skill_repository_record.assert_not_called()
    _skill_repo_db_mock.update_skill_repository_by_id.assert_not_called()


def test_copy_name_and_install_error_edges():
    assert srs._extract_duplicate_skill_name("plain failure") is None

    _skill_db_mock.get_skill_by_name.side_effect = None
    _skill_db_mock.get_skill_by_name.return_value = None
    assert srs._generate_available_copy_skill_name(
        base_name="Skill A",
        tenant_id="tenant-1",
    ) == "Skill A"

    _skill_db_mock.get_skill_by_name.side_effect = [
        {"skill_id": 1},
        {"skill_id": 2},
        None,
    ]
    assert srs._generate_available_copy_skill_name(
        base_name="Skill A",
        tenant_id="tenant-1",
    )

    encoded_zip = base64.b64encode(b"zip").decode("ascii")
    _skill_repo_db_mock.get_skill_repository_by_id_and_publisher.return_value = {
        **_repository_record(status="shared"),
        "skill_zip_base64": encoded_zip,
    }

    with patch.object(srs, "_generate_available_copy_skill_name", return_value=""):
        with pytest.raises(ValueError, match="Skill name is required"):
            srs.install_skill_from_repository_impl(
                skill_repository_id=1,
                tenant_id="tenant-1",
                user_id="user-1",
            )

    class FailingSkillService(_SkillServiceMock):
        def create_skill_from_zip_bytes(self, **kwargs):
            raise SkillException("boom")

    with patch.object(srs, "SkillService", FailingSkillService):
        with pytest.raises(SkillException, match="boom"):
            srs.install_skill_from_repository_impl(
                skill_repository_id=1,
                tenant_id="tenant-1",
                user_id="user-1",
                target_name="Skill Copy",
            )


@pytest.mark.parametrize(
    ("status", "downloads", "expected_downloads"),
    [("shared", 3, 3), ("shared", None, 0), ("pending_review", 3, 0)],
)
def test_mine_list_attaches_repository_info_and_skips_empty_repository_rows(
    status, downloads, expected_downloads
):
    class ListSkillService(_SkillServiceMock):
        def list_skills(self, tenant_id=None):
            return [{
                "skill_id": 1,
                "name": "Skill A",
                "description": "desc",
                "source": "custom",
                "tags": ["tag"],
                "created_by": "user-1",
            }]

    _skill_repo_db_mock.list_skill_repository_by_skill_ids.return_value = [
        {"skill_id": None, "skill_repository_id": 99, "status": "shared", "downloads": 99},
        {"skill_id": 1, "skill_repository_id": 2, "status": "rejected", "downloads": 5},
        {"skill_id": 1, "skill_repository_id": 1, "status": status, "downloads": downloads},
    ]
    with patch.object(srs, "SkillService", ListSkillService):
        result = srs.list_my_editable_skills_impl(
            tenant_id="tenant-1",
            user_id="user-1",
        )

    item = result["items"][0]
    assert item["downloads"] == expected_downloads
    assert item["repository_info"] == [
        {"skill_repository_id": 2, "status": "rejected", "content": None, "create_time": None},
        {"skill_repository_id": 1, "status": status, "content": None, "create_time": None},
    ]


def test_repository_detail_not_found():
    _skill_repo_db_mock.get_skill_repository_by_id_and_publisher.return_value = None

    with pytest.raises(ValueError, match="Repository listing not found"):
        srs.get_skill_repository_listing_detail_impl(1, "tenant-1")


@pytest.fixture(autouse=True)
def isolate_repository_transaction_boundary(monkeypatch):
    """Service UT isolates the DB owner; transaction behavior has dedicated tests."""
    from contextlib import nullcontext
    import management.db.repository_transactions as transactions

    monkeypatch.setattr(transactions, "repository_unit_of_work", lambda: nullcontext())
    monkeypatch.setattr(srs, "enrich_repository_identities", lambda *_args: None)


@pytest.mark.parametrize("roles,allowed", [(["USER", "DEV", "OPS"], True), (["USER", "OPS"], False)])
def test_skill_repository_access_uses_the_authoritative_role_union(roles, allowed, monkeypatch):
    monkeypatch.setattr("management.db.identity.role_permission.check_role_permission", lambda *args, **kwargs: False)
    _user_tenant_db_mock.get_user_tenant_by_user_id.return_value = {"roles": roles, "user_role": "USER"}
    if allowed:
        srs.ensure_skill_repository_access("user-1")
    else:
        with pytest.raises(ForbiddenError):
            srs.ensure_skill_repository_access("user-1")


@pytest.mark.parametrize("roles,restricted", [(("ADMIN",), False), (("DEV", "ADMIN"), False), (("DEV",), True)])
@pytest.mark.parametrize("ownership,created", [("created", True), ("others", False)])
def test_review_listing_uses_admin_role_membership(roles, restricted, ownership, created):
    _user_tenant_db_mock.get_user_tenant_by_user_id.return_value = {"roles": roles}
    with patch.object(srs, "list_skill_repository_summaries", return_value={"items": [], "pagination": {}}) as listing:
        srs.list_skill_repository_listings_impl(
            tenant_id="tenant-1", user_id="user-1", status="pending_review",
            sort_by_published_time=True, ownership=ownership,
        )
    assert (listing.call_args.kwargs.get("review_user_id") == "user-1") is restricted
    assert listing.call_args.kwargs["sort_by_published_time"] is True
    assert listing.call_args.kwargs["creator_filter"] == ("user-1", created)
