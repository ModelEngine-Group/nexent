# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Verified TLS transport and non-destructive migration of legacy containers."""

import io
import logging
import socket
import ssl
import tarfile
from concurrent.futures import CancelledError
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from unittest.mock import Mock

import pytest
from cryptography import x509
from nexent.core.agents.sandbox import execution as sandbox
from nexent.core.agents.sandbox import tls
from nexent.core.agents.sandbox import tls_bootstrap as bootstrap
from nexent.core.agents.sandbox.tls_bootstrap import generate_identity
from requests.exceptions import SSLError


@pytest.fixture
def certificate(tmp_path):
    key, cert = generate_identity('sandbox-test')
    (tmp_path / 'server.key').write_bytes(key)
    (tmp_path / 'server.crt').write_bytes(cert)
    return cert


@pytest.fixture
def expired_certificate(monkeypatch, tmp_path):
    class PastClock:
        @staticmethod
        def now(tz):
            return datetime.now(timezone.utc) - timedelta(days=366)

    monkeypatch.setattr(bootstrap, 'datetime', PastClock)
    key, cert = generate_identity('sandbox-test')
    (tmp_path / 'server.key').write_bytes(key)
    (tmp_path / 'server.crt').write_bytes(cert)
    monkeypatch.setattr(bootstrap, 'datetime', datetime)
    return key, cert


def test_generated_certificate_covers_native_and_docker_hosts(certificate):
    cert = x509.load_pem_x509_certificate(certificate)
    names = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert 'sandbox-test' in names.get_values_for_type(x509.DNSName)
    assert '127.0.0.1' in [str(value) for value in names.get_values_for_type(x509.IPAddress)]


def test_long_kubernetes_service_dns_remains_complete_in_san():
    hostname = 'nexent-sandbox-' + 'a' * 40 + '.nexent-ksm-s1-20261112.svc'
    _, certificate = generate_identity(hostname)
    cert = x509.load_pem_x509_certificate(certificate)
    names = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert hostname in names.get_values_for_type(x509.DNSName)
    assert len(cert.subject.get_attributes_for_oid(x509.NameOID.COMMON_NAME)[0].value) <= 64


def test_verified_transport_keeps_certificate_checks_enabled(certificate):
    client = tls.SandboxTLSClient(certificate)
    try:
        assert client.ssl_context.verify_mode == ssl.CERT_REQUIRED
        assert client.ssl_context.check_hostname
        assert client.ssl_context.minimum_version == ssl.TLSVersion.TLSv1_2
        assert client.http.verify == str(client.ca_file)
        assert client.http.trust_env is False
        assert client.ca_file.read_bytes() == certificate
    finally:
        client.close()
    assert not client.ca_file.exists()


def test_recovered_executor_uses_https(certificate):
    client = tls.SandboxTLSClient(certificate)
    owner = sandbox._RecoveredDockerExecutor(Mock(), logging.getLogger('tls-test'), '127.0.0.1',
                                             port=49000, tls_client=client)
    try:
        assert owner.base_url == 'https://127.0.0.1:49000'
    finally:
        owner.cleanup()


@pytest.mark.parametrize('status', [200, 302, 500])
def test_kernel_creation_rejects_non_created_status(status):
    lease = object.__new__(sandbox._DockerKernelLease)
    lease.base_url = 'https://sandbox-test:8888'
    lease._receive_timeout_seconds = 3
    lease._requests = Mock()
    lease._requests.post.return_value.status_code = status
    with pytest.raises(RuntimeError, match=f'status={status}'):
        lease._create_kernel()
    lease._requests.post.assert_called_once_with('https://sandbox-test:8888/api/kernels', timeout=3)


def test_trust_file_creation_failure_cleans_temporary_directory(certificate, monkeypatch, tmp_path):
    directory = Mock(name=str(tmp_path))
    directory.name = str(tmp_path)
    monkeypatch.setattr(tls.tempfile, 'TemporaryDirectory', lambda **kwargs: directory)
    monkeypatch.setattr(tls.Path, 'write_bytes', Mock(side_effect=OSError('disk full')))
    with pytest.raises(OSError, match='disk full'):
        tls.SandboxTLSClient(certificate)
    directory.cleanup.assert_called_once()


