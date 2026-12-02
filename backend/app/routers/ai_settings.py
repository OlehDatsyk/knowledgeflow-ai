"""AI provider configuration. API keys are encrypted at rest and never returned (only a 4-char hint)."""

from __future__ import annotations

from typing import Any, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deps import WorkspaceContext, require_role, workspace_context
from app.models import AIProviderConfig, Role
from app.ratelimit import enforce
from app.security import encrypt_secret, secret_hint
from app.services import audit
from app.services.ai_providers import (
    EMBEDDING_CATALOG,
    GENERATION_CATALOG,
    PROVIDER_SETUP,
    resolve_api_key,
    validate_embedding_config,
    validate_generation_config,
)

router = APIRouter(prefix="/api/workspaces/{workspace_id}/ai-settings", tags=["ai-settings"])

Provider = Literal["openai", "anthropic", "gemini"]


class CredentialIn(BaseModel):
    api_key: str = Field(min_length=8, max_length=500)


class GenerationIn(BaseModel):
    provider: Provider | None = None
    model: str | None = Field(default=None, max_length=120)


class EmbeddingDefaultsIn(BaseModel):
    provider: Literal["local", "openai", "gemini"]
    model: str = Field(max_length=120)
    dimensions: int | None = None


def _state(db: Session, ctx: WorkspaceContext) -> dict[str, Any]:
    s = get_settings()
    configs = {
        c.provider: c
        for c in db.scalars(select(AIProviderConfig).where(AIProviderConfig.workspace_id == ctx.workspace_id))
    }
    providers = []
    for name in ("openai", "anthropic", "gemini"):
        key, source = resolve_api_key(db, ctx.workspace_id, name)
        cfg = configs.get(name)
        providers.append(
            {
                "provider": name,
                "configured": key is not None,
                "source": source,
                "key_hint": cfg.key_hint if cfg else None,
                "updated_at": cfg.updated_at.isoformat() if cfg else None,
                "supports_embeddings": name in EMBEDDING_CATALOG,
                "supports_generation": name in GENERATION_CATALOG,
                "setup": PROVIDER_SETUP[name],
            }
        )
    ws = ctx.workspace
    configured = {p["provider"] for p in providers if p["configured"]}
    generation_available = bool(
        ws.generation_provider and ws.generation_model and ws.generation_provider in configured
    )
    return {
        "providers": providers,
        "generation": {
            "provider": ws.generation_provider,
            "model": ws.generation_model,
            "available": generation_available,
            "message": None
            if generation_available
            else "AI answers are disabled until an administrator adds an API key and selects a generation "
            "model. Without it, chat returns the most relevant cited passages instead of a generated answer.",
        },
        "embedding_defaults": {
            "provider": ws.default_embedding_provider,
            "model": ws.default_embedding_model,
            "dimensions": ws.default_embedding_dimensions,
            "available": ws.default_embedding_provider == "local"
            or ws.default_embedding_provider in configured,
        },
        "catalog": {
            "embedding": EMBEDDING_CATALOG,
            "generation": {k: {"suggested": v["suggested"]} for k, v in GENERATION_CATALOG.items()},
        },
        "platform_keys_enabled": s.platform_ai_keys_enabled,
        "can_edit": ctx.at_least(Role.ADMIN),
    }


