# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Tests for OpenAIVLMAdapter - the VLM protocol that lives on the adapter."""

import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from nexent.core.gateway.modality import ModelEngineVLMAdapter, OpenAIVLMAdapter


@pytest.fixture()
def vlm_adapter():
    """Return an OpenAIVLMAdapter with a mocked _model."""
    adapter = OpenAIVLMAdapter.__new__(OpenAIVLMAdapter)
    inner = MagicMock()
    inner.model_id = "dummy-model"
    inner.client.chat.completions.create = MagicMock()
    adapter._model = inner
    return adapter


# Tests for check_connectivity


@pytest.mark.asyncio
async def test_check_connectivity_success(vlm_adapter):
    """check_connectivity should return True when no exception is raised."""
    with patch(
        "nexent.core.gateway.modality.vlm.openai.run_blocking",
        new_callable=AsyncMock,
        return_value=None,
    ) as mock_run_blocking:
        result = await vlm_adapter.check_connectivity()

    assert result is True
    mock_run_blocking.assert_awaited_once()


@pytest.mark.asyncio
async def test_check_connectivity_failure(vlm_adapter, caplog):
    """check_connectivity should return False when managed execution raises."""
    vlm_adapter._model.client.api_key = "synthetic-provider-key"
    with patch(
        "nexent.core.gateway.modality.vlm.openai.run_blocking",
        new_callable=AsyncMock,
        side_effect=ConnectionError("Provider echoed synthetic-provider-key"),
    ):
        result = await vlm_adapter.check_connectivity()
    assert result is False
    assert "ConnectionError" in caplog.text
    assert "synthetic-provider-key" not in caplog.text
    assert "Provider echoed [redacted]" in caplog.text


@pytest.mark.asyncio
async def test_check_connectivity_uses_fallback_url(vlm_adapter):
    """check_connectivity should use fallback remote URL when local image missing."""

    async def mock_run_blocking(*args, **kwargs):
        return None

    with patch.object(vlm_adapter, "encode_image", return_value=""), \
         patch("nexent.core.gateway.modality.vlm.openai.run_blocking",
               new_callable=AsyncMock, side_effect=mock_run_blocking):
        import os.path

        with patch.object(os.path, "exists", return_value=False):
            result = await vlm_adapter.check_connectivity()

    assert result is True


@pytest.mark.asyncio
async def test_check_connectivity_jpg_to_jpeg_conversion(vlm_adapter):
    """check_connectivity should convert jpg to jpeg format for MIME type."""
    import os.path

    def mock_exists(path):
        return "git-flow" in str(path)

    def mock_splitext(path):
        if "git-flow" in str(path):
            return ("", ".jpg")
        return ("", "")

    async def mock_run_blocking(*args, **kwargs):
        return None

    with patch.object(os.path, "exists", side_effect=mock_exists), \
         patch.object(os.path, "splitext", side_effect=mock_splitext), \
         patch.object(vlm_adapter, "encode_image", return_value="fakebase64"), \
         patch("nexent.core.gateway.modality.vlm.openai.run_blocking",
               new_callable=AsyncMock, side_effect=mock_run_blocking):
        result = await vlm_adapter.check_connectivity()

    assert result is True


# Tests for encode_image


def test_encode_image_with_file_path(vlm_adapter, tmp_path):
    test_image = tmp_path / "test.png"
    test_image.write_bytes(b"fake image data")

    result = vlm_adapter.encode_image(str(test_image))

    expected = base64.b64encode(b"fake image data").decode('utf-8')
    assert result == expected


def test_encode_image_with_binary_io(vlm_adapter):
    mock_file = MagicMock()
    mock_file.read.return_value = b"binary image data"

    result = vlm_adapter.encode_image(mock_file)

    expected = base64.b64encode(b"binary image data").decode('utf-8')
    assert result == expected


# Tests for prepare_image_message


