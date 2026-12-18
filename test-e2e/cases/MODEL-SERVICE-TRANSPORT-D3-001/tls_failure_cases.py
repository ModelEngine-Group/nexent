# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Real TLS failure boundaries; only this run's CA is explicitly trusted."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import ipaddress
import json
from pathlib import Path
import ssl
import subprocess
import sys
import time
from types import SimpleNamespace

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
import httpx
import pytest

from nexent.core.model_service.service import ModelServiceError


@contextmanager
def tls_peer(tmp_path, mode):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "controlled-loopback")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=1))
            .not_valid_after(now + timedelta(hours=1))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                           critical=False).sign(key, hashes.SHA256()))
    (tmp_path / "cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    private = tmp_path / "key.pem"
    private.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                         serialization.NoEncryption()))
    private.chmod(0o600)
    with (tmp_path / "peer.log").open("w", encoding="utf-8") as log:
        process = subprocess.Popen([sys.executable, str(Path(__file__).with_name("tls_peer.py")), str(tmp_path), mode],
                                   stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 5
            while not (tmp_path / "ready.json").exists():
                assert process.poll() is None and time.monotonic() < deadline, "Owned TLS peer did not start"
                time.sleep(0.02)
            port = json.loads((tmp_path / "ready.json").read_text())["port"]
            yield "https://127.0.0.1:" + str(port), tmp_path / "wire.jsonl", tmp_path / "cert.pem"
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=3)
            assert process.poll() is not None
            private.unlink(missing_ok=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("asynchronous", [False, True])
@pytest.mark.parametrize("mode", ["eof_once", "certificate", "tls_stall", "header_stall"])
async def test_real_tls_failure_policy_and_safe_diagnostics(tmp_path, monkeypatch, caplog, asynchronous, mode):
    from .test import setup

    original_sync, original_async = httpx.Client, httpx.AsyncClient
    with tls_peer(tmp_path, mode) as (base, journal, cert):
        if mode != "certificate":
            trusted = ssl.create_default_context(cafile=str(cert))
            assert trusted.verify_mode == ssl.CERT_REQUIRED and trusted.check_hostname

            def client(factory, **kwargs):
                assert kwargs["verify"] is True
                return factory(**{**kwargs, "verify": trusted})

            monkeypatch.setattr(httpx, "Client", lambda **kwargs: client(original_sync, **kwargs))
            monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client(original_async, **kwargs))
        attempts = 2 if mode == "eof_once" else 1
        policy = SimpleNamespace(max_attempts=attempts, calculate_backoff=lambda _: 0)
        service, request, profile, limiter, _, _ = setup((base, journal), "normal", retry_policy=policy)
        profile = profile.model_copy(update={"connection": profile.connection.model_copy(update={"timeout_seconds": 1})})
        if mode == "eof_once":
            result = await service.ainvoke(request, profile) if asynchronous else service.invoke(request, profile)
            assert result.content_parts == [{"type": "text", "text": "TLS_RECOVERED"}]
        else:
            with pytest.raises(ModelServiceError) as caught:
                if asynchronous:
                    await service.ainvoke(request, profile)
                else:
                    service.invoke(request, profile)
            assert caught.value.error.category == ("MODEL_TLS_ERROR" if mode == "certificate" else "MODEL_TIMEOUT")
            assert caught.value.error.attempt == 1 and not caught.value.error.will_retry
        rows = [json.loads(line) for line in journal.read_text().splitlines()]
        assert sum(row["kind"] == "connection" for row in rows) == attempts
        assert sum(row["kind"] == "request" for row in rows) == int(mode in {"eof_once", "header_stall"})
        failures = [record for record in caplog.records if hasattr(record, "transport_phase")]
        assert len(failures) == 1
        assert failures[0].transport_phase == ("response_headers" if mode == "header_stall" else "tls_handshake")
        assert failures[0].levelname == "WARNING" and failures[0].timeout_seconds == 1
        assert "dummy-loopback" not in failures[0].message and base not in failures[0].message
        assert "BEGIN" not in failures[0].message and not limiter._entries
