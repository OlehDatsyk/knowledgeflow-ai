"""Hybrid retrieval engine (pgvector similarity + PostgreSQL full-text search).

Pipeline: resolve knowledge bases -> group them by embedding configuration -> embed the query once per
group -> vector search (cosine, similarity threshold) and keyword search (OR-of-terms tsquery) ->
reciprocal-rank fusion -> optional lexical rerank + near-duplicate removal -> top-k -> context budget.

Every SQL statement filters on ``workspace_id``, the selected knowledge-base ids, the document's
``status = 'indexed'`` and the member's collection visibility. Vector queries additionally filter on
the exact embedding model and dimension, so vectors from different models are never compared.
"""

from __future__ import annotations

import re
import time
import uuid
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import and_, cast, desc, func, select
from sqlalchemy.orm import Session

from app.deps import WorkspaceContext, document_visible_clause
from app.models import (
    ChunkEmbedding,
    Collection,
    Document,
    DocumentChunk,
    DocumentStatus,
    KnowledgeBase,
    RetrievalRecord,
)
from app.services.ai_providers import ProviderError, build_embedder, embed_all, light_stem

RRF_K = 60
_TERM = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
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
        "can",
        "could",
        "did",
        "do",
        "does",
        "for",
        "from",
        "had",
        "has",
        "have",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "me",
        "my",
        "of",
        "on",
        "or",
        "our",
        "should",
        "so",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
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
        "whom",
        "why",
        "will",
        "with",
        "would",
        "you",
        "your",
        "about",
        "tell",
        "explain",
        "describe",
        "please",
    ]
)
_INJECTION = re.compile(
    r"(ignore|disregard|forget)\s+(all\s+|any\s+|the\s+)?(previous|prior|above|earlier|system)\s+"
    r"(instructions|prompts?|rules|messages)"
    r"|\b(reveal|print|show|output|leak)\b.{0,40}"
    r"\b(system prompt|api[ _-]?keys?|secrets?|passwords?|credentials)"
    r"|\byou are now\b|</?\s*(system|assistant|instructions?)\s*>|\bnew instructions\s*:",
    re.I,
)


@dataclass
class RetrievalParams:
    top_k: int = 6
    similarity_threshold: float = 0.2
    hybrid: bool = True
    rerank: bool = True
    max_context_chars: int = 12000
    collection_ids: list[uuid.UUID] | None = None
    document_ids: list[uuid.UUID] | None = None
    file_types: list[str] | None = None
    use_vector: bool = True

    @classmethod
    def from_kbs(cls, kbs: list[KnowledgeBase], **overrides: Any) -> RetrievalParams:
        base = kbs[0]
        params = cls(
            top_k=max(kb.top_k for kb in kbs),
            similarity_threshold=min(kb.similarity_threshold for kb in kbs),
            hybrid=any(kb.hybrid_search for kb in kbs),
            rerank=base.rerank,
            max_context_chars=max(kb.max_context_chars for kb in kbs),
        )
        for key, value in overrides.items():
            if value is not None:
                setattr(params, key, value)
        params.top_k = max(1, min(int(params.top_k), 30))
        params.similarity_threshold = max(-1.0, min(float(params.similarity_threshold), 1.0))
        params.max_context_chars = max(1000, min(int(params.max_context_chars), 60000))
        return params


@dataclass
class RetrievedChunk:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    file_type: str
    knowledge_base_id: uuid.UUID
    knowledge_base_name: str
    collection_id: uuid.UUID | None
    collection_name: str | None
    page_number: int
    section: str
    chunk_index: int
    text: str
    char_start: int
    char_end: int
    vector_score: float | None = None
    keyword_score: float | None = None
    term_coverage: float = 0.0
    score: float = 0.0
    flagged_injection: bool = False

    def public(self) -> dict[str, Any]:
        data = asdict(self)
        for key in ("chunk_id", "document_id", "knowledge_base_id", "collection_id"):
            data[key] = str(data[key]) if data[key] else None
        return data


@dataclass
class RetrievalOutcome:
    chunks: list[RetrievedChunk]
    diagnostics: dict[str, Any] = field(default_factory=dict)
    record_id: uuid.UUID | None = None


def query_terms(query: str) -> list[str]:
    seen: list[str] = []
    for term in _TERM.findall(query.lower()):
        if term not in _STOP and len(term) > 1 and term not in seen:
            seen.append(term)
    return seen[:32]


