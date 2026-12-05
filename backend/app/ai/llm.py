"""Text-only chat with the configured language model, for the patient chatbot.

It uses the same providers and VLM_* settings as the document reader, through the adapters in model_api.py
(the other side of the Bridge described there).

    chat(system, messages) -> reply text
    messages: [{"role": "user" | "assistant", "content": "..."}]
"""
import re

from . import model_api

CLOUD_TIMEOUT = 60
LOCAL_TIMEOUT = 120


class LlmUnavailable(RuntimeError):
    """No language model is configured (tesseract or mock reader, or a cloud provider without a key)."""


def available() -> bool:
    return model_api.configured()


def chat(system: str, messages: list[dict], max_tokens: int = 700) -> str:
    try:
        api = model_api.from_settings()
    except model_api.ModelNotConfigured as exc:
        raise LlmUnavailable("No language model is configured") from exc
    text = api.chat(system, messages, max_tokens, timeout=LOCAL_TIMEOUT if api.is_local else CLOUD_TIMEOUT)
    # Some local models print their reasoning first.
    return re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()
