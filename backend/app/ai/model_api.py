"""The language-model providers MediTrust can use, behind one small interface.

Design (see ARCHITECTURE.md):
  * Adapter: each provider speaks its own HTTP API (Anthropic Messages, OpenAI Chat Completions, Google
    Gemini). An adapter class per API turns MediTrust's two needs, "read these images" and "chat", into
    that API's request, and its reply back into plain text.
  * Factory: `from_settings()` picks and configures the adapter from the VLM_* settings in .env, so no
    other module knows which providers exist.
  * Bridge: the document reader (ai/reader.py) and the chatbot (ai/llm.py) are two different uses built
    on the same adapters. Either side can change without touching the other: a new provider is one
    adapter class, a new use is one new caller.

Providers (VLM_PROVIDER):
  claude    Anthropic API                    gemini   Google Gemini API
  chatgpt   OpenAI API                       grok     xAI API (OpenAI-compatible)
  local     a model on this machine, e.g. LM Studio (OpenAI-compatible, or Anthropic-compatible when
            VLM_MODEL_URL ends in /messages)
"""
import base64
import io
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass

import httpx
from PIL import Image

from ..config import settings

log = logging.getLogger("meditrust.model_api")

CLOUD_PROVIDERS = {"claude", "gemini", "chatgpt", "grok"}
DEFAULT_MODELS = {"claude": "claude-sonnet-5-5", "gemini": "gemini-2.5-flash", "chatgpt": "gpt-4o", "grok": "grok-4"}
DEFAULT_URLS = {
    "claude": "https://api.anthropic.com/v1/messages",
    "chatgpt": "https://api.openai.com/v1/chat/completions",
    "grok": "https://api.x.ai/v1/chat/completions",
}
MAX_IMAGES = 3              # pages sent per document
READ_MAX_TOKENS = 2000      # room for a full list of extracted fields


class ModelNotConfigured(RuntimeError):
    """VLM_PROVIDER names no usable language model (tesseract, mock, a cloud provider without a key, or a
    local provider without a URL or model)."""


@dataclass(frozen=True)
class ModelConfig:
    provider: str    # the VLM_PROVIDER value, e.g. "claude" or "local"
    model: str
    url: str
    key: str

    @property
    def is_local(self) -> bool:
        return self.provider == "local"

    @property
    def label(self) -> str:
        """How the model is named in records, e.g. "claude:claude-sonnet-5-5"."""
        return f"{self.provider}:{self.model}"


# ------------------------------------------------------------------ adapters
class ModelApi(ABC):
    """One provider's HTTP API, adapted to the two things MediTrust asks of a model."""

    def __init__(self, config: ModelConfig):
        self.config = config

    @property
    def label(self) -> str:
        return self.config.label

    @property
    def is_local(self) -> bool:
        return self.config.is_local

    @abstractmethod
    def chat(self, system: str, messages: list[dict], max_tokens: int, timeout: float) -> str:
        """Reply text to a conversation. messages: [{"role": "user" | "assistant", "content": "..."}]."""

    @abstractmethod
    def read_images(self, images: list[Image.Image], prompt: str, timeout: float) -> str:
        """Reply text to `prompt` about the first MAX_IMAGES `images`."""

    @staticmethod
    def jpeg_base64(images: list[Image.Image]) -> list[str]:
        out = []
        for img in images[:MAX_IMAGES]:
            im = img.copy()
            im.thumbnail((1600, 1600))
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=88)
            out.append(base64.b64encode(buf.getvalue()).decode())
        return out

    def _post(self, url: str, headers: dict, body: dict, timeout: float) -> dict:
        r = httpx.post(url, headers=headers, json=body, timeout=timeout)
        r.raise_for_status()
        return r.json()


class AnthropicApi(ModelApi):
    """Anthropic's Messages API (also served by some local model servers)."""

    def _headers(self) -> dict:
        headers = {"anthropic-version": "2023-06-01", "content-type": "application/json"}
        if self.config.key:
            headers["x-api-key"] = self.config.key
            if self.is_local:
                # Some local servers expect a bearer token; the Anthropic API takes only x-api-key.
                headers["Authorization"] = f"Bearer {self.config.key}"
        return headers

    def _send(self, body: dict, timeout: float) -> str:
        reply = self._post(self.config.url, self._headers(), {"model": self.config.model, **body}, timeout)
        return "".join(b.get("text", "") for b in reply.get("content", []) if b.get("type") == "text")

    def chat(self, system, messages, max_tokens, timeout):
        return self._send({"max_tokens": max_tokens, "system": system, "messages": messages}, timeout)

    def read_images(self, images, prompt, timeout):
        content = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}}
                   for data in self.jpeg_base64(images)]
        content.append({"type": "text", "text": prompt})
        return self._send({"max_tokens": READ_MAX_TOKENS, "messages": [{"role": "user", "content": content}]},
                          timeout)


