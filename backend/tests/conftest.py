"""Test fixtures. Tests run against a real PostgreSQL + pgvector database (TEST_DATABASE_URL) and
never call paid AI APIs: every provider call goes through httpx.MockTransport or a fake generator."""

from __future__ import annotations

import io
import os
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import pytest

TEST_DB = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://knowledgeflow:knowledgeflow@127.0.0.1:5442/knowledgeflow_test"
)
os.environ.update(
    {
        "APP_ENV": "test",
        "DATABASE_URL": TEST_DB,
        "EMBEDDED_WORKER": "false",
        "STORAGE_BACKEND": "database",
        "JWT_SECRET_KEY": "test-secret-key-that-is-long-enough-for-hs256-0123456789",
        "PLATFORM_AI_KEYS_ENABLED": "false",
        "OPENAI_API_KEY": "",
        "ANTHROPIC_API_KEY": "",
        "GEMINI_API_KEY": "",
        "EMBEDDING_PROVIDER": "local",
        "EMBEDDING_MODEL": "local-hash-384",
        "SMTP_HOST": "",
        "FRONTEND_DIST": "",
    }
)

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.ratelimit import limiter  # noqa: E402


def _ensure_database() -> None:
    url = make_url(TEST_DB)
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        exists = conn.scalar(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": url.database})
        if not exists:
            conn.execute(text(f'CREATE DATABASE "{url.database}"'))
    admin.dispose()


@pytest.fixture(scope="session", autouse=True)
def database() -> Iterator[None]:
    get_settings.cache_clear()
    _ensure_database()
    from alembic.config import Config

    from alembic import command

    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = Config(os.path.join(here, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(here, "alembic"))
    cfg.attributes["skip_logging"] = True
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    yield


TABLES = (
    "chunk_embeddings, document_chunks, document_pages, document_versions, file_blobs, messages, "
    "retrieval_records, conversations, documents, collections, knowledge_bases, ai_provider_configs, "
    "usage_records, audit_events, jobs, worker_heartbeats, memberships, auth_sessions, "
    "password_reset_tokens, workspaces, users"
)


@pytest.fixture(autouse=True)
def clean_db() -> Iterator[None]:
    from app.db import get_engine
    from app.services import ai_providers

    with get_engine().begin() as conn:
        conn.execute(text(f"TRUNCATE {TABLES} CASCADE"))
    limiter.reset()
    ai_providers.set_transport(None)
    ai_providers._sleep = lambda _s: None
    yield
    ai_providers.set_transport(None)


@pytest.fixture
def client() -> Iterator[TestClient]:
    from app.main import create_app

    with TestClient(create_app()) as c:
        yield c


class Account:
    def __init__(self, client: TestClient, email: str, token: str, workspace_id: str) -> None:
        self.client = client
        self.email = email
        self.token = token
        self.workspace_id = workspace_id

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def url(self, path: str) -> str:
        return f"/api/workspaces/{self.workspace_id}{path}"

    def get(self, path: str, **kw: Any) -> Any:
        return self.client.get(self.url(path), headers=self.headers, **kw)

    def post(self, path: str, **kw: Any) -> Any:
        return self.client.post(self.url(path), headers=self.headers, **kw)

    def patch(self, path: str, **kw: Any) -> Any:
        return self.client.patch(self.url(path), headers=self.headers, **kw)

    def put(self, path: str, **kw: Any) -> Any:
        return self.client.put(self.url(path), headers=self.headers, **kw)

    def delete(self, path: str, **kw: Any) -> Any:
        return self.client.request("DELETE", self.url(path), headers=self.headers, **kw)

    def create_kb(self, name: str = "Handbook", **extra: Any) -> dict[str, Any]:
        response = self.post("/knowledge-bases", json={"name": name, **extra})
        assert response.status_code == 201, response.text
        return response.json()

    def upload(self, kb_id: str, files: list[tuple[str, bytes]], **form: Any) -> Any:
        payload = [("files", (name, io.BytesIO(data), "application/octet-stream")) for name, data in files]
        return self.post(f"/knowledge-bases/{kb_id}/documents", files=payload, data=form)

    def ask(self, conversation_id: str, question: str, **extra: Any) -> Any:
        return self.post(f"/conversations/{conversation_id}/messages", json={"content": question, **extra})

    def new_conversation(self, kb_ids: list[str]) -> str:
        response = self.post("/conversations", json={"knowledge_base_ids": kb_ids})
        assert response.status_code == 201, response.text
        return str(response.json()["id"])


STRONG_PASSWORD = "Correct-Horse-42"


@pytest.fixture
def make_account(client: TestClient) -> Callable[..., Account]:
    def factory(email: str | None = None, password: str = STRONG_PASSWORD) -> Account:
        email = email or f"user-{uuid.uuid4().hex[:8]}@example.com"
        response = client.post(
            "/api/auth/register", json={"email": email, "password": password, "full_name": "Test User"}
        )
        assert response.status_code == 201, response.text
        token = response.json()["access_token"]
        me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).json()
        return Account(client, email, token, me["workspaces"][0]["id"])

    return factory


@pytest.fixture
def account(make_account: Callable[..., Account]) -> Account:
    return make_account()


def run_jobs() -> int:
    from app.services.jobs import run_pending_jobs

    return run_pending_jobs()


def add_member(owner: Account, member: Account, role: str) -> str:
    response = owner.post("/members", json={"email": member.email, "role": role})
    assert response.status_code == 201, response.text
    return str(response.json()["id"])
