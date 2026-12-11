# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Run authorized, immutable images on explicitly configured Docker workers."""

import hashlib
import hmac
import io
import ipaddress
import json
import ssl
import tarfile
import tempfile
import time
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit

import docker
import httpx
from contracts.constants import environment
from contracts.hosted_agent import HostedDeploymentSpec
from docker.errors import NotFound
from docker.types import LogConfig, Ulimit
from pydantic import BaseModel, ConfigDict, Field
from runtime.hosted.protocol import Instance
from sqlalchemy import select

from infrastructure.hosted_image_layers import copy_verified_layer
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.hosted_agent_access import HostedImage
from infrastructure.rdb.hosted_runtime import (
    active_instance_tasks,
    deployment_accepts_work,
)

_PREFIX = "io.nexent.hosted."
_verified_images = {}
_verified_lock = Lock()
_LIMITS = {"small": (512, 1), "medium": (1024, 2)}


class WorkerUnavailable(RuntimeError):
    """The configured dedicated node cannot run this request."""


class ImageInUse(RuntimeError):
    """A retained archive or container still references this worker cache tag."""


class WorkerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    docker_host: str
    network: str
    tls_ca: str | None = None
    tls_cert: str | None = None
    tls_key: str | None = None
    broker_url: str | None = None
    broker_ca: str | None = None
    broker_cert: str | None = None
    broker_key: str | None = None
    volume_driver: str = "local"
    volume_options: dict[str, str] = Field(default_factory=dict)
    instance_limit: int = Field(default=32, ge=1, le=10000)


def config_for(tenant: str):
    path = environment.HOSTED_WORKERS_FILE
    if not path:
        raise WorkerUnavailable("No hosted worker has been assigned")
    settings = json.loads(Path(path).read_text(encoding="utf-8"))
    if tenant not in settings:
        raise WorkerUnavailable("No hosted worker has been assigned to this tenant")
    return WorkerConfig.model_validate(settings[tenant])


def _identity(*parts):
    canonical = json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(canonical).hexdigest()


def _token(instance_key):
    secret = environment.HOSTED_INSTANCE_SIGNING_KEY.encode()
    if len(secret) < 32:
        raise WorkerUnavailable("Hosted instance authentication is not configured")
    return hmac.new(secret, instance_key.encode(), hashlib.sha256).hexdigest()


@contextmanager
def _client(config):
    tls = None
    if config.docker_host.startswith("tcp://"):
        if not all((config.tls_ca, config.tls_cert, config.tls_key)):
            raise WorkerUnavailable("Docker TCP transport requires mutual TLS")
        tls = docker.tls.TLSConfig(
            client_cert=(config.tls_cert, config.tls_key), ca_cert=config.tls_ca, verify=True,
        )
    elif not config.docker_host.startswith("unix:///"):
        raise WorkerUnavailable("Unsupported hosted Docker transport")
    client = docker.DockerClient(base_url=config.docker_host, version="auto", tls=tls, timeout=90)
    try:
        version = client.version()["ApiVersion"]
        if tuple(map(int, version.split("."))) < (1, 39):
            raise WorkerUnavailable("Hosted workers require Docker API 1.39 or later")
        yield client
    finally:
        client.close()


def cache_tag(spec):
    return "nexent-hosted/by-config:" + spec.image_id.removeprefix("sha256:")


def cache_owner_marker(client, spec, *, record=False):
    """Keep provenance on the daemon, including across independently deployed Runtime replicas."""
    name = "nxh-cache-owner-" + spec.image_id.removeprefix("sha256:")
    expected = {_PREFIX + "kind": "cache-ownership", _PREFIX + "config-digest": spec.image_id}
    try:
        marker = client.volumes.get(name)
    except NotFound:
        if not record:
            return None
        marker = client.volumes.create(name=name, labels=expected)
    if not all((marker.attrs.get("Labels") or {}).get(k) == v for k, v in expected.items()):
        raise WorkerUnavailable("Worker image cache ownership could not be verified")
    return marker


