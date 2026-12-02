"""Shared Pydantic schemas and serialisers."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.models import Collection, Document, KnowledgeBase, User


class APIModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


def _clean(value: str) -> str:
    return " ".join(value.split())


class NameDescription(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)

    @field_validator("name")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = _clean(v)
        if not v:
            raise ValueError("Name must not be blank")
        return v


class UserOut(APIModel):
    id: uuid.UUID
    email: EmailStr
    full_name: str
    created_at: datetime
    last_workspace_id: uuid.UUID | None = None


class WorkspaceOut(APIModel):
    id: uuid.UUID
    name: str
    description: str
    role: str
    created_at: datetime


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - OAuth token type, not a secret
    expires_in: int
    user: UserOut


def user_out(user: User) -> UserOut:
    return UserOut.model_validate(user)


def kb_out(kb: KnowledgeBase, stats: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "id": str(kb.id),
        "name": kb.name,
        "description": kb.description,
        "embedding_provider": kb.embedding_provider,
        "embedding_model": kb.embedding_model,
        "embedding_dimensions": kb.embedding_dimensions,
        "chunk_size": kb.chunk_size,
        "chunk_overlap": kb.chunk_overlap,
        "index_version": kb.index_version,
        "top_k": kb.top_k,
        "similarity_threshold": kb.similarity_threshold,
        "hybrid_search": kb.hybrid_search,
        "rerank": kb.rerank,
        "max_context_chars": kb.max_context_chars,
        "created_at": kb.created_at.isoformat(),
        "updated_at": kb.updated_at.isoformat(),
        "stats": stats or {},
    }


def collection_out(c: Collection, document_count: int | None = None) -> dict[str, Any]:
    return {
        "id": str(c.id),
        "knowledge_base_id": str(c.knowledge_base_id),
        "name": c.name,
        "description": c.description,
        "visibility": c.visibility,
        "created_by": str(c.created_by) if c.created_by else None,
        "created_at": c.created_at.isoformat(),
        "document_count": document_count,
    }


def document_out(
    d: Document, *, collection_name: str | None = None, kb_name: str | None = None
) -> dict[str, Any]:
    return {
        "id": str(d.id),
        "knowledge_base_id": str(d.knowledge_base_id),
        "knowledge_base_name": kb_name,
        "collection_id": str(d.collection_id) if d.collection_id else None,
        "collection_name": collection_name,
        "title": d.title,
        "original_filename": d.original_filename,
        "file_type": d.file_type,
        "mime_type": d.mime_type,
        "size_bytes": d.size_bytes,
        "checksum_sha256": d.checksum_sha256,
        "status": d.status,
        "status_detail": d.status_detail,
        "page_count": d.page_count,
        "chunk_count": d.chunk_count,
        "char_count": d.char_count,
        "embedding_model": d.embedding_model,
        "embedding_dimensions": d.embedding_dimensions,
        "index_version": d.index_version,
        "created_at": d.created_at.isoformat(),
        "updated_at": d.updated_at.isoformat(),
        "indexed_at": d.indexed_at.isoformat() if d.indexed_at else None,
    }
