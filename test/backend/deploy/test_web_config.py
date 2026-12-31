# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Check Web configuration rendering without starting a server or a container."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml


WEB = Path(__file__).resolve().parents[3] / "deploy/images/dockerfiles/web"


@pytest.fixture
def render(tmp_path):
    missing_tools = [name for name in ("bash", "envsubst", "jq") if not shutil.which(name)]
    if missing_tools:
        pytest.skip(f"Web render needs its shell tools: {', '.join(missing_tools)}")
    (tmp_path / "site.conf.template").write_bytes((WEB / "site.conf.template").read_bytes())
    (tmp_path / "index.html").write_text('<html><head><base data-nexent-base href="./" /></head></html>')

    def execute(**env):
        subprocess.run(
            ["bash", "-c", 'source "$1"; render_config "$2" "$3" "$2"', "web-render",
             str(WEB / "configure.sh"), str(tmp_path), str(tmp_path / "run")],
            env={"PATH": os.environ.get("PATH", os.defpath), **env},
            cwd=tmp_path, text=True, capture_output=True, check=True, timeout=10,
        )
        return (tmp_path / "run/site.conf").read_text()

    return execute


@pytest.mark.parametrize("prefix", ["", "/nexent"])
def test_pdf_worker_module_has_javascript_type_under_assets(render, prefix):
    conf = render(NEXT_PUBLIC_BASE_PATH=prefix or "/")
    assets = conf.split("location ^~ /assets/ {", 1)[1].split("\n    }", 1)[0]
    assert r"location ~ \.mjs$ {" in assets
    assert "default_type application/javascript;" in assets
    assert "immutable" in assets
    assert "try_files $uri =404;" in assets


def test_gateway_and_attachment_proxy_ignore_legacy_environment(render):
    conf = render(
        HTTP_BACKEND="http://gateway.invalid:15013",
        MINIO_ENDPOINT="http://storage.invalid:19000",
        MINIO_EXTERNAL_ENDPOINT="http://signed.invalid:9010",
        MINIO_DEFAULT_BUCKET="unexpected-bucket",
        http_host="spoofed.invalid",
        nexent_relative_request="spoofed.invalid",
    )
    assert "upstream nexent_gateway { server nexent-gateway:5013; }" in conf
    assert "proxy_pass http://nexent_gateway/_web$nexent_relative_request;" in conf
    assert "proxy_set_header Host $http_host;" in conf
    assert "upstream nexent_minio { server nexent-minio:9000; }" in conf
    assert "location ^~ /nexent/attachments/" in conf
    assert "proxy_pass http://nexent_minio$nexent_relative_request;" in conf
    assert "proxy_set_header Host nexent-minio:9000;" in conf
    assert "proxy_set_header Cookie \"\";" in conf
    assert "proxy_set_header Authorization \"\";" in conf
    assert ".invalid" not in conf
    assert "unexpected-bucket" not in conf
    assert not any(line.strip().startswith("resolver ") for line in conf.splitlines())


@pytest.mark.parametrize("prefix", ["", "/team_1/web-v2~x"])
def test_runtime_prefix_is_removed_before_location_matching(render, tmp_path, prefix):
    conf = render(NEXT_PUBLIC_BASE_PATH=prefix or "/")
    assert f"~^{prefix}(?<site_suffix>/.*)$ $site_suffix;" in conf
    assert f"~^{prefix}(?<raw_suffix>/.*)$" in conf
    assert f"return 307 {prefix}/$chosen_locale$nexent_relative_request;" in conf
    assert "rewrite ^ $nexent_site_path last;" in conf
    assert "location /api/ {" in conf
    assert "location ~ ^/(?:api/)?nb/ {" in conf
    assert f'<base data-nexent-base href="{prefix}/"' in (tmp_path / "run/index.html").read_text()
    if prefix:
        assert all(prefix not in line for line in conf.splitlines() if line.strip().startswith("location "))


@pytest.mark.parametrize("prefix", ["/team.v2", "/team\nreturn 200"])
def test_unsafe_runtime_prefix_is_rejected_before_rendering(render, tmp_path, prefix):
    with pytest.raises(subprocess.CalledProcessError) as failure:
        render(NEXT_PUBLIC_BASE_PATH=prefix)
    assert "Invalid NEXT_PUBLIC_BASE_PATH" in failure.value.stderr
    assert not (tmp_path / "run/site.conf").exists()


@pytest.mark.parametrize("prefix", ["", "/team/web"])
def test_custom_routes_are_included_in_the_web_server(render, prefix):
    conf = render(NEXT_PUBLIC_BASE_PATH=prefix)
    assert conf.endswith("    include /etc/nexent-web/routes.d/*.conf;\n}\n")


