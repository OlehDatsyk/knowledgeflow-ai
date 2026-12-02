"""Conversations, grounded answers with citations, feedback and retrieval diagnostics."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import WorkspaceContext, workspace_context
from app.models import Conversation, KnowledgeBase, Message, RetrievalRecord, Role
from app.ratelimit import enforce
from app.services import usage
from app.services.rag import answer_question, new_conversation_title

router = APIRouter(prefix="/api/workspaces/{workspace_id}", tags=["chat"])


class ConversationIn(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    knowledge_base_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)


class ConversationUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    knowledge_base_ids: list[uuid.UUID] | None = Field(default=None, max_length=20)


class AskIn(BaseModel):
    content: str = Field(min_length=1, max_length=4000)
    knowledge_base_ids: list[uuid.UUID] | None = Field(default=None, max_length=20)
    top_k: int | None = Field(default=None, ge=1, le=30)
    similarity_threshold: float | None = Field(default=None, ge=-1, le=1)
    collection_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)


class FeedbackIn(BaseModel):
    value: int = Field(ge=-1, le=1)
    comment: str = Field(default="", max_length=2000)


def _conversation(db: Session, ctx: WorkspaceContext, conversation_id: uuid.UUID) -> Conversation:
    conv = db.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.workspace_id == ctx.workspace_id,
            Conversation.user_id == ctx.user.id,  # conversations are private to their author
        )
    )
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return conv


def _validated_kbs(db: Session, ctx: WorkspaceContext, ids: list[uuid.UUID]) -> list[KnowledgeBase]:
    if not ids:
        return []
    kbs = list(
        db.scalars(
            select(KnowledgeBase).where(
                KnowledgeBase.id.in_(ids), KnowledgeBase.workspace_id == ctx.workspace_id
            )
        ).all()
    )
    if len(kbs) != len(set(ids)):
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    return kbs


def _conv_out(c: Conversation, message_count: int | None = None) -> dict[str, Any]:
    return {
        "id": str(c.id),
        "title": c.title,
        "knowledge_base_ids": c.knowledge_base_ids,
        "created_at": c.created_at.isoformat(),
        "updated_at": c.updated_at.isoformat(),
        "message_count": message_count,
    }


def _msg_out(m: Message) -> dict[str, Any]:
    return {
        "id": str(m.id),
        "role": m.role,
        "content": m.content,
        "answer_mode": m.answer_mode,
        "citations": m.citations,
        "retrieval_record_id": str(m.retrieval_record_id) if m.retrieval_record_id else None,
        "provider": m.provider,
        "model": m.model,
        "prompt_tokens": m.prompt_tokens,
        "completion_tokens": m.completion_tokens,
        "feedback": m.feedback,
        "feedback_comment": m.feedback_comment,
        "created_at": m.created_at.isoformat(),
    }


@router.get("/conversations")
def list_conversations(
    limit: int = Query(50, ge=1, le=200),
    ctx: WorkspaceContext = Depends(workspace_context),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    rows = db.execute(
        select(Conversation, func.count(Message.id))
        .outerjoin(Message, Message.conversation_id == Conversation.id)
        .where(Conversation.workspace_id == ctx.workspace_id, Conversation.user_id == ctx.user.id)
        .group_by(Conversation.id)
        .order_by(Conversation.updated_at.desc())
        .limit(limit)
    ).all()
    return [_conv_out(c, int(n)) for c, n in rows]


@router.post("/conversations", status_code=status.HTTP_201_CREATED)
def create_conversation(
    body: ConversationIn, ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    kbs = _validated_kbs(db, ctx, body.knowledge_base_ids)
    conv = Conversation(
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        title=(body.title or "New conversation").strip()[:200] or "New conversation",
        knowledge_base_ids=[str(k.id) for k in kbs],
    )
    db.add(conv)
    db.commit()
    return _conv_out(conv, 0)


@router.get("/conversations/{conversation_id}")
def get_conversation(
    conversation_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(workspace_context),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    conv = _conversation(db, ctx, conversation_id)
    messages = db.scalars(
        select(Message)
        .where(Message.conversation_id == conv.id)
        .order_by(Message.created_at, Message.role.desc())
    ).all()
    data = _conv_out(conv, len(messages))
    data["messages"] = [_msg_out(m) for m in messages]
    return data


@router.patch("/conversations/{conversation_id}")
def update_conversation(
    conversation_id: uuid.UUID,
    body: ConversationUpdate,
    ctx: WorkspaceContext = Depends(workspace_context),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    conv = _conversation(db, ctx, conversation_id)
    if body.title is not None:
        conv.title = " ".join(body.title.split())[:200] or conv.title
    if body.knowledge_base_ids is not None:
        conv.knowledge_base_ids = [str(k.id) for k in _validated_kbs(db, ctx, body.knowledge_base_ids)]
    db.commit()
    return _conv_out(conv)


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_conversation(
    conversation_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(workspace_context),
    db: Session = Depends(get_db),
) -> Response:
    conv = _conversation(db, ctx, conversation_id)
    db.delete(conv)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/conversations/{conversation_id}/messages")
def ask(
    conversation_id: uuid.UUID,
    body: AskIn,
    request: Request,
    ctx: WorkspaceContext = Depends(workspace_context),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    enforce(request, "chat", limit=20, window_seconds=60, subject=str(ctx.user.id))
    conv = _conversation(db, ctx, conversation_id)
    question = body.content.strip()
    if not question:
        raise HTTPException(status_code=422, detail="Question must not be empty.")
    if body.knowledge_base_ids is not None:
        conv.knowledge_base_ids = [str(k.id) for k in _validated_kbs(db, ctx, body.knowledge_base_ids)]
    kbs = _validated_kbs(db, ctx, [uuid.UUID(k) for k in conv.knowledge_base_ids])
    if not kbs:
        raise HTTPException(
            status_code=422, detail="Select at least one knowledge base for this conversation."
        )
    try:
        usage.check_chat_quota(db, ctx.workspace_id)
    except usage.QuotaExceededError as exc:
        raise HTTPException(status_code=403, detail=exc.message) from exc

    answer = answer_question(
        db,
        ctx,
        conv,
        question,
        kbs,
        {
            "top_k": body.top_k,
            "similarity_threshold": body.similarity_threshold,
            "collection_ids": body.collection_ids,
        },
    )
    now = datetime.now(UTC)
    user_msg = Message(
        conversation_id=conv.id, workspace_id=ctx.workspace_id, role="user", content=question, created_at=now
    )
    assistant_msg = Message(
        conversation_id=conv.id,
        workspace_id=ctx.workspace_id,
        role="assistant",
        content=answer.content,
        answer_mode=answer.mode,
        citations=answer.citations,
        retrieval_record_id=answer.retrieval.record_id,
        provider=answer.provider,
        model=answer.model,
        prompt_tokens=answer.input_tokens,
        completion_tokens=answer.output_tokens,
        created_at=datetime.now(UTC),
    )
    db.add_all([user_msg, assistant_msg])
    if conv.title == "New conversation":
        conv.title = new_conversation_title(question)
    conv.updated_at = now
    usage.record_usage(
        db, ctx.workspace_id, usage.CHAT_REQUEST, 1, user_id=ctx.user.id, details={"mode": answer.mode}
    )
    db.commit()
    return {
        "conversation": _conv_out(conv),
        "user_message": _msg_out(user_msg),
        "assistant_message": _msg_out(assistant_msg),
        "warnings": answer.warnings,
        "diagnostics": answer.retrieval.diagnostics,
    }


@router.post("/messages/{message_id}/feedback")
def feedback(
    message_id: uuid.UUID,
    body: FeedbackIn,
    ctx: WorkspaceContext = Depends(workspace_context),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    message = db.scalar(
        select(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            Message.id == message_id,
            Message.workspace_id == ctx.workspace_id,
            Conversation.user_id == ctx.user.id,
            Message.role == "assistant",
        )
    )
    if message is None:
        raise HTTPException(status_code=404, detail="Message not found")
    message.feedback = body.value or None
    message.feedback_comment = body.comment
    db.commit()
    return _msg_out(message)


@router.get("/retrieval-records/{record_id}")
def retrieval_record(
    record_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    record = db.scalar(
        select(RetrievalRecord).where(
            RetrievalRecord.id == record_id, RetrievalRecord.workspace_id == ctx.workspace_id
        )
    )
    if record is None or (record.user_id != ctx.user.id and not ctx.at_least(Role.ADMIN)):
        raise HTTPException(status_code=404, detail="Retrieval record not found")
    return {
        "id": str(record.id),
        "query": record.query,
        "source": record.source,
        "knowledge_base_ids": record.knowledge_base_ids,
        "params": record.params,
        "results": record.results,
        "diagnostics": record.diagnostics,
        "result_count": record.result_count,
        "latency_ms": record.latency_ms,
        "created_at": record.created_at.isoformat(),
    }
