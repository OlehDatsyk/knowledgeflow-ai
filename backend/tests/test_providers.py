"""Embedding/generation adapters with mocked HTTP - no paid API calls."""

from __future__ import annotations

import json
import math

import httpx
import pytest

from app.services import ai_providers
from app.services.ai_providers import (
    AnthropicGenerator,
    ChatTurn,
    GeminiEmbedder,
    GeminiGenerator,
    LocalHashEmbedder,
    OpenAIEmbedder,
    OpenAIGenerator,
    ProviderError,
    embed_all,
    validate_embedding_config,
    validate_generation_config,
)


def _mock(handler):  # type: ignore[no-untyped-def]
    ai_providers.set_transport(httpx.MockTransport(handler))


def test_local_embeddings_are_deterministic_normalised_and_lexical() -> None:
    emb = LocalHashEmbedder()
    a, b, c = emb.embed(["vacation days per year", "vacation days per year", "encrypt laptop disks"]).vectors
    assert len(a) == 384
    assert a == b
    assert math.isclose(math.sqrt(sum(x * x for x in a)), 1.0, rel_tol=1e-9)
    query = emb.embed(["how many vacation days"]).vectors[0]
    sim = lambda u, v: sum(x * y for x, y in zip(u, v, strict=True))  # noqa: E731
    assert sim(query, a) > sim(query, c)


def test_embedding_config_validation() -> None:
    assert validate_embedding_config("openai", "text-embedding-3-small", None) == 1536
    assert validate_embedding_config("gemini", "gemini-embedding-001", 1536) == 1536
    with pytest.raises(ValueError):
        validate_embedding_config("openai", "text-embedding-3-small", 3072)  # no index for 3072
    with pytest.raises(ValueError):
        validate_embedding_config("anthropic", "anything", None)  # Anthropic has no embeddings API
    with pytest.raises(ValueError):
        validate_embedding_config("openai", "gemini-embedding-001", None)
    validate_generation_config("anthropic", "claude-sonnet-5-5")
    with pytest.raises(ValueError):
        validate_generation_config("openai", "claude-sonnet-5-5")
    with pytest.raises(ValueError):
        validate_generation_config("gemini", "gemini-pro; DROP TABLE users")


def test_openai_embedder_request_and_order() -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        data = [
            {"index": i, "embedding": [float(i + 1)] + [0.0] * 511} for i in range(len(seen["body"]["input"]))
        ]
        return httpx.Response(200, json={"data": list(reversed(data)), "usage": {"prompt_tokens": 12}})

    _mock(handler)
    result = OpenAIEmbedder("sk-test-key", "text-embedding-3-small", 512).embed(["a", "b"])
    assert seen["auth"] == "Bearer sk-test-key"
    assert seen["body"]["dimensions"] == 512
    assert result.tokens == 12
    assert result.vectors[0][0] == 1.0 and result.vectors[1][0] == 1.0  # sorted by index + normalised


def test_gemini_embedder_task_types() -> None:
    bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        bodies.append(body)
        assert request.headers["x-goog-api-key"] == "g-key-123456"
        return httpx.Response(200, json={"embeddings": [{"values": [0.5] * 768} for _ in body["requests"]]})

    _mock(handler)
    emb = GeminiEmbedder("g-key-123456", "gemini-embedding-001", 768)
    emb.embed(["doc"])
    emb.embed(["query"], is_query=True)
    assert bodies[0]["requests"][0]["taskType"] == "RETRIEVAL_DOCUMENT"
    assert bodies[1]["requests"][0]["taskType"] == "RETRIEVAL_QUERY"
    assert bodies[0]["requests"][0]["outputDimensionality"] == 768


def test_retry_on_rate_limit_then_success() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(429, json={"error": {"message": "slow down"}})
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0] * 1536}], "usage": {}})

    _mock(handler)
    result = OpenAIEmbedder("sk-x-12345678", "text-embedding-3-small", 1536).embed(["hi"])
    assert calls["n"] == 3 and len(result.vectors[0]) == 1536


def test_permanent_error_is_not_retried_and_key_is_redacted() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(401, json={"error": {"message": "Incorrect API key provided: sk-secret-999"}})

    _mock(handler)
    with pytest.raises(ProviderError) as info:
        OpenAIEmbedder("sk-secret-999", "text-embedding-3-small", 1536).embed(["hi"])
    assert calls["n"] == 1
    assert not info.value.transient
    assert "sk-secret-999" not in info.value.message


def test_timeouts_are_transient() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout", request=request)

    _mock(handler)
    with pytest.raises(ProviderError) as info:
        OpenAIEmbedder("sk-x-12345678", "text-embedding-3-small", 1536).embed(["hi"])
    assert info.value.transient


def test_dimension_mismatch_is_refused() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0] * 768}], "usage": {}})

    _mock(handler)
    with pytest.raises(ProviderError, match="Refusing to mix dimensions"):
        embed_all(OpenAIEmbedder("sk-x-12345678", "text-embedding-3-small", 1536), ["hi"])


def test_batching(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "embedding_batch_size", 2)
    sizes = []

    def handler(request: httpx.Request) -> httpx.Response:
        n = len(json.loads(request.content)["input"])
        sizes.append(n)
        return httpx.Response(
            200,
            json={
                "data": [{"index": i, "embedding": [1.0] * 512} for i in range(n)],
                "usage": {"prompt_tokens": n},
            },
        )

    _mock(handler)
    result = embed_all(
        OpenAIEmbedder("sk-x-12345678", "text-embedding-3-small", 512), ["a", "b", "c", "d", "e"]
    )
    assert sizes == [2, 2, 1] and len(result.vectors) == 5 and result.tokens == 5


def test_generators_parse_responses() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        body = json.loads(request.content)
        if "anthropic" in url:
            assert request.headers["anthropic-version"] == "2023-06-01"
            assert body["system"].startswith("SYS")
            return httpx.Response(
                200,
                json={
                    "content": [{"type": "text", "text": "Hi [S1]"}],
                    "usage": {"input_tokens": 10, "output_tokens": 3},
                    "model": "claude-x",
                },
            )
        if "openai" in url:
            assert body["messages"][0] == {"role": "system", "content": "SYS"}
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": "Hello"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 7, "completion_tokens": 2},
                },
            )
        assert body["contents"][-1]["role"] == "user"
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": "Hallo"}]}}],
                "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 1},
            },
        )

    _mock(handler)
    turns = [ChatTurn("user", "q")]
    a = AnthropicGenerator("k-anthropic-1", "claude-sonnet-5-5").generate("SYS", turns)
    assert (a.text, a.input_tokens, a.output_tokens) == ("Hi [S1]", 10, 3)
    o = OpenAIGenerator("k-openai-123", "gpt-5-mini").generate("SYS", turns)
    assert (o.text, o.input_tokens) == ("Hello", 7)
    g = GeminiGenerator("k-gemini-123", "gemini-2.5-flash").generate("SYS", turns)
    assert (g.text, g.output_tokens) == ("Hallo", 1)
