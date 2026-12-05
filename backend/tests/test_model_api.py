"""What MediTrust sends to each language-model provider and how it reads the answer.

The document reader and the chatbot talk to the same providers. These tests pin the wire format of every
provider (URL, headers, body, timeout, how the reply is read) and the fallbacks, without any network: httpx.post
is replaced by a recorder.
"""
import json

import httpx
import pytest
from PIL import Image

from app.ai import llm, reader
from app.config import settings

FIELDS = {"doc_type": "lab_result", "type_confidence": 0.9, "specialty": "Hematology",
          "fields": [{"attribute": "hemoglobin", "label": "Hemoglobin", "value": "13.5", "unit": "g/dL",
                      "confidence": 0.95}]}


class Recorder:
    """Stands in for httpx.post: records the request and answers in the provider's format."""

    def __init__(self, reply_text: str, fail: bool = False):
        self.reply_text, self.fail, self.calls = reply_text, fail, []

    def __call__(self, url, headers=None, json=None, timeout=None):
        self.calls.append({"url": url, "headers": headers or {}, "json": json, "timeout": timeout})
        if self.fail:
            raise httpx.ConnectError("no route to host")
        if "generativelanguage" in url or url.endswith(":generateContent"):
            body = {"candidates": [{"content": {"parts": [{"text": self.reply_text}]}}]}
        elif url.rstrip("/").endswith("/messages"):
            body = {"content": [{"type": "text", "text": self.reply_text}]}
        else:
            body = {"choices": [{"message": {"content": self.reply_text}}]}
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    @property
    def last(self):
        return self.calls[-1]


def configure(monkeypatch, provider, key="", model="", url=""):
    monkeypatch.setattr(settings, "vlm_provider", provider)
    monkeypatch.setattr(settings, "vlm_model_api_key", key)
    monkeypatch.setattr(settings, "vlm_model", model)
    monkeypatch.setattr(settings, "vlm_model_url", url)


def record(monkeypatch, reply_text, fail=False) -> Recorder:
    rec = Recorder(reply_text, fail)
    monkeypatch.setattr(httpx, "post", rec)
    return rec


@pytest.fixture
def page():
    return [Image.new("RGB", (40, 40), "white")]


@pytest.fixture
def no_ocr(monkeypatch):
    """Tesseract reads one known line, so fallbacks are deterministic on any machine."""
    from app.ai.ocr import Line
    monkeypatch.setattr(reader, "read_lines", lambda images, lang="eng": [Line("Hemoglobin 13.5 g/dL", 0.97)])


# ------------------------------------------------------------------ document reader
def test_reader_claude(monkeypatch, page):
    configure(monkeypatch, "claude", key="sk-ant")
    rec = record(monkeypatch, json.dumps(FIELDS))
    out = reader.read_document(page)
    call = rec.last
    assert call["url"] == "https://api.anthropic.com/v1/messages"
    assert call["headers"]["x-api-key"] == "sk-ant" and "Authorization" not in call["headers"]
    assert call["headers"]["anthropic-version"] == "2023-06-01"
    assert call["json"]["model"] == "claude-sonnet-5-5" and call["json"]["max_tokens"] == 2000
    content = call["json"]["messages"][0]["content"]
    assert content[0]["type"] == "image" and content[0]["source"]["media_type"] == "image/jpeg"
    assert content[-1] == {"type": "text", "text": reader.PROMPT}
    assert call["timeout"] == 90
    assert out["provider"] == "claude:claude-sonnet-5-5"
    assert out["doc_type"] == "lab_result" and out["fields"][0]["value"] == "13.5"


