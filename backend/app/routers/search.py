"""Full-text / semantic / hybrid search across selected knowledge bases."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import WorkspaceContext, document_visible_clause, workspace_context
from app.models import Document, KnowledgeBase
from app.ratelimit import enforce
from app.schemas import document_out
from app.services import usage
from app.services.retrieval import RetrievalParams, retrieve

router = APIRouter(prefix="/api/workspaces/{workspace_id}", tags=["search"])


class SearchIn(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
    knowledge_base_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)
    collection_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)
    file_types: list[Literal["pdf", "docx", "txt", "md", "csv", "xlsx"]] | None = None
    mode: Literal["hybrid", "keyword", "semantic"] = "hybrid"
    top_k: int = Field(default=10, ge=1, le=30)
    similarity_threshold: float | None = Field(default=None, ge=-1, le=1)


@router.post("/search")
def search(
    body: SearchIn,
    request: Request,
    ctx: WorkspaceContext = Depends(workspace_context),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    enforce(request, "search", limit=60, window_seconds=60, subject=str(ctx.user.id))
    query = select(KnowledgeBase).where(KnowledgeBase.workspace_id == ctx.workspace_id)
    if body.knowledge_base_ids:
        query = query.where(KnowledgeBase.id.in_(body.knowledge_base_ids))
    kbs = list(db.scalars(query).all())
    if body.knowledge_base_ids and len(kbs) != len(set(body.knowledge_base_ids)):
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    if not kbs:
        return {
            "passages": [],
            "documents": [],
            "diagnostics": {"warnings": ["No knowledge bases to search."]},
        }

    params = RetrievalParams.from_kbs(
        kbs,
        top_k=body.top_k,
        similarity_threshold=body.similarity_threshold,
        collection_ids=body.collection_ids,
        file_types=list(body.file_types) if body.file_types else None,
        rerank=True,
    )
    if body.mode == "keyword":
        params.use_vector = False  # no embedding call at all
        params.hybrid = True
    elif body.mode == "semantic":
        params.hybrid = False
    else:
        params.hybrid = True
    outcome = retrieve(db, ctx, body.query, kbs, params, source="search")

    pattern = "%" + body.query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    doc_filters = [
        Document.workspace_id == ctx.workspace_id,
        Document.knowledge_base_id.in_([k.id for k in kbs]),
        document_visible_clause(ctx),
        or_(
            Document.title.ilike(pattern, escape="\\"), Document.original_filename.ilike(pattern, escape="\\")
        ),
    ]
    if body.collection_ids:
        doc_filters.append(Document.collection_id.in_(body.collection_ids))
    if body.file_types:
        doc_filters.append(Document.file_type.in_(body.file_types))
    title_matches = db.scalars(select(Document).where(*doc_filters).limit(10)).all()
    kb_names = {k.id: k.name for k in kbs}
    usage.record_usage(db, ctx.workspace_id, usage.SEARCH_REQUEST, 1, user_id=ctx.user.id)
    db.commit()
    return {
        "passages": [c.public() for c in outcome.chunks],
        "documents": [document_out(d, kb_name=kb_names.get(d.knowledge_base_id)) for d in title_matches],
        "diagnostics": outcome.diagnostics,
        "retrieval_record_id": str(outcome.record_id) if outcome.record_id else None,
    }
