# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""The production SDK installation must consume implementation files, not just metadata."""

from pathlib import Path


def test_main_images_install_sdk_implementation_from_role_sources():
    root = Path(__file__).resolve().parents[3]
    source = (root / "deploy/images/dockerfiles/main/Dockerfile").read_text(encoding="utf-8")
    sources = source.split("FROM base AS sdk-source\n", 1)[1].split("\nFROM ", 1)[0]
    assert "COPY sdk /opt/sdk" in sources.splitlines()
    for role, sdk_source in (("management", "sdk-source"), ("runtime", "runtime-sdk-source")):
        stage = source.split(f" AS {role}\n", 1)[1].split("\nFROM ", 1)[0]
        assert f"from={sdk_source},source=/opt/sdk,target=/opt/sdk," in stage
        assert "uv pip install --no-deps --link-mode copy /opt/sdk" in stage
