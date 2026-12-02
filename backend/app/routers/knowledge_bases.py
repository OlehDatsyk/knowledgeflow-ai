"""Knowledge bases, collections and controlled re-indexing."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import (
    WorkspaceContext,
    can_manage_collection,
    document_visible_clause,
    get_collection,
    get_kb,
    require_role,
    workspace_context,
)
from app.models import Collection, Document, KnowledgeBase, Role, Visibility
from app.schemas import collection_out, kb_out
from app.services import audit
from app.services.ai_providers import (
    EMBEDDING_CATALOG,
    ProviderNotConfiguredError,
    build_embedder,
    validate_embedding_config,
)
from app.services.chunking import validate_chunking
from app.services.ingestion import enqueue_ingest
from app.services.workspaces import delete_database_blobs, purge_external_files

router = APIRouter(prefix="/api/workspaces/{workspace_id}", tags=["knowledge-bases"])


class RetrievalSettings(BaseModel):
    top_k: int | None = Field(default=None, ge=1, le=30)
    similarity_threshold: float | None = Field(default=None, ge=-1.0, le=1.0)
    hybrid_search: bool | None = None
    rerank: bool | None = None
    max_context_chars: int | None = Field(default=None, ge=1000, le=60000)


class IndexSettings(BaseModel):
    embedding_provider: str | None = None
    embedding_model: str | None = None
    embedding_dimensions: int | None = None
    chunk_size: int | None = None
    chunk_overlap: int | None = None


class KBCreate(RetrievalSettings, IndexSettings):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("Name must not be blank")
        return v


class KBUpdate(RetrievalSettings, IndexSettings):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)


class CollectionIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    visibility: Visibility = Visibility.WORKSPACE


class CollectionUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    visibility: Visibility | None = None


def _resolve_index(
    settings: IndexSettings, fallback: KnowledgeBase | None, ctx: WorkspaceContext
) -> dict[str, Any]:
    ws = ctx.workspace
    provider = settings.embedding_provider or (
        fallback.embedding_provider if fallback else ws.default_embedding_provider
    )
    model = settings.embedding_model or (
        fallback.embedding_model
        if fallback and provider == fallback.embedding_provider
        else (ws.default_embedding_model if provider == ws.default_embedding_provider else None)
    )
    if model is None:
        model = next(iter(EMBEDDING_CATALOG.get(provider, {})), "")
    dims = settings.embedding_dimensions or (
        fallback.embedding_dimensions if fallback and model == fallback.embedding_model else None
    )
    if dims is None and model == ws.default_embedding_model:
        dims = ws.default_embedding_dimensions
    chunk_size = settings.chunk_size or (fallback.chunk_size if fallback else 1200)
    chunk_overlap = (
        settings.chunk_overlap
        if settings.chunk_overlap is not None
        else (fallback.chunk_overlap if fallback else 200)
    )
    try:
        dims = validate_embedding_config(provider, model, dims)
        validate_chunking(chunk_size, chunk_overlap)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "embedding_provider": provider,
        "embedding_model": model,
        "embedding_dimensions": dims,
        "chunk_size": chunk_size,
        "chunk_overlap": chunk_overlap,
    }


def _kb_stats(db: Session, ctx: WorkspaceContext, kb_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[str, Any]]:
    stats: dict[uuid.UUID, dict[str, Any]] = {
        k: {"documents": 0, "by_status": {}, "storage_bytes": 0, "chunks": 0} for k in kb_ids
    }
    if not kb_ids:
        return stats
    rows = db.execute(
        select(
            Document.knowledge_base_id,
            Document.status,
            func.count(),
            func.coalesce(func.sum(Document.size_bytes), 0),
            func.coalesce(func.sum(Document.chunk_count), 0),
        )
        .where(
            Document.workspace_id == ctx.workspace_id,
            Document.knowledge_base_id.in_(kb_ids),
            document_visible_clause(ctx),
        )
        .group_by(Document.knowledge_base_id, Document.status)
    ).all()
    for kb_id, doc_status, count, size, chunks in rows:
        s = stats[kb_id]
        s["documents"] += int(count)
        s["by_status"][doc_status] = int(count)
        s["storage_bytes"] += int(size)
        s["chunks"] += int(chunks)
    return stats


@router.get("/knowledge-bases")
def list_kbs(
    ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    kbs = db.scalars(
        select(KnowledgeBase)
        .where(KnowledgeBase.workspace_id == ctx.workspace_id)
        .order_by(KnowledgeBase.name)
    ).all()
    stats = _kb_stats(db, ctx, [k.id for k in kbs])
    return [kb_out(kb, stats[kb.id]) for kb in kbs]


@router.post("/knowledge-bases", status_code=status.HTTP_201_CREATED)
def create_kb(
    body: KBCreate, ctx: WorkspaceContext = Depends(require_role(Role.EDITOR)), db: Session = Depends(get_db)
) -> dict[str, Any]:
    if (db.scalar(select(func.count()).where(KnowledgeBase.workspace_id == ctx.workspace_id)) or 0) >= 100:
        raise HTTPException(status_code=409, detail="A workspace can have at most 100 knowledge bases.")
    index = _resolve_index(body, None, ctx)
    kb = KnowledgeBase(
        workspace_id=ctx.workspace_id,
        name=body.name,
        description=body.description,
        created_by=ctx.user.id,
        **index,
    )
    for key in ("top_k", "similarity_threshold", "hybrid_search", "rerank", "max_context_chars"):
        value = getattr(body, key)
        if value is not None:
            setattr(kb, key, value)
    if body.similarity_threshold is None and index["embedding_provider"] == "local":
        kb.similarity_threshold = 0.1  # lexical hashing produces lower cosine scores (see PROJECT_REVIEW.md)
    db.add(kb)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409, detail="A knowledge base with this name already exists."
        ) from exc
    audit.record(
        db,
        "knowledge_base.created",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="knowledge_base",
        target_id=kb.id,
        ip_address=ctx.ip,
    )
    db.commit()
    return kb_out(kb, _kb_stats(db, ctx, [kb.id])[kb.id])


@router.get("/knowledge-bases/{kb_id}")
def get_kb_detail(
    kb_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    kb = get_kb(db, ctx, kb_id)
    data = kb_out(kb, _kb_stats(db, ctx, [kb.id])[kb.id])
    data["collections"] = _collections(db, ctx, kb.id)
    return data


@router.patch("/knowledge-bases/{kb_id}")
def update_kb(
    kb_id: uuid.UUID,
    body: KBUpdate,
    ctx: WorkspaceContext = Depends(require_role(Role.EDITOR)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    kb = get_kb(db, ctx, kb_id)
    index_fields = (
        "embedding_provider",
        "embedding_model",
        "embedding_dimensions",
        "chunk_size",
        "chunk_overlap",
    )
    requested = {f: getattr(body, f) for f in index_fields if getattr(body, f) is not None}
    if requested:
        new_index = _resolve_index(body, kb, ctx)
        changed = any(getattr(kb, f) != new_index[f] for f in index_fields)
        has_docs = db.scalar(select(func.count()).where(Document.knowledge_base_id == kb.id)) or 0
        if changed and has_docs:
            raise HTTPException(
                status_code=409,
                detail="This knowledge base already has documents. Changing the embedding model or chunking "
                "requires an explicit re-index (POST .../reindex).",
            )
        for f, v in new_index.items():
            setattr(kb, f, v)
    if body.name is not None:
        kb.name = " ".join(body.name.split())
    if body.description is not None:
        kb.description = body.description
    for key in ("top_k", "similarity_threshold", "hybrid_search", "rerank", "max_context_chars"):
        value = getattr(body, key)
        if value is not None:
            setattr(kb, key, value)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409, detail="A knowledge base with this name already exists."
        ) from exc
    audit.record(
        db,
        "knowledge_base.updated",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="knowledge_base",
        target_id=kb.id,
        ip_address=ctx.ip,
    )
    db.commit()
    return kb_out(kb, _kb_stats(db, ctx, [kb.id])[kb.id])


@router.delete("/knowledge-bases/{kb_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_kb(
    kb_id: uuid.UUID, ctx: WorkspaceContext = Depends(require_role(Role.ADMIN)), db: Session = Depends(get_db)
) -> Response:
    from app.models import DocumentVersion

    kb = get_kb(db, ctx, kb_id)
    versions = list(
        db.scalars(
            select(DocumentVersion)
            .join(Document, Document.id == DocumentVersion.document_id)
            .where(Document.knowledge_base_id == kb.id, Document.workspace_id == ctx.workspace_id)
        ).all()
    )
    delete_database_blobs(db, versions)
    purge_external_files(db, versions)
    audit.record(
        db,
        "knowledge_base.deleted",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="knowledge_base",
        target_id=kb.id,
        details={"name": kb.name},
        ip_address=ctx.ip,
    )
    db.delete(kb)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/knowledge-bases/{kb_id}/reindex")
def reindex_kb(
    kb_id: uuid.UUID,
    body: IndexSettings,
    ctx: WorkspaceContext = Depends(require_role(Role.EDITOR)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Explicit, controlled re-index. Optionally switches embedding model / chunking at the same time."""
    kb = db.scalar(
        select(KnowledgeBase)
        .where(KnowledgeBase.id == kb_id, KnowledgeBase.workspace_id == ctx.workspace_id)
        .with_for_update()
    )
    if kb is None:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    new_index = _resolve_index(body, kb, ctx)
    try:
        build_embedder(
            db,
            ctx.workspace_id,
            new_index["embedding_provider"],
            new_index["embedding_model"],
            new_index["embedding_dimensions"],
        )
    except ProviderNotConfiguredError as exc:
        raise HTTPException(status_code=422, detail=exc.message) from exc
    previous = {f: getattr(kb, f) for f in new_index}
    for f, v in new_index.items():
        setattr(kb, f, v)
    kb.index_version += 1
    documents = db.scalars(
        select(Document).where(Document.knowledge_base_id == kb.id, Document.workspace_id == ctx.workspace_id)
    ).all()
    for document in documents:
        enqueue_ingest(db, document, f"Queued for re-indexing (index v{kb.index_version})")
    audit.record(
        db,
        "knowledge_base.reindex",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="knowledge_base",
        target_id=kb.id,
        details={"previous": previous, "new": new_index, "documents": len(documents)},
        ip_address=ctx.ip,
    )
    db.commit()
    return {
        "queued_documents": len(documents),
        "index_version": kb.index_version,
        "knowledge_base": kb_out(kb),
    }


