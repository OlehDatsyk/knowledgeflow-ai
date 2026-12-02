"""Embedding and generation provider adapters (OpenAI, Anthropic, Google Gemini, local).

Adapters talk to the providers' REST APIs with httpx (no vendor SDKs), which keeps dependencies
small and makes every call easy to mock in tests. Secrets are never logged or echoed back.
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
import time
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import AIProviderConfig
from app.security import decrypt_secret

log = logging.getLogger(__name__)

# Dimensions that have a partial HNSW index (migration 0001). Every catalogue entry must use one.
INDEXED_DIMENSIONS = (384, 512, 768, 1024, 1536)

EMBEDDING_CATALOG: dict[str, dict[str, dict[str, Any]]] = {
    "local": {
        "local-hash-384": {
            "dimensions": [384],
            "default": 384,
            "label": "Local lexical hashing (no API key; keyword-level similarity, not semantic)",
        }
    },
    "openai": {
        "text-embedding-3-small": {
            "dimensions": [512, 768, 1024, 1536],
            "default": 1536,
            "label": "OpenAI v3 small",
        },
        "text-embedding-3-large": {
            "dimensions": [768, 1024, 1536],
            "default": 1536,
            "label": "OpenAI v3 large",
        },
        "text-embedding-ada-002": {"dimensions": [1536], "default": 1536, "label": "OpenAI ada-002 (legacy)"},
    },
    "gemini": {
        "gemini-embedding-001": {"dimensions": [768, 1536], "default": 768, "label": "Gemini embedding 001"},
    },
}

GENERATION_CATALOG: dict[str, dict[str, Any]] = {
    "openai": {"pattern": r"^(gpt-|o\d|chatgpt-)", "suggested": ["gpt-5-mini", "gpt-5", "gpt-4.1-mini"]},
    "anthropic": {
        "pattern": r"^claude-",
        "suggested": ["claude-sonnet-5-5", "claude-haiku-5-5", "claude-opus-5-5"],
    },
    "gemini": {"pattern": r"^gemini-", "suggested": ["gemini-2.5-flash", "gemini-2.5-pro"]},
}

PROVIDER_SETUP = {
    "openai": "Create a key at https://platform.openai.com/api-keys and add it under AI settings.",
    "anthropic": "Create a key at https://console.anthropic.com/settings/keys and add it under AI settings.",
    "gemini": "Create a key at https://aistudio.google.com/app/apikey and add it under AI settings.",
}

_MODEL_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\-/]{1,119}$")


class ProviderError(Exception):
    def __init__(self, message: str, *, transient: bool = False, status_code: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.transient = transient
        self.status_code = status_code


class ProviderNotConfiguredError(ProviderError):
    pass


# --------------------------------------------------------------------------- validation


def validate_embedding_config(provider: str, model: str, dimensions: int | None) -> int:
    """Return the effective dimension count or raise ValueError."""
    models = EMBEDDING_CATALOG.get(provider)
    if models is None:
        raise ValueError(f"Unknown embedding provider {provider!r}")
    spec = models.get(model)
    if spec is None:
        raise ValueError(f"Embedding model {model!r} is not supported for provider {provider!r}")
    dims = dimensions or int(spec["default"])
    if dims not in spec["dimensions"]:
        raise ValueError(f"{model} supports dimensions {spec['dimensions']}, not {dims}")
    if dims not in INDEXED_DIMENSIONS:
        raise ValueError(f"Dimension {dims} has no vector index")
    return dims


def validate_generation_config(provider: str, model: str) -> None:
    spec = GENERATION_CATALOG.get(provider)
    if spec is None:
        raise ValueError(f"Unknown generation provider {provider!r}")
    if not _MODEL_NAME.match(model) or not re.match(spec["pattern"], model):
        raise ValueError(f"Model {model!r} does not look like a {provider} chat model")


# --------------------------------------------------------------------------- HTTP helpers

_transport: httpx.BaseTransport | None = None  # tests inject httpx.MockTransport here
_sleep: Callable[[float], None] = time.sleep


def set_transport(transport: httpx.BaseTransport | None) -> None:
    global _transport
    _transport = transport


def _client() -> httpx.Client:
    return httpx.Client(timeout=get_settings().provider_timeout_seconds, transport=_transport)


def _redact(text: str, secret: str) -> str:
    return text.replace(secret, "[redacted]") if secret else text


def _post_json(
    provider: str, url: str, headers: dict[str, str], body: dict[str, Any], secret: str
) -> dict[str, Any]:
    attempts = 3
    last: ProviderError | None = None
    for attempt in range(attempts):
        try:
            with _client() as client:
                response = client.post(url, headers=headers, json=body)
        except httpx.TimeoutException:
            last = ProviderError(f"{provider} request timed out", transient=True)
        except httpx.HTTPError as exc:
            last = ProviderError(f"{provider} connection error: {type(exc).__name__}", transient=True)
        else:
            if response.status_code < 400:
                try:
                    data: dict[str, Any] = response.json()
                except ValueError as exc:
                    raise ProviderError(f"{provider} returned invalid JSON") from exc
                return data
            detail = _redact(_error_detail(response), secret)
            transient = response.status_code in (408, 409, 429) or response.status_code >= 500
            last = ProviderError(
                f"{provider} API error {response.status_code}: {detail}",
                transient=transient,
                status_code=response.status_code,
            )
            if not transient:
                raise last
            retry_after = response.headers.get("retry-after")
            if retry_after and retry_after.isdigit() and attempt < attempts - 1:
                _sleep(min(float(retry_after), 10.0))
                continue
        if attempt < attempts - 1:
            _sleep(0.5 * (2**attempt))
    assert last is not None
    raise last


def _error_detail(response: httpx.Response) -> str:
    try:
        data = response.json()
    except ValueError:
        return response.text[:200]
    err = data.get("error") if isinstance(data, dict) else None
    if isinstance(err, dict):
        return str(err.get("message", ""))[:300]
    if isinstance(err, str):
        return err[:300]
    return str(data)[:200]


# --------------------------------------------------------------------------- embeddings


@dataclass
class EmbeddingBatch:
    vectors: list[list[float]]
    tokens: int
    tokens_estimated: bool = False


class Embedder(Protocol):
    provider: str
    model: str
    dimensions: int

    def embed(self, texts: list[str], *, is_query: bool = False) -> EmbeddingBatch: ...


def _l2_normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec))
    return [v / norm for v in vec] if norm > 0 else vec


_STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "but",
        "by",
        "for",
        "from",
        "has",
        "have",
        "he",
        "her",
        "his",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "our",
        "she",
        "that",
        "the",
        "their",
        "them",
        "they",
        "this",
        "to",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "will",
        "with",
        "you",
        "your",
        "do",
        "does",
        "did",
        "not",
        "no",
        "so",
        "than",
        "then",
        "there",
        "these",
        "those",
        "can",
        "could",
        "should",
        "would",
        "may",
        "might",
    ]
)
_TOKEN = re.compile(r"[a-z0-9]+")


def light_stem(token: str) -> str:
    """Tiny English suffix stripper shared by the local embedder and retrieval term matching."""
    if len(token) > 4 and token.endswith(("ies", "ied")):
        return token[:-3] + "y"
    for suffix, min_len in (("ingly", 7), ("edly", 6), ("ing", 5), ("ed", 4), ("es", 5)):
        if len(token) > min_len and token.endswith(suffix):
            return token[: -len(suffix)]
    if len(token) > 3 and token.endswith("s") and not token.endswith(("ss", "us", "is")):
        token = token[:-1]
    if len(token) > 4 and token.endswith("e"):
        token = token[:-1]  # reserve/reserved -> reserv
    return token


_stem = light_stem


class LocalHashEmbedder:
    """Deterministic feature-hashing embedder (unigrams + bigrams, signed hashing, log-TF, L2).

    It needs no network or API key and captures lexical overlap only - it is not a semantic model.
    """

    provider = "local"

    def __init__(self, model: str = "local-hash-384", dimensions: int = 384) -> None:
        self.model = model
        self.dimensions = dimensions

    def _vector(self, text: str) -> list[float]:
        tokens = [_stem(t) for t in _TOKEN.findall(text.lower()) if t not in _STOPWORDS]
        features: Counter[str] = Counter(tokens)
        features.update(f"{a}_{b}" for a, b in zip(tokens, tokens[1:], strict=False))
        vec = [0.0] * self.dimensions
        for feature, count in features.items():
            digest = int.from_bytes(hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest(), "big")
            index = digest % self.dimensions
            sign = 1.0 if (digest >> 63) & 1 else -1.0
            weight = 1.0 if "_" not in feature else 0.5
            vec[index] += sign * weight * (1.0 + math.log(count))
        return _l2_normalize(vec)

    def embed(self, texts: list[str], *, is_query: bool = False) -> EmbeddingBatch:
        return EmbeddingBatch(vectors=[self._vector(t) for t in texts], tokens=0)


class OpenAIEmbedder:
    provider = "openai"
    url = "https://api.openai.com/v1/embeddings"

    def __init__(self, api_key: str, model: str, dimensions: int) -> None:
        self.api_key, self.model, self.dimensions = api_key, model, dimensions

    def embed(self, texts: list[str], *, is_query: bool = False) -> EmbeddingBatch:
        body: dict[str, Any] = {"model": self.model, "input": texts}
        if self.model.startswith("text-embedding-3"):
            body["dimensions"] = self.dimensions
        data = _post_json("OpenAI", self.url, {"Authorization": f"Bearer {self.api_key}"}, body, self.api_key)
        items = sorted(data.get("data", []), key=lambda d: d.get("index", 0))
        vectors = [_l2_normalize([float(x) for x in item["embedding"]]) for item in items]
        tokens = int((data.get("usage") or {}).get("prompt_tokens") or 0)
        return EmbeddingBatch(vectors=vectors, tokens=tokens)


class GeminiEmbedder:
    provider = "gemini"

    def __init__(self, api_key: str, model: str, dimensions: int) -> None:
        self.api_key, self.model, self.dimensions = api_key, model, dimensions

    def embed(self, texts: list[str], *, is_query: bool = False) -> EmbeddingBatch:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:batchEmbedContents"
        task = "RETRIEVAL_QUERY" if is_query else "RETRIEVAL_DOCUMENT"
        body = {
            "requests": [
                {
                    "model": f"models/{self.model}",
                    "content": {"parts": [{"text": t}]},
                    "taskType": task,
                    "outputDimensionality": self.dimensions,
                }
                for t in texts
            ]
        }
        data = _post_json("Gemini", url, {"x-goog-api-key": self.api_key}, body, self.api_key)
        vectors = [_l2_normalize([float(x) for x in e["values"]]) for e in data.get("embeddings", [])]
        tokens = sum(max(1, len(t) // 4) for t in texts)
        return EmbeddingBatch(vectors=vectors, tokens=tokens, tokens_estimated=True)


def embed_all(embedder: Embedder, texts: list[str], *, is_query: bool = False) -> EmbeddingBatch:
    """Embed in batches and verify every vector has the configured dimension."""
    batch_size = max(1, get_settings().embedding_batch_size)
    vectors: list[list[float]] = []
    tokens = 0
    estimated = False
    for start in range(0, len(texts), batch_size):
        batch = texts[start : start + batch_size]
        result = embedder.embed(batch, is_query=is_query)
        if len(result.vectors) != len(batch):
            raise ProviderError(
                f"{embedder.provider} returned {len(result.vectors)} embeddings for {len(batch)} inputs"
            )
        for vec in result.vectors:
            if len(vec) != embedder.dimensions:
                raise ProviderError(
                    f"{embedder.provider}/{embedder.model} returned {len(vec)}-dimensional vectors; "
                    f"the index expects {embedder.dimensions}. Refusing to mix dimensions."
                )
        vectors.extend(result.vectors)
        tokens += result.tokens
        estimated = estimated or result.tokens_estimated
    return EmbeddingBatch(vectors=vectors, tokens=tokens, tokens_estimated=estimated)


# --------------------------------------------------------------------------- generation


@dataclass
class ChatTurn:
    role: str  # user | assistant
    content: str


@dataclass
class Generation:
    text: str
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    raw_stop_reason: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


class Generator(Protocol):
    provider: str
    model: str

    def generate(self, system: str, turns: list[ChatTurn], max_tokens: int = 1500) -> Generation: ...


class OpenAIGenerator:
    provider = "openai"
    url = "https://api.openai.com/v1/chat/completions"

    def __init__(self, api_key: str, model: str) -> None:
        self.api_key, self.model = api_key, model

    def generate(self, system: str, turns: list[ChatTurn], max_tokens: int = 1500) -> Generation:
        messages = [{"role": "system", "content": system}] + [
            {"role": t.role, "content": t.content} for t in turns
        ]
        body = {"model": self.model, "messages": messages, "max_completion_tokens": max_tokens + 2000}
        data = _post_json("OpenAI", self.url, {"Authorization": f"Bearer {self.api_key}"}, body, self.api_key)
        choices = data.get("choices") or []
        if not choices:
            raise ProviderError("OpenAI returned no answer")
        text = (choices[0].get("message") or {}).get("content") or ""
        usage = data.get("usage") or {}
        return Generation(
            text=text,
            provider=self.provider,
            model=str(data.get("model") or self.model),
            input_tokens=int(usage.get("prompt_tokens") or 0),
            output_tokens=int(usage.get("completion_tokens") or 0),
            raw_stop_reason=str(choices[0].get("finish_reason") or ""),
        )


class AnthropicGenerator:
    provider = "anthropic"
    url = "https://api.anthropic.com/v1/messages"

    def __init__(self, api_key: str, model: str) -> None:
        self.api_key, self.model = api_key, model

    def generate(self, system: str, turns: list[ChatTurn], max_tokens: int = 1500) -> Generation:
        body = {
            "model": self.model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": [{"role": t.role, "content": t.content} for t in turns],
        }
        headers = {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"}
        data = _post_json("Anthropic", self.url, headers, body, self.api_key)
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        usage = data.get("usage") or {}
        return Generation(
            text=text,
            provider=self.provider,
            model=str(data.get("model") or self.model),
            input_tokens=int(usage.get("input_tokens") or 0),
            output_tokens=int(usage.get("output_tokens") or 0),
            raw_stop_reason=str(data.get("stop_reason") or ""),
        )


class GeminiGenerator:
    provider = "gemini"

    def __init__(self, api_key: str, model: str) -> None:
        self.api_key, self.model = api_key, model

    def generate(self, system: str, turns: list[ChatTurn], max_tokens: int = 1500) -> Generation:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [
                {"role": "model" if t.role == "assistant" else "user", "parts": [{"text": t.content}]}
                for t in turns
            ],
            "generationConfig": {"maxOutputTokens": max_tokens + 2000, "temperature": 0.2},
        }
        data = _post_json("Gemini", url, {"x-goog-api-key": self.api_key}, body, self.api_key)
        candidates = data.get("candidates") or []
        if not candidates:
            reason = (data.get("promptFeedback") or {}).get("blockReason", "no candidates")
            raise ProviderError(f"Gemini returned no answer ({reason})")
        parts = (candidates[0].get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        usage = data.get("usageMetadata") or {}
        return Generation(
            text=text,
            provider=self.provider,
            model=self.model,
            input_tokens=int(usage.get("promptTokenCount") or 0),
            output_tokens=int(usage.get("candidatesTokenCount") or 0)
            + int(usage.get("thoughtsTokenCount") or 0),
            raw_stop_reason=str(candidates[0].get("finishReason") or ""),
        )


# --------------------------------------------------------------------------- credential resolution


def _env_key(provider: str) -> str | None:
    s = get_settings()
    return {"openai": s.openai_api_key, "anthropic": s.anthropic_api_key, "gemini": s.gemini_api_key}.get(
        provider
    )


def resolve_api_key(db: Session, workspace_id: uuid.UUID, provider: str) -> tuple[str | None, str | None]:
    """Return (key, source) where source is 'workspace', 'platform' or None."""
    config = db.scalar(
        select(AIProviderConfig).where(
            AIProviderConfig.workspace_id == workspace_id, AIProviderConfig.provider == provider
        )
    )
    if config is not None:
        key = decrypt_secret(config.encrypted_api_key)
        if key:
            return key, "workspace"
        log.warning("Stored %s credential for workspace %s cannot be decrypted", provider, workspace_id)
    if get_settings().platform_ai_keys_enabled:
        key = _env_key(provider)
        if key:
            return key, "platform"
    return None, None


def build_embedder(
    db: Session, workspace_id: uuid.UUID, provider: str, model: str, dimensions: int
) -> Embedder:
    validate_embedding_config(provider, model, dimensions)
    if provider == "local":
        return LocalHashEmbedder(model, dimensions)
    key, _ = resolve_api_key(db, workspace_id, provider)
    if not key:
        raise ProviderNotConfiguredError(
            f"Embedding provider '{provider}' has no API key for this workspace. {PROVIDER_SETUP[provider]}"
        )
    if provider == "openai":
        return OpenAIEmbedder(key, model, dimensions)
    return GeminiEmbedder(key, model, dimensions)


def build_generator(
    db: Session, workspace_id: uuid.UUID, provider: str | None, model: str | None
) -> Generator:
    if not provider or not model:
        raise ProviderNotConfiguredError("No AI generation provider is configured for this workspace.")
    validate_generation_config(provider, model)
    key, _ = resolve_api_key(db, workspace_id, provider)
    if not key:
        raise ProviderNotConfiguredError(
            f"Generation provider '{provider}' has no API key for this workspace. {PROVIDER_SETUP[provider]}"
        )
    if provider == "openai":
        return OpenAIGenerator(key, model)
    if provider == "anthropic":
        return AnthropicGenerator(key, model)
    return GeminiGenerator(key, model)
