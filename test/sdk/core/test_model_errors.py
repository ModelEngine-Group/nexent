# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import httpx
import pytest

from nexent.core.model_errors import model_error_diagnostics


@pytest.mark.parametrize(
    ("headers", "echo", "expected"),
    [
        (
            [("Cookie", 'session=synthetic-session; route="synthetic-route=="')],
            "session=synthetic-session and synthetic-route==",
            "session=[redacted] and [redacted]",
        ),
        (
            [("Cookie", "broken; blank=; route=synthetic-route")],
            "synthetic-route",
            "[redacted]",
        ),
        (
            [
                ("Set-Cookie", "session=synthetic-session; HttpOnly; Path=/api"),
                ("Set-Cookie", "route=synthetic-route; Max-Age=600"),
            ],
            "synthetic-session and synthetic-route for /api (600)",
            "[redacted] and [redacted] for /api (600)",
        ),
        (
            [("Cookie", r'session="synthetic\054value"; other=synthetic-other')],
            r"synthetic,value and synthetic\054value",
            "[redacted] and [redacted]",
        ),
    ],
)
def test_model_error_diagnostics_redacts_partial_cookie_echoes(headers, echo, expected):
    request = httpx.Request("POST", "https://example.invalid", headers=headers)
    error = httpx.RequestError(f"Provider rejected {echo}", request=request)

    assert model_error_diagnostics(error)["error_message"] == f"Provider rejected {expected}"