def _sanitize_archive(source, output, spec):
    """Import only the manifest and referenced image files, with no archive-chosen tags."""
    source.seek(0)
    with tarfile.open(fileobj=source, mode="r:") as archive, tarfile.open(fileobj=output, mode="w") as target:
        index = archive.getmember("manifest.json")
        if not index.isfile() or index.size > 1024 * 1024:
            raise WorkerUnavailable("Invalid image manifest")
        manifest = json.load(archive.extractfile(index))
        if not isinstance(manifest, list) or len(manifest) != 1:
            raise WorkerUnavailable("Expected one Docker image")
        record = manifest[0]
        config_member = archive.getmember(record["Config"])
        if not config_member.isfile() or config_member.size > 2 * 1024 * 1024:
            raise WorkerUnavailable("Invalid Docker image configuration")
        config = archive.extractfile(config_member).read()
        config_name = hashlib.sha256(config).hexdigest() + ".json"
        if "sha256:" + config_name[:-5] != spec.image_id:
            raise WorkerUnavailable("Unexpected Docker image configuration")
        header = tarfile.TarInfo(config_name)
        header.size = len(config)
        target.addfile(header, io.BytesIO(config))
        diffs = json.loads(config)["rootfs"]["diff_ids"]
        layers = record["Layers"]
        if len(diffs) != len(layers) or len(diffs) > 128:
            raise WorkerUnavailable("Invalid layer count")
        normalized = []
        remaining = environment.HOSTED_AGENT_EXPANDED_BYTES - len(config)
        for index, (name, digest) in enumerate(zip(layers, diffs, strict=True)):
            member = archive.getmember(name)
            if not member.isfile():
                raise WorkerUnavailable("Invalid image member")
            # Classic docker load accepts uncompressed layer tarballs and config digest filenames.
            layer_name = f"layer-{index}/layer.tar"
            with archive.extractfile(member) as body, tempfile.TemporaryFile() as layer:
                size = copy_verified_layer(body, digest, remaining, output=layer)
                remaining -= size
                layer.seek(0)
                header = tarfile.TarInfo(layer_name)
                header.size = size
                target.addfile(header, layer)
            normalized.append(layer_name)
        encoded = json.dumps([{"Config": config_name, "RepoTags": [cache_tag(spec)], "Layers": normalized}]).encode()
        info = tarfile.TarInfo("manifest.json")
        info.size = len(encoded)
        target.addfile(info, io.BytesIO(encoded))
    output.seek(0)


def _verified_config(image, spec):
    if image.id == spec.image_id:
        return True
    with _verified_lock:
        if _verified_images.get(image.id) == spec.image_id:
            return True
    # A containerd manifest ID alone does not identify the Docker configuration. Imported
    # manifests need not carry any annotations; verify the config referenced by the exported manifest.
    with tempfile.TemporaryFile() as bundle:
        for chunk in image.save(named=False):
            bundle.write(chunk)
            if bundle.tell() > environment.HOSTED_AGENT_EXPANDED_BYTES + 64 * 1024 * 1024:
                raise WorkerUnavailable("Unexpected size of exported worker image")
        bundle.seek(0)
        with tarfile.open(fileobj=bundle, mode="r:") as archive:
            manifest = json.load(archive.extractfile("manifest.json"))
            if len(manifest) != 1:
                return False
            member = archive.getmember(manifest[0]["Config"])
            if not member.isfile() or member.size > 2 * 1024 * 1024:
                return False
            actual = "sha256:" + hashlib.file_digest(archive.extractfile(member), "sha256").hexdigest()
    if actual != spec.image_id:
        return False
    with _verified_lock:
        if len(_verified_images) >= 1024:
            _verified_images.clear()
        _verified_images[image.id] = actual
    return True