def test_prepare_image_message_with_png_file(vlm_adapter, tmp_path):
    test_image = tmp_path / "test.png"
    test_image.write_bytes(b"fake png data")

    messages = vlm_adapter.prepare_image_message(str(test_image))

    assert len(messages) == 2
    assert messages[0]["role"] == "system"
    assert messages[1]["role"] == "user"
    assert "data:image/png;base64," in messages[1]["content"][0]["image_url"]["url"]


def test_prepare_image_message_with_jpg_file(vlm_adapter, tmp_path):
    test_image = tmp_path / "test.jpg"
    test_image.write_bytes(b"fake jpg data")

    messages = vlm_adapter.prepare_image_message(str(test_image))

    assert "data:image/jpeg;base64," in messages[1]["content"][0]["image_url"]["url"]


def test_prepare_image_message_with_jpeg_file(vlm_adapter, tmp_path):
    test_image = tmp_path / "test.jpeg"
    test_image.write_bytes(b"fake jpeg data")

    messages = vlm_adapter.prepare_image_message(str(test_image))

    assert "data:image/jpeg;base64," in messages[1]["content"][0]["image_url"]["url"]


def test_prepare_image_message_with_gif_file(vlm_adapter, tmp_path):
    test_image = tmp_path / "test.gif"
    test_image.write_bytes(b"fake gif data")

    messages = vlm_adapter.prepare_image_message(str(test_image))

    assert "data:image/gif;base64," in messages[1]["content"][0]["image_url"]["url"]


def test_prepare_image_message_with_webp_file(vlm_adapter, tmp_path):
    test_image = tmp_path / "test.webp"
    test_image.write_bytes(b"fake webp data")

    messages = vlm_adapter.prepare_image_message(str(test_image))

    assert "data:image/webp;base64," in messages[1]["content"][0]["image_url"]["url"]


def test_prepare_image_message_with_binary_io(vlm_adapter):
    mock_file = MagicMock()
    mock_file.read.return_value = b"binary data"

    messages = vlm_adapter.prepare_image_message(mock_file)

    assert "data:image/jpeg;base64," in messages[1]["content"][0]["image_url"]["url"]


def test_prepare_image_message_custom_system_prompt(vlm_adapter, tmp_path):
    test_image = tmp_path / "test.png"
    test_image.write_bytes(b"fake png data")

    custom_prompt = "What is in this image?"
    messages = vlm_adapter.prepare_image_message(str(test_image), system_prompt=custom_prompt)

    assert messages[0]["content"][0]["text"] == custom_prompt


# Tests for analyze_image / analyze_audio / analyze_video


def test_analyze_image_calls_prepare_image_message(vlm_adapter, tmp_path):
    """analyze_image should call prepare_image_message and delegate to _model."""
    test_image = tmp_path / "test.png"
    test_image.write_bytes(b"fake png data")

    with patch.object(vlm_adapter, "prepare_image_message",
                           return_value=[{"role": "user", "content": "test"}]) as mock_prepare:
        custom_prompt = "Describe this image"
        vlm_adapter.analyze_image(str(test_image), system_prompt=custom_prompt, stream=False)

        mock_prepare.assert_called_once_with(str(test_image), custom_prompt)
        vlm_adapter._model.assert_called_once()
        # ensure the prepared messages were forwarded to _model
        _, kwargs = vlm_adapter._model.call_args
        assert kwargs["messages"] == [{"role": "user", "content": "test"}]


def test_prepare_media_message_audio(vlm_adapter):
    audio_stream = MagicMock()
    audio_stream.read.return_value = b"audio bytes"

    messages = vlm_adapter.prepare_media_message(
        audio_stream,
        media_type="audio",
        content_type="audio/mpeg",
        system_prompt="Listen carefully",
    )

    assert messages[0]["content"][0]["type"] == "audio_url"
    assert messages[0]["content"][0]["audio_url"]["url"].startswith("data:audio/mpeg;base64,")
    assert messages[0]["content"][1] == {"type": "text", "text": "Listen carefully"}