# --------------------------------------------------------------------------- collections


def _collections(db: Session, ctx: WorkspaceContext, kb_id: uuid.UUID) -> list[dict[str, Any]]:
    from app.deps import collection_visible_clause

    rows = db.execute(
        select(Collection, func.count(Document.id))
        .outerjoin(Document, Document.collection_id == Collection.id)
        .where(
            Collection.knowledge_base_id == kb_id,
            Collection.workspace_id == ctx.workspace_id,
            collection_visible_clause(ctx),
        )
        .group_by(Collection.id)
        .order_by(Collection.name)
    ).all()
    return [collection_out(c, int(n)) for c, n in rows]


@router.get("/knowledge-bases/{kb_id}/collections")
def list_collections(
    kb_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    kb = get_kb(db, ctx, kb_id)
    return _collections(db, ctx, kb.id)


@router.post("/knowledge-bases/{kb_id}/collections", status_code=status.HTTP_201_CREATED)
def create_collection(
    kb_id: uuid.UUID,
    body: CollectionIn,
    ctx: WorkspaceContext = Depends(require_role(Role.EDITOR)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    kb = get_kb(db, ctx, kb_id)
    collection = Collection(
        workspace_id=ctx.workspace_id,
        knowledge_base_id=kb.id,
        name=" ".join(body.name.split()),
        description=body.description,
        visibility=body.visibility.value,
        created_by=ctx.user.id,
    )
    db.add(collection)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="A collection with this name already exists.") from exc
    audit.record(
        db,
        "collection.created",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="collection",
        target_id=collection.id,
        ip_address=ctx.ip,
    )
    db.commit()
    return collection_out(collection, 0)


@router.patch("/collections/{collection_id}")
def update_collection(
    collection_id: uuid.UUID,
    body: CollectionUpdate,
    ctx: WorkspaceContext = Depends(require_role(Role.EDITOR)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    collection = get_collection(db, ctx, collection_id)
    if not can_manage_collection(ctx, collection):
        raise HTTPException(status_code=403, detail="You cannot modify this collection.")
    if (
        body.visibility == Visibility.PRIVATE
        and collection.created_by != ctx.user.id
        and not ctx.at_least(Role.ADMIN)
    ):
        raise HTTPException(
            status_code=403, detail="Only the creator or an administrator can make it private."
        )
    if body.name is not None:
        collection.name = " ".join(body.name.split())
    if body.description is not None:
        collection.description = body.description
    if body.visibility is not None:
        collection.visibility = body.visibility.value
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="A collection with this name already exists.") from exc
    audit.record(
        db,
        "collection.updated",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="collection",
        target_id=collection.id,
        ip_address=ctx.ip,
        details={"visibility": collection.visibility},
    )
    db.commit()
    return collection_out(collection)


@router.delete("/collections/{collection_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_collection(
    collection_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_role(Role.EDITOR)),
    db: Session = Depends(get_db),
) -> Response:
    collection = get_collection(db, ctx, collection_id)
    if not (ctx.at_least(Role.ADMIN) or collection.created_by == ctx.user.id):
        raise HTTPException(status_code=403, detail="Only the creator or an administrator can delete it.")
    # Refuse to delete non-empty collections: orphaned documents would silently become visible to the
    # whole workspace, which would leak documents from a restricted collection.
    if db.scalar(select(func.count()).where(Document.collection_id == collection.id)):
        raise HTTPException(status_code=409, detail="Move or delete the collection's documents first.")
    audit.record(
        db,
        "collection.deleted",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="collection",
        target_id=collection.id,
        details={"name": collection.name},
        ip_address=ctx.ip,
    )
    db.delete(collection)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
