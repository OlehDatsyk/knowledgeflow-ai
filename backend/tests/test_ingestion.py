"""Ingestion pipeline, failure handling, retries, duplicates, re-indexing and deletion."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import func, select, update

from app.db import get_sessionmaker
from app.models import ChunkEmbedding, Document, DocumentChunk, DocumentPage, FileBlob, Job
from app.services import ai_providers
from app.services.jobs import recover_stale_jobs
from tests.conftest import Account, run_jobs
from tests.docs import HANDBOOK, make_pdf


def _count(model, **where):  # type: ignore[no-untyped-def]
    with get_sessionmaker()() as db:
        query = select(func.count()).select_from(model)
        for key, value in where.items():
            query = query.where(getattr(model, key) == value)
        return db.scalar(query)


def test_upload_extract_chunk_embed_index(account: Account) -> None:
    kb = account.create_kb(chunk_size=400, chunk_overlap=80)
    pdf = make_pdf(
        ["Page one is about onboarding new staff members.", "Page two covers the security badge rules."]
    )
    r = account.upload(kb["id"], [("guide.pdf", pdf), ("handbook.md", HANDBOOK.encode())])
    assert r.status_code == 201 and r.json()["accepted"] == 2
    docs = account.get("/documents").json()["items"]
    assert {d["status"] for d in docs} == {"queued"}
    assert run_jobs() == 2
    docs = {d["title"]: d for d in account.get("/documents").json()["items"]}
    guide = docs["guide"]
    assert guide["status"] == "indexed" and guide["page_count"] == 2 and guide["chunk_count"] >= 2
    assert guide["embedding_model"] == "local-hash-384" and guide["embedding_dimensions"] == 384

    with get_sessionmaker()() as db:
        chunks = db.scalars(select(DocumentChunk).where(DocumentChunk.document_id == guide["id"])).all()
        assert {c.page_number for c in chunks} == {1, 2}
        for c in chunks:
            assert str(c.workspace_id) == account.workspace_id
            assert str(c.knowledge_base_id) == kb["id"]
            assert c.embedding_model == "local-hash-384" and c.created_at is not None
        emb = db.scalars(select(ChunkEmbedding).where(ChunkEmbedding.document_id == guide["id"])).all()
        assert len(emb) == len(chunks) and all(e.dimensions == 384 for e in emb)

    page = account.get(f"/documents/{guide['id']}/pages/2").json()
    assert "badge" in page["text"] and page["page_label"] == "page"


def test_corrupt_document_is_marked_failed_not_indexed(account: Account) -> None:
    kb = account.create_kb()
    r = account.upload(kb["id"], [("broken.pdf", b"%PDF-1.4\n this is not really a pdf")])
    assert r.status_code == 201
    run_jobs()
    doc = account.get("/documents").json()["items"][0]
    assert doc["status"] == "failed"
    assert doc["chunk_count"] == 0 and "PDF" in doc["status_detail"]
    assert _count(DocumentChunk) == 0


def test_invalid_files_are_rejected_at_upload(account: Account) -> None:
    kb = account.create_kb()
    r = account.upload(kb["id"], [("evil.exe", b"MZ..."), ("fake.pdf", b"hello"), ("ok.txt", b"Fine text.")])
    body = r.json()
    assert body["accepted"] == 1 and body["rejected"] == 2


def test_duplicate_upload_is_rejected(account: Account) -> None:
    kb = account.create_kb()
    account.upload(kb["id"], [("a.md", HANDBOOK.encode())])
    again = account.upload(kb["id"], [("copy.md", HANDBOOK.encode())]).json()
    assert again["accepted"] == 0 and "Duplicate" in again["results"][0]["error"]


def test_duplicate_jobs_are_deduplicated(account: Account) -> None:
    kb = account.create_kb()
    doc_id = account.upload(kb["id"], [("a.md", HANDBOOK.encode())]).json()["results"][0]["document"]["id"]
    for _ in range(3):
        assert account.post(f"/documents/{doc_id}/reindex").status_code == 200
    assert _count(Job, status="queued") == 1
    assert run_jobs() == 1


def test_transient_provider_failure_is_retried_then_succeeds(account: Account) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] <= 3:  # one full attempt (3 HTTP tries) fails
            return httpx.Response(503, json={"error": {"message": "overloaded"}})
        n = len(json.loads(request.content)["input"])
        return httpx.Response(
            200,
            json={
                "data": [{"index": i, "embedding": [1.0] + [0.0] * 1535} for i in range(n)],
                "usage": {"prompt_tokens": 50},
            },
        )

    account.put("/ai-settings/credentials/openai", json={"api_key": "sk-test-0123456789"})
    kb = account.create_kb(embedding_provider="openai", embedding_model="text-embedding-3-small")
    ai_providers.set_transport(httpx.MockTransport(handler))
    account.upload(kb["id"], [("a.md", HANDBOOK.encode())])
    run_jobs()
    doc = account.get("/documents").json()["items"][0]
    assert doc["status"] == "queued" and "Retrying" in doc["status_detail"]
    with get_sessionmaker()() as db:  # make the backoff elapse
        db.execute(update(Job).values(run_after=datetime.now(UTC) - timedelta(seconds=1)))
        db.commit()
    run_jobs()
    doc = account.get("/documents").json()["items"][0]
    assert doc["status"] == "indexed" and doc["embedding_dimensions"] == 1536
    usage = account.get("/usage").json()
    assert next(m for m in usage["metrics"] if m["key"] == "embedding_tokens")["used"] == 50


def test_missing_provider_key_fails_document_clearly(account: Account) -> None:
    account.put("/ai-settings/credentials/openai", json={"api_key": "sk-test-0123456789"})
    kb = account.create_kb(embedding_provider="openai", embedding_model="text-embedding-3-small")
    account.delete("/ai-settings/credentials/openai")
    account.upload(kb["id"], [("a.md", HANDBOOK.encode())])
    run_jobs()
    doc = account.get("/documents").json()["items"][0]
    assert doc["status"] == "failed" and "no API key" in doc["status_detail"]


def test_embedding_model_change_requires_explicit_reindex(account: Account) -> None:
    kb = account.create_kb()
    account.upload(kb["id"], [("a.md", HANDBOOK.encode())])
    run_jobs()
    blocked = account.patch(f"/knowledge-bases/{kb['id']}", json={"chunk_size": 600})
    assert blocked.status_code == 409 and "re-index" in blocked.json()["detail"]
    # Re-index to OpenAI without a key is refused up-front.
    refused = account.post(
        f"/knowledge-bases/{kb['id']}/reindex",
        json={"embedding_provider": "openai", "embedding_model": "text-embedding-3-small"},
    )
    assert refused.status_code == 422

    def handler(request: httpx.Request) -> httpx.Response:
        n = len(json.loads(request.content)["input"])
        return httpx.Response(
            200,
            json={
                "data": [{"index": i, "embedding": [0.0] * 511 + [1.0]} for i in range(n)],
                "usage": {"prompt_tokens": n},
            },
        )

    ai_providers.set_transport(httpx.MockTransport(handler))
    account.put("/ai-settings/credentials/openai", json={"api_key": "sk-test-0123456789"})
    r = account.post(
        f"/knowledge-bases/{kb['id']}/reindex",
        json={
            "embedding_provider": "openai",
            "embedding_model": "text-embedding-3-small",
            "embedding_dimensions": 512,
            "chunk_size": 600,
        },
    )
    assert r.status_code == 200 and r.json()["index_version"] == 2
    doc = account.get("/documents").json()["items"][0]
    assert doc["status"] == "queued"
    # While queued for re-index the document is not searched, and the answer says so.
    conv = account.new_conversation([kb["id"]])
    msg = account.ask(conv, "vacation days").json()["assistant_message"]["content"]
    assert "still being processed" in msg
    run_jobs()
    with get_sessionmaker()() as db:
        dims = set(db.scalars(select(ChunkEmbedding.dimensions)).all())
        models = set(db.scalars(select(ChunkEmbedding.embedding_model)).all())
    assert dims == {512} and models == {"text-embedding-3-small"}  # never mixed
    doc = account.get("/documents").json()["items"][0]
    assert doc["status"] == "indexed" and doc["index_version"] == 2


def test_document_deletion_removes_chunks_vectors_pages_and_blob(account: Account) -> None:
    kb = account.create_kb()
    doc_id = account.upload(kb["id"], [("a.md", HANDBOOK.encode())]).json()["results"][0]["document"]["id"]
    run_jobs()
    assert _count(DocumentChunk) > 0 and _count(FileBlob) == 1
    assert account.delete(f"/documents/{doc_id}").status_code == 204
    for model in (DocumentChunk, ChunkEmbedding, DocumentPage, FileBlob, Document):
        assert _count(model) == 0, model.__name__
    usage = account.get("/usage").json()
    assert next(m for m in usage["metrics"] if m["key"] == "storage")["used"] == 0


def test_deleted_while_queued_job_is_harmless(account: Account) -> None:
    kb = account.create_kb()
    doc_id = account.upload(kb["id"], [("a.md", HANDBOOK.encode())]).json()["results"][0]["document"]["id"]
    account.delete(f"/documents/{doc_id}")
    run_jobs()
    assert _count(DocumentChunk) == 0


def test_new_version_reindexes(account: Account) -> None:
    kb = account.create_kb()
    doc_id = account.upload(kb["id"], [("p.txt", b"The parking garage opens at 7 am.")]).json()["results"][0][
        "document"
    ]["id"]
    run_jobs()
    r = account.post(
        f"/documents/{doc_id}/versions",
        files=[("file", ("p.txt", b"The parking garage now opens at 6 am.", "text/plain"))],
    )
    assert r.status_code == 201
    run_jobs()
    detail = account.get(f"/documents/{doc_id}").json()
    assert len(detail["versions"]) == 2 and detail["versions"][0]["is_current"]
    assert "6 am" in account.get(f"/documents/{doc_id}/pages/1").json()["text"]


def test_stale_running_job_is_recovered(account: Account) -> None:
    kb = account.create_kb()
    account.upload(kb["id"], [("a.md", HANDBOOK.encode())])
    with get_sessionmaker()() as db:  # simulate a worker that died mid-job
        db.execute(
            update(Job).values(status="running", attempts=1, locked_at=datetime.now(UTC) - timedelta(hours=1))
        )
        db.commit()
    assert recover_stale_jobs() == 1
    with get_sessionmaker()() as db:
        db.execute(update(Job).values(run_after=datetime.now(UTC) - timedelta(seconds=1)))
        db.commit()
    run_jobs()
    assert account.get("/documents").json()["items"][0]["status"] == "indexed"