def test_prepare_media_message_video(vlm_adapter):
    video_stream = MagicMock()
    video_stream.read.return_value = b"video bytes"

    messages = vlm_adapter.prepare_media_message(
        video_stream,
        media_type="video",
        content_type="video/mp4",
        system_prompt="Watch carefully",
    )

    assert messages[0]["content"][0]["type"] == "video_url"
    assert messages[0]["content"][0]["video_url"]["url"].startswith("data:video/mp4;base64,")
    assert messages[0]["content"][0]["video_url"]["max_frames"] == 16
    assert messages[0]["content"][0]["video_url"]["fps"] == 1
    assert messages[0]["content"][1] == {"type": "text", "text": "Watch carefully"}


def test_analyze_audio_calls_prepare_media_message(vlm_adapter):
    with patch.object(vlm_adapter, "prepare_media_message",
                           return_value=[{"role": "user", "content": "test"}]) as mock_prepare:
        vlm_adapter.analyze_audio("audio.mp3", system_prompt="Analyze", content_type="audio/mpeg")

        mock_prepare.assert_called_once_with("audio.mp3", "audio", "audio/mpeg", "Analyze")
        vlm_adapter._model.assert_called_once()


def test_analyze_video_calls_prepare_media_message(vlm_adapter):
    with patch.object(vlm_adapter, "prepare_media_message",
                           return_value=[{"role": "user", "content": "test"}]) as mock_prepare:
        vlm_adapter.analyze_video("video.mp4", system_prompt="Analyze", content_type="video/mp4")

        mock_prepare.assert_called_once_with("video.mp4", "video", "video/mp4", "Analyze")
        vlm_adapter._model.assert_called_once()


def test_invoke_sync_dispatches_by_media_type(vlm_adapter):
    """invoke_sync routes to the adapter's own analyze_* via _METHOD_MAP."""
    with patch.object(vlm_adapter, "analyze_image", return_value="img-result") as mock_analyze:
        from nexent.core.gateway.modality import VLMRequest
        result = vlm_adapter.invoke_sync(
            VLMRequest(media_type="image", media_input=b"bytes", prompt="p", stream=False)
        )
    assert result == "img-result"
    mock_analyze.assert_called_once_with(b"bytes", system_prompt="p", stream=False)


# Regression: _build_model must not leak frequency_penalty onto the wire.


def test_build_model_does_not_send_frequency_penalty():
    """Real _build_model (offline OpenAIModel construction) must keep
    frequency_penalty out of self.kwargs - smolagents merges self.kwargs into
    every chat.completions.create, so leaking it would silently send
    frequency_penalty=0.5 to the VLM API. The original OpenAIVLModel set it
    only as a dead instance attribute (never forwarded, never read).
    """
    from nexent.core.gateway.model_context import VLMContext
    from nexent.core.utils.observer import MessageObserver

    adapter = OpenAIVLMAdapter(VLMContext(
        modality="vlm",
        factory="openai",
        model_name="qwen-vl-max",
        display_name="vlm-test",
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        api_key="sk-fake",
        ssl_verify=True,
        observer=MessageObserver(),
    ))
    adapter._build_model()  # offline - no network call

    inner = adapter._model
    # frequency_penalty must NOT ride along in the smolagents model-defaults
    # dict that _prepare_completion_kwargs merges into the wire request.
    assert "frequency_penalty" not in getattr(inner, "kwargs", {}), inner.kwargs
    # the dead instance attribute is still set for getattr parity.
    assert inner.frequency_penalty == 0.5
    assert inner.temperature is None
    assert inner.top_p is None
    assert inner.max_tokens == 512