def test_tls_gateway_command_includes_certificate_and_key():
    command = sandbox._kernel_gateway_command('session-test')
    assert '--KernelGatewayApp.certfile=' + tls.TLS_CERTIFICATE in command
    assert '--KernelGatewayApp.keyfile=' + tls.TLS_DIRECTORY + '/server.key' in command
    assert command[:2] == ['python', '-c']
    assert 'session-test' in command


def test_running_legacy_container_requires_explicit_migration():
    container = Mock(status='running', labels={'com.nexent.sandbox': 'runtime'})
    with pytest.raises(tls.SandboxTLSMigrationRequired, match='Drain'):
        tls.require_tls_container(container)
    container.remove.assert_not_called()


def test_certificate_loaded_via_docker_api(certificate):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode='w') as archive:
        member = tarfile.TarInfo('server.crt')
        member.size = len(certificate)
        archive.addfile(member, io.BytesIO(certificate))
    container = Mock()
    container.get_archive.return_value = ([buffer.getvalue()], {})
    client = tls.load_container_tls(container)
    try:
        assert client.ca_file.read_bytes() == certificate
        container.get_archive.assert_called_once_with(tls.TLS_CERTIFICATE)
    finally:
        client.close()


@pytest.fixture
def https_server(certificate, tmp_path, request):
    if getattr(request, 'param', None) == 'expired':
        key, cert = request.getfixturevalue('expired_certificate')
        (tmp_path / 'server.key').write_bytes(key)
        (tmp_path / 'server.crt').write_bytes(cert)
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302 if self.path == '/redirect' else 200)
            self.send_header('Location', 'http://127.0.0.1:1/plaintext')
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(tmp_path / 'server.crt', tmp_path / 'server.key')
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_real_https_verification_and_no_plaintext_redirect(certificate, https_server):
    host, port = https_server
    client = tls.SandboxTLSClient(certificate)
    try:
        assert client.http.get(f'https://{host}:{port}', timeout=3).status_code == 200
        response = client.http.get(f'https://{host}:{port}/redirect', timeout=3)
        assert response.status_code == 302
        assert not response.history
        with pytest.raises(ValueError, match='require HTTPS'):
            client.http.get(f'http://{host}:{port}', timeout=3)
    finally:
        client.close()


def test_real_handshake_rejects_wrong_host_and_untrusted_ca(certificate, https_server):
    client = tls.SandboxTLSClient(certificate)
    try:
        for context, hostname in [
            (client.ssl_context, 'wrong-sandbox'),
            (ssl.create_default_context(), 'localhost'),
        ]:
            with socket.create_connection(https_server, timeout=3) as raw, pytest.raises(ssl.SSLCertVerificationError):
                context.wrap_socket(raw, server_hostname=hostname)
        # The same context used by WSS also validates the Docker DNS SAN.
        with (
            socket.create_connection(https_server, timeout=3) as raw,
            client.ssl_context.wrap_socket(raw, server_hostname='sandbox-test') as secured,
        ):
            assert secured.version() is not None
    finally:
        client.close()


@pytest.mark.parametrize('failure', ['wrong_ca', 'wrong_hostname'])
def test_https_and_wss_reject_invalid_peer(certificate, https_server, failure, monkeypatch):
    from websocket import create_connection

    host, port = https_server
    trust = generate_identity('other-container')[1] if failure == 'wrong_ca' else certificate
    client = tls.SandboxTLSClient(trust)
    sslopt = {'context': client.ssl_context}
    if failure == 'wrong_hostname':
        # Connect to the local test listener while validating an incorrect DNS name.
        original_getaddrinfo = socket.getaddrinfo

        def resolve_test_host(name, *args, **kwargs):
            return original_getaddrinfo('127.0.0.1' if name == 'wrong-sandbox' else name, *args, **kwargs)

        monkeypatch.setattr(socket, 'getaddrinfo', resolve_test_host)
        host = 'wrong-sandbox'
    try:
        with pytest.raises(SSLError):
            client.http.get(f'https://{host}:{port}', timeout=3)
        with pytest.raises(ssl.SSLCertVerificationError):
            create_connection(f'wss://{host}:{port}', sslopt=sslopt, timeout=3, http_no_proxy=[host])
    finally:
        client.close()


def test_expired_identity_is_rejected_before_launch(expired_certificate):
    key, cert = expired_certificate
    with pytest.raises(ValueError, match='not currently valid'):
        bootstrap.validate_identity(key, cert)


