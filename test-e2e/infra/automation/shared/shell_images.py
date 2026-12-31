# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Resolve local SHW fixtures without pulling images or substituting variants."""

import os

import docker
import pytest

VARIANTS = {"sandbox": "lightweight", "sandbox-full": "full"}
LABEL = "io.nexent.sandbox.variant"
LAUNCHER = "/usr/local/libexec/nexent/launcher.py"


def _references(engine, variant):
    flavor = VARIANTS[variant]
    for key in (f"NEXENT_SHW_{flavor.upper()}_IMAGE", "NEXENT_SANDBOX_LEASE_TEST_IMAGE",
                "NEXENT_SANDBOX_DOCKER_IMAGE"):
        if ref := os.environ.get(key, "").strip():
            yield ref
    yield f"nexent/nexent-{variant}:v2.9.1"

    # Prefer recent builds, with a deterministic tie-breaker. Ignore unrelated
    # repositories, intermediate layers and temporary SHW build tags.
    repositories = {f"{prefix}/nexent-{variant}" for prefix in (
        "nexent", "nexent-local", "ccr.ccs.tencentyun.com/nexent-hub",
    )}
    local = engine.api.images(filters={"label": f"{LABEL}={flavor}"})
    for row in sorted(local, key=lambda item: (-item["Created"], item["Id"])):
        for tag in sorted(row.get("RepoTags") or []):
            if tag.rpartition(":")[0] in repositories:
                yield tag


def _has_launcher(engine, image):
    # Inspect the stopped container. Do not run a candidate during discovery.
    probe = engine.containers.create(image.id, ["true"], network_mode="none")
    try:
        try:
            stream, _ = probe.get_archive(LAUNCHER)
        except docker.errors.NotFound:
            return False
        stream.close()
        return True
    finally:
        probe.remove(v=True)


def resolve_shell_image(engine, variant, *, legacy=False):
    flavor = VARIANTS[variant]
    seen_refs, seen_ids = set(), set()
    for ref in _references(engine, variant):
        if ref in seen_refs:
            continue
        seen_refs.add(ref)
        try:
            image = engine.images.get(ref)
        except docker.errors.ImageNotFound:
            continue
        if image.id in seen_ids:
            continue
        seen_ids.add(image.id)
        config = image.attrs["Config"]
        if (image.attrs["Os"] != "linux" or config.get("User") != "sandbox"
                or image.labels.get(LABEL) != flavor or config.get("Entrypoint")):
            continue
        if legacy and _has_launcher(engine, image):
            continue
        print(f"SHW {flavor}: {ref} -> {image.id}")
        return ref, image
    requirement = " without the launcher" if legacy else ""
    pytest.skip(f"BLOCKED_BY_DEPENDENCY: no compatible local Linux nexent-{variant} image{requirement} "
                f"(user=sandbox, {LABEL}={flavor}); set NEXENT_SHW_{flavor.upper()}_IMAGE")