def test_modelengine_vlm_disables_message_flattening():
    """ModelEngine VLM must preserve typed image_url blocks."""
    from nexent.core.gateway.model_context import VLMContext
    from nexent.core.gateway.modality import ModelEngineVLMAdapter
    from nexent.core.utils.observer import MessageObserver

    adapter = ModelEngineVLMAdapter(VLMContext(
        modality="vlm",
        factory="modelengine",
        model_name="modelengine-vlm",
        base_url="https://modelengine.example.com/v1",
        api_key="sk-fake",
        ssl_verify=True,
        observer=MessageObserver(),
    ))

    adapter._build_model()

    assert adapter._model.model_factory == "modelengine"
    assert adapter._model.flatten_messages_as_text is False


# get_model_info: the adapter owns the (provider, model) -> capability mapping,
# replacing analyze_audio_tool's getattr + URL sniffing on the wrapped model.


def _make_vlm(model_name, base_url, **ctx_overrides):
    from nexent.core.gateway.model_context import VLMContext

    return OpenAIVLMAdapter(VLMContext(
        modality="vlm",
        factory="openai",
        model_name=model_name,
        display_name="vlm-test",
        base_url=base_url,
        api_key="sk-fake",
        ssl_verify=True,
        **ctx_overrides,
    ))


def test_model_info_siliconflow_non_omni_disables_audio():
    """SiliconFlow non-omni VLMs report audio=False - callers read
    get_model_info() instead of sniffing client_kwargs / model_id."""
    adapter = _make_vlm(
        "Qwen/Qwen3-VL-32B-Instruct",
        "https://api.siliconflow.cn/v1",
    )
    info = adapter.get_model_info()
    assert info.capabilities["audio"] is False
    assert info.capabilities["image"] is True
    assert info.capabilities["video"] is True


def test_model_info_siliconflow_omni_keeps_audio():
    adapter = _make_vlm(
        "Qwen/Qwen3-Omni-7B",
        "https://api.siliconflow.cn/v1",
    )
    assert adapter.get_model_info().capabilities["audio"] is True


def test_model_info_non_siliconflow_keeps_audio():
    adapter = _make_vlm(
        "qwen-vl-max",
        "https://dashscope.aliyuncs.com/compatible-mode/v1",
    )
    assert adapter.get_model_info().capabilities["audio"] is True


def test_model_info_explicit_capability_overrides_heuristic():
    """An explicit audio=True in context.capabilities wins over the
    SiliconFlow heuristic - the config author declared the capability."""
    from nexent.core.gateway.model_context import VLMContext

    adapter = OpenAIVLMAdapter(VLMContext(
        modality="vlm",
        factory="openai",
        model_name="Qwen/Qwen3-VL-32B-Instruct",
        display_name="vlm-test",
        base_url="https://api.siliconflow.cn/v1",
        api_key="sk-fake",
        ssl_verify=True,
        capabilities={"audio": True},
    ))
    assert adapter.get_model_info().capabilities["audio"] is True


# Coverage gaps: unknown image extensions, media type validation, lazy model
# construction, async invoke / health_check delegation, and invoke_sync kwargs.

def test_prepare_image_message_unknown_extension_defaults_to_jpeg(vlm_adapter, tmp_path):
    """Unknown extensions fall back to the default jpeg MIME type."""
    test_image = tmp_path / "test.bmp"
    test_image.write_bytes(b"fake bmp data")

    messages = vlm_adapter.prepare_image_message(str(test_image))

    assert "data:image/jpeg;base64," in messages[1]["content"][0]["image_url"]["url"]


def test_prepare_media_message_unsupported_type_raises(vlm_adapter):
    """prepare_media_message rejects media types other than audio/video."""
    with pytest.raises(ValueError, match="Unsupported media type: text"):
        vlm_adapter.prepare_media_message(b"data", "text", "text/plain", "prompt")


def _fresh_vlm_adapter():
    """Return a real OpenAIVLMAdapter whose wrapped model is not built yet."""
    from nexent.core.gateway.model_context import VLMContext

    return OpenAIVLMAdapter(VLMContext(
        modality="vlm",
        factory="openai",
        model_name="qwen-vl-max",
        display_name="vlm-test",
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        api_key="sk-fake",
        ssl_verify=True,
    ))


