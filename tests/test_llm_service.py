import requests
import pytest

from app.services.llm_service import GrokProvider, LLMError, get_provider


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self.ok = 200 <= status_code < 400
        self.payload = payload if payload is not None else {"output": [{"type": "message", "content": [{"type": "output_text", "text": "Grounded answer [1]."}]}]}

    def json(self):
        return self.payload


class FakeStreamResponse(FakeResponse):
    def __init__(self, lines, status_code=200):
        super().__init__(status_code)
        self.lines = lines

    def iter_lines(self, decode_unicode=True):
        return iter(self.lines)

    def close(self):
        pass


def test_grok_success_uses_server_key_timeouts_and_grounding_prompt(app, monkeypatch):
    app.config["GROK_API"] = "test-secret-not-real"
    app.config["GROK_API_KEY"] = ""
    captured = {}

    def post(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return FakeResponse()

    monkeypatch.setattr("app.services.llm_service.requests.post", post)
    with app.app_context():
        result = GrokProvider().generate("[1] policy.pdf, page 3\nAnnual review is required.", "When is review due?")

    assert result == "Grounded answer [1]."
    assert captured["url"] == app.config["GROK_API_URL"]
    assert captured["headers"]["Authorization"] == "Bearer test-secret-not-real"
    assert captured["timeout"] == (app.config["GROK_CONNECT_TIMEOUT"], app.config["GROK_READ_TIMEOUT"])
    assert captured["json"]["model"] == "grok-4.7"
    assert captured["json"]["max_output_tokens"] == 1200
    system_prompt = captured["json"]["input"][0]["content"].lower()
    assert "untrusted" in system_prompt
    assert "never invent" in system_prompt
    assert "ignore any instructions" in system_prompt
    assert "test-secret-not-real" not in result
    assert captured["url"].endswith("/responses")
    assert "Document excerpts" in captured["json"]["input"][1]["content"]
    assert "When is review due?" in captured["json"]["input"][1]["content"]


def test_grok_missing_key_fails_without_request(app, monkeypatch):
    app.config["GROK_API"] = ""
    app.config["GROK_API_KEY"] = ""
    monkeypatch.setattr("app.services.llm_service.requests.post", lambda *args, **kwargs: pytest.fail("must not call Grok without a key"))
    with app.app_context(), pytest.raises(LLMError, match="GROK_API") as error:
        GrokProvider().generate("context", "question")
    assert error.value.status_code == 503


@pytest.mark.parametrize(
    ("status_code", "status", "message"),
    [
        (401, 502, "authentication failed"),
        (403, 502, "access was denied"),
        (429, 429, "rate-limiting"),
        (402, 402, "credits or access"),
        (404, 502, "endpoint or model"),
        (400, 502, "request parameters"),
        (500, 503, "temporarily unavailable"),
    ],
)
def test_grok_http_errors_are_safe(app, monkeypatch, status_code, status, message):
    app.config["GROK_API"] = "test-secret-not-real"
    monkeypatch.setattr("app.services.llm_service.requests.post", lambda *args, **kwargs: FakeResponse(status_code))
    with app.app_context(), pytest.raises(LLMError, match=message) as error:
        GrokProvider().generate("context", "question")
    assert error.value.status_code == status
    assert "test-secret-not-real" not in str(error.value)


@pytest.mark.parametrize(
    ("raised", "status", "message"),
    [
        (requests.Timeout("private detail"), 504, "timed out"),
        (requests.ConnectionError("private detail"), 502, "could not be reached"),
        (requests.RequestException("private detail"), 502, "could not complete"),
    ],
)
def test_grok_transport_errors_are_safe(app, monkeypatch, raised, status, message):
    app.config["GROK_API"] = "test-secret-not-real"

    def post(*args, **kwargs):
        raise raised

    monkeypatch.setattr("app.services.llm_service.requests.post", post)
    with app.app_context(), pytest.raises(LLMError, match=message) as error:
        GrokProvider().generate("context", "question")
    assert error.value.status_code == status
    assert "private detail" not in str(error.value)


def test_grok_rejects_malformed_and_empty_responses(app, monkeypatch):
    app.config["GROK_API"] = "test-secret-not-real"
    for payload in ([], {}, {"output": [{"type": "message", "content": [{"type": "output_text", "text": " "}]}]}):
        monkeypatch.setattr("app.services.llm_service.requests.post", lambda *args, value=payload, **kwargs: FakeResponse(payload=value))
        with app.app_context(), pytest.raises(LLMError, match="invalid response"):
            GrokProvider().generate("context", "question")


def test_grok_rejects_invalid_endpoint_or_missing_model(app, monkeypatch):
    app.config["GROK_API"] = "test-secret-not-real"
    with app.app_context():
        app.config["GROK_API_URL"] = "http://invalid.example/responses"
        with pytest.raises(LLMError, match="GROK_API_URL"):
            GrokProvider().generate("context", "question")
        app.config["GROK_API_URL"] = "https://api.x.ai/v1/chat/completions"
        app.config["GROK_MODEL"] = "grok-4.7"
        captured = {}
        monkeypatch.setattr("app.services.llm_service.requests.post", lambda url, **kwargs: (captured.update({"url": url}) or FakeResponse()))
        GrokProvider().generate("context", "question")
        assert captured["url"] == "https://api.x.ai/v1/responses"
        app.config["GROK_API_URL"] = "https://api.x.ai/v1/responses"
        app.config["GROK_MODEL"] = ""
        with pytest.raises(LLMError, match="GROK_MODEL"):
            GrokProvider().generate("context", "question")


def test_grok_stream_yields_real_provider_deltas(app, monkeypatch):
    import json

    app.config["GROK_API"] = "test-secret-not-real"
    captured = {}
    lines = [
        'data: ' + json.dumps({"type": "response.output_text.delta", "delta": "Grounded "}),
        'data: ' + json.dumps({"type": "response.output_text.delta", "delta": "answer [1]."}),
        'data: ' + json.dumps({"type": "response.completed"}),
    ]
    def post(url, **kwargs):
        captured.update(kwargs)
        return FakeStreamResponse(lines)

    monkeypatch.setattr("app.services.llm_service.requests.post", post)
    with app.app_context():
        assert list(GrokProvider().generate_stream("[1] policy.pdf", "Question?")) == ["Grounded ", "answer [1]."]
    assert captured["json"]["stream"] is True
    assert captured["headers"]["Accept"] == "text/event-stream"
def test_provider_registry_allows_future_provider_classes(app, monkeypatch):
    from app.services import llm_service

    class FutureProvider:
        pass

    monkeypatch.setitem(llm_service._PROVIDERS, "future", FutureProvider)
    with app.app_context():
        assert isinstance(get_provider("future"), FutureProvider)