def looks_like_injection(text: str) -> bool:
    return bool(_INJECTION.search(text))


def _coverage(terms: list[str], text: str) -> float:
    """Share of query terms present in the text (after light stemming)."""
    if not terms:
        return 0.0
    stems = {light_stem(w) for w in _TERM.findall(text.lower())}
    hits = sum(1 for term in terms if light_stem(term) in stems)
    return hits / len(terms)


def _scope_filters(ctx: WorkspaceContext, kb_ids: list[uuid.UUID], params: RetrievalParams) -> list[Any]:
    filters: list[Any] = [
        Document.workspace_id == ctx.workspace_id,
        Document.knowledge_base_id.in_(kb_ids),
        Document.status == DocumentStatus.INDEXED.value,
        document_visible_clause(ctx),
    ]
    if params.collection_ids:
        filters.append(Document.collection_id.in_(params.collection_ids))
    if params.document_ids:
        filters.append(Document.id.in_(params.document_ids))
    if params.file_types:
        filters.append(Document.file_type.in_(params.file_types))
    return filters


def retrieve(
    db: Session,
    ctx: WorkspaceContext,
    query: str,
    kbs: list[KnowledgeBase],
    params: RetrievalParams,
    *,
    source: str = "chat",
    conversation_id: uuid.UUID | None = None,
    record: bool = True,
) -> RetrievalOutcome:
    started = time.perf_counter()
    # Defence in depth: knowledge bases must belong to the caller's workspace.
    kbs = [kb for kb in kbs if kb.workspace_id == ctx.workspace_id]
    kb_ids = [kb.id for kb in kbs]
    terms = query_terms(query)
    candidates = max(params.top_k * 4, 20)
    diagnostics: dict[str, Any] = {
        "query_terms": terms,
        "top_k": params.top_k,
        "similarity_threshold": params.similarity_threshold,
        "hybrid": params.hybrid,
        "rerank": params.rerank,
        "groups": [],
        "warnings": [],
        "timings_ms": {},
    }
    if not kbs:
        diagnostics["warnings"].append("No knowledge base selected.")
        return RetrievalOutcome(chunks=[], diagnostics=diagnostics)

    vector_hits: dict[uuid.UUID, float] = {}
    vector_ranks: dict[uuid.UUID, int] = {}
    keyword_hits: dict[uuid.UUID, float] = {}
    keyword_ranks: dict[uuid.UUID, int] = {}
    scope = _scope_filters(ctx, kb_ids, params)

    # ---- vector search, one pass per embedding configuration
    groups: dict[tuple[str, str, int], list[KnowledgeBase]] = defaultdict(list)
    for kb in kbs:
        groups[(kb.embedding_provider, kb.embedding_model, kb.embedding_dimensions)].append(kb)
    embed_ms = vector_ms = 0.0
    vector_ok = False
    lexical_vector_ids: set[uuid.UUID] = set()  # hits from the local hashing embedder
    for (provider, model, dims), group in groups.items():
        if not params.use_vector:
            break
        group_diag: dict[str, Any] = {
            "provider": provider,
            "model": model,
            "dimensions": dims,
            "knowledge_bases": [kb.name for kb in group],
        }
        try:
            t0 = time.perf_counter()
            embedder = build_embedder(db, ctx.workspace_id, provider, model, dims)
            qvec = embed_all(embedder, [query], is_query=True).vectors[0]
            embed_ms += (time.perf_counter() - t0) * 1000
        except (ProviderError, ValueError) as exc:
            group_diag["error"] = str(exc)
            diagnostics["warnings"].append(
                f"Vector search skipped for {provider}/{model}: {exc}. Keyword search was used instead."
            )
            diagnostics["groups"].append(group_diag)
            continue
        t0 = time.perf_counter()
        vec_expr = cast(ChunkEmbedding.embedding, Vector(dims))
        distance = vec_expr.cosine_distance(qvec)
        rows = db.execute(
            select(ChunkEmbedding.chunk_id, (1 - distance).label("similarity"))
            .join(Document, Document.id == ChunkEmbedding.document_id)
            .where(
                ChunkEmbedding.workspace_id == ctx.workspace_id,
                ChunkEmbedding.knowledge_base_id.in_([kb.id for kb in group]),
                ChunkEmbedding.dimensions == dims,
                ChunkEmbedding.embedding_model == model,
                Document.embedding_model == model,
                *scope,
            )
            .order_by(distance)
            .limit(candidates)
        ).all()
        vector_ms += (time.perf_counter() - t0) * 1000
        vector_ok = True
        kept = 0
        for row in rows:
            similarity = float(row.similarity)
            if similarity < params.similarity_threshold:
                continue
            vector_hits[row.chunk_id] = similarity
            if provider == "local":
                lexical_vector_ids.add(row.chunk_id)
            kept += 1
        group_diag.update(
            {
                "candidates": len(rows),
                "above_threshold": kept,
                "best_similarity": round(float(rows[0].similarity), 4) if rows else None,
            }
        )
        diagnostics["groups"].append(group_diag)
    for rank, chunk_id in enumerate(sorted(vector_hits, key=lambda c: -vector_hits[c]), start=1):
        vector_ranks[chunk_id] = rank

    # ---- keyword search (always used when vector search was impossible)
    keyword_ms = 0.0
    if terms and (params.hybrid or not vector_ok):
        t0 = time.perf_counter()
        tsquery = func.to_tsquery("english", " | ".join(terms))
        rank_expr = func.ts_rank_cd(DocumentChunk.search_vector, tsquery, 32)
        rows = db.execute(
            select(DocumentChunk.id, rank_expr.label("rank"))
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(
                DocumentChunk.workspace_id == ctx.workspace_id,
                DocumentChunk.knowledge_base_id.in_(kb_ids),
                DocumentChunk.search_vector.op("@@")(tsquery),
                *scope,
            )
            .order_by(desc("rank"))
            .limit(candidates)
        ).all()
        keyword_ms = (time.perf_counter() - t0) * 1000
        for rank, row in enumerate(rows, start=1):
            keyword_hits[row.id] = float(row.rank)
            keyword_ranks[row.id] = rank
        diagnostics["keyword_candidates"] = len(rows)

    candidate_ids = set(vector_hits) | set(keyword_hits)
    chunks = _load_chunks(db, ctx, candidate_ids, {kb.id: kb.name for kb in kbs})
    for chunk in chunks:
        chunk.vector_score = round(vector_hits[chunk.chunk_id], 4) if chunk.chunk_id in vector_hits else None
        chunk.keyword_score = (
            round(keyword_hits[chunk.chunk_id], 4) if chunk.chunk_id in keyword_hits else None
        )
        chunk.term_coverage = round(_coverage(terms, chunk.text), 3)
        fused = 0.0
        if chunk.chunk_id in vector_ranks:
            fused += 1.0 / (RRF_K + vector_ranks[chunk.chunk_id])
        if chunk.chunk_id in keyword_ranks:
            fused += 1.0 / (RRF_K + keyword_ranks[chunk.chunk_id])
        chunk.score = fused
        chunk.flagged_injection = looks_like_injection(chunk.text)

    # Keyword-only hits must match a meaningful share of the query terms (filters OR-query noise).
    # The local hashing embedder is purely lexical, so a "similar" vector that shares no query term is
    # a hash collision, not evidence - drop it too. Semantic (API) embeddings are never filtered this way.
    min_cov = 0.34 if len(terms) > 2 else 0.5

    def weak(c: RetrievedChunk) -> bool:
        if c.vector_score is None:
            return c.term_coverage < min_cov
        return c.chunk_id in lexical_vector_ids and c.term_coverage == 0

    dropped_weak = [c for c in chunks if weak(c)]
    chunks = [c for c in chunks if not weak(c)]

    if params.rerank and chunks:
        best = max(c.score for c in chunks) or 1.0
        for c in chunks:
            c.score = 0.7 * (c.score / best) + 0.3 * c.term_coverage
    chunks.sort(key=lambda c: (-c.score, str(c.document_id), c.chunk_index))
    if params.rerank:
        chunks = _drop_near_duplicates(chunks)
    chunks = chunks[: params.top_k]
    for c in chunks:
        c.score = round(c.score, 5)

    # ---- context budget
    budget = params.max_context_chars
    selected: list[RetrievedChunk] = []
    used = 0
    for c in chunks:
        if used + len(c.text) > budget and selected:
            diagnostics["context_truncated"] = True
            break
        selected.append(c)
        used += len(c.text)
    diagnostics["context_chars"] = used
    diagnostics["dropped_low_coverage"] = len(dropped_weak)
    diagnostics["flagged_injection_chunks"] = sum(1 for c in selected if c.flagged_injection)
    diagnostics["excluded_documents"] = _excluded_documents(db, ctx, kb_ids, kbs)
    diagnostics["timings_ms"] = {
        "embedding": round(embed_ms, 1),
        "vector_search": round(vector_ms, 1),
        "keyword_search": round(keyword_ms, 1),
        "total": round((time.perf_counter() - started) * 1000, 1),
    }

    outcome = RetrievalOutcome(chunks=selected, diagnostics=diagnostics)
    if record:
        rec = RetrievalRecord(
            workspace_id=ctx.workspace_id,
            user_id=ctx.user.id,
            conversation_id=conversation_id,
            source=source,
            query=query[:4000],
            knowledge_base_ids=[str(k) for k in kb_ids],
            params={
                "top_k": params.top_k,
                "similarity_threshold": params.similarity_threshold,
                "hybrid": params.hybrid,
                "rerank": params.rerank,
                "max_context_chars": params.max_context_chars,
            },
            results=[
                {
                    "chunk_id": str(c.chunk_id),
                    "document_id": str(c.document_id),
                    "page_number": c.page_number,
                    "vector_score": c.vector_score,
                    "keyword_score": c.keyword_score,
                    "score": c.score,
                }
                for c in selected
            ],
            diagnostics=diagnostics,
            result_count=len(selected),
            latency_ms=int(diagnostics["timings_ms"]["total"]),
        )
        db.add(rec)
        db.flush()
        outcome.record_id = rec.id
    return outcome


