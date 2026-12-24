# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Repository ZIP installation preserves provenance and cleans up failed uploads."""

import io
import sys
import zipfile
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from test.backend.configuration.helpers import system_config_snapshot
from test.backend.services.test_skill_service import create_test_service, skill_service


@pytest.fixture
def repository_zip():
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("sample/SKILL.md", "---\nname: sample\ndescription: Sample\n---\nBody")
    return stream.getvalue()


@pytest.fixture
def repository_service(mocker):
    mocker.patch.object(skill_service, "get_config_snapshot", return_value=system_config_snapshot())
    service = create_test_service()
    service.skill_manager = MagicMock()
    service._resolve_local_skills_dir_for_overlay = lambda: None
    mocker.patch.object(skill_service.skill_db, "get_skill_by_name", return_value=None)
    return service


def test_zip_import_preserves_explicit_repository_source(repository_service, repository_zip, mocker, monkeypatch):
    """Repository installs use the ZIP importer but must keep their listing identity."""
    service = repository_service
    mocker.patch.object(service, "_upload_zip_files")
    create = mocker.patch.object(
        skill_service.skill_db, "create_skill", return_value={"skill_id": 17, "name": "sample"}
    )
    transaction = mocker.patch.object(skill_service, "repository_unit_of_work")
    transaction.return_value.__enter__.return_value.scalar.return_value = object()
    downloads = MagicMock(return_value=1)
    monkeypatch.setitem(
        sys.modules, "management.db.skill.catalog", SimpleNamespace(increment_skill_repository_downloads=downloads)
    )

    service.create_skill_from_zip_bytes(
        zip_bytes=repository_zip,
        skill_name="sample",
        source="repository",
        source_repository_id=42,
        tenant_id="test-tenant",
        user_id="actor",
    )

    create.assert_called_once()
    data, tenant_id = create.call_args.args
    assert tenant_id == "test-tenant"
    assert data["source"] == "repository"
    assert data["source_repository_id"] == 42
    downloads.assert_called_once_with(repository_id=42, user_id="actor")


@pytest.mark.parametrize("failure_stage", ["save", "upload"])
def test_repository_install_cleans_prepared_files_before_database_write(failure_stage, repository_service, repository_zip):
    service = repository_service
    failure = RuntimeError("Controlled preparation failure")
    if failure_stage == "save":
        service.skill_manager.save_skill.side_effect = failure
    with (
        patch.object(skill_service.skill_db, "create_skill") as create,
        patch.object(service, "_delete_local_skill_files") as cleanup,
        patch.object(service, "_upload_zip_files", side_effect=failure if failure_stage == "upload" else None),
    ):
        with pytest.raises(RuntimeError, match="Controlled preparation failure"):
            service._save_skill_upload(
                repository_zip, "sample", "zip", tenant_id="test-tenant",
                user_id="actor", source="repository", source_repository_id=42,
            )
    cleanup.assert_called_once_with("sample", tenant_id="test-tenant")
    create.assert_not_called()
