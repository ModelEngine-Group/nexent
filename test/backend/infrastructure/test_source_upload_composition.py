# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Source grants are finite and composition closes every resource after failures."""

from io import BytesIO
from time import monotonic

import pytest
from contracts.constants import environment
from nexent.storage.errors import InvalidInput, OutcomeUnknown, ScopeDenied
from nexent.storage.models import ObjectRef, OperationContext

from infrastructure.storage.files import source_upload
from infrastructure.object_storage import composition


def test_source_grant_denies_other_keys_before_client_creation(monkeypatch, mocker):
    for name, value in {
        "MINIO_ENDPOINT": "http://fixture",
        "MINIO_ACCESS_KEY": "fixture-user",
        "MINIO_SECRET_KEY": "fixture-password",
        "MINIO_DEFAULT_BUCKET": "files",
    }.items():
        monkeypatch.setattr(environment, name, value)
    factory = mocker.patch.object(composition, "_configured_client")
    store = composition.bind_source_objects("tenant-a", "user-a", "source.txt", "files")
    with pytest.raises(ScopeDenied):
        store.stat(
            ObjectRef("files", "another.txt"),
            context=OperationContext("grant", monotonic() + 5),
        )
    factory.assert_not_called()


def test_incomplete_config_never_falls_back_to_default_cloud(monkeypatch):
    monkeypatch.setattr(environment, "MINIO_ENDPOINT", None)
    with pytest.raises(InvalidInput):
        composition.bind_source_objects("tenant-a", "user-a", "source.txt", "files")


def test_runtime_image_grant_is_exact_and_read_only(monkeypatch, mocker):
    for name, value in {"MINIO_ENDPOINT": "http://fixture", "MINIO_ACCESS_KEY": "fixture-user",
                        "MINIO_SECRET_KEY": "fixture-password", "MINIO_DEFAULT_BUCKET": "files"}.items():
        monkeypatch.setattr(environment, name, value)
    factory = mocker.patch.object(composition, "_configured_client")
    objects = composition.bind_source_objects("tenant", "owner", "attachments/owner/a.png", "files",
                                               writable=False, role="runtime")
    assert objects.scope.service_role == "runtime"
    assert objects.scope.tenant_id == "tenant" and objects.scope.actor_id == "owner"
    ctx = OperationContext("image-grant", monotonic() + 5)
    with pytest.raises(ScopeDenied):
        objects.stat(ObjectRef("files", "attachments/owner/other.png"), context=ctx)
    with pytest.raises(ScopeDenied):
        objects.delete(ObjectRef("files", "attachments/owner/a.png"), context=ctx)
    with pytest.raises(InvalidInput):
        composition.bind_source_objects("tenant", "owner", "attachments/owner/a.png", "files", role="runtime")
    factory.assert_not_called()
    objects.close()


def test_recovery_object_grant_denies_mutations_before_client_creation(
    monkeypatch, mocker
):
    for name, value in {
        "MINIO_ENDPOINT": "http://fixture",
        "MINIO_ACCESS_KEY": "fixture-user",
        "MINIO_SECRET_KEY": "fixture-password",
        "MINIO_DEFAULT_BUCKET": "files",
    }.items():
        monkeypatch.setattr(environment, name, value)
    factory = mocker.patch.object(composition, "_configured_client")
    store = composition.bind_source_objects(
        "tenant-a", "source-reconciliation", "source.txt", "files", writable=False
    )
    ctx = OperationContext("recovery", monotonic() + 5)
    with pytest.raises(ScopeDenied):
        store.put(
            ObjectRef("files", "source.txt"),
            BytesIO(b"x"),
            size=1,
            content_type="text/plain",
            context=ctx,
        )
    with pytest.raises(ScopeDenied):
        store.delete(ObjectRef("files", "source.txt"), context=ctx)
    factory.assert_not_called()


def test_all_ports_close_even_if_one_close_fails(mocker, monkeypatch):
    monkeypatch.setattr(environment, "POSTGRES_PORT", "5432")
    engine = mocker.patch.object(source_upload, "record_engine").return_value
    records = mocker.patch.object(source_upload, "bind_upload_records").return_value
    objects = mocker.patch.object(source_upload, "bind_source_objects").return_value
    objects.close.side_effect = RuntimeError("private")
    record = {
        "tenant_id": "tenant-a",
        "created_by": "user-a",
        "object_name": "source.txt",
        "bucket_name": "files",
    }
    with (
        pytest.raises(OutcomeUnknown),
        source_upload.source_upload_ports(
            record, context=OperationContext("cleanup", monotonic() + 5)
        ),
    ):
        pass
    records.close.assert_called_once()
    engine.dispose.assert_called_once()