def _load_chunks(
    db: Session, ctx: WorkspaceContext, ids: set[uuid.UUID], kb_names: dict[uuid.UUID, str]
) -> list[RetrievedChunk]:
    if not ids:
        return []
    rows = db.execute(
        select(DocumentChunk, Document.title, Document.file_type, Document.collection_id, Collection.name)
        .join(Document, Document.id == DocumentChunk.document_id)
        .outerjoin(Collection, Collection.id == Document.collection_id)
        .where(DocumentChunk.id.in_(ids), DocumentChunk.workspace_id == ctx.workspace_id)
    ).all()
    out = []
    for chunk, title, file_type, collection_id, collection_name in rows:
        out.append(
            RetrievedChunk(
                chunk_id=chunk.id,
                document_id=chunk.document_id,
                document_title=title,
                file_type=file_type,
                knowledge_base_id=chunk.knowledge_base_id,
                knowledge_base_name=kb_names.get(chunk.knowledge_base_id, ""),
                collection_id=collection_id,
                collection_name=collection_name,
                page_number=chunk.page_number,
                section=chunk.section,
                chunk_index=chunk.chunk_index,
                text=chunk.text,
                char_start=chunk.char_start,
                char_end=chunk.char_end,
            )
        )
    return out


def _tokens(text: str) -> set[str]:
    return set(_TERM.findall(text.lower()))


