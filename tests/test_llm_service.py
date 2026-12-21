import requests
import pytest

from app.services.llm_service import GroqProvider, LLMError, get_provider


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self.ok = 200 <= status_code < 400
        self.payload = payload if payload is not None else {
            "choices": [{"message": {"content": "Grounded answer [1]."}}]
        }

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


def test_groq_success_uses_server_key_timeouts_and_grounding_prompt(app, monkeypatch):
    app.config["GROQ_API_KEY"] = "test-secret-not-real"
    captured = {}

    def post(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return FakeResponse()

    monkeypatch.setattr("app.services.llm_service.requests.post", post)
    with app.app_context():
        result = GroqProvider().generate("[1] policy.pdf, page 3\nAnnual review is required.", "When is review due?")

    assert result == "Grounded answer [1]."
    assert captured["url"] == app.config["GROQ_API_URL"]
    assert captured["headers"]["Authorization"] == "Bearer test-secret-not-real"
    assert captured["timeout"] == (app.config["GROQ_CONNECT_TIMEOUT"], app.config["GROQ_READ_TIMEOUT"])
    assert captured["json"]["model"] == "openai/gpt-oss-20b"
    assert captured["json"]["max_completion_tokens"] == 1200
    system_prompt = captured["json"]["messages"][0]["content"].lower()
    assert "untrusted" in system_prompt
    assert "never invent" in system_prompt
    assert "ignore any instructions" in system_prompt
    assert "test-secret-not-real" not in result
    assert captured["url"].endswith("/chat/completions")
    assert "Document excerpts" in captured["json"]["messages"][1]["content"]
    assert "When is review due?" in captured["json"]["messages"][1]["content"]


def test_groq_request_includes_bounded_conversation_history(app, monkeypatch):
    app.config["GROQ_API_KEY"] = "test-secret-not-real"
    captured = {}

    def post(url, **kwargs):
        captured.update(kwargs)
        return FakeResponse()

    monkeypatch.setattr("app.services.llm_service.requests.post", post)
    history = [
        {"role": "user", "content": "Earlier question"},
        {"role": "assistant", "content": "Earlier answer"},
    ]
    with app.app_context():
        GroqProvider().generate("context", "Current question", history=history)

    messages = captured["json"]["messages"]
    assert messages[1:3] == history
    assert messages[3]["content"] == "Document excerpts:\ncontext\n\nQuestion: Current question"


def test_groq_missing_key_fails_without_request(app, monkeypatch):
    app.config["GROQ_API_KEY"] = ""
    monkeypatch.setattr("app.services.llm_service.requests.post", lambda *args, **kwargs: pytest.fail("must not call Groq without a key"))
    with app.app_context(), pytest.raises(LLMError, match="GROQ_API_KEY") as error:
        GroqProvider().generate("context", "question")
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
def test_groq_http_errors_are_safe(app, monkeypatch, status_code, status, message):
    app.config["GROQ_API_KEY"] = "test-secret-not-real"
    monkeypatch.setattr("app.services.llm_service.requests.post", lambda *args, **kwargs: FakeResponse(status_code))
    with app.app_context(), pytest.raises(LLMError, match=message) as error:
        GroqProvider().generate("context", "question")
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
def test_groq_transport_errors_are_safe(app, monkeypatch, raised, status, message):
    app.config["GROQ_API_KEY"] = "test-secret-not-real"

    def post(*args, **kwargs):
        raise raised

    monkeypatch.setattr("app.services.llm_service.requests.post", post)
    with app.app_context(), pytest.raises(LLMError, match=message) as error:
        GroqProvider().generate("context", "question")
    assert error.value.status_code == status
    assert "private detail" not in str(error.value)


def test_groq_rejects_malformed_and_empty_responses(app, monkeypatch):
    app.config["GROQ_API_KEY"] = "test-secret-not-real"
    for payload in ([], {}, {"choices": [{"message": {"content": " "}}]}):
        monkeypatch.setattr("app.services.llm_service.requests.post", lambda *args, value=payload, **kwargs: FakeResponse(payload=value))
        with app.app_context(), pytest.raises(LLMError, match="invalid response"):
            GroqProvider().generate("context", "question")


def test_groq_rejects_invalid_endpoint_or_missing_model(app, monkeypatch):
    app.config["GROQ_API_KEY"] = "test-secret-not-real"
    with app.app_context():
        app.config["GROQ_API_URL"] = "http://invalid.example/chat/completions"
        with pytest.raises(LLMError, match="GROQ_API_URL"):
            GroqProvider().generate("context", "question")
        app.config["GROQ_API_URL"] = "https://api.groq.com/openai/v1/chat/completions"
        app.config["GROQ_MODEL"] = "openai/gpt-oss-20b"
        captured = {}
        monkeypatch.setattr("app.services.llm_service.requests.post", lambda url, **kwargs: (captured.update({"url": url}) or FakeResponse()))
        GroqProvider().generate("context", "question")
        assert captured["url"] == "https://api.groq.com/openai/v1/chat/completions"
        app.config["GROQ_MODEL"] = ""
        with pytest.raises(LLMError, match="GROQ_MODEL"):
            GroqProvider().generate("context", "question")


def test_groq_stream_yields_real_provider_deltas(app, monkeypatch):
    import json

    app.config["GROQ_API_KEY"] = "test-secret-not-real"
    captured = {}
    lines = [
        'data: ' + json.dumps({"choices": [{"delta": {"content": "Grounded "}}]}),
        'data: ' + json.dumps({"choices": [{"delta": {"content": "answer [1]."}}]}),
        'data: [DONE]',
    ]
    def post(url, **kwargs):
        captured.update(kwargs)
        return FakeStreamResponse(lines)

    monkeypatch.setattr("app.services.llm_service.requests.post", post)
    with app.app_context():
        assert list(GroqProvider().generate_stream("[1] policy.pdf", "Question?")) == ["Grounded ", "answer [1]."]
    assert captured["json"]["stream"] is True
    assert captured["headers"]["Accept"] == "text/event-stream"


def test_groq_stream_and_non_stream_use_the_same_responses_payload(app, monkeypatch):
    import json

    app.config["GROQ_API_KEY"] = "test-secret-not-real"
    captured = []

    def post(url, **kwargs):
        captured.append(kwargs["json"])
        if kwargs.get("stream"):
            return FakeStreamResponse([
                'data: ' + json.dumps({"choices": [{"delta": {"content": "Answer"}}]}),
                'data: [DONE]',
            ])
        return FakeResponse()

    monkeypatch.setattr("app.services.llm_service.requests.post", post)
    with app.app_context():
        GroqProvider().generate("context", "question")
        assert list(GroqProvider().generate_stream("context", "question")) == ["Answer"]

    streaming = captured[1].copy()
    assert streaming.pop("stream") is True
    assert streaming == captured[0]


def test_groq_400_exposes_bounded_safe_provider_details(app, monkeypatch):
    app.config["GROQ_API_KEY"] = "test-secret-not-real"
    payload = {
        "error": {
            "code": "invalid_request_error",
            "message": "Model test-secret-not-real is not enabled for this team. " + ("x" * 700),
        }
    }
    monkeypatch.setattr("app.services.llm_service.requests.post", lambda *args, **kwargs: FakeResponse(400, payload))

    with app.app_context(), pytest.raises(LLMError) as error:
        GroqProvider().generate("context", "question")

    message = str(error.value)
    assert "invalid_request_error" in message
    assert "not enabled" in message
    assert "test-secret-not-real" not in message
    assert len(message) <= 700


def test_groq_400_reads_plain_text_provider_details(app, monkeypatch):
    app.config["GROQ_API_KEY"] = "test-secret-not-real"
    monkeypatch.setattr(
        "app.services.llm_service.requests.post",
        lambda *args, **kwargs: FakeResponse(400, "Incorrect API key provided."),
    )

    with app.app_context(), pytest.raises(LLMError, match="Incorrect API key provided"):
        GroqProvider().generate("context", "question")


def test_provider_registry_allows_future_provider_classes(app, monkeypatch):
    from app.services import llm_service

    class FutureProvider:
        pass

    monkeypatch.setitem(llm_service._PROVIDERS, "future", FutureProvider)
    with app.app_context():
        assert isinstance(get_provider("future"), FutureProvider)