@router.get("")
def get_ai_settings(
    ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    return _state(db, ctx)


@router.put("/credentials/{provider}")
def set_credential(
    provider: Provider,
    body: CredentialIn,
    request: Request,
    ctx: WorkspaceContext = Depends(require_role(Role.ADMIN)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    enforce(request, "ai-credentials", limit=20, window_seconds=3600, subject=str(ctx.user.id))
    key = body.api_key.strip()
    if any(ch.isspace() for ch in key):
        raise HTTPException(status_code=422, detail="API keys cannot contain whitespace.")
    cfg = db.scalar(
        select(AIProviderConfig).where(
            AIProviderConfig.workspace_id == ctx.workspace_id, AIProviderConfig.provider == provider
        )
    )
    if cfg is None:
        cfg = AIProviderConfig(
            workspace_id=ctx.workspace_id, provider=provider, encrypted_api_key="", key_hint=""
        )
        db.add(cfg)
    cfg.encrypted_api_key = encrypt_secret(key)
    cfg.key_hint = secret_hint(key)
    cfg.updated_by = ctx.user.id
    audit.record(
        db,
        "ai.credential_set",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="provider",
        target_id=provider,
        ip_address=ctx.ip,
    )
    db.commit()
    return _state(db, ctx)


@router.delete("/credentials/{provider}", status_code=status.HTTP_204_NO_CONTENT)
def delete_credential(
    provider: Provider,
    ctx: WorkspaceContext = Depends(require_role(Role.ADMIN)),
    db: Session = Depends(get_db),
) -> Response:
    cfg = db.scalar(
        select(AIProviderConfig).where(
            AIProviderConfig.workspace_id == ctx.workspace_id, AIProviderConfig.provider == provider
        )
    )
    if cfg is not None:
        db.delete(cfg)
        audit.record(
            db,
            "ai.credential_deleted",
            workspace_id=ctx.workspace_id,
            user_id=ctx.user.id,
            target_type="provider",
            target_id=provider,
            ip_address=ctx.ip,
        )
        db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/credentials/{provider}/test")
def test_credential(
    provider: Provider,
    request: Request,
    ctx: WorkspaceContext = Depends(require_role(Role.ADMIN)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Verify a key by listing models - a free, read-only call on all three providers."""
    enforce(request, "ai-test", limit=10, window_seconds=600, subject=str(ctx.user.id))
    key, source = resolve_api_key(db, ctx.workspace_id, provider)
    if not key:
        raise HTTPException(status_code=422, detail=f"No API key configured for {provider}.")
    if provider == "openai":
        url, headers = "https://api.openai.com/v1/models", {"Authorization": f"Bearer {key}"}
    elif provider == "anthropic":
        url, headers = (
            "https://api.anthropic.com/v1/models",
            {"x-api-key": key, "anthropic-version": "2023-06-01"},
        )
    else:
        url, headers = "https://generativelanguage.googleapis.com/v1beta/models", {"x-goog-api-key": key}
    from app.services import ai_providers

    try:
        with httpx.Client(timeout=15, transport=ai_providers._transport) as client:
            response = client.get(url, headers=headers)
    except httpx.HTTPError as exc:
        return {
            "ok": False,
            "provider": provider,
            "source": source,
            "message": f"Connection failed: {type(exc).__name__}",
        }
    ok = response.status_code == 200
    message = "The key is valid." if ok else f"The provider rejected the key (HTTP {response.status_code})."
    audit.record(
        db,
        "ai.credential_tested",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="provider",
        target_id=provider,
        details={"ok": ok},
        ip_address=ctx.ip,
    )
    db.commit()
    return {"ok": ok, "provider": provider, "source": source, "message": message}


@router.put("/generation")
def set_generation(
    body: GenerationIn,
    ctx: WorkspaceContext = Depends(require_role(Role.ADMIN)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    ws = db.merge(ctx.workspace)
    if body.provider is None:
        ws.generation_provider, ws.generation_model = None, None
    else:
        model = (body.model or GENERATION_CATALOG[body.provider]["suggested"][0]).strip()
        try:
            validate_generation_config(body.provider, model)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        ws.generation_provider, ws.generation_model = body.provider, model
    audit.record(
        db,
        "ai.generation_configured",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        details={"provider": ws.generation_provider, "model": ws.generation_model},
        ip_address=ctx.ip,
    )
    db.commit()
    return _state(db, ctx)


@router.put("/embedding-defaults")
def set_embedding_defaults(
    body: EmbeddingDefaultsIn,
    ctx: WorkspaceContext = Depends(require_role(Role.ADMIN)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Defaults for NEW knowledge bases only. Existing indexes change only via an explicit re-index."""
    try:
        dims = validate_embedding_config(body.provider, body.model, body.dimensions)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    ws = db.merge(ctx.workspace)
    ws.default_embedding_provider, ws.default_embedding_model, ws.default_embedding_dimensions = (
        body.provider,
        body.model,
        dims,
    )
    audit.record(
        db,
        "ai.embedding_defaults",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        details={"provider": body.provider, "model": body.model, "dimensions": dims},
        ip_address=ctx.ip,
    )
    db.commit()
    return _state(db, ctx)