@pytest.mark.parametrize('https_server', ['expired'], indirect=True)
def test_https_and_wss_reject_expired_certificate(expired_certificate, https_server):
    from websocket import create_connection

    host, port = https_server
    client = tls.SandboxTLSClient(expired_certificate[1])
    sslopt = {'context': client.ssl_context}
    try:
        with pytest.raises(SSLError, match='expired'):
            client.http.get(f'https://{host}:{port}', timeout=3)
        with pytest.raises(ssl.SSLCertVerificationError, match='expired'):
            create_connection(f'wss://{host}:{port}', sslopt=sslopt, timeout=3, http_no_proxy=[host])
    finally:
        client.close()


def test_certificate_wait_handles_retry_timeout_and_cancellation(certificate, monkeypatch):
    from docker.errors import NotFound

    container = Mock()
    container.get_archive.side_effect = NotFound('not ready')
    with pytest.raises(RuntimeError, match='startup deadline'):
        tls.load_container_tls(container, timeout=0)
    monkeypatch.setattr(tls.time, 'sleep', Mock(side_effect=CancelledError))
    with pytest.raises(CancelledError):
        tls.load_container_tls(container)
    container.reset_mock()
    check_cancelled = Mock(side_effect=CancelledError)
    with pytest.raises(CancelledError):
        tls.load_container_tls(container, check_cancelled=check_cancelled)
    container.get_archive.assert_not_called()


@pytest.mark.parametrize('kind', ['archive_size', 'member_size', 'symlink', 'invalid_cert'])
def test_rejects_invalid_certificate_archives(kind):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode='w') as archive:
        member = tarfile.TarInfo('server.crt')
        data = b'x' * (16385 if kind == 'member_size' else 4)
        member.size = len(data)
        if kind == 'symlink':
            member.type = tarfile.SYMTYPE
            member.linkname = '/etc/shadow'
        archive.addfile(member, io.BytesIO(data))
    container = Mock()
    container.get_archive.return_value = ([b'x' * 65537 if kind == 'archive_size' else buffer.getvalue()], {})
    with pytest.raises((ValueError, ssl.SSLError)):
        tls.load_container_tls(container)


@pytest.mark.parametrize('failure', ['legacy', 'old_tls', 'certificate', 'handshake'])
def test_recovery_security_failure_preserves_running_owner(monkeypatch, failure, docker_system_inspect):
    container = Mock(status='running', labels={'com.nexent.sandbox': 'runtime'})
    container.name = sandbox.SANDBOX_CONTAINER_NAME
    container.attrs = {'NetworkSettings': {'Ports': {'8888/tcp': [
        {'HostIp': '127.0.0.1', 'HostPort': '49000'},
    ]}}}
    docker_system_inspect(container)
    if failure != 'legacy':
        container.labels[tls.TLS_LABEL] = tls.TLS_VERSION
    if failure == 'old_tls':
        container.labels[tls.TLS_LABEL] = '1'
    client = Mock()
    client.containers.list.return_value = [container]
    monkeypatch.setattr('docker.from_env', lambda: client)
    monkeypatch.setattr(sandbox, '_is_containerized_runtime', lambda: False)
    transport = Mock()
    transport.http.get.side_effect = SSLError('expired or wrong identity')
    loader = Mock(return_value=transport)
    if failure == 'certificate':
        loader.side_effect = ssl.SSLError('invalid certificate')
    monkeypatch.setattr(sandbox, 'load_container_tls', loader)
    config = sandbox.SandboxConfig(level=sandbox.SandboxLevel.DOCKER, scope=sandbox.SandboxScope.SYSTEM)
    pool = sandbox.SandboxPoolManager()
    logger_ = logging.getLogger(__name__)
    with pytest.raises((tls.SandboxTLSMigrationRequired, tls.SandboxTLSRecoveryError)):
        pool._acquire_shared_docker_kernel(config, logger_, False)
    container.remove.assert_not_called()
    client.containers.run.assert_not_called()
    if failure == 'handshake':
        transport.close.assert_called_once()
    if failure in ('legacy', 'old_tls'):
        with pytest.raises(tls.SandboxTLSMigrationRequired):
            pool._remove_stale_docker_containers(config, logger_)
        container.remove.assert_not_called()
