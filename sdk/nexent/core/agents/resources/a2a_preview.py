# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Project a remote answer snapshot onto the current sub-agent's preview."""

import uuid
from collections.abc import Callable

from nexent.core.agents.output.answer import PublicTextFilter


class A2AAnswerPreview:
    def __init__(self, publish: Callable[[str, str], None]) -> None:
        self._publish = publish
        self._text = ""
        self._step_id = uuid.uuid4().hex
        self._filter = PublicTextFilter()
        self.emitted = False

    def update(self, text: str) -> None:
        replaced = not text.startswith(self._text)
        if replaced:
            self._step_id = uuid.uuid4().hex
            self._filter = PublicTextFilter()
        delta = self._filter.push(text if replaced else text[len(self._text):])
        self._text = text
        if delta or (replaced and self.emitted):
            self._publish(delta, self._step_id)
            self.emitted = True