@pytest.mark.parametrize("provider,url,model", [
    ("chatgpt", "https://api.openai.com/v1/chat/completions", "gpt-4o"),
    ("grok", "https://api.x.ai/v1/chat/completions", "grok-4"),
])
def test_reader_openai_style(monkeypatch, page, provider, url, model):
    configure(monkeypatch, provider, key="sk")
    rec = record(monkeypatch, "Here you go:\n" + json.dumps(FIELDS))
    out = reader.read_document(page)
    call = rec.last
    assert call["url"] == url and call["headers"]["Authorization"] == "Bearer sk"
    assert call["json"]["model"] == model and "max_tokens" not in call["json"]
    content = call["json"]["messages"][0]["content"]
    assert content[0]["type"] == "image_url" and content[0]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert content[-1]["text"] == reader.PROMPT and call["timeout"] == 90
    assert out["provider"] == f"{provider}:{model}" and len(out["fields"]) == 1


def test_reader_gemini(monkeypatch, page):
    configure(monkeypatch, "gemini", key="g-key")
    rec = record(monkeypatch, json.dumps(FIELDS))
    out = reader.read_document(page)
    call = rec.last
    assert call["url"] == "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
    assert call["headers"] == {"x-goog-api-key": "g-key"}
    assert call["json"]["generationConfig"] == {"responseMimeType": "application/json"}
    parts = call["json"]["contents"][0]["parts"]
    assert parts[0]["inline_data"]["mime_type"] == "image/jpeg" and parts[-1] == {"text": reader.PROMPT}
    assert out["provider"] == "gemini:gemini-2.5-flash"


def test_reader_local_lm_studio_native_url_is_rewritten(monkeypatch, page):
    configure(monkeypatch, "local", key="lm", model="qwen-vl", url="http://localhost:1234/api/v1/chat")
    rec = record(monkeypatch, json.dumps(FIELDS))
    out = reader.read_document(page)
    call = rec.last
    assert call["url"] == "http://localhost:1234/v1/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer lm" and call["timeout"] == 300
    assert out["provider"] == "local:qwen-vl"


def test_reader_local_anthropic_style_server(monkeypatch, page):
    configure(monkeypatch, "local", key="lm", model="m", url="http://localhost:8080/v1/messages")
    rec = record(monkeypatch, json.dumps(FIELDS))
    out = reader.read_document(page)
    call = rec.last
    assert call["url"] == "http://localhost:8080/v1/messages"
    assert call["headers"]["x-api-key"] == "lm" and call["headers"]["Authorization"] == "Bearer lm"
    assert call["timeout"] == 300 and out["provider"] == "local:m"


def test_reader_local_without_model_falls_back_to_tesseract(monkeypatch, page, no_ocr):
    configure(monkeypatch, "local", url="http://localhost:1234/v1/chat/completions")
    rec = record(monkeypatch, "{}")
    out = reader.read_document(page)
    assert rec.calls == [] and out["provider"] == "tesseract (fallback from local)"


def test_reader_cloud_without_key_uses_tesseract_without_calling(monkeypatch, page, no_ocr):
    configure(monkeypatch, "claude")
    rec = record(monkeypatch, "{}")
    out = reader.read_document(page)
    assert rec.calls == [] and out["provider"] == "tesseract"


def test_reader_failing_provider_falls_back_to_tesseract(monkeypatch, page, no_ocr):
    configure(monkeypatch, "chatgpt", key="sk")
    record(monkeypatch, "", fail=True)
    assert reader.read_document(page)["provider"] == "tesseract (fallback from chatgpt)"


def test_reader_unreadable_reply_falls_back(monkeypatch, page, no_ocr):
    configure(monkeypatch, "claude", key="sk")
    record(monkeypatch, "I cannot read this image, sorry.")
    assert reader.read_document(page)["provider"] == "tesseract (fallback from claude)"


def test_reader_without_tesseract_marks_everything_for_review(monkeypatch, page):
    from app.ai.ocr import OcrUnavailable

    def unavailable(images, lang="eng"):
        raise OcrUnavailable("Tesseract is not installed")
    monkeypatch.setattr(reader, "read_lines", unavailable)
    for provider in ("tesseract", "unknown-provider"):
        configure(monkeypatch, provider)
        out = reader.read_document(page)
        assert out["provider"] == "mock" and out["fields"] == [] and out["doc_type"] == "lab_result"
    configure(monkeypatch, "chatgpt", key="sk")
    record(monkeypatch, "", fail=True)
    assert reader.read_document(page)["provider"] == "mock"


