# Nexent Model Module

This module provides multiple AI model services, including speech services, embedding models, large language models, and vision language models. Every model follows a unified interface design with configuration passed in through constructor parameters.

## 📋 Table of Contents

- [Speech Services (STT & TTS)](#speech-services-stt--tts)
- [Embedding Models](#embedding-models)
- [Large Language Models](#large-language-models)
- [Vision Language Models](#vision-language-models)
- [Model Capabilities & Governance](#model-capabilities--governance)

## 🎤 Speech Services (STT & TTS)

The SDK provides STT/TTS model classes in `nexent.core.models` (`BaseSTTModel` / `BaseTTSModel` abstract base classes, plus `VolcSTTModel`, `VolcTTSModel`, `AliSTTModel`, `AliTTSModel` implementations, where the Aliyun implementations are based on the DashScope Qwen Realtime WebSocket protocol). On top of these, the backend voice service (backend/runtime/api/voice/streaming.py, with model orchestration in backend/runtime/model/voice.py) provides a unified voice service that runs both speech recognition (STT) and speech synthesis (TTS) on a single port, using WebSocket for real-time communication.

### Features

- **Speech recognition (STT)**: real-time audio transcription over a WebSocket connection
- **Speech synthesis (TTS)**: text-to-audio conversion over WebSocket streaming
- **Single port**: both services run on the same port, simplifying deployment and usage
- **WebSocket only**: both services use a consistent WebSocket API pattern
- **Streaming**: real-time streaming recognition and synthesis for low-latency experiences
- **Error handling**: solid error handling and status feedback

### API Endpoints

#### Speech Recognition (STT)

- WebSocket: `/voice/stt/ws` (runtime service, port 5014)
  - **First message**: a JSON config (text or binary JSON) that may include `model_factory`, `api_key`, `model_appid`, `access_token`, `language`, `base_url`, etc.; when omitted, the service falls back to the tenant model configuration
  - **Subsequent messages**: PCM audio data streamed in binary chunks
  - **Audio requirements**: 16 kHz sample rate, 16-bit depth, mono, raw PCM
  - **Response format**: real-time JSON transcription results
  - **Response fields**:
    - Volcano Engine: forwards the original Volcano payload; the recognized text is at `result.text`
    - Aliyun: `{"text": "recognized text", "is_final": true/false}`
    - `vad`: VAD events (`started` / `stopped`, Aliyun implementation)
    - `status`: service status (`ready` / `processing`)
    - `error`: error message when present

#### Speech Synthesis (TTS)

- WebSocket: `/voice/tts/ws` (runtime service, port 5014)
  - **First message**: JSON text `{"text": "text to synthesize"}`, optionally carrying `model_factory`, `api_key`, `model_appid`, `access_token`, `base_url`, `model_name`, etc.; tenant identity is resolved from the trusted identity layer, not from this message
  - **Response format**: binary audio chunks (MP3 by default)
  - **Completion signal**: final message `{"status": "completed"}`
  - **Error response**: `{"error": "error message"}`

## 🔗 Embedding Models

Embedding models convert text, images, and other data types into vector representations, with several backends supported.

### Features

-   **Multi-backend support**: Jina, OpenAI-compatible, DashScope, Siliconflow, and other embedding services.
-   **Unified text interface**: every model provides the same `get_embeddings` method that accepts a string or a list of strings for plain-text input.
-   **Multimodal capability**: multimodal embedding models additionally provide `get_multimodal_embeddings` for mixed text + image input. Supported: `JinaEmbedding` (`jina-clip-v2`), `DashScopeMultimodalEmbedding` (`tongyi-embedding-vision`, requires an explicit `model_name`), and `SiliconflowMultimodalEmbedding` (`Qwen3-VL-Embedding` series).
-   **Image input formats**: the `image` value accepts URLs and raw bytes. Bytes are automatically encoded as base64 data URIs (Jina / Siliconflow detect the MIME type; DashScope always converts to PNG).
-   **Parameterized configuration**: all configuration is passed through constructor parameters; the SDK does not read environment variables.

### Usage Examples

#### Getting Text Embeddings (all models)

All embedding models use `get_embeddings` to embed text. The method accepts a single string or a list of strings.

```python
from nexent.core.models.embedding_model import JinaEmbedding, OpenAICompatibleEmbedding

# Initialize the Jina model (the same applies to OpenAICompatibleEmbedding)
embedding = JinaEmbedding(api_key="your_jina_api_key")

# Embed a single text
text_input = "Hello, Nexent!"
embeddings = embedding.get_embeddings(text_input)
print(f"Embedding vectors for single text: {len(embeddings)}")

# Embed multiple texts
text_list_input = ["This is the first text.", "This is the second text."]
embeddings_list = embedding.get_embeddings(text_list_input)
print(f"Embedding vectors for multiple texts: {len(embeddings_list)}")
```

#### Getting Multimodal Embeddings (JinaEmbedding)

For models with multimodal input (such as `JinaEmbedding`), use `get_multimodal_embeddings` with mixed text and image input.

```python
from nexent.core.models.embedding_model import JinaEmbedding

# Initialize the Jina model
embedding = JinaEmbedding(api_key="your_jina_api_key")

# Mixed text + image input (`image` accepts a URL or raw bytes)
multimodal_input = [
    {"text": "A beautiful sunset over the beach"},
    {"image": "https://example.com/sunset.jpg"}
]

# Get multimodal embeddings
multimodal_embeddings = embedding.get_multimodal_embeddings(multimodal_input)
print(f"Multimodal embedding vectors: {len(multimodal_embeddings)}")
```


## 🤖 Large Language Models

Large language models provide text generation and conversation capabilities on top of the OpenAI API.

### Features

- **Streaming output**: real-time streaming text generation
- **Temperature control**: adjustable generation randomness
- **Context management**: multi-turn conversations and context retention
- **Tool calling**: function calling and tool usage

### Usage Example

```python
from nexent.core.models.openai_llm import OpenAIModel
from nexent.core.utils.observer import MessageObserver

# Initialize the model
observer = MessageObserver()
model = OpenAIModel(
    model_id="your-model-id",
    api_key="your-api-key",
    api_base="your-api-base",
    observer=observer,
    temperature=0.2,
    top_p=0.95
)

# Send a message
messages = [{"role": "user", "content": "Hello"}]
response = model(messages=messages)
```

## 👁️ Vision Language Models

Vision language models combine image understanding with text generation, supporting image captioning and visual question answering.

### Features

- **Image handling**: local image file paths and file streams (BinaryIO) are supported; images are automatically base64-encoded for transport
- **Streaming output**: real-time streaming text generation
- **Custom prompts**: customizable system prompts
- **Multimodal understanding**: combined visual and language understanding

### Usage Example

```python
from nexent.core.models.openai_vlm import OpenAIVLModel
from nexent.core.utils.observer import MessageObserver

# Initialize the model (model_id / api_key / api_base are forwarded via kwargs to the underlying OpenAI-compatible client)
observer = MessageObserver()
model = OpenAIVLModel(
    observer=observer,
    model_id="your-vlm-model-id",
    api_key="your-api-key",
    api_base="your-api-base"
)

# Analyze an image
image_path = "path/to/image.jpg"
result = model.analyze_image(image_path, system_prompt="Describe this image")
```

## 🧭 Model Capabilities & Governance

- **Full model type coverage**: llm / vlm (vlm2-vlm4 categories, supporting image/video/audio understanding) / embedding / multi_embedding / rerank / stt / tts
- **Provider extensibility**: STT/TTS inherit from `BaseSTTModel` / `BaseTTSModel` (Volcano Engine and Aliyun implementations; the Aliyun ones use the DashScope Qwen Realtime WebSocket protocol)
- **Retry mechanism**: `ModelRetryConfig` in core/models/retry.py (max_attempts, backoff_base_seconds, max_backoff_seconds, jitter) retries transient errors with exponential backoff
- **Optional logprobs**: the backend passes a logprobs configuration through `extra_body`, which the SDK forwards to the model client
- **Concurrency governance**: tenant-level model concurrency limits and timeout configuration
- **Long context**: `OpenAILongContextModel` with `LongTextPreparation` (tiktoken-based truncation) handles oversized inputs
- **Prompt cache**: cache-directive injection (`apply_cache_directives`) and cache usage metrics in `core/models/prompt_cache.py`
- **Reasoning parameters**: `reasoning_effort` / `reasoning_budget_tokens` / `reasoning_capability` with provider-specific wire-format adaptation
- **Output length**: prefer `max_output_tokens` (`max_tokens` is deprecated)
- **Capacity & context budget**: `nexent.core.models` exports `capacity_resolver` / `capacity_budget` / `tokenizer_registry` for context budgeting and trimming

## 🔧 General Features

All models support the following common features:

### Error Handling

- Connection error capture and handling
- Service status monitoring and feedback
- Client-friendly error messages

### Configuration Management

- All configuration is passed through constructor parameters; the SDK does not read environment variables or `.env` files — services read configuration centrally and pass it to the SDK.

### Connectivity Testing

Model classes provide async methods for testing connectivity to the remote service:

```python
import asyncio

# Test connectivity
connected = asyncio.run(model.check_connectivity())
if connected:
    print("Service connection OK")
else:
    print("Service connection failed")
```

> Note: embedding model classes expose an async `dimension_check` method (which returns a test embedding rather than a boolean) instead of `check_connectivity`.
