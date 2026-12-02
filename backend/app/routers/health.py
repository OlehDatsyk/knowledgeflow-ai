"""Liveness and readiness probes."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app import __version__
from app.config import get_settings
from app.db import get_db
from app.models import Job, WorkerHeartbeat

router = APIRouter(prefix="/api/health", tags=["health"])


@router.get("")
def liveness() -> dict[str, str]:
    return {"status": "ok", "version": __version__}


@router.get("/ready")
def readiness(db: Session = Depends(get_db)) -> JSONResponse:
    s = get_settings()
    checks: dict[str, Any] = {}
    healthy = True
    try:
        db.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception as exc:
        checks["database"] = f"error: {type(exc).__name__}"
        return JSONResponse({"status": "unavailable", "checks": checks}, status_code=503)
    try:
        version = db.scalar(text("SELECT extversion FROM pg_extension WHERE extname = 'vector'"))
        # A real vector operation proves the extension works, not just that it is installed.
        distance = db.scalar(text("SELECT '[1,0,0]'::vector <=> '[0,1,0]'::vector"))
        checks["pgvector"] = {"version": version, "cosine_check": round(float(distance), 3)}
    except Exception as exc:
        checks["pgvector"] = f"error: {type(exc).__name__}"
        healthy = False
    try:
        checks["migration"] = db.scalar(text("SELECT version_num FROM alembic_version"))
    except Exception:
        checks["migration"] = "missing"
        healthy = False
    cutoff = datetime.now(UTC) - timedelta(minutes=2)
    alive = db.scalar(select(func.count()).where(WorkerHeartbeat.last_seen >= cutoff)) or 0
    queued = db.scalar(select(func.count()).where(Job.status == "queued")) or 0
    running = db.scalar(select(func.count()).where(Job.status == "running")) or 0
    checks["worker"] = {
        "alive": int(alive),
        "embedded": s.embedded_worker,
        "queued_jobs": int(queued),
        "running_jobs": int(running),
    }
    checks["storage_backend"] = s.storage_backend
    db.rollback()
    return JSONResponse(
        {"status": "ok" if healthy else "degraded", "checks": checks}, status_code=200 if healthy else 503
    )
