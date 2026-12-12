# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from collections.abc import Iterator
from itertools import count

from contracts.constants.constants import LANGUAGE


def copy_name_candidates(
    base_name: str, *, language: str, max_length: int | None = None
) -> Iterator[str]:
    """Yield localized copy names in collision order."""
    copy_suffix = " Copy" if language == LANGUAGE["EN"] else " 副本"
    for index in count(1):
        suffix = copy_suffix if index == 1 else f"{copy_suffix} {index}"
        base = base_name
        if max_length is not None:
            base = base[:max(max_length - len(suffix), 1)]
            base = base.rstrip() or base
        yield f"{base}{suffix}"
