# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Ship the probe and its history reader together without installing code in the image."""

import subprocess
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile


def copy_probe(source, container, target):
    with tempfile.TemporaryDirectory() as directory:
        archive = Path(directory) / "probe.pyz"
        with ZipFile(archive, "w") as bundle:
            bundle.write(source, "__main__.py")
            bundle.write(Path(__file__).with_name("jiuwen_history.py"), "jiuwen_history.py")
        subprocess.run(["docker", "cp", str(archive), f"{container}:{target}"], check=True, timeout=30)


if __name__ == "__main__":
    copy_probe(*sys.argv[1:])
