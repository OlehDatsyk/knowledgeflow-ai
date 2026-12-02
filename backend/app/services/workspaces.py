"""Workspace lifecycle helpers shared by the auth and workspace routers."""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import DocumentVersion, Membership, Role, User, Workspace
from app.services import jobs
from app.services.ai_providers import validate_embedding_config
from app.services.storage import StorageError, get_storage

log = logging.getLogger(__name__)


def create_workspace(db: Session, user: User, name: str, description: str = "") -> Workspace:
    s = get_settings()
    provider, model = s.embedding_provider, s.embedding_model
    try:
        dims = validate_embedding_config(provider, model, s.embedding_dimensions)
    except ValueError:
        log.warning(
            "Invalid EMBEDDING_PROVIDER/EMBEDDING_MODEL in environment; falling back to local hashing"
        )
        provider, model, dims = "local", "local-hash-384", 384
    workspace = Workspace(
        name=name,
        description=description,
        created_by=user.id,
        default_embedding_provider=provider,
        default_embedding_model=model,
        default_embedding_dimensions=dims,
        generation_provider=s.ai_provider if s.platform_ai_keys_enabled else None,
        generation_model=s.ai_model if s.platform_ai_keys_enabled else None,
    )
    db.add(workspace)
    db.flush()
    db.add(Membership(workspace_id=workspace.id, user_id=user.id, role=Role.OWNER.value))
    user.last_workspace_id = workspace.id
    return workspace


def purge_external_files(db: Session, versions: list[DocumentVersion]) -> None:
    """Delete stored bytes for non-database backends (database blobs are removed by FK cascade).

    Failures are queued as workspace-independent ``delete_blob`` jobs so they are retried even after
    the workspace row (and its own jobs) are gone.
    """
    for version in versions:
        if version.storage_backend == "database":
            continue
        try:
            get_storage(version.storage_backend).delete(db, version.storage_key)
        except StorageError:
            jobs.enqueue(
                db,
                "delete_blob",
                {"storage_backend": version.storage_backend, "storage_key": version.storage_key},
                dedupe_key=f"blob:{version.storage_key}",
            )


def versions_for(db: Session, workspace_id: uuid.UUID, **filters: uuid.UUID) -> list[DocumentVersion]:
    query = select(DocumentVersion).where(DocumentVersion.workspace_id == workspace_id)
    if "document_id" in filters:
        query = query.where(DocumentVersion.document_id == filters["document_id"])
    return list(db.scalars(query).all())


def delete_database_blobs(db: Session, versions: list[DocumentVersion]) -> None:
    for version in versions:
        if version.storage_backend == "database":
            get_storage("database").delete(db, version.storage_key)