def _load(client, spec):
    from infrastructure.object_storage.hosted_images import hosted_image_store

    try:
        image = client.images.get(cache_tag(spec))
    except NotFound:
        # Reserve ownership only after establishing that the normalized tag does not already exist.
        cache_owner_marker(client, spec, record=True)
        with tempfile.TemporaryFile() as raw, tempfile.TemporaryFile() as clean:
            ok, stream = hosted_image_store().get_file_stream(spec.object_key)
            if not ok:
                raise WorkerUnavailable("Hosted image object is unavailable")
            digest = hashlib.sha256()
            with closing(stream):
                while chunk := stream.read(1024 * 1024):
                    if raw.tell() + len(chunk) > environment.HOSTED_AGENT_UPLOAD_BYTES:
                        raise WorkerUnavailable("Hosted image exceeds the worker limit")
                    digest.update(chunk)
                    raw.write(chunk)
            if not hmac.compare_digest(digest.hexdigest(), spec.archive_sha256):
                raise WorkerUnavailable("Hosted image archive digest mismatch")
            _sanitize_archive(raw, clean, spec)
            for result in client.api.load_image(clean):
                if isinstance(result, dict) and result.get("error"):
                    raise WorkerUnavailable("Hosted image could not be loaded")
        image = client.images.get(cache_tag(spec))
    image_config = image.attrs["Config"]
    # Classic Engine uses the config digest as its ID; containerd exposes a manifest ID instead.
    if not _verified_config(image, spec) or (image_config.get("Labels") or {}).get(_PREFIX + "contract") != "v1":
        raise WorkerUnavailable("Hosted image identity or contract label mismatch")
    if set(image_config.get("Volumes") or {}) - {"/workspace", "/dsh-home"}:
        raise WorkerUnavailable("Hosted image declares unsupported write volumes")
    return image.id


def _model_environment(config, actor, spec, instance_key):
    if spec.model_id is None:
        return {}, 0
    if not config.broker_url or urlsplit(config.broker_url).scheme != "https" or not all(
        (config.broker_ca, config.broker_cert, config.broker_key)
    ):
        raise WorkerUnavailable("A scoped model credential broker is required")
    tls = ssl.create_default_context(cafile=config.broker_ca)
    tls.load_cert_chain(config.broker_cert, config.broker_key)
    with httpx.Client(verify=tls, trust_env=False, timeout=10) as broker:
        response = broker.post(config.broker_url, json={
            "tenant_id": actor.tenant_id, "user_id": actor.user_id, "model_id": spec.model_id,
            "deployment_id": spec.deployment_id, "instance_id": instance_key,
        })
        response.raise_for_status()
        grant = response.json()
    return _validate_grant(grant)


def _validate_grant(grant):
    fields = {"token": 8192, "base_url": 2048, "model": 512}
    if not isinstance(grant, dict) or any(
        not isinstance(grant.get(key), str) or not 0 < len(grant[key]) <= maximum
        or not grant[key].strip() or any(ord(char) < 32 for char in grant[key])
        for key, maximum in fields.items()
    ):
        raise WorkerUnavailable("Invalid scoped model grant")
    expires = grant.get("expires_at")
    target = urlsplit(grant["base_url"])
    now = time.time()
    if (type(expires) is not int or not now + 1900 < expires <= now + 86400
            or target.scheme != "https" or not target.hostname or target.username or target.password or target.fragment):
        raise WorkerUnavailable("Invalid scoped model grant")
    return {"DEEPSEEK_API_KEY": grant["token"], "DEEPSEEK_BASE_URL": grant["base_url"],
            "NEXENT_HOSTED_MODEL": grant["model"]}, expires


def _assert_owned(container, labels):
    if not all(container.labels.get(key) == value for key, value in labels.items()):
        raise WorkerUnavailable("Hosted instance ownership mismatch")


