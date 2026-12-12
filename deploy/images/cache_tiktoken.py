# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import hashlib
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


ASSET_REVISION = "801f6b9ef38b27b60ecac4b5e13d4cd2d42e09cf"
ASSET_PATH = "tiktoken/cl100k_base.tiktoken"
UPSTREAM_URL = "https://openaipublic.blob.core.windows.net/encodings/cl100k_base.tiktoken"
EXPECTED_SHA256 = "223921b76ee99bde995b7ff738513eef100fb51d18c93597a113bcffe865b2a7"


def cache_encoding(endpoint: str, cache_dir: Path) -> None:
    url = f"{endpoint.rstrip('/')}/Nexent-AI/model-assets/resolve/{ASSET_REVISION}/{ASSET_PATH}"
    # tiktoken derives the cache filename from its original URL.
    cache_key = hashlib.sha1(UPSTREAM_URL.encode()).hexdigest()
    cache_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=cache_dir) as tmp_dir:
        download = Path(tmp_dir) / "cl100k_base.tiktoken"
        print(f"Downloading tiktoken cl100k_base from {url}", flush=True)
        subprocess.run(
            [
                "curl", "--fail", "--silent", "--show-error", "--location",
                "--proto", "=https", "--proto-redir", "=https",
                "--connect-timeout", "10", "--max-time", "30",
                "--retry", "2", "--retry-max-time", "60", "--output", str(download), url,
            ],
            check=True,
        )
        actual_sha256 = hashlib.sha256(download.read_bytes()).hexdigest()
        if actual_sha256 != EXPECTED_SHA256:
            raise ValueError(f"SHA-256 mismatch for {url}: expected {EXPECTED_SHA256}, got {actual_sha256}")
        download.chmod(0o644)
        download.replace(cache_dir / cache_key)


if __name__ == "__main__":
    cache_encoding(sys.argv[1], Path(os.environ["TIKTOKEN_CACHE_DIR"]))
