# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Object byte uploads preserve exact keys and client outcomes."""

import pytest

from management.db.file import attachment as attachment_db


def test_upload_file_bytes_propagates_client_exception(mocker):
    mocker.patch.object(
        attachment_db.minio_client, "upload_fileobj", side_effect=OSError("offline"),
    )

    with pytest.raises(OSError, match="offline"):
        attachment_db.upload_file_bytes(b"image", "icons/42")
