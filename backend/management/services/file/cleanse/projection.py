# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Management-owned text projection for uploaded document cleansing."""

import hashlib
import io

from agentos.knowledge.protocol import (
    CleanseArtifact,
    CleanseBlock,
    ObjectReference,
    cleanse_output_prefix,
)
from nexent.storage.models import ObjectRef, OperationContext, Revision

from infrastructure.system_configuration.runtime import get_config_snapshot


def prepare_artifact(
    file_content: bytes,
    filename: str,
    source: ObjectReference,
    parser_version: str,
    *,
    parser,
    objects=None,
    context: OperationContext | None = None,
    run=None,
    extract_images: bool = False,
):
    """Extract structure and publish image blocks through the caller's scoped port."""
    prefix = cleanse_output_prefix(run)
    if hashlib.sha256(file_content).hexdigest() != source.sha256:
        raise ValueError("Source checksum does not match")
    params = {"model_type": "multi_embedding"} if extract_images else {}
    chunks, images = parser.file_structure(file_data=file_content, filename=filename, **params)
    if images and (objects is None or context is None):
        raise ValueError("Image artifacts require the ObjectStore upload capability")
    blocks = []
    for chunk in chunks:
        if "content" not in chunk:
            raise ValueError("Parser returned a structural block without content")
        content = chunk["content"]
        location = {**(chunk.get("metadata") or {}), "filename": filename}
        coordinates = location.get("coordinates")
        if isinstance(coordinates, dict):
            points = coordinates.get("points")
            if isinstance(points, (tuple, list)):
                location["coordinates"] = {
                    **coordinates,
                    "points": [list(point) if isinstance(point, tuple) else point for point in points],
                }
        if chunk.get("language"):
            location["languages"] = [chunk["language"]]
        blocks.append(
            CleanseBlock(
                ordinal=len(blocks),
                kind="table" if location.get("element_type") == "Table" else "text",
                content=content,
                sha256=hashlib.sha256(content.encode("utf-8")).hexdigest(),
                location=location,
            )
        )
    published_images = {}
    for image in images:
        content = image.get("image_bytes")
        image_format = image.get("image_format", "png").lower()
        if (
            not isinstance(content, bytes)
            or not content
            or image_format not in {"png", "jpg", "jpeg", "gif", "webp", "bmp", "tiff"}
        ):
            raise ValueError("Invalid extracted image")
        digest = hashlib.sha256(content).hexdigest()
        mime = "image/jpeg" if image_format == "jpg" else "image/" + image_format
        key = f"{prefix}images/{source.sha256}/{digest}.{image_format}"
        metadata = published_images.get(key)
        if metadata is None:
            metadata = objects.put(
                ObjectRef(source.space, key), io.BytesIO(content),
                content_type=mime, size=len(content), context=context,
            )
            published_images[key] = metadata
        if metadata.sha256 != digest or metadata.ref.version is None:
            raise ValueError("Image publication was not confirmed")
        blocks.append(
            CleanseBlock(
                ordinal=len(blocks),
                kind="image",
                sha256=digest,
                object_ref=_object_reference(metadata),
                location=image.get("position") or {},
            )
        )
    return CleanseArtifact(source=source, parser_version=parser_version, blocks=blocks)


def _object_reference(metadata):
    if metadata.ref.version is None or metadata.sha256 is None:
        raise ValueError("Object publication requires a revision and checksum")
    return ObjectReference(
        space=metadata.ref.space,
        key=metadata.ref.key,
        version=metadata.ref.version.value,
        sha256=metadata.sha256,
    )


def cleanse_object(
    source,
    filename,
    parser_version,
    *,
    parser,
    objects,
    context,
    run=None,
    extract_images=False,
    max_bytes=None,
):
    """Read an immutable source and publish the cross-service artifact by reference."""
    prefix = cleanse_output_prefix(run)
    ref = ObjectRef(source.space, source.key, Revision(source.version))
    metadata = objects.stat(ref, context=context)
    limit_bytes = (
        max_bytes
        if max_bytes is not None
        else get_config_snapshot().get("MAX_KNOWLEDGE_FILE_SIZE_MB") * 1024 * 1024
    )
    if (
        metadata.ref.version != ref.version
        or not 0 <= metadata.size <= limit_bytes
    ):
        raise ValueError("Invalid source revision or size")
    content = io.BytesIO()
    with objects.open_read(ref, context=context) as stream:
        remaining = metadata.size
        while remaining:
            context.remaining()
            part = stream.read(min(remaining, 1024 * 1024))
            if not part or len(part) > remaining:
                raise ValueError("Source size changed while reading")
            content.write(part)
            remaining -= len(part)
        if stream.read(1):
            raise ValueError("Source size changed while reading")
    context.remaining()
    artifact = prepare_artifact(
        content.getvalue(),
        filename,
        source,
        parser_version,
        parser=parser,
        objects=objects,
        context=context,
        run=run,
        extract_images=extract_images,
    )
    context.remaining()
    serialized = artifact.model_dump_json().encode("utf-8")
    digest = hashlib.sha256(serialized).hexdigest()
    published = objects.put(
        ObjectRef(source.space, f"{prefix}artifacts/{source.sha256}/{digest}.json"),
        io.BytesIO(serialized),
        content_type="application/json",
        size=len(serialized),
        context=context,
    )
    if published.sha256 != digest:
        raise ValueError("Artifact publication was not confirmed")
    return _object_reference(published)