@pytest.mark.parametrize("filename", ["docker-compose.yml", "docker-compose.prod.yml"])
def test_compose_mounts_custom_routes_read_only(filename):
    compose = WEB.parents[2] / "docker/compose" / filename
    services = yaml.safe_load(compose.read_text())["services"]
    assert "${ROOT_DIR}/nginx/routes.d:/etc/nexent-web/routes.d:ro" in services["nexent-web"]["volumes"]


def test_northbound_routes_use_fixed_gateway(render):
    conf = render(NORTHBOUND_API_SERVER="https://unused.test:19000/api")
    assert "upstream nexent_gateway { server nexent-gateway:5013; }" in conf
    assert "proxy_pass http://nexent_gateway$nexent_northbound_request;" in conf
    assert "'' $nexent_northbound_canonical_request;" in conf
    assert "~^/api(?<northbound_suffix>/nb/.*)$ $northbound_suffix;" in conf
    assert "default /_web$nexent_northbound_canonical_request;" in conf
    assert "unused.test" not in conf


def test_browser_api_uses_one_gateway_location_and_timeout(render):
    conf = render(PROXY_TIMEOUT_MS="1234", SSE_PROXY_TIMEOUT_MS="2345", PROXY_WS_TIMEOUT_MS="0")
    assert conf.count("proxy_pass http://nexent_gateway/_web$nexent_relative_request;") == 1
    assert "location /api/ {" in conf
    assert "location = /api/frontend-config {" in conf
    assert "map $uri $voice_upgrade {\n    default '';\n    ~^/api/voice/ $http_upgrade;\n}" in conf
    assert "proxy_read_timeout 1234ms;" in conf and "proxy_send_timeout 1234ms;" in conf
    assert "location ~ ^/(?:api/)?nb/ {\n        proxy_read_timeout 2345ms;" in conf


def test_formatted_timeout_also_supplies_the_northbound_default(render):
    conf = render(PROXY_TIMEOUT_MS=" +00123 ", SSE_PROXY_TIMEOUT_MS="")
    assert conf.count("proxy_read_timeout 123ms;") == 2
    assert "proxy_send_timeout 123ms;" in conf


@pytest.mark.parametrize("mode", ["disabled", "self-signed", "custom"])
def test_protocol_selection_only_changes_tls_on_port_3000(render, mode):
    conf = render(NEXENT_HTTPS_MODE=mode)
    listeners = [line.strip() for line in conf.splitlines() if line.strip().startswith("listen ")]
    if mode == "disabled":
        assert listeners == ["listen 0.0.0.0:3000;", "listen [::]:3000;"]
        assert "ssl_certificate " not in conf and "ssl_certificate_key " not in conf
    else:
        assert listeners == ["listen 0.0.0.0:3000 ssl;", "listen [::]:3000 ssl;"]
        assert "ssl_certificate /etc/nginx/ssl/server.pem;" in conf
        assert "ssl_certificate_key /etc/nginx/ssl/server.key;" in conf
        assert "ssl_protocols TLSv1.2 TLSv1.3;" in conf


def test_public_json_escapes_values_and_contains_only_public_addresses(render, tmp_path):
    share = 'https://外部.example/"quoted"\n\\share'
    output = tmp_path / "run/frontend-config.json"
    render(NEXT_PUBLIC_SHARE_BASE_URL=share, PRIVATE_TOKEN="test-only")
    assert json.loads(output.read_text()) == {"shareBaseUrl": share}
    render(SHARE_BASE_URL="explicit", NEXT_PUBLIC_SHARE_BASE_URL=share,
           NORTHBOUND_EXTERNAL_URL="  https://outside.example/api///  ", PRIVATE_TOKEN="test-only")
    assert json.loads(output.read_text()) == {"shareBaseUrl": "explicit"}


@pytest.mark.parametrize(("overrides", "interval", "size", "count"), [
    ({}, "1", "52428800", "30"),
    ({"LOG_ROTATION_INTERVAL": "3", "LOG_MAX_BYTES": "4096", "LOG_BACKUP_COUNT": "7"}, "3", "4096", "7"),
    ({"LOG_ROTATION_INTERVAL": "", "LOG_MAX_BYTES": "0", "LOG_BACKUP_COUNT": "0"}, "1", "9223372036854775807", "-1"),
])
def test_file_logging_schedules_rotation_inside_web(render, tmp_path, overrides, interval, size, count):
    log_dir = "/mnt/nexent-data/logs/web"
    conf = render(**overrides)
    runtime = tmp_path / "run"
    assert f"access_log {log_dir}/nexent_web.log web;" in conf
    assert "error_log /dev/stderr crit;" in conf
    assert f"error_log {log_dir}/nexent_web_error.log crit;" in conf
    cron = (runtime / "cron/root").read_text().splitlines()
    assert len(cron) == 3
    for job, suffix in zip(cron, ("", "_error", "_crond")):
        config = runtime / f"logrotate{suffix}.conf"
        directives = [line.strip() for line in config.read_text().splitlines()]
        assert directives[0] == f'"{log_dir}/nexent_web{suffix}.log" {{'
        assert {f"size {size}", f"rotate {count}", "missingok", "notifempty"} <= set(directives)
        if suffix == "_crond":
            assert "create" in directives and "postrotate" not in directives
        else:
            assert {"nocreate", "postrotate", 'kill -USR1 "$(cat /run/nginx.pid)"'} <= set(directives)
        assert job.startswith("* * * * * ")
        args = f"{interval} {log_dir} {suffix}".rstrip()
        assert job.endswith(f"nexent-web-logrotate {args}; }} >>{log_dir}/nexent_web_crond.log 2>&1")


