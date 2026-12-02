"""Usage limits, AI settings secrecy, analytics, health, headers and misc endpoints."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import get_settings
from app.db import get_sessionmaker
from app.models import AIProviderConfig
from tests.conftest import Account, run_jobs
from tests.docs import HANDBOOK


def test_health_and_security_headers(client: TestClient) -> None:
    assert client.get("/api/health").json()["status"] == "ok"
    ready = client.get("/api/health/ready")
    assert ready.status_code == 200
    checks = ready.json()["checks"]
    assert checks["database"] == "ok" and checks["pgvector"]["cosine_check"] == 1.0
    assert checks["migration"] == "0001"
    headers = ready.headers
    assert headers["x-content-type-options"] == "nosniff"
    assert "frame-ancestors 'self'" in headers["content-security-policy"]
    assert headers["cache-control"] == "no-store"


def test_body_size_limit(client: TestClient, account: Account) -> None:
    r = client.post(
        "/api/auth/login", content=b"x" * (2 * 1024 * 1024), headers={"Content-Type": "application/json"}
    )
    assert r.status_code == 413


def test_storage_and_document_quotas(account: Account, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "quota_documents", 1)
    kb = account.create_kb()
    assert account.upload(kb["id"], [("a.txt", b"first document")]).status_code == 201
    r = account.upload(kb["id"], [("b.txt", b"second document")])
    assert r.status_code == 403 and "quota" in r.json()["detail"]


def test_chat_quota_and_usage_warnings(account: Account, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "quota_chat_requests_per_day", 2)
    kb = account.create_kb()
    account.upload(kb["id"], [("h.md", HANDBOOK.encode())])
    run_jobs()
    conv = account.new_conversation([kb["id"]])
    assert account.ask(conv, "vacation days").status_code == 200
    usage = account.get("/usage").json()
    chat = next(m for m in usage["metrics"] if m["key"] == "chat_requests")
    assert chat["used"] == 1 and chat["warning"] is False
    assert account.ask(conv, "remote work").status_code == 200
    blocked = account.ask(conv, "expenses")
    assert blocked.status_code == 403
    usage = account.get("/usage").json()
    chat = next(m for m in usage["metrics"] if m["key"] == "chat_requests")
    assert chat["exceeded"] and chat["warning"]
    assert usage["billing"]["configured"] is False


def test_api_keys_are_encrypted_and_never_returned(account: Account) -> None:
    secret = "fake-key-for-redaction-test-1234"
    r = account.put("/ai-settings/credentials/openai", json={"api_key": secret})
    assert r.status_code == 200
    assert secret not in r.text
    openai = next(p for p in r.json()["providers"] if p["provider"] == "openai")
    assert openai["configured"] and openai["key_hint"] == "…1234" and openai["source"] == "workspace"
    assert secret not in account.get("/ai-settings").text
    with get_sessionmaker()() as db:
        stored = db.scalar(select(AIProviderConfig.encrypted_api_key))
    assert stored and secret not in stored
    events = account.get("/audit-events").json()["items"]
    assert any(e["action"] == "ai.credential_set" for e in events)
    assert secret not in str(events)


def test_generation_model_validation(account: Account) -> None:
    bad = account.put("/ai-settings/generation", json={"provider": "openai", "model": "claude-3"})
    assert bad.status_code == 422
    state = account.get("/ai-settings").json()
    assert state["generation"]["available"] is False and state["generation"]["message"]


def test_dashboard_and_analytics_reflect_database(account: Account) -> None:
    empty = account.get("/dashboard").json()
    assert empty["totals"]["documents"] == 0 and empty["totals"]["questions_asked"] == 0
    kb = account.create_kb()
    account.upload(kb["id"], [("h.md", HANDBOOK.encode()), ("bad.pdf", b"%PDF-1.4 broken")])
    run_jobs()
    conv = account.new_conversation([kb["id"]])
    account.ask(conv, "How many vacation days?")
    dash = account.get("/dashboard").json()
    assert dash["totals"] == {
        "documents": 2,
        "knowledge_bases": 1,
        "processing": 0,
        "indexed": 1,
        "failed": 1,
        "questions_asked": 1,
        "my_questions": 1,
    }
    assert dash["knowledge_bases"][0]["queries"] == 1
    assert dash["storage"]["used_bytes"] == len(HANDBOOK.encode()) + len(b"%PDF-1.4 broken")
    assert any(a["action"] == "document.uploaded" for a in dash["recent_activity"])
    analytics = account.get("/analytics").json()
    assert {t["file_type"] for t in analytics["documents_by_type"]} == {"md", "pdf"}
    assert analytics["retrieval"]["total"] == 1
    assert analytics["ai_usage"]["answer_modes"] == {"extractive": 1}
    assert analytics["top_collections"][0]["name"] == "(no collection)"


def test_search_modes_and_filters(account: Account) -> None:
    kb = account.create_kb()
    account.upload(kb["id"], [("h.md", HANDBOOK.encode())])
    run_jobs()
    for mode in ("hybrid", "keyword", "semantic"):
        r = account.post("/search", json={"query": "travel expenses reimbursed", "mode": mode})
        assert r.status_code == 200, mode
        assert "14 days" in r.json()["passages"][0]["text"], mode
    none = account.post("/search", json={"query": "travel expenses", "file_types": ["pdf"]}).json()
    assert none["passages"] == []
    titles = account.post("/search", json={"query": "h"}).json()["documents"]
    assert titles and titles[0]["title"] == "h"


def test_workspace_management(account: Account, make_account) -> None:  # type: ignore[no-untyped-def]
    second = account.client.post("/api/workspaces", headers=account.headers, json={"name": "Research"})
    assert second.status_code == 201
    ws_id = second.json()["id"]
    assert len(account.client.get("/api/workspaces", headers=account.headers).json()) == 2
    other = make_account()
    add = account.client.post(
        f"/api/workspaces/{ws_id}/members",
        headers=account.headers,
        json={"email": other.email, "role": "editor"},
    )
    assert add.status_code == 201
    wrong = account.client.request(
        "DELETE",
        f"/api/workspaces/{ws_id}",
        headers=account.headers,
        json={"confirm_name": "nope", "password": "Correct-Horse-42"},
    )
    assert wrong.status_code == 400
    ok = account.client.request(
        "DELETE",
        f"/api/workspaces/{ws_id}",
        headers=account.headers,
        json={"confirm_name": "Research", "password": "Correct-Horse-42"},
    )
    assert ok.status_code == 204
    assert account.client.get(f"/api/workspaces/{ws_id}", headers=other.headers).status_code == 404


def test_validation_errors_are_readable(account: Account) -> None:
    r = account.post("/knowledge-bases", json={"name": "   "})
    assert r.status_code == 422 and "Name must not be blank" in r.json()["detail"]
    r = account.post("/knowledge-bases", json={"name": "x", "chunk_size": 50})
    assert r.status_code == 422 and "chunk_size" in r.json()["detail"]


def test_render_external_url_sets_public_urls(monkeypatch):
    from app.config import Settings

    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://kf-demo.onrender.com/")
    monkeypatch.delenv("FRONTEND_URL", raising=False)
    monkeypatch.delenv("BACKEND_URL", raising=False)
    s = Settings(_env_file=None)
    assert s.frontend_url == "https://kf-demo.onrender.com"
    assert s.backend_url == "https://kf-demo.onrender.com"
    assert "https://kf-demo.onrender.com" in s.allowed_origins

    explicit = Settings(_env_file=None, frontend_url="https://app.example.com")
    assert explicit.frontend_url == "https://app.example.com"


def test_production_rejects_dev_secret(monkeypatch):
    import pytest

    from app.config import Settings

    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
    with pytest.raises(ValueError, match="JWT_SECRET_KEY"):
        Settings(_env_file=None, app_env="production")
