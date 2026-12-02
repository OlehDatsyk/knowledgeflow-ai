"""Document ingestion pipeline: storage -> validation -> extraction -> chunking -> embeddings -> index.

The expensive phases (parsing, embedding API calls) run outside database transactions. The final
swap - delete the previous pages/chunks/vectors, insert the new ones and mark the document indexed -
is a single transaction, so a document is never half-indexed and never marked indexed on failure.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import delete, insert, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.db import session_scope
from app.models import (
    ChunkEmbedding,
    Document,
    DocumentChunk,
    DocumentPage,
    DocumentStatus,
    DocumentVersion,
    KnowledgeBase,
)
from app.services import jobs, usage
from app.services.ai_providers import ProviderError, ProviderNotConfiguredError, build_embedder, embed_all
from app.services.chunking import chunk_sections
from app.services.extraction import ExtractionError, detect_file_type, extract
from app.services.storage import StorageError, get_storage

log = logging.getLogger(__name__)

INGEST = "ingest_document"
DELETE_BLOB = "delete_blob"


@dataclass
class IndexConfig:
    provider: str
    model: str
    dimensions: int
    chunk_size: int
    chunk_overlap: int
    index_version: int


def enqueue_ingest(db: Session, document: Document, detail: str = "Queued for processing") -> None:
    document.status = DocumentStatus.QUEUED.value
    document.status_detail = detail
    jobs.enqueue(
        db,
        INGEST,
        {"document_id": str(document.id)},
        workspace_id=document.workspace_id,
        dedupe_key=f"ingest:{document.id}",
    )


def _set_status(document_id: uuid.UUID, status: DocumentStatus, detail: str) -> None:
    with session_scope() as db:
        doc = db.get(Document, document_id)
        if doc is not None:
            doc.status = status.value
            doc.status_detail = detail[:2000]


def ingest_document(job: jobs.ClaimedJob) -> None:
    document_id = uuid.UUID(job.payload["document_id"])

    # Phase 1 - load configuration and bytes.
    try:
        with session_scope() as db:
            doc = db.get(Document, document_id)
            if doc is None:
                return  # deleted meanwhile
            kb = db.get(KnowledgeBase, doc.knowledge_base_id)
            version = db.get(DocumentVersion, doc.current_version_id) if doc.current_version_id else None
            if kb is None or version is None:
                return
            cfg = IndexConfig(
                kb.embedding_provider,
                kb.embedding_model,
                kb.embedding_dimensions,
                kb.chunk_size,
                kb.chunk_overlap,
                kb.index_version,
            )
            workspace_id, kb_id, version_id = doc.workspace_id, kb.id, version.id
            filename = version.original_filename
            doc.status = DocumentStatus.PROCESSING.value
            doc.status_detail = "Extracting text"
            data = get_storage(version.storage_backend).get(db, version.storage_key)
    except (StorageError, OperationalError) as exc:
        raise jobs.RetryableJobError(f"Could not read the stored file: {exc}") from exc

    # Phase 2 - validate again (defence in depth), extract, normalise and chunk.
    file_type = detect_file_type(filename, data)
    extracted = extract(file_type, data)
    chunks = chunk_sections(extracted.sections, cfg.chunk_size, cfg.chunk_overlap)
    if not chunks:
        raise ExtractionError("No text chunks could be created from the document.")
    _set_status(document_id, DocumentStatus.PROCESSING, f"Generating embeddings for {len(chunks)} chunks")

    # Phase 3 - embeddings (network calls, outside any transaction).
    with session_scope() as db:
        embedder = build_embedder(db, workspace_id, cfg.provider, cfg.model, cfg.dimensions)
        if cfg.provider != "local":
            usage.check_embedding_quota(db, workspace_id, sum(c.token_estimate for c in chunks))
    try:
        batch = embed_all(embedder, [c.text for c in chunks])
    except ProviderNotConfiguredError:
        raise
    except ProviderError as exc:
        if exc.transient:
            raise jobs.RetryableJobError(exc.message) from exc
        raise

    # Phase 4 - atomic swap.
    with session_scope() as db:
        doc = db.scalar(select(Document).where(Document.id == document_id).with_for_update())
        if doc is None:
            return
        kb = db.get(KnowledgeBase, kb_id)
        if kb is None:
            return
        stale_config = (
            kb.index_version != cfg.index_version
            or kb.embedding_model != cfg.model
            or kb.embedding_dimensions != cfg.dimensions
            or doc.current_version_id != version_id
        )
        if stale_config:
            # Configuration or file changed while we worked: index again with the new settings.
            enqueue_ingest(db, doc, "Configuration changed during processing - queued again")
            return

        db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document_id))
        db.execute(delete(DocumentPage).where(DocumentPage.document_id == document_id))
        now = datetime.now(UTC)
        db.execute(
            insert(DocumentPage),
            [
                {
                    "id": uuid.uuid4(),
                    "document_id": document_id,
                    "workspace_id": workspace_id,
                    "page_number": s.page_number,
                    "section": s.title[:300],
                    "text": s.text,
                }
                for s in extracted.sections
            ],
        )
        chunk_rows = []
        embedding_rows = []
        for chunk, vector in zip(chunks, batch.vectors, strict=True):
            chunk_id = uuid.uuid4()
            chunk_rows.append(
                {
                    "id": chunk_id,
                    "workspace_id": workspace_id,
                    "knowledge_base_id": kb_id,
                    "document_id": document_id,
                    "version_id": version_id,
                    "chunk_index": chunk.chunk_index,
                    "page_number": chunk.page_number,
                    "section": chunk.section[:300],
                    "text": chunk.text,
                    "char_start": chunk.char_start,
                    "char_end": chunk.char_end,
                    "content_hash": chunk.content_hash,
                    "token_estimate": chunk.token_estimate,
                    "embedding_model": cfg.model,
                    "index_version": cfg.index_version,
                    "created_at": now,
                }
            )
            embedding_rows.append(
                {
                    "id": uuid.uuid4(),
                    "chunk_id": chunk_id,
                    "workspace_id": workspace_id,
                    "knowledge_base_id": kb_id,
                    "document_id": document_id,
                    "embedding_provider": cfg.provider,
                    "embedding_model": cfg.model,
                    "dimensions": cfg.dimensions,
                    "embedding": vector,
                    "created_at": now,
                }
            )
        db.execute(insert(DocumentChunk), chunk_rows)
        db.execute(insert(ChunkEmbedding), embedding_rows)

        doc.status = DocumentStatus.INDEXED.value
        doc.status_detail = (
            f"Indexed {len(chunks)} chunks from {len(extracted.sections)} {extracted.page_label}s "
            f"with {cfg.provider}/{cfg.model}"
        )
        doc.page_count = len(extracted.sections)
        doc.chunk_count = len(chunks)
        doc.char_count = extracted.char_count
        doc.embedding_model = cfg.model
        doc.embedding_dimensions = cfg.dimensions
        doc.index_version = cfg.index_version
        doc.indexed_at = now
        doc.updated_at = now
        usage.record_usage(
            db, workspace_id, usage.DOCUMENT_PROCESSED, 1, details={"document_id": str(document_id)}
        )
        usage.record_usage(
            db,
            workspace_id,
            usage.EMBEDDING_TOKENS,
            batch.tokens,
            provider=cfg.provider,
            model=cfg.model,
            details={"document_id": str(document_id), "estimated": batch.tokens_estimated},
        )
    log.info("indexed document %s (%d chunks)", document_id, len(chunks))


def on_ingest_failure(job: jobs.ClaimedJob, message: str, will_retry: bool) -> None:
    document_id = uuid.UUID(job.payload["document_id"])
    if will_retry:
        _set_status(
            document_id,
            DocumentStatus.QUEUED,
            f"Temporary error: {message[:300]}. Retrying (attempt {job.attempts + 1} of {job.max_attempts}).",
        )
    else:
        _set_status(document_id, DocumentStatus.FAILED, message[:1000])


def delete_blob(job: jobs.ClaimedJob) -> None:
    try:
        with session_scope() as db:
            get_storage(job.payload["storage_backend"]).delete(db, job.payload["storage_key"])
    except StorageError as exc:
        raise jobs.RetryableJobError(str(exc)) from exc


jobs.register(INGEST, ingest_document, on_ingest_failure)
jobs.register(DELETE_BLOB, delete_blob)
