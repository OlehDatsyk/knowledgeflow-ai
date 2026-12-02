"""Documents: upload, listing, metadata, versions, extracted text, re-index, deletion and secure download."""

from __future__ import annotations

import hashlib
import uuid
from typing import Any
from urllib.parse import quote

import jwt
from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deps import (
    WorkspaceContext,
    document_visible_clause,
    get_collection,
    get_document,
    get_kb,
    require_role,
    workspace_context,
)
from app.models import (
    Collection,
    Document,
    DocumentChunk,
    DocumentPage,
    DocumentStatus,
    DocumentVersion,
    KnowledgeBase,
    Membership,
    Role,
    User,
    Workspace,
)
from app.ratelimit import enforce
from app.schemas import document_out
from app.security import create_download_token, decode_token
from app.services import audit, usage
from app.services.extraction import MIME_TYPES, FileValidationError, detect_file_type, sanitize_filename
from app.services.ingestion import enqueue_ingest
from app.services.storage import StorageError, get_storage, make_storage_key
from app.services.workspaces import delete_database_blobs, purge_external_files, versions_for

router = APIRouter(prefix="/api/workspaces/{workspace_id}", tags=["documents"])
files_router = APIRouter(prefix="/api/files", tags=["documents"])

INLINE_TYPES = {"pdf", "txt", "md", "csv"}


class DocumentUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    collection_id: uuid.UUID | None = None
    clear_collection: bool = False


class DownloadIn(BaseModel):
    inline: bool = False
    version_id: uuid.UUID | None = None


async def _read_limited(upload: UploadFile) -> bytes:
    limit = get_settings().max_upload_bytes
    data = await upload.read(limit + 1)
    if len(data) > limit:
        raise FileValidationError(f"The file exceeds the {get_settings().max_upload_mb} MB upload limit.")
    return data


def _names(db: Session, docs: list[Document]) -> tuple[dict[Any, str], dict[Any, str]]:
    coll_ids = {d.collection_id for d in docs if d.collection_id}
    kb_ids = {d.knowledge_base_id for d in docs}
    colls: dict[Any, str] = {}
    kbs: dict[Any, str] = {}
    if coll_ids:
        colls = {
            r[0]: r[1]
            for r in db.execute(select(Collection.id, Collection.name).where(Collection.id.in_(coll_ids)))
        }
    if kb_ids:
        kbs = {
            r[0]: r[1]
            for r in db.execute(
                select(KnowledgeBase.id, KnowledgeBase.name).where(KnowledgeBase.id.in_(kb_ids))
            )
        }
    return colls, kbs


def _out(db: Session, doc: Document) -> dict[str, Any]:
    colls, kbs = _names(db, [doc])
    return document_out(
        doc, collection_name=colls.get(doc.collection_id), kb_name=kbs.get(doc.knowledge_base_id)
    )


def _store_version(
    db: Session,
    ctx: WorkspaceContext,
    document: Document,
    data: bytes,
    filename: str,
    file_type: str,
    number: int,
) -> DocumentVersion:
    version_id = uuid.uuid4()
    storage = get_storage()
    key = make_storage_key(ctx.workspace_id, document.id, version_id)
    storage.put(db, key, ctx.workspace_id, data)
    version = DocumentVersion(
        id=version_id,
        document_id=document.id,
        workspace_id=ctx.workspace_id,
        version_number=number,
        storage_backend=storage.name,
        storage_key=key,
        original_filename=filename,
        mime_type=MIME_TYPES[file_type],
        size_bytes=len(data),
        checksum_sha256=hashlib.sha256(data).hexdigest(),
        created_by=ctx.user.id,
    )
    db.add(version)
    return version


