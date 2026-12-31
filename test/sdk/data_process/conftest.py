# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest


@pytest.fixture(scope="session")
def file_splitter_module():
    """Load the format implementation without initializing the document processor."""
    source = Path(__file__).resolve().parents[3] / "sdk/nexent/data_process/file_splitter.py"
    spec = spec_from_file_location("_ut_data_process_file_splitter", source)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