def ensure_instance(spec: HostedDeploymentSpec, actor, *, purpose="user", run_id=None):
    spec.verify_artifact_owner(actor.tenant_id)
    config = config_for(actor.tenant_id)
    tenant = _identity(actor.tenant_id)
    key = _identity(actor.tenant_id, "probe" if purpose == "probe" else actor.user_id, spec.deployment_id, purpose)
    labels = {_PREFIX + "tenant": tenant, _PREFIX + "deployment": spec.deployment_id,
              _PREFIX + "instance": key, _PREFIX + "purpose": purpose}
    name = "nxh-" + key[:40]
    token = _token(key)
    with _client(config) as client:
        network = client.networks.get(config.network)
        # The inventory identifies a routed private worker bridge with inter-container traffic denied.
        if (config.network in {"host", "bridge", "none", "nexent_network"} or network.attrs["Driver"] != "bridge"
                or network.attrs.get("Options", {}).get("com.docker.network.bridge.enable_icc") != "false"):
            raise WorkerUnavailable("A dedicated isolated worker network is required")
        if purpose in {"user", "probe"} and not deployment_accepts_work(actor.tenant_id, spec.deployment_id):
            raise WorkerUnavailable("The hosted deployment is stopping")
        runtime_image_id = _load(client, spec)
        container = None
        try:
            container = client.containers.get(name)
            _assert_owned(container, labels)
            recorded = container.attrs["Image"]
            if recorded not in {runtime_image_id, spec.image_id} and not _verified_config(client.images.get(recorded), spec):
                # Re-importing the same config can produce another manifest ID on a containerd node.
                raise WorkerUnavailable("Hosted version image mismatch")
            expires = int(container.labels.get(_PREFIX + "grant_expires", "0"))
            if expires and expires <= time.time() + 1850:
                if active_instance_tasks(actor.tenant_id, actor.user_id, spec.deployment_id, run_id):
                    raise WorkerUnavailable("Hosted model grant renewal is waiting for active tasks")
                container.remove(force=True)
                container = None
        except NotFound:
            pass
        if container is None:
            if len(client.containers.list(all=True, filters={"label": _PREFIX + "tenant=" + tenant})) >= config.instance_limit:
                raise WorkerUnavailable("The hosted instance quota is exhausted")
            model_env, expires = _model_environment(config, actor, spec, key) if purpose != "probe" else ({}, 0)
            memory, cpus = _LIMITS[spec.resource_profile]
            volumes = {}
            for suffix, path in (("work", "/workspace"), ("home", "/dsh-home")):
                volume_name = name + "-" + suffix
                volume = client.volumes.create(name=volume_name, driver=config.volume_driver,
                                               driver_opts=config.volume_options, labels=labels)
                if not all((volume.attrs.get("Labels") or {}).get(k) == v for k, v in labels.items()):
                    raise WorkerUnavailable("Hosted volume ownership mismatch")
                volumes[volume_name] = {"bind": path, "mode": "rw"}
            try:
                container = client.containers.create(
                    runtime_image_id, name=name, user="65532:65532", labels={**labels, _PREFIX + "grant_expires": str(expires),
                                                   _PREFIX + "config-digest": spec.image_id},
                    network=config.network, volumes=volumes, read_only=True,
                    environment={**model_env, "DSH_HOME": "/dsh-home", "NEXENT_HOSTED_INSTANCE_TOKEN": token},
                    cap_drop=["ALL"], security_opt=["no-new-privileges:true"], tmpfs={"/tmp": "rw,nosuid,nodev,size=64m"},
                    mem_limit=f"{memory}m", memswap_limit=f"{memory}m", nano_cpus=cpus * 1_000_000_000, pids_limit=128,
                    ulimits=[Ulimit(name="nofile", soft=1024, hard=1024)],
                    restart_policy={"Name": "unless-stopped"},
                    log_config=LogConfig(type="json-file", config={"max-size": "5m", "max-file": "2"}),
                )
            except docker.errors.APIError as exc:
                if exc.status_code != 409:
                    raise
                container = client.containers.get(name)
                _assert_owned(container, labels)
        if container.status != "running":
            container.start()
        container.reload()
        address = ipaddress.ip_address(container.attrs["NetworkSettings"]["Networks"][config.network]["IPAddress"])
        if address.version != 4 or not address.is_private or address.is_loopback or address.is_link_local:
            raise WorkerUnavailable("Invalid hosted instance address")
        return Instance(f"http://{address}:8080", token)