def _build_model_side_effect(adapter):
    def _build():
        adapter._model = MagicMock()
    return _build


def test_analyze_image_builds_model_lazily():
    """analyze_image builds the wrapped model when it is missing."""
    adapter = _fresh_vlm_adapter()

    with patch.object(adapter, "_build_model", side_effect=_build_model_side_effect(adapter)) as mock_build, \
         patch.object(adapter, "prepare_image_message", return_value=[{"role": "user", "content": "x"}]):
        adapter.analyze_image("dummy.png", system_prompt="Analyze")

    mock_build.assert_called_once()
    adapter._model.assert_called_once()


def test_analyze_audio_builds_model_lazily():
    """analyze_audio builds the wrapped model when it is missing."""
    adapter = _fresh_vlm_adapter()

    with patch.object(adapter, "_build_model", side_effect=_build_model_side_effect(adapter)) as mock_build, \
         patch.object(adapter, "prepare_media_message", return_value=[{"role": "user", "content": "x"}]):
        adapter.analyze_audio("dummy.mp3", system_prompt="Analyze", content_type="audio/mpeg")

    mock_build.assert_called_once()
    adapter._model.assert_called_once()


def test_analyze_video_builds_model_lazily():
    """analyze_video builds the wrapped model when it is missing."""
    adapter = _fresh_vlm_adapter()

    with patch.object(adapter, "_build_model", side_effect=_build_model_side_effect(adapter)) as mock_build, \
         patch.object(adapter, "prepare_media_message", return_value=[{"role": "user", "content": "x"}]):
        adapter.analyze_video("dummy.mp4", system_prompt="Analyze", content_type="video/mp4")

    mock_build.assert_called_once()
    adapter._model.assert_called_once()


@pytest.mark.asyncio
async def test_check_connectivity_builds_model_and_uses_local_asset():
    """check_connectivity lazily builds the model and probes with local asset."""
    import os.path

    adapter = _fresh_vlm_adapter()

    with patch.object(adapter, "_build_model", side_effect=_build_model_side_effect(adapter)) as mock_build, \
         patch.object(os.path, "exists", return_value=True), \
         patch.object(adapter, "encode_image", return_value="fakebase64"), \
         patch("nexent.core.gateway.modality.vlm.openai.run_blocking",
               new_callable=AsyncMock, return_value=None):
        result = await adapter.check_connectivity()

    assert result is True
    mock_build.assert_called_once()


@pytest.mark.asyncio
async def test_invoke_dispatches_to_invoke_sync(vlm_adapter):
    """invoke forwards the request to invoke_sync."""
    from nexent.core.gateway.modality import VLMRequest

    request = VLMRequest(media_type="image", media_input=b"bytes", stream=False)
    with patch.object(vlm_adapter, "invoke_sync", return_value="result") as mock_invoke_sync:
        result = await vlm_adapter.invoke(request)

    assert result == "result"
    mock_invoke_sync.assert_called_once_with(request)


def test_invoke_sync_without_prompt_merges_kwargs(vlm_adapter):
    """invoke_sync skips system_prompt when empty and merges request kwargs."""
    from nexent.core.gateway.modality import VLMRequest

    request = VLMRequest(media_type="audio", media_input=b"bytes", stream=False, kwargs={"max_tokens": 5})
    with patch.object(vlm_adapter, "analyze_audio", return_value="audio-result") as mock_analyze:
        result = vlm_adapter.invoke_sync(request)

    assert result == "audio-result"
    mock_analyze.assert_called_once_with(b"bytes", stream=False, max_tokens=5)


@pytest.mark.asyncio
async def test_health_check_delegates_to_check_connectivity(vlm_adapter):
    """health_check delegates to check_connectivity."""
    with patch.object(vlm_adapter, "check_connectivity", new_callable=AsyncMock, return_value=False) as mock_check:
        result = await vlm_adapter.health_check()

    assert result is False
    mock_check.assert_awaited_once()


# --- ModelEngineVLMAdapter connectivity probe selection ---


