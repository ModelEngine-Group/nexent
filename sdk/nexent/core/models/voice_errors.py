# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.


class VoiceServiceException(Exception):
    """Raised when voice service fails."""

    pass


class STTConnectionException(Exception):
    """Raised when STT service connection fails."""

    pass


class TTSConnectionException(Exception):
    """Raised when TTS service connection fails."""

    pass