def release_instances(deployment_id, actor, *, purpose=None, discard_volumes=False):
    config = config_for(actor.tenant_id)
    labels = {_PREFIX + "tenant": _identity(actor.tenant_id), _PREFIX + "deployment": deployment_id}
    if purpose is not None:
        labels[_PREFIX + "instance"] = _identity(actor.tenant_id, "probe" if purpose == "probe" else actor.user_id,
                                                  deployment_id, purpose)
    filters = {"label": [f"{k}={v}" for k, v in labels.items()]}
    with _client(config) as client:
        for container in client.containers.list(all=True, filters=filters):
            _assert_owned(container, labels)
            container.remove(force=True)
        for volume in client.volumes.list(filters=filters):
            scope = (volume.attrs.get("Labels") or {}).get(_PREFIX + "purpose", "")
            if discard_volumes or scope == "probe" or scope.startswith("test-"):
                volume.remove()


def find_running_instance(deployment_id, actor):
    """Look up the exact existing instance for crash reconciliation without creating another."""
    key = _identity(actor.tenant_id, actor.user_id, deployment_id, "user")
    config = config_for(actor.tenant_id)
    with _client(config) as client:
        try:
            container = client.containers.get("nxh-" + key[:40])
        except NotFound:
            return None
        _assert_owned(container, {_PREFIX + "tenant": _identity(actor.tenant_id), _PREFIX + "deployment": deployment_id,
                                  _PREFIX + "instance": key, _PREFIX + "purpose": "user"})
        if container.status != "running":
            return None
        address = ipaddress.ip_address(container.attrs["NetworkSettings"]["Networks"][config.network]["IPAddress"])
        if address.version != 4 or not address.is_private or address.is_loopback or address.is_link_local:
            raise WorkerUnavailable("Invalid hosted instance address")
        return Instance(f"http://{address}:8080", _token(key))

def reclaim_image_tag(spec, actor):
    """Retire only the validated platform tag; caller holds the worker and content-digest locks."""
    config = config_for(actor.tenant_id)
    tag = cache_tag(spec)
    with _client(config) as client:
        marker = cache_owner_marker(client, spec)
        if marker is None:
            # An operator may have preloaded the same digest under the reserved tag.
            return
        try:
            image = client.images.get(tag)
        except NotFound:
            marker.remove()
            return
        if tag not in image.tags or not _verified_config(image, spec):
            raise WorkerUnavailable("Refusing to release a worker cache with an unverified identity")
        # Names and TLS endpoints may alias the same daemon. Resolve its actual identity for
        # any other tenant whose retained archive can still use this exact config digest.
        with get_db_session() as db:
            tenants = db.scalars(select(HostedImage.tenant_id).where(
                HostedImage.image_id == spec.image_id, HostedImage.delete_flag == "N",
            ).distinct()).all()
        daemon_id = None
        for tenant in tenants:
            if tenant == actor.tenant_id:
                raise ImageInUse("A retained archive still uses this cache")
            other = config_for(tenant)
            if other.docker_host == config.docker_host:
                raise ImageInUse("A tenant on this node still uses this cache")
            daemon_id = daemon_id or client.info()["ID"]
            with _client(other) as peer:
                if not daemon_id or daemon_id == peer.info()["ID"]:
                    raise ImageInUse("A tenant on this node still uses this cache")
        if (client.containers.list(all=True, filters={"ancestor": tag})
                or client.containers.list(all=True, filters={"label": _PREFIX + "config-digest=" + spec.image_id})):
            raise ImageInUse("A container still pins this cache")
        # Keep the daemon's reference checks and preserve independently tagged images and parents.
        client.images.remove(tag, force=False, noprune=True)
        marker.remove()
