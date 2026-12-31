# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from contextlib import contextmanager
from contextvars import ContextVar

import httpx

VOICE_TIMEOUT_ERRORS = (TimeoutError, httpx.TimeoutException)
_probing = ContextVar("voice_connectivity_probe", default=False)


@contextmanager
def propagate_voice_transport_errors():
    """Keep transport failures distinct only during a model health check."""
    token = _probing.set(True)
    try:
        yield
    finally:
        _probing.reset(token)


def raise_for_voice_transport_error(exc: Exception) -> None:
    """Preserve the normal SDK return contract outside the current probe."""
    if not _probing.get():
        return
    if isinstance(exc, VOICE_TIMEOUT_ERRORS) or isinstance(exc, ConnectionError):
        raise exc
    if isinstance(exc, OSError):
        raise ConnectionError("Voice provider connection failed") from exc

    from websockets.exceptions import ConnectionClosed, InvalidStatus

    # Temporary handshake failures say nothing about the saved credentials.
    if isinstance(exc, InvalidStatus):
        status = exc.response.status_code
        if status in (408, 504):
            raise TimeoutError("Voice provider handshake timed out") from exc
        if status == 429 or 500 <= status < 600:
            raise ConnectionError("Voice provider temporarily unavailable") from exc

    # A policy rejection (1008) is conclusive, a lost connection is not.
    if isinstance(exc, ConnectionClosed) and (
        exc.rcvd is None or exc.rcvd.code in {1006, 1011, 1012, 1013, 1014}
    ):
        raise ConnectionError("Voice provider disconnected") from exc


class VoiceServiceException(Exception):
    """Raised when voice service fails."""

    pass


class STTConnectionException(Exception):
    """Raised when STT service connection fails."""

    pass


class TTSConnectionException(Exception):
    """Raised when TTS service connection fails."""

    pass