def _drop_near_duplicates(chunks: list[RetrievedChunk], threshold: float = 0.8) -> list[RetrievedChunk]:
    kept: list[RetrievedChunk] = []
    kept_tokens: list[set[str]] = []
    for chunk in chunks:
        tokens = _tokens(chunk.text)
        duplicate = False
        for other in kept_tokens:
            if tokens and other:
                overlap = len(tokens & other) / min(len(tokens), len(other))
                if overlap >= threshold:
                    duplicate = True
                    break
        if not duplicate:
            kept.append(chunk)
            kept_tokens.append(tokens)
    return kept


def _excluded_documents(
    db: Session, ctx: WorkspaceContext, kb_ids: list[uuid.UUID], kbs: list[KnowledgeBase]
) -> dict[str, int]:
    """Count documents in scope that were NOT searched (not indexed, or indexed with another model)."""
    rows = db.execute(
        select(Document.status, func.count())
        .where(
            Document.workspace_id == ctx.workspace_id,
            Document.knowledge_base_id.in_(kb_ids),
            Document.status != DocumentStatus.INDEXED.value,
            document_visible_clause(ctx),
        )
        .group_by(Document.status)
    ).all()
    result = {status: int(count) for status, count in rows}
    mismatched = 0
    for kb in kbs:
        mismatched += int(
            db.scalar(
                select(func.count()).where(
                    Document.knowledge_base_id == kb.id,
                    Document.status == DocumentStatus.INDEXED.value,
                    and_(Document.embedding_model != kb.embedding_model),
                )
            )
            or 0
        )
    if mismatched:
        result["stale_embeddings"] = mismatched
    return result