@router.post("/knowledge-bases/{kb_id}/documents", status_code=status.HTTP_201_CREATED)
async def upload_documents(
    kb_id: uuid.UUID,
    request: Request,
    files: list[UploadFile] = File(...),
    collection_id: uuid.UUID | None = Form(default=None),
    ctx: WorkspaceContext = Depends(require_role(Role.EDITOR)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    enforce(request, "upload", limit=30, window_seconds=600, subject=str(ctx.user.id))
    settings = get_settings()
    kb = get_kb(db, ctx, kb_id)
    if collection_id is not None:
        collection = get_collection(db, ctx, collection_id)
        if collection.knowledge_base_id != kb.id:
            raise HTTPException(status_code=422, detail="The collection belongs to another knowledge base.")
    if not files:
        raise HTTPException(status_code=422, detail="No files were uploaded.")
    if len(files) > settings.max_files_per_upload:
        raise HTTPException(
            status_code=422, detail=f"Upload at most {settings.max_files_per_upload} files at once."
        )

    results: list[dict[str, Any]] = []
    accepted: list[tuple[str, str, bytes]] = []
    for upload in files:
        filename = sanitize_filename(upload.filename or "document")
        try:
            data = await _read_limited(upload)
            file_type = detect_file_type(filename, data)
        except FileValidationError as exc:
            results.append({"filename": filename, "accepted": False, "error": str(exc)})
            continue
        finally:
            await upload.close()
        accepted.append((filename, file_type, data))

    try:
        usage.check_upload_quota(db, ctx.workspace_id, sum(len(d) for _, _, d in accepted), len(accepted))
    except usage.QuotaExceededError as exc:
        raise HTTPException(status_code=403, detail=exc.message) from exc

    seen_checksums: set[str] = set()
    for filename, file_type, data in accepted:
        checksum = hashlib.sha256(data).hexdigest()
        duplicate = db.scalar(
            select(Document.title).where(
                Document.knowledge_base_id == kb.id, Document.checksum_sha256 == checksum
            )
        )
        if duplicate or checksum in seen_checksums:
            results.append(
                {
                    "filename": filename,
                    "accepted": False,
                    "error": f"Duplicate of an existing document{f' ({duplicate!r})' if duplicate else ''}.",
                }
            )
            continue
        seen_checksums.add(checksum)
        document = Document(
            id=uuid.uuid4(),
            workspace_id=ctx.workspace_id,
            knowledge_base_id=kb.id,
            collection_id=collection_id,
            title=filename.rsplit(".", 1)[0][:300] or filename,
            original_filename=filename,
            file_type=file_type,
            mime_type=MIME_TYPES[file_type],
            size_bytes=len(data),
            checksum_sha256=checksum,
            uploaded_by=ctx.user.id,
        )
        db.add(document)
        db.flush()
        try:
            version = _store_version(db, ctx, document, data, filename, file_type, 1)
        except StorageError as exc:
            db.rollback()
            raise HTTPException(status_code=503, detail="File storage is unavailable; please retry.") from exc
        document.current_version_id = version.id
        enqueue_ingest(db, document)
        audit.record(
            db,
            "document.uploaded",
            workspace_id=ctx.workspace_id,
            user_id=ctx.user.id,
            target_type="document",
            target_id=document.id,
            details={"filename": filename, "size": len(data)},
            ip_address=ctx.ip,
        )
        results.append(
            {"filename": filename, "accepted": True, "document": document_out(document, kb_name=kb.name)}
        )
    db.commit()
    return {
        "results": results,
        "accepted": sum(1 for r in results if r["accepted"]),
        "rejected": sum(1 for r in results if not r["accepted"]),
    }


@router.get("/documents")
def list_documents(
    knowledge_base_id: uuid.UUID | None = None,
    collection_id: uuid.UUID | None = None,
    status_filter: DocumentStatus | None = Query(default=None, alias="status"),
    file_type: str | None = Query(default=None, max_length=10),
    q: str | None = Query(default=None, max_length=200),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    ctx: WorkspaceContext = Depends(workspace_context),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    filters = [Document.workspace_id == ctx.workspace_id, document_visible_clause(ctx)]
    if knowledge_base_id:
        filters.append(Document.knowledge_base_id == knowledge_base_id)
    if collection_id:
        filters.append(Document.collection_id == collection_id)
    if status_filter:
        filters.append(Document.status == status_filter.value)
    if file_type:
        filters.append(Document.file_type == file_type)
    if q:
        pattern = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        filters.append(
            or_(
                Document.title.ilike(pattern, escape="\\"),
                Document.original_filename.ilike(pattern, escape="\\"),
            )
        )
    total = db.scalar(select(func.count()).select_from(Document).where(*filters)) or 0
    docs = list(
        db.scalars(
            select(Document).where(*filters).order_by(Document.created_at.desc()).limit(limit).offset(offset)
        )
    )
    colls, kbs = _names(db, docs)
    return {
        "total": total,
        "items": [
            document_out(d, collection_name=colls.get(d.collection_id), kb_name=kbs.get(d.knowledge_base_id))
            for d in docs
        ],
    }


@router.get("/documents/{document_id}")
def get_document_detail(
    document_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    doc = get_document(db, ctx, document_id)
    data = _out(db, doc)
    versions = db.execute(
        select(DocumentVersion, User.email)
        .outerjoin(User, User.id == DocumentVersion.created_by)
        .where(DocumentVersion.document_id == doc.id, DocumentVersion.workspace_id == ctx.workspace_id)
        .order_by(DocumentVersion.version_number.desc())
    ).all()
    data["versions"] = [
        {
            "id": str(v.id),
            "version_number": v.version_number,
            "original_filename": v.original_filename,
            "size_bytes": v.size_bytes,
            "checksum_sha256": v.checksum_sha256,
            "created_by_email": email,
            "created_at": v.created_at.isoformat(),
            "is_current": v.id == doc.current_version_id,
        }
        for v, email in versions
    ]
    data["page_label"] = "page" if doc.file_type == "pdf" else "section"
    data["sections"] = [
        {"page_number": n, "section": s}
        for n, s in db.execute(
            select(DocumentPage.page_number, DocumentPage.section)
            .where(DocumentPage.document_id == doc.id)
            .order_by(DocumentPage.page_number)
        ).all()
    ]
    data["can_preview_inline"] = doc.file_type in INLINE_TYPES
    return data


@router.patch("/documents/{document_id}")
def update_document(
    document_id: uuid.UUID,
    body: DocumentUpdate,
    ctx: WorkspaceContext = Depends(require_role(Role.EDITOR)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    doc = get_document(db, ctx, document_id, for_update=True)
    if body.title is not None:
        doc.title = " ".join(body.title.split())
    if body.clear_collection:
        doc.collection_id = None
    elif body.collection_id is not None:
        collection = get_collection(db, ctx, body.collection_id)
        if collection.knowledge_base_id != doc.knowledge_base_id:
            raise HTTPException(status_code=422, detail="The collection belongs to another knowledge base.")
        doc.collection_id = collection.id
    audit.record(
        db,
        "document.updated",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="document",
        target_id=doc.id,
        ip_address=ctx.ip,
    )
    db.commit()
    return _out(db, doc)


@router.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(
    document_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_role(Role.EDITOR)),
    db: Session = Depends(get_db),
) -> Response:
    doc = get_document(db, ctx, document_id, for_update=True)
    versions = versions_for(db, ctx.workspace_id, document_id=doc.id)
    delete_database_blobs(db, versions)
    purge_external_files(db, versions)
    audit.record(
        db,
        "document.deleted",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="document",
        target_id=doc.id,
        details={"title": doc.title},
        ip_address=ctx.ip,
    )
    db.delete(doc)  # cascades: versions, pages, chunks, embeddings
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/documents/{document_id}/reindex")
def reindex_document(
    document_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_role(Role.EDITOR)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    doc = get_document(db, ctx, document_id, for_update=True)
    enqueue_ingest(db, doc, "Queued for re-indexing")
    audit.record(
        db,
        "document.reindex",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="document",
        target_id=doc.id,
        ip_address=ctx.ip,
    )
    db.commit()
    return _out(db, doc)


@router.post("/documents/{document_id}/versions", status_code=status.HTTP_201_CREATED)
async def upload_version(
    document_id: uuid.UUID,
    request: Request,
    file: UploadFile = File(...),
    ctx: WorkspaceContext = Depends(require_role(Role.EDITOR)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    enforce(request, "upload", limit=30, window_seconds=600, subject=str(ctx.user.id))
    doc = get_document(db, ctx, document_id, for_update=True)
    filename = sanitize_filename(file.filename or doc.original_filename)
    try:
        data = await _read_limited(file)
        file_type = detect_file_type(filename, data)
    except FileValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        await file.close()
    if file_type != doc.file_type:
        raise HTTPException(status_code=422, detail=f"A new version must also be a .{doc.file_type} file.")
    try:
        usage.check_upload_quota(db, ctx.workspace_id, len(data), 0)
    except usage.QuotaExceededError as exc:
        raise HTTPException(status_code=403, detail=exc.message) from exc
    number = (
        db.scalar(
            select(func.max(DocumentVersion.version_number)).where(DocumentVersion.document_id == doc.id)
        )
        or 0
    ) + 1
    try:
        version = _store_version(db, ctx, doc, data, filename, file_type, number)
    except StorageError as exc:
        raise HTTPException(status_code=503, detail="File storage is unavailable; please retry.") from exc
    doc.current_version_id = version.id
    doc.original_filename = filename
    doc.size_bytes = len(data)
    doc.checksum_sha256 = version.checksum_sha256
    enqueue_ingest(db, doc, f"Version {number} queued for processing")
    audit.record(
        db,
        "document.version_uploaded",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="document",
        target_id=doc.id,
        details={"version": number},
        ip_address=ctx.ip,
    )
    db.commit()
    return _out(db, doc)


@router.get("/documents/{document_id}/pages/{page_number}")
def get_page(
    document_id: uuid.UUID,
    page_number: int,
    ctx: WorkspaceContext = Depends(workspace_context),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    doc = get_document(db, ctx, document_id)
    page = db.scalar(
        select(DocumentPage).where(
            DocumentPage.document_id == doc.id,
            DocumentPage.workspace_id == ctx.workspace_id,
            DocumentPage.page_number == page_number,
        )
    )
    if page is None:
        raise HTTPException(status_code=404, detail="Page not found (the document may not be indexed yet).")
    chunks = db.execute(
        select(DocumentChunk.id, DocumentChunk.chunk_index, DocumentChunk.char_start, DocumentChunk.char_end)
        .where(DocumentChunk.document_id == doc.id, DocumentChunk.page_number == page_number)
        .order_by(DocumentChunk.chunk_index)
    ).all()
    return {
        "document_id": str(doc.id),
        "page_number": page.page_number,
        "section": page.section,
        "text": page.text,
        "total_pages": doc.page_count,
        "page_label": "page" if doc.file_type == "pdf" else "section",
        "chunks": [
            {
                "id": str(c.id),
                "chunk_index": c.chunk_index,
                "char_start": c.char_start,
                "char_end": c.char_end,
            }
            for c in chunks
        ],
    }


@router.get("/chunks/{chunk_id}")
def get_chunk(
    chunk_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    row = db.execute(
        select(DocumentChunk)
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(
            DocumentChunk.id == chunk_id,
            DocumentChunk.workspace_id == ctx.workspace_id,
            document_visible_clause(ctx),
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Passage not found (it may have been re-indexed).")
    return {
        "id": str(row.id),
        "document_id": str(row.document_id),
        "page_number": row.page_number,
        "section": row.section,
        "chunk_index": row.chunk_index,
        "char_start": row.char_start,
        "char_end": row.char_end,
        "text": row.text,
    }


@router.post("/documents/{document_id}/download-url")
def download_url(
    document_id: uuid.UUID,
    body: DownloadIn,
    ctx: WorkspaceContext = Depends(workspace_context),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    doc = get_document(db, ctx, document_id)
    version_id = body.version_id or doc.current_version_id
    version = db.scalar(
        select(DocumentVersion).where(DocumentVersion.id == version_id, DocumentVersion.document_id == doc.id)
    )
    if version is None:
        raise HTTPException(status_code=404, detail="Version not found")
    inline = body.inline and doc.file_type in INLINE_TYPES
    token = create_download_token(
        document_id=doc.id,
        version_id=version.id,
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        inline=inline,
    )
    audit.record(
        db,
        "document.download_url",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="document",
        target_id=doc.id,
        details={"inline": inline},
        ip_address=ctx.ip,
    )
    db.commit()
    return {
        "url": f"/api/files/{token}",
        "expires_in": get_settings().download_url_ttl_seconds,
        "inline": inline,
    }


@files_router.get("/{token}")
def serve_file(token: str, request: Request, db: Session = Depends(get_db)) -> Response:
    """Short-lived signed URL. Membership and visibility are re-checked at download time."""
    enforce(request, "download", limit=120, window_seconds=300)
    try:
        payload = decode_token(token, "download")
        doc_id, ver_id = uuid.UUID(payload["doc"]), uuid.UUID(payload["ver"])
        ws_id, user_id = uuid.UUID(payload["ws"]), uuid.UUID(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError) as exc:
        raise HTTPException(status_code=403, detail="This download link is invalid or has expired.") from exc
    from app.deps import WorkspaceContext as Ctx

    row = db.execute(
        select(Membership, Workspace, User)
        .join(Workspace, Workspace.id == Membership.workspace_id)
        .join(User, User.id == Membership.user_id)
        .where(Membership.workspace_id == ws_id, Membership.user_id == user_id, User.is_active.is_(True))
    ).first()
    if row is None:
        raise HTTPException(status_code=403, detail="This download link is invalid or has expired.")
    ctx = Ctx(workspace=row[1], membership=row[0], user=row[2], ip="")
    doc = get_document(db, ctx, doc_id)
    version = db.scalar(
        select(DocumentVersion).where(DocumentVersion.id == ver_id, DocumentVersion.document_id == doc.id)
    )
    if version is None:
        raise HTTPException(status_code=404, detail="File not found")
    inline = bool(payload.get("inline")) and doc.file_type in INLINE_TYPES
    storage = get_storage(version.storage_backend)
    presigned = storage.presigned_url(
        version.storage_key, version.original_filename, inline, version.mime_type
    )
    if presigned:
        return RedirectResponse(presigned, status_code=status.HTTP_307_TEMPORARY_REDIRECT)
    try:
        data = storage.get(db, version.storage_key)
    except StorageError as exc:
        raise HTTPException(status_code=404, detail="Stored file is missing") from exc
    disposition = "inline" if inline else "attachment"
    ascii_name = version.original_filename.encode("ascii", "ignore").decode().replace('"', "") or "document"
    media_type = version.mime_type
    headers = {
        "Content-Disposition": f'{disposition}; filename="{ascii_name}"; '
        f"filename*=UTF-8''{quote(version.original_filename)}",
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
        "Cross-Origin-Resource-Policy": "same-origin",
    }
    if doc.file_type in ("txt", "md", "csv"):
        media_type = "text/plain; charset=utf-8"  # never let the browser render uploaded HTML/Markdown
    if doc.file_type != "pdf":
        # Browsers' built-in PDF viewers refuse to run in a sandbox; every other type gets one.
        headers["Content-Security-Policy"] = "sandbox; default-src 'none'"
    return Response(content=data, media_type=media_type, headers=headers)
