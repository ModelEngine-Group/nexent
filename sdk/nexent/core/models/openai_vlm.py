# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import asyncio
import base64
import logging
import os
from typing import List, Dict, Any, Union, BinaryIO

from smolagents.models import ChatMessage

from ..model_errors import model_error_diagnostics
from ..models import OpenAIModel
from ..concurrency import run_blocking
from ..utils.observer import MessageObserver
from ...monitor.model_fact import suppress_model_attempts

logger = logging.getLogger(__name__)


class OpenAIVLModel(OpenAIModel):
    def __init__(
        self,
        observer: MessageObserver,
        temperature: float | None = None,
        top_p: float | None = None,
        frequency_penalty: float = 0.5,
        max_tokens: int = 512,
        ssl_verify: bool = True,
        *args,
        **kwargs,
    ):
        """
        Initialize VLM model. Accepts `ssl_verify` and forwards it to parent.
        """
        super().__init__(observer=observer, ssl_verify=ssl_verify, top_p=top_p, *args, **kwargs)
        self.temperature = temperature
        self.frequency_penalty = frequency_penalty
        self.max_tokens = max_tokens
        self._current_request = None  # Used to store the current request

    async def check_connectivity(self) -> bool:
        """
        Check the connectivity of the VLM model by sending a test request with
        a text prompt and an image. VLM APIs (especially DashScope qwen-vl)
        require specific format: content as a list with 'type': 'image' and
        'type': 'text' objects.

        Returns:
            bool: True if the model responds successfully, otherwise False.
        """
        # Use local test image from images folder - anchor on the nexent
        # package root (asset lives in nexent/assets/). A relative dirname
        # chain worked here only by coincidence of module depth and broke in
        # the gateway copy of this probe; anchoring on the package makes both
        # robust against future module moves.
        import nexent
        module_dir = os.path.dirname(os.path.abspath(nexent.__file__))
        test_image_path = os.path.join(module_dir, "assets", "git-flow.png")
        if os.path.exists(test_image_path):
            base64_image = self.encode_image(test_image_path)
            # Detect image format for proper MIME type
            _, ext = os.path.splitext(test_image_path)
            image_format = ext.lower()[1:] if ext else "png"
            if image_format == "jpg":
                image_format = "jpeg"

            content_parts: List[Dict[str, Any]] = [
                {"type": "image_url", "image_url": {"url": f"data:image/{image_format};base64,{base64_image}"}},
                {"type": "text", "text": "Hello"},
            ]
        else:
            # Fallback to remote URL if local image not found
            test_image_url = "https://help-static-aliyun-doc.aliyuncs.com/file-manage-files/zh-CN/20250925/thtclx/input1.png"
            content_parts = [
                {"type": "image_url", "image_url": {"url": test_image_url}},
                {"type": "text", "text": "Hello"},
            ]

        try:
            with suppress_model_attempts():
                await run_blocking(
                    "openai-vlm-connectivity",
                    self.client.chat.completions.create,
                    model=self.model_id,
                    messages=[{"role": "user", "content": content_parts}],
                    max_tokens=5,
                    stream=False,
                )
            return True
        except Exception as e:
            logger.error("VLM connectivity check failed: %s", model_error_diagnostics(e, client=self.client))
            return False

    def encode_image(self, image_input: Union[str, BinaryIO]) -> str:
        """
        Encode an image file or file stream into a base64 string.

        Args:
            image_input: Image file path or file stream object.

        Returns:
            str: Base64 encoded image data.
        """
        if isinstance(image_input, str):
            with open(image_input, "rb") as image_file:
                return base64.b64encode(image_file.read()).decode('utf-8')
        else:
            # For file stream objects, read directly
            return base64.b64encode(image_input.read()).decode('utf-8')

    def prepare_image_message(self, image_input: Union[str, BinaryIO], system_prompt: str = "Describe this picture.") -> \
    List[Dict[str, Any]]:
        """
        Prepare a message format containing an image.

        Args:
            image_input: Image file path or file stream object.
            system_prompt: System prompt.

        Returns:
            List[Dict[str, Any]]: Prepared message list.
        """
        base64_image = self.encode_image(image_input)

        # Detect image format
        image_format = "jpeg"  # Default format
        if isinstance(image_input, str) and os.path.exists(image_input):
            _, ext = os.path.splitext(image_input)
            if ext.lower() in ['.png', '.jpg', '.jpeg', '.gif', '.webp']:
                image_format = ext.lower()[1:]  # Remove the dot
                if image_format == 'jpg':
                    image_format = 'jpeg'

        messages = [{"role": "system", "content": [{"text": system_prompt, "type": "text"}]}, {"role": "user",
            "content": [{"type": "image_url",
                "image_url": {"url": f"data:image/{image_format};base64,{base64_image}", "detail": "auto"}}]}]

        return messages

    def prepare_media_message(
            self,
            media_input: Union[str, BinaryIO],
            media_type: str,
            content_type: str,
            system_prompt: str) -> List[Dict[str, Any]]:
        """
        Prepare an OpenAI-compatible multimodal message for audio or video inputs.

        Args:
            media_input: Media file path or file stream object.
            media_type: Either "audio" or "video".
            content_type: MIME type for the data URL.
            system_prompt: System prompt.

        Returns:
            List[Dict[str, Any]]: Prepared message list.
        """
        if media_type not in ("audio", "video"):
            raise ValueError(f"Unsupported media type: {media_type}")

        base64_media = self.encode_image(media_input)
        media_url_key = f"{media_type}_url"
        media_config: Dict[str, Any] = {"url": f"data:{content_type};base64,{base64_media}"}
        if media_type == "video":
            media_config.update({"detail": "high", "max_frames": 16, "fps": 1})

        messages = [
            {
                "role": "user",
                "content": [
                    {
                        "type": media_url_key,
                        media_url_key: media_config
                    },
                    {"type": "text", "text": system_prompt}
                ]
            }
        ]
        return messages

    def analyze_image(self, image_input: Union[str, BinaryIO],
            system_prompt: str = "Please describe this picture concisely and carefully, within 200 words.", stream: bool = True,
            **kwargs) -> ChatMessage:
        """
        Analyze image content.

        Args:
            image_input: Image file path or file stream object.
            system_prompt: System prompt.
            stream: Whether to output in streaming mode.
            **kwargs: Other parameters.

        Returns:
            ChatMessage: Message returned by the model.
        """
        messages = self.prepare_image_message(image_input, system_prompt)
        # Call __call__ explicitly so instance-level mocks work in tests.
        return self.__call__(messages=messages, **kwargs)

    def analyze_audio(
            self,
            audio_input: Union[str, BinaryIO],
            system_prompt: str = "Please analyze this audio carefully.",
            content_type: str = "audio/mpeg",
            **kwargs) -> ChatMessage:
        """Analyze audio content using the configured multimodal model."""
        messages = self.prepare_media_message(audio_input, "audio", content_type, system_prompt)
        return self.__call__(messages=messages, **kwargs)

    def analyze_video(
            self,
            video_input: Union[str, BinaryIO],
            system_prompt: str = "Please analyze this video carefully.",
            content_type: str = "video/mp4",
            **kwargs) -> ChatMessage:
        """Analyze video content using the configured multimodal model."""
        messages = self.prepare_media_message(video_input, "video", content_type, system_prompt)
        return self.__call__(messages=messages, **kwargs)
