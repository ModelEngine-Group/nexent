# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
from pathlib import Path
import logging
from typing import Any, Dict, Optional

from nexent.core.models.stt_model import BaseSTTModel
from nexent.core.models.tts_model import BaseTTSModel
from nexent.core.models.volc_stt_model import (
    VOLC_STT_2_HOURLY_RESOURCE_ID,
    VOLC_STT_LEGACY_RESOURCE_ID,
    VOLC_STT_LEGACY_WS_URL,
    VolcSTTConfig,
    VolcSTTModel,
)
from nexent.core.models.ali_stt_model import AliSTTConfig, AliSTTModel
from nexent.core.models.volc_tts_model import VolcTTSConfig, VolcTTSModel
from nexent.core.models.ali_tts_model import AliTTSConfig, AliTTSModel

from nexent.core.models.voice_errors import VoiceServiceException, STTConnectionException, TTSConnectionException

TEST_PCM_PATH = str(Path(__file__).with_name("assets") / "test_voice.pcm")
logger = logging.getLogger("voice_service")


class VoiceProvider:
    """Construct speech adapters and probe explicit provider configurations."""

    def _get_stt_model_from_config(
        self,
        model_factory: Optional[str] = None,
        model_name: Optional[str] = None,
        api_key: Optional[str] = None,
        model_appid: Optional[str] = None,
        access_token: Optional[str] = None,
        base_url: Optional[str] = None,
        language: str = "zh"
    ) -> BaseSTTModel:
        """
        Get the appropriate STT model based on model factory configuration.

        Args:
            model_factory: Model factory/vendor name
            model_name: Model name
            api_key: API key (for Ali STT)
            model_appid: Application ID (for Volcano STT)
            access_token: Access token (for Volcano STT)
            base_url: Custom WebSocket URL (optional)
            language: Language for speech recognition

        Returns:
            STT model instance based on configuration
        """
        # Default to Ali Cloud if model_factory is not specified or is dashscope
        use_volc = model_factory and model_factory.lower() in ["volc", "volcano", "volcengine", "火山引擎"]

        if use_volc:
            # Use Volcano Engine STT
            resource_id = (
                VOLC_STT_2_HOURLY_RESOURCE_ID
                if model_name == VOLC_STT_2_HOURLY_RESOURCE_ID
                else VOLC_STT_LEGACY_RESOURCE_ID
            )
            volc_config = VolcSTTConfig(
                appid=model_appid or "",
                access_token=access_token or "",
                ws_url=base_url or VOLC_STT_LEGACY_WS_URL,
                format="pcm",
                rate=16000,
                resourceid=resource_id,
            )
            return VolcSTTModel(volc_config, TEST_PCM_PATH)
        else:
            # Use Ali Cloud STT (default)
            ali_config = AliSTTConfig(
                api_key=api_key or "",
                model=model_name or "qwen3-asr-flash-realtime",
                language=language,
                ws_url=base_url if base_url else None,
                format="pcm",
                rate=16000,
                enable_vad=True,
                timeout=5
            )
            return AliSTTModel(ali_config, TEST_PCM_PATH)

    def _get_tts_model_from_config(
        self,
        model_factory: Optional[str] = None,
        api_key: Optional[str] = None,
        model_appid: Optional[str] = None,
        access_token: Optional[str] = None,
        speed_ratio: float = 1.0,
        base_url: Optional[str] = None,
        model: Optional[str] = None
    ) -> BaseTTSModel:
        """
        Get the appropriate TTS model based on model factory configuration.

        Args:
            model_factory: Model factory/vendor name
            api_key: API key (for Ali TTS)
            model_appid: Application ID (for Volcano TTS)
            access_token: Access token (for Volcano TTS)
            speed_ratio: Speech speed ratio
            base_url: Custom WebSocket URL (optional)
            model: Model name (for Ali TTS)

        Returns:
            TTS model instance based on configuration
        """
        use_volc = model_factory and model_factory.lower() in ["volc", "volcano", "volcengine", "火山引擎"]

        if use_volc:
            volc_config = VolcTTSConfig(
                appid=model_appid or "",
                token=access_token or "",
                speed_ratio=speed_ratio,
                ws_url=base_url or None,
            )
            return VolcTTSModel(volc_config)
        else:
            ali_config = AliTTSConfig(
                api_key=api_key or "",
                model=model or "qwen3-tts-flash",
                voice="Cherry",
                speech_rate=speed_ratio,
                ws_url=base_url if base_url else None
            )
            return AliTTSModel(ali_config)

    async def check_stt_connectivity(
        self,
        model_factory: Optional[str] = None,
        api_key: Optional[str] = None,
        model_appid: Optional[str] = None,
        access_token: Optional[str] = None,
        language: str = "zh",
        model: str = "qwen3-asr-flash-realtime",
        base_url: Optional[str] = None
    ) -> bool:
        """
        Check STT service connectivity.

        Args:
            model_factory: Model factory/vendor name (e.g., "volc", "dashscope")
            api_key: API key for Ali STT
            model_appid: Application ID for Volcano STT
            access_token: Access token for Volcano STT
            language: Language for speech recognition (default: zh)
            model: STT model name (default: qwen3-asr-flash-realtime)
            base_url: Custom WebSocket URL (optional)

        Returns:
            bool: True if STT service is connected, False otherwise

        Raises:
            STTConnectionException: If connectivity check fails
        """
        try:
            # Get STT model based on factory
            stt_model = self._get_stt_model_from_config(
                model_factory=model_factory,
                model_name=model,
                api_key=api_key,
                model_appid=model_appid,
                access_token=access_token,
                base_url=base_url,
                language=language
            )


            connected = await stt_model.check_connectivity()

            if not connected:
                logger.error("STT service connection failed")
                raise STTConnectionException("STT service connection failed")
            return connected
        except STTConnectionException:
            raise
        except Exception as e:
            logger.error(f"STT connectivity check failed: {str(e)}")
            raise STTConnectionException(f"STT connectivity check failed: {str(e)}") from e

    async def check_tts_connectivity(
        self,
        model_factory: Optional[str] = None,
        api_key: Optional[str] = None,
        model_appid: Optional[str] = None,
        access_token: Optional[str] = None,
        speed_ratio: float = 1.0,
        base_url: Optional[str] = None,
        model: Optional[str] = None
    ) -> bool:
        """
        Check TTS service connectivity.

        Args:
            model_factory: Model factory/vendor name (e.g., "volc", "dashscope")
            api_key: API key for Ali TTS
            model_appid: Application ID for Volcano TTS
            access_token: Access token for Volcano TTS
            speed_ratio: Speech speed ratio
            base_url: Custom WebSocket URL (optional)
            model: Model name (e.g., "qwen3-tts-flash")

        Returns:
            bool: True if TTS service is connected, False otherwise

        Raises:
            TTSConnectionException: If connectivity check fails
        """
        try:
            tts_model = self._get_tts_model_from_config(
                model_factory=model_factory,
                api_key=api_key,
                model_appid=model_appid,
                access_token=access_token,
                speed_ratio=speed_ratio,
                base_url=base_url,
                model=model
            )

            connected = await tts_model.check_connectivity()
            if not connected:
                msg = "TTS service connectivity check returned False"
                logger.warning(msg)
                raise TTSConnectionException(msg)
            return connected
        except TTSConnectionException:
            raise
        except Exception as e:
            logger.error(f"TTS connectivity check failed: {str(e)}")
            raise TTSConnectionException(f"TTS connectivity check failed: {str(e)}") from e

    async def check_voice_connectivity(
        self,
        model_type: str,
        stt_config: Optional[Dict[str, Any]] = None
    ) -> bool:
        """
        Check voice service connectivity based on model type.

        Args:
            model_type: Type of model to check ('stt' or 'tts')
            stt_config: Optional STT configuration dict

        Returns:
            bool: True if the specified service is connected, False otherwise

        Raises:
            VoiceServiceException: If model_type is invalid
            STTConnectionException: If STT connectivity check fails
            TTSConnectionException: If TTS connectivity check fails
        """
        try:
            if model_type == 'stt':
                model_factory = stt_config.get("model_factory") if stt_config else None
                api_key = stt_config.get("api_key") if stt_config else None
                model_appid = stt_config.get("model_appid") if stt_config else None
                access_token = stt_config.get("access_token") if stt_config else None
                language = stt_config.get("language", "zh") if stt_config else "zh"
                model = stt_config.get("model", "qwen3-asr-flash-realtime") if stt_config else "qwen3-asr-flash-realtime"
                base_url = stt_config.get("base_url") if stt_config else None

                return await self.check_stt_connectivity(
                    model_factory=model_factory,
                    api_key=api_key,
                    model_appid=model_appid,
                    access_token=access_token,
                    language=language,
                    model=model,
                    base_url=base_url
                )
            elif model_type == 'tts':
                model_factory = stt_config.get("model_factory") if stt_config else None
                api_key = stt_config.get("api_key") if stt_config else None
                model_appid = stt_config.get("model_appid") if stt_config else None
                access_token = stt_config.get("access_token") if stt_config else None
                speed_ratio = float(stt_config.get("speed_ratio", 1.0)) if stt_config else 1.0
                base_url = stt_config.get("base_url") if stt_config else None
                model = stt_config.get("model", "qwen3-tts-flash") if stt_config else "qwen3-tts-flash"

                connected = await self.check_tts_connectivity(
                    model_factory=model_factory,
                    api_key=api_key,
                    model_appid=model_appid,
                    access_token=access_token,
                    speed_ratio=speed_ratio,
                    base_url=base_url,
                    model=model
                )
                if not connected:
                    raise TTSConnectionException("TTS service connectivity check returned False")
                return connected
            else:
                logger.error(f"Unknown model type: {model_type}")
                raise VoiceServiceException(f"Unknown model type: {model_type}")
        except (STTConnectionException, TTSConnectionException):
            raise
        except Exception as e:
            logger.error(f"Voice service connectivity check failed: {str(e)}")
            raise VoiceServiceException(f"Voice service connectivity check failed: {str(e)}") from e