def test_file_log_location_cannot_be_overridden(render, tmp_path):
    conf = render(WEB_LOG_DIR="/tmp/legacy-log-dir")
    assert "access_log /dev/stdout web;" in conf
    assert "access_log /mnt/nexent-data/logs/web/nexent_web.log web;" in conf
    assert "error_log /mnt/nexent-data/logs/web/nexent_web_error.log crit;" in conf
    assert "/tmp/legacy-log-dir" not in conf
    assert "/tmp/legacy-log-dir" not in (tmp_path / "run/logrotate.conf").read_text()
    assert "/tmp/legacy-log-dir" not in (tmp_path / "run/logrotate_error.conf").read_text()
    assert "/tmp/legacy-log-dir" not in (tmp_path / "run/logrotate_crond.conf").read_text()
    assert "/tmp/legacy-log-dir" not in (tmp_path / "run/cron/root").read_text()


def test_access_log_records_the_sanitized_path_second(render):
    conf = render()
    assert '"~^(?<log_original_path>[^?]+)" $log_original_path;' in conf
    assert "default $nexent_log_original_path;" in conf
    assert "{shareId}" in conf and "{share_token}" in conf and "{invitation_code}" in conf
    assert "{conversation_id}" not in conf and "{asset_id}" not in conf and "{object}" not in conf
    log_format, = (line for line in conf.splitlines() if line.startswith("log_format web "))
    assert log_format == (
        "log_format web '$nexent_log_timestamp $nexent_log_path $request_method $status "
        "$body_bytes_sent $request_time';"
    )
    assert '"$log_year/$log_month/$log_day $log_time";' in conf


def test_error_log_records_failed_http_requests(render):
    conf = render()
    assert "map $status $nexent_log_http_error {\n    default 0;\n    ~^[45] 1;\n}" in conf
    assert "access_log /mnt/nexent-data/logs/web/nexent_web_error.log web if=$nexent_log_http_error;" in conf


@pytest.mark.parametrize("overrides", [
    {"LOG_MAX_BYTES": "4096\nrotate 0"},
    {"LOG_MAX_BYTES": "9007199254740992"},
    {"LOG_BACKUP_COUNT": "-2"},
    {"LOG_BACKUP_COUNT": "2147483648"},
])
def test_invalid_rotation_settings_prevent_file_logging_startup(render, tmp_path, overrides):
    with pytest.raises(subprocess.CalledProcessError) as failure:
        render(**overrides)
    assert "Invalid LOG_MAX_BYTES or LOG_BACKUP_COUNT" in failure.value.stderr
    assert not (tmp_path / "run/logrotate.conf").exists()
    assert not (tmp_path / "run/logrotate_error.conf").exists()
    assert not (tmp_path / "run/logrotate_crond.conf").exists()
    assert not (tmp_path / "run/cron").exists()


@pytest.mark.parametrize("interval", ["0", "-1", "1.5", "9007199254740992", "3\n* * * * * false"])
def test_rotation_interval_requires_a_positive_integer(render, tmp_path, interval):
    with pytest.raises(subprocess.CalledProcessError) as failure:
        render(LOG_ROTATION_INTERVAL=interval)
    assert "LOG_ROTATION_INTERVAL must be a positive integer" in failure.value.stderr
    assert not (tmp_path / "run/cron").exists()


@pytest.mark.parametrize("invalid", [
    {"PROXY_TIMEOUT_MS": "0"},
    {"PROXY_TIMEOUT_MS": "9007199254740992"},
    {"SSE_PROXY_TIMEOUT_MS": "1200\nreturn 200"},
    {"NEXT_PUBLIC_BASE_PATH": "/team/"},
    {"NEXT_PUBLIC_BASE_PATH": "team"},
    {"NEXENT_HTTPS_MODE": "external"},
])
def test_invalid_configuration_fails_before_serving(render, invalid):
    with pytest.raises(subprocess.CalledProcessError):
        render(**invalid)
