"""Request dependencies: authentication, workspace membership, RBAC and collection visibility.

Every tenant-scoped route lives under ``/api/workspaces/{workspace_id}/...`` and depends on
``workspace_context``. Membership is verified on every request, and all lookups of child objects go
through helpers that filter by ``workspace_id`` - an object id from another workspace yields 404,
never the object (IDOR protection).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeVar

import jwt
from fastapi import Depends, HTTPException, Path, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import ColumnElement, and_, or_, select, true
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import (
    ROLE_RANK,
    Collection,
    Document,
    KnowledgeBase,
    Membership,
    Role,
    User,
    Visibility,
    Workspace,
)
from app.ratelimit import client_ip
from app.security import decode_token

_bearer = HTTPBearer(auto_error=False)

T = TypeVar("T")


def _unauthorized(detail: str = "Not authenticated") -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED, detail=detail, headers={"WWW-Authenticate": "Bearer"}
    )


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise _unauthorized()
    try:
        payload = decode_token(credentials.credentials, "access")
        user_id = uuid.UUID(str(payload["sub"]))
    except (jwt.PyJWTError, KeyError, ValueError) as exc:
        raise _unauthorized("Invalid or expired token") from exc
    user = db.get(User, user_id)
    if user is None or not user.is_active or payload.get("tv") != user.token_version:
        raise _unauthorized("Invalid or expired token")
    return user


@dataclass
class WorkspaceContext:
    workspace: Workspace
    membership: Membership
    user: User
    ip: str

    @property
    def role(self) -> Role:
        return Role(self.membership.role)

    @property
    def rank(self) -> int:
        return ROLE_RANK[self.role]

    @property
    def workspace_id(self) -> uuid.UUID:
        return self.workspace.id

    def at_least(self, role: Role) -> bool:
        return self.rank >= ROLE_RANK[role]


def workspace_context(
    request: Request,
    workspace_id: uuid.UUID = Path(...),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WorkspaceContext:
    row = db.execute(
        select(Membership, Workspace)
        .join(Workspace, Workspace.id == Membership.workspace_id)
        .where(Membership.workspace_id == workspace_id, Membership.user_id == user.id)
    ).first()
    if row is None:
        # Identical response whether the workspace exists or not.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found")
    membership, workspace = row
    return WorkspaceContext(workspace=workspace, membership=membership, user=user, ip=client_ip(request))


def require_role(minimum: Role) -> Callable[..., WorkspaceContext]:
    def dependency(ctx: WorkspaceContext = Depends(workspace_context)) -> WorkspaceContext:
        if not ctx.at_least(minimum):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"This action requires the {minimum.value} role or higher.",
            )
        return ctx

    return dependency


# --------------------------------------------------------------------------- visibility


def collection_visible_clause(ctx: WorkspaceContext) -> ColumnElement[bool]:
    """SQL condition on ``Collection`` rows the member may see."""
    if ctx.at_least(Role.ADMIN):
        return true()
    conditions: list[ColumnElement[bool]] = [
        Collection.visibility == Visibility.WORKSPACE.value,
        and_(Collection.visibility == Visibility.PRIVATE.value, Collection.created_by == ctx.user.id),
    ]
    if ctx.at_least(Role.EDITOR):
        conditions.append(Collection.visibility == Visibility.EDITORS.value)
    return or_(*conditions)


def document_visible_clause(ctx: WorkspaceContext, collection_column: Any = None) -> ColumnElement[bool]:
    """SQL condition on documents (or chunks joined to documents) the member may see."""
    column = collection_column if collection_column is not None else Document.collection_id
    if ctx.at_least(Role.ADMIN):
        return true()
    visible = select(Collection.id).where(
        Collection.workspace_id == ctx.workspace_id, collection_visible_clause(ctx)
    )
    return or_(column.is_(None), column.in_(visible))


def visible_collection_ids(db: Session, ctx: WorkspaceContext) -> set[uuid.UUID] | None:
    """None means 'all collections' (admins/owners)."""
    if ctx.at_least(Role.ADMIN):
        return None
    rows = db.scalars(
        select(Collection.id).where(
            Collection.workspace_id == ctx.workspace_id, collection_visible_clause(ctx)
        )
    ).all()
    return set(rows)


# --------------------------------------------------------------------------- scoped lookups


def not_found(kind: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{kind} not found")


def get_kb(db: Session, ctx: WorkspaceContext, kb_id: uuid.UUID) -> KnowledgeBase:
    kb = db.scalar(
        select(KnowledgeBase).where(KnowledgeBase.id == kb_id, KnowledgeBase.workspace_id == ctx.workspace_id)
    )
    if kb is None:
        raise not_found("Knowledge base")
    return kb


def get_collection(db: Session, ctx: WorkspaceContext, collection_id: uuid.UUID) -> Collection:
    collection = db.scalar(
        select(Collection).where(
            Collection.id == collection_id,
            Collection.workspace_id == ctx.workspace_id,
            collection_visible_clause(ctx),
        )
    )
    if collection is None:
        raise not_found("Collection")
    return collection


def get_document(
    db: Session, ctx: WorkspaceContext, document_id: uuid.UUID, *, for_update: bool = False
) -> Document:
    query = select(Document).where(
        Document.id == document_id,
        Document.workspace_id == ctx.workspace_id,
        document_visible_clause(ctx),
    )
    if for_update:
        query = query.with_for_update()
    document = db.scalar(query)
    if document is None:
        raise not_found("Document")
    return document


def can_manage_collection(ctx: WorkspaceContext, collection: Collection) -> bool:
    return (
        ctx.at_least(Role.ADMIN)
        or (ctx.at_least(Role.EDITOR) and collection.created_by == ctx.user.id)
        or (ctx.at_least(Role.EDITOR) and collection.visibility != Visibility.PRIVATE.value)
    )


__all__ = [
    "WorkspaceContext",
    "can_manage_collection",
    "collection_visible_clause",
    "document_visible_clause",
    "get_collection",
    "get_current_user",
    "get_document",
    "get_kb",
    "not_found",
    "require_role",
    "visible_collection_ids",
    "workspace_context",
]
