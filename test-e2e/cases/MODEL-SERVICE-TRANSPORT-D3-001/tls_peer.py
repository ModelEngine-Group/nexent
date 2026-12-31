# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Case-owned TLS peer: controlled handshake closure, stalls and JSON responses."""
import json
from pathlib import Path
import socket
import ssl
import sys
import time

home, mode = Path(sys.argv[1]), sys.argv[2]
context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.minimum_version = ssl.TLSVersion.TLSv1_2
context.load_cert_chain(home / "cert.pem", home / "key.pem")


def record(kind):
    with (home / "wire.jsonl").open("a", encoding="utf-8") as log:
        log.write(json.dumps({"kind": kind}) + "\n")


with socket.socket() as listener:
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    ready = home / "ready.tmp"
    ready.write_text(json.dumps({"port": listener.getsockname()[1]}))
    ready.replace(home / "ready.json")
    attempts = 0
    while True:
        raw, _ = listener.accept()
        attempts += 1
        record("connection")
        raw.settimeout(4)
        try:
            if mode == "eof_once" and attempts == 1:
                raw.recv(4096)
                raw.shutdown(socket.SHUT_WR)
                continue
            if mode == "tls_stall":
                time.sleep(3)
                continue
            with context.wrap_socket(raw, server_side=True) as secure:
                buffer = b""
                while b"\r\n\r\n" not in buffer:
                    part = secure.recv(4096)
                    if not part:
                        raise OSError("Controlled client disconnected")
                    buffer += part
                headers, body = buffer.split(b"\r\n\r\n", 1)
                length = next(int(line.split(b":", 1)[1]) for line in headers.split(b"\r\n")
                              if line.lower().startswith(b"content-length:"))
                while len(body) < length:
                    part = secure.recv(4096)
                    if not part:
                        raise OSError("Controlled client disconnected")
                    body += part
                record("request")
                if mode == "header_stall":
                    time.sleep(3)
                    continue
                payload = json.dumps({"id": "tls-peer", "model": "qwen3.5-plus",
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": "TLS_RECOVERED"},
                                 "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}).encode()
                secure.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: "
                               + str(len(payload)).encode() + b"\r\n\r\n" + payload)
        except (OSError, ValueError):
            record("peer_failure")
        finally:
            raw.close()