def test_reader_mock_and_unknown(monkeypatch, page, no_ocr):
    configure(monkeypatch, "mock")
    assert reader.read_document(page)["provider"] == "mock"
    configure(monkeypatch, "something-else")
    assert reader.read_document(page)["provider"] == "tesseract"


# ------------------------------------------------------------------ chatbot model
HISTORY = [{"role": "user", "content": "Hi"}, {"role": "assistant", "content": "Hello"},
           {"role": "user", "content": "Find a cardiologist"}]


def test_chat_claude(monkeypatch):
    configure(monkeypatch, "claude", key="sk-ant", model="claude-x")
    rec = record(monkeypatch, "Dr. Sara Nabil")
    assert llm.chat("SYSTEM", HISTORY, max_tokens=300) == "Dr. Sara Nabil"
    call = rec.last
    assert call["url"] == "https://api.anthropic.com/v1/messages" and call["timeout"] == 60
    assert call["headers"]["x-api-key"] == "sk-ant" and "Authorization" not in call["headers"]
    assert call["json"] == {"model": "claude-x", "max_tokens": 300, "system": "SYSTEM", "messages": HISTORY}


@pytest.mark.parametrize("provider,limit", [("chatgpt", "max_completion_tokens"), ("grok", "max_tokens")])
def test_chat_openai_style(monkeypatch, provider, limit):
    configure(monkeypatch, provider, key="sk")
    rec = record(monkeypatch, "Sure")
    assert llm.chat("SYSTEM", HISTORY, max_tokens=200) == "Sure"
    call = rec.last
    assert call["json"]["messages"] == [{"role": "system", "content": "SYSTEM"}, *HISTORY]
    assert call["json"][limit] == 200 and call["timeout"] == 60
    assert call["headers"]["Authorization"] == "Bearer sk"


def test_chat_gemini(monkeypatch):
    configure(monkeypatch, "gemini", key="g")
    rec = record(monkeypatch, "Hello there")
    assert llm.chat("SYSTEM", HISTORY, max_tokens=100) == "Hello there"
    body = rec.last["json"]
    assert body["systemInstruction"] == {"parts": [{"text": "SYSTEM"}]}
    assert [c["role"] for c in body["contents"]] == ["user", "model", "user"]
    assert body["generationConfig"] == {"maxOutputTokens": 100} and rec.last["timeout"] == 60


def test_chat_local_openai_style_and_reasoning_is_removed(monkeypatch):
    configure(monkeypatch, "local", model="qwen", url="http://localhost:1234/api/v1/chat")
    rec = record(monkeypatch, "<think>The user wants a doctor.</think>\nTry Cardiology.")
    assert llm.chat("SYSTEM", HISTORY) == "Try Cardiology."
    call = rec.last
    assert call["url"] == "http://localhost:1234/v1/chat/completions"
    assert call["timeout"] == 120 and call["json"]["max_tokens"] == 700
    assert "Authorization" not in call["headers"]


def test_chat_local_anthropic_style(monkeypatch):
    configure(monkeypatch, "local", key="k", model="m", url="http://localhost:8080/v1/messages")
    rec = record(monkeypatch, "Hi")
    assert llm.chat("S", HISTORY) == "Hi"
    assert rec.last["headers"]["x-api-key"] == "k" and rec.last["headers"]["Authorization"] == "Bearer k"
    assert rec.last["timeout"] == 120


def test_chat_availability(monkeypatch):
    for provider, key, model, url, expected in [
        ("tesseract", "", "", "", False), ("mock", "", "", "", False), ("claude", "", "", "", False),
        ("claude", "k", "", "", True), ("local", "", "m", "", False), ("local", "", "", "http://x", False),
        ("local", "", "m", "http://x", True),
    ]:
        configure(monkeypatch, provider, key=key, model=model, url=url)
        assert llm.available() is expected, (provider, key, model, url)
    configure(monkeypatch, "tesseract")
    with pytest.raises(llm.LlmUnavailable):
        llm.chat("S", HISTORY)
