"""Dashboard statistics and knowledge-base analytics. Every number comes from database records."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import case, func, select, text
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import WorkspaceContext, document_visible_clause, workspace_context
from app.models import (
    AuditEvent,
    Collection,
    Conversation,
    Document,
    DocumentStatus,
    KnowledgeBase,
    Message,
    RetrievalRecord,
    UsageRecord,
    User,
)
from app.services import usage

router = APIRouter(prefix="/api/workspaces/{workspace_id}", tags=["analytics"])


def _status_counts(db: Session, ctx: WorkspaceContext) -> dict[str, int]:
    rows = db.execute(
        select(Document.status, func.count())
        .where(Document.workspace_id == ctx.workspace_id, document_visible_clause(ctx))
        .group_by(Document.status)
    ).all()
    return {s: int(n) for s, n in rows}


def _kb_query_counts(db: Session, ctx: WorkspaceContext, since: datetime | None = None) -> dict[str, int]:
    since_clause = " AND r.created_at >= :since" if since else ""  # constant fragment; values are bound
    sql = (
        "SELECT kb.value AS kb_id, count(*) AS n FROM retrieval_records r "
        "CROSS JOIN LATERAL jsonb_array_elements_text(r.knowledge_base_ids) AS kb(value) "
        f"WHERE r.workspace_id = :ws{since_clause} GROUP BY kb.value"
    )
    params: dict[str, Any] = {"ws": ctx.workspace_id}
    if since:
        params["since"] = since
    return {row.kb_id: int(row.n) for row in db.execute(text(sql), params)}


@router.get("/dashboard")
def dashboard(
    ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    statuses = _status_counts(db, ctx)
    kbs = db.scalars(select(KnowledgeBase).where(KnowledgeBase.workspace_id == ctx.workspace_id)).all()
    kb_rows = db.execute(
        select(
            Document.knowledge_base_id,
            func.count(),
            func.coalesce(func.sum(Document.size_bytes), 0),
            func.coalesce(func.sum(Document.chunk_count), 0),
        )
        .where(Document.workspace_id == ctx.workspace_id, document_visible_clause(ctx))
        .group_by(Document.knowledge_base_id)
    ).all()
    per_kb = {kb_id: (int(n), int(size), int(chunks)) for kb_id, n, size, chunks in kb_rows}
    queries = _kb_query_counts(db, ctx)
    questions = (
        db.scalar(
            select(func.count()).where(Message.workspace_id == ctx.workspace_id, Message.role == "user")
        )
        or 0
    )
    my_questions = (
        db.scalar(
            select(func.count())
            .select_from(Message)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(
                Message.workspace_id == ctx.workspace_id,
                Message.role == "user",
                Conversation.user_id == ctx.user.id,
            )
        )
        or 0
    )
    activity = db.execute(
        select(AuditEvent, User.email)
        .outerjoin(User, User.id == AuditEvent.user_id)
        .where(AuditEvent.workspace_id == ctx.workspace_id)
        .order_by(AuditEvent.created_at.desc())
        .limit(12)
    ).all()
    metrics = {m.key: m for m in usage.usage_metrics(db, ctx.workspace_id)}
    storage_metric = metrics["storage"]
    return {
        "totals": {
            "documents": sum(statuses.values()),
            "knowledge_bases": len(kbs),
            "processing": statuses.get(DocumentStatus.QUEUED.value, 0)
            + statuses.get(DocumentStatus.PROCESSING.value, 0),
            "indexed": statuses.get(DocumentStatus.INDEXED.value, 0),
            "failed": statuses.get(DocumentStatus.FAILED.value, 0),
            "questions_asked": int(questions),
            "my_questions": int(my_questions),
        },
        "storage": {"used_bytes": storage_metric.used, "limit_bytes": storage_metric.limit},
        "knowledge_bases": [
            {
                "id": str(kb.id),
                "name": kb.name,
                "documents": per_kb.get(kb.id, (0, 0, 0))[0],
                "storage_bytes": per_kb.get(kb.id, (0, 0, 0))[1],
                "chunks": per_kb.get(kb.id, (0, 0, 0))[2],
                "queries": queries.get(str(kb.id), 0),
                "embedding_model": kb.embedding_model,
            }
            for kb in kbs
        ],
        "recent_activity": [
            {
                "action": e.action,
                "actor_email": email,
                "target_type": e.target_type,
                "details": {
                    k: v for k, v in (e.details or {}).items() if k in ("title", "filename", "name", "role")
                },
                "created_at": e.created_at.isoformat(),
            }
            for e, email in activity
        ],
    }


@router.get("/analytics")
def analytics(
    days: int = Query(30, ge=1, le=365),
    ctx: WorkspaceContext = Depends(workspace_context),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    since = datetime.now(UTC) - timedelta(days=days)
    visible = document_visible_clause(ctx)
    by_type = db.execute(
        select(Document.file_type, func.count(), func.coalesce(func.sum(Document.size_bytes), 0))
        .where(Document.workspace_id == ctx.workspace_id, visible)
        .group_by(Document.file_type)
    ).all()
    kb_storage = db.execute(
        select(KnowledgeBase.name, func.count(Document.id), func.coalesce(func.sum(Document.size_bytes), 0))
        .outerjoin(Document, (Document.knowledge_base_id == KnowledgeBase.id) & visible)
        .where(KnowledgeBase.workspace_id == ctx.workspace_id)
        .group_by(KnowledgeBase.name)
    ).all()
    collection_hits = db.execute(
        text(
            "SELECT coalesce(c.name, '(no collection)') AS name, k.name AS kb_name, count(*) AS n "
            "FROM retrieval_records r CROSS JOIN LATERAL jsonb_array_elements(r.results) AS res(value) "
            "JOIN documents d ON d.id = (res.value->>'document_id')::uuid "
            "AND d.workspace_id = r.workspace_id "
            "JOIN knowledge_bases k ON k.id = d.knowledge_base_id "
            "LEFT JOIN collections c ON c.id = d.collection_id "
            "WHERE r.workspace_id = :ws AND r.created_at >= :since "
            "GROUP BY c.name, k.name ORDER BY n DESC LIMIT 10"
        ),
        {"ws": ctx.workspace_id, "since": since},
    ).all()
    # Hide restricted collection names from members who cannot see them.
    visible_names = set(
        db.scalars(
            select(Collection.name).where(
                Collection.workspace_id == ctx.workspace_id,
                Collection.id.in_(select(Document.collection_id).where(visible)),
            )
        ).all()
    )
    day = func.date_trunc("day", RetrievalRecord.created_at)
    retrieval_daily = db.execute(
        select(
            day.label("day"),
            func.count(),
            func.sum(case((RetrievalRecord.source == "chat", 1), else_=0)),
            func.avg(RetrievalRecord.latency_ms),
            func.sum(case((RetrievalRecord.result_count == 0, 1), else_=0)),
        )
        .where(RetrievalRecord.workspace_id == ctx.workspace_id, RetrievalRecord.created_at >= since)
        .group_by(day)
        .order_by(day)
    ).all()
    retrieval_totals = db.execute(
        select(
            func.count(),
            func.avg(RetrievalRecord.latency_ms),
            func.avg(RetrievalRecord.result_count),
            func.sum(case((RetrievalRecord.result_count == 0, 1), else_=0)),
        ).where(RetrievalRecord.workspace_id == ctx.workspace_id, RetrievalRecord.created_at >= since)
    ).one()
    uday = func.date_trunc("day", UsageRecord.created_at)
    usage_daily = db.execute(
        select(uday.label("day"), UsageRecord.kind, func.sum(UsageRecord.quantity))
        .where(
            UsageRecord.workspace_id == ctx.workspace_id,
            UsageRecord.created_at >= since,
            UsageRecord.kind.in_(
                [
                    usage.GENERATION_INPUT_TOKENS,
                    usage.GENERATION_OUTPUT_TOKENS,
                    usage.EMBEDDING_TOKENS,
                    usage.CHAT_REQUEST,
                ]
            ),
        )
        .group_by(uday, UsageRecord.kind)
        .order_by(uday)
    ).all()
    by_model = db.execute(
        select(UsageRecord.provider, UsageRecord.model, UsageRecord.kind, func.sum(UsageRecord.quantity))
        .where(
            UsageRecord.workspace_id == ctx.workspace_id,
            UsageRecord.created_at >= since,
            UsageRecord.provider.is_not(None),
        )
        .group_by(UsageRecord.provider, UsageRecord.model, UsageRecord.kind)
    ).all()
    modes = db.execute(
        select(Message.answer_mode, func.count())
        .where(
            Message.workspace_id == ctx.workspace_id, Message.role == "assistant", Message.created_at >= since
        )
        .group_by(Message.answer_mode)
    ).all()
    feedback = db.execute(
        select(Message.feedback, func.count())
        .where(
            Message.workspace_id == ctx.workspace_id,
            Message.feedback.is_not(None),
            Message.created_at >= since,
        )
        .group_by(Message.feedback)
    ).all()
    recent = db.execute(
        select(Conversation, func.count(Message.id))
        .outerjoin(Message, Message.conversation_id == Conversation.id)
        .where(Conversation.workspace_id == ctx.workspace_id, Conversation.user_id == ctx.user.id)
        .group_by(Conversation.id)
        .order_by(Conversation.updated_at.desc())
        .limit(8)
    ).all()
    daily_usage: dict[str, dict[str, int]] = {}
    for d, kind, qty in usage_daily:
        daily_usage.setdefault(d.date().isoformat(), {})[kind] = int(qty)
    statuses = _status_counts(db, ctx)
    kb_queries = _kb_query_counts(db, ctx, since)
    kb_names = dict(
        db.execute(
            select(KnowledgeBase.id, KnowledgeBase.name).where(KnowledgeBase.workspace_id == ctx.workspace_id)
        )
        .tuples()
        .all()
    )
    return {
        "period_days": days,
        "documents_by_type": [{"file_type": t, "documents": int(n), "bytes": int(b)} for t, n, b in by_type],
        "documents_by_status": statuses,
        "storage_by_knowledge_base": [
            {"name": n, "documents": int(c), "bytes": int(b)} for n, c, b in kb_storage
        ],
        "queries_by_knowledge_base": sorted(
            [
                {"name": kb_names.get(_uuid(k), "(deleted)"), "queries": v}
                for k, v in kb_queries.items()
                if _uuid(k) in kb_names
            ],
            key=lambda x: -int(x["queries"]),
        ),
        "top_collections": [
            {
                "name": n if (n == "(no collection)" or n in visible_names) else "(restricted)",
                "knowledge_base": kb,
                "retrieved_passages": int(c),
            }
            for n, kb, c in collection_hits
        ],
        "retrieval": {
            "total": int(retrieval_totals[0] or 0),
            "avg_latency_ms": round(float(retrieval_totals[1] or 0), 1),
            "avg_results": round(float(retrieval_totals[2] or 0), 2),
            "zero_result": int(retrieval_totals[3] or 0),
            "daily": [
                {
                    "day": d.date().isoformat(),
                    "total": int(n),
                    "chat": int(chat or 0),
                    "avg_latency_ms": round(float(lat or 0), 1),
                    "zero_result": int(zero or 0),
                }
                for d, n, chat, lat, zero in retrieval_daily
            ],
        },
        "ai_usage": {
            "daily": [{"day": d, **v} for d, v in sorted(daily_usage.items())],
            "by_model": [
                {"provider": p, "model": m, "kind": k, "quantity": int(q)} for p, m, k, q in by_model
            ],
            "answer_modes": {m or "unknown": int(n) for m, n in modes},
            "feedback": {
                "helpful": sum(int(n) for f, n in feedback if f == 1),
                "not_helpful": sum(int(n) for f, n in feedback if f == -1),
            },
        },
        "recent_conversations": [
            {"id": str(c.id), "title": c.title, "messages": int(n), "updated_at": c.updated_at.isoformat()}
            for c, n in recent
        ],
    }


def _uuid(value: str) -> Any:
    import uuid

    try:
        return uuid.UUID(value)
    except ValueError:
        return None