def _modelengine_adapter(caps):
    """Build a ModelEngineVLMAdapter bypassing __init__, with given capabilities."""
    adapter = ModelEngineVLMAdapter.__new__(ModelEngineVLMAdapter)
    adapter._context = SimpleNamespace(
        capabilities=caps,
        model_name="me-asr",
        display_name="ME-ASR",
        base_url="http://192.168.1.10:8080/open/router/v1",
    )
    inner = MagicMock()
    inner.model_id = "me-asr"
    inner.client.chat.completions.create = MagicMock(return_value=MagicMock())
    adapter._model = inner
    return adapter


@pytest.mark.asyncio
async def test_modelengine_audio_model_probes_with_audio():
    """An audio-only (vlm4) ModelEngine model must be probed with audio, not image."""
    adapter = _modelengine_adapter({"audio": True, "video": False, "image": False})
    with patch.object(adapter, "_build_model") as mock_build:
        result = await adapter.check_connectivity()

    assert result is True
    mock_build.assert_not_called()  # _model already set
    create = adapter._model.client.chat.completions.create
    create.assert_called_once()
    messages = create.call_args.kwargs["messages"]
    content = messages[0]["content"]
    assert content[0]["type"] == "audio_url"
    assert content[0]["audio_url"]["url"].startswith("data:audio/wav;base64,")


@pytest.mark.asyncio
async def test_modelengine_audio_probe_failure_logs_only_safe_diagnostics(caplog):
    adapter = _modelengine_adapter({"audio": True, "video": False, "image": False})
    adapter._model.client.api_key = "synthetic-provider-key"
    with patch(
        "nexent.core.gateway.modality.vlm.modelengine.run_blocking",
        new_callable=AsyncMock,
        side_effect=ConnectionError("Provider echoed synthetic-provider-key"),
    ):
        assert await adapter.check_connectivity() is False

    assert "ConnectionError" in caplog.text
    assert "synthetic-provider-key" not in caplog.text
    assert "Provider echoed [redacted]" in caplog.text


@pytest.mark.asyncio
async def test_modelengine_image_model_delegates_to_image_probe():
    """An image-capable ModelEngine model falls back to the inherited image probe."""
    adapter = _modelengine_adapter({"audio": False, "video": False, "image": True})
    with patch.object(
        OpenAIVLMAdapter, "check_connectivity", new_callable=AsyncMock, return_value=True
    ) as mock_super:
        result = await adapter.check_connectivity()

    assert result is True
    mock_super.assert_awaited_once()


def test_modelengine_silent_wav_data_url_is_valid():
    url = ModelEngineVLMAdapter._silent_wav_data_url()
    assert url.startswith("data:audio/wav;base64,")
    payload = base64.b64decode(url.split(",", 1)[1])
    # RIFF header for a WAV
    assert payload[:4] == b"RIFF"
    assert payload[8:12] == b"WAVE"


@pytest.mark.asyncio
async def test_modelengine_audio_probe_returns_false_on_error():
    """A failing ASR endpoint must report False, not raise."""
    adapter = _modelengine_adapter({"audio": True, "video": False, "image": False})
    adapter._model.client.chat.completions.create = MagicMock(side_effect=RuntimeError("boom"))
    result = await adapter.check_connectivity()
    assert result is False



@pytest.mark.asyncio
async def test_modelengine_probe_audio_builds_model_when_missing():
    """_probe_audio must build the model when it is not initialized yet."""
    adapter = _modelengine_adapter({"audio": True, "video": False, "image": False})
    inner = adapter._model
    adapter._model = None
    with patch.object(
        adapter, "_build_model", side_effect=lambda: setattr(adapter, "_model", inner)
    ):
        result = await adapter._probe_audio()

    assert result is True
    create = inner.client.chat.completions.create
    create.assert_called_once()
    messages = create.call_args.kwargs["messages"]
    assert messages[0]["content"][0]["type"] == "audio_url"