class OpenAiApi(ModelApi):
    """OpenAI's Chat Completions API, also used by xAI (Grok) and LM Studio."""

    def _headers(self) -> dict:
        headers = {"content-type": "application/json"}
        if self.config.key:
            headers["Authorization"] = f"Bearer {self.config.key}"
        return headers

    def _send(self, body: dict, timeout: float) -> str:
        reply = self._post(self.config.url, self._headers(), {"model": self.config.model, **body}, timeout)
        return reply["choices"][0]["message"]["content"] or ""

    def chat(self, system, messages, max_tokens, timeout):
        # OpenAI's newer models only take max_completion_tokens; LM Studio and xAI take max_tokens.
        limit = "max_completion_tokens" if self.config.provider == "chatgpt" else "max_tokens"
        return self._send({"messages": [{"role": "system", "content": system}, *messages], limit: max_tokens},
                          timeout)

    def read_images(self, images, prompt, timeout):
        content = [{"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{data}"}}
                   for data in self.jpeg_base64(images)]
        content.append({"type": "text", "text": prompt})
        return self._send({"messages": [{"role": "user", "content": content}]}, timeout)


class GeminiApi(ModelApi):
    """Google's Gemini generateContent API."""

    def _url(self) -> str:
        return (self.config.url or
                f"https://generativelanguage.googleapis.com/v1beta/models/{self.config.model}:generateContent")

    def _send(self, body: dict, timeout: float) -> str:
        reply = self._post(self._url(), {"x-goog-api-key": self.config.key}, body, timeout)
        return "".join(p.get("text", "") for p in reply["candidates"][0]["content"]["parts"])

    def chat(self, system, messages, max_tokens, timeout):
        contents = [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
                    for m in messages]
        return self._send({"systemInstruction": {"parts": [{"text": system}]}, "contents": contents,
                           "generationConfig": {"maxOutputTokens": max_tokens}}, timeout)

    def read_images(self, images, prompt, timeout):
        parts = [{"inline_data": {"mime_type": "image/jpeg", "data": data}} for data in self.jpeg_base64(images)]
        parts.append({"text": prompt})
        return self._send({"contents": [{"parts": parts}],
                           "generationConfig": {"responseMimeType": "application/json"}}, timeout)


# ------------------------------------------------------------------ factory
CLOUD_APIS: dict[str, type[ModelApi]] = {"claude": AnthropicApi, "chatgpt": OpenAiApi, "grok": OpenAiApi,
                                          "gemini": GeminiApi}


def local_url(url: str) -> str:
    """LM Studio serves an OpenAI-compatible API at /v1/chat/completions and its own native API at
    /api/v1/chat, which takes a different request body ("input"). Point the native URL at the
    compatible one on the same server, so either URL works in VLM_MODEL_URL."""
    stripped = url.rstrip("/")
    if stripped.endswith("/api/v1/chat"):
        fixed = stripped[: -len("/api/v1/chat")] + "/v1/chat/completions"
        log.info("VLM_MODEL_URL %s is LM Studio's native API; using %s", url, fixed)
        return fixed
    return url


def provider() -> str:
    return (settings.vlm_provider or "tesseract").strip().lower()


def from_settings() -> ModelApi:
    """The adapter for the model configured in .env. Raises ModelNotConfigured when there is none."""
    name, key = provider(), settings.vlm_model_api_key
    if name == "local":
        if not settings.vlm_model_url:
            raise ModelNotConfigured("VLM_MODEL_URL is required for the local provider")
        if not settings.vlm_model:
            raise ModelNotConfigured("VLM_MODEL is required for the local provider")
        url = local_url(settings.vlm_model_url)
        api = AnthropicApi if url.rstrip("/").endswith("/messages") else OpenAiApi
        return api(ModelConfig("local", settings.vlm_model, url, key))
    if name in CLOUD_APIS:
        if not key:
            raise ModelNotConfigured(f"{name} is selected but VLM_MODEL_API_KEY is empty")
        return CLOUD_APIS[name](ModelConfig(name, settings.vlm_model or DEFAULT_MODELS[name],
                                            settings.vlm_model_url or DEFAULT_URLS.get(name, ""), key))
    raise ModelNotConfigured(f"VLM_PROVIDER '{name}' is not a language model")


def configured() -> bool:
    try:
        from_settings()
        return True
    except ModelNotConfigured:
        return False
