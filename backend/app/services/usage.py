"""Usage tracking and quota enforcement (billing foundations - no payment processing)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Document, DocumentVersion, UsageRecord

DOCUMENT_PROCESSED = "document_processed"
EMBEDDING_TOKENS = "embedding_tokens"
GENERATION_INPUT_TOKENS = "generation_input_tokens"
GENERATION_OUTPUT_TOKENS = "generation_output_tokens"
CHAT_REQUEST = "chat_request"
SEARCH_REQUEST = "search_request"


class QuotaExceededError(Exception):
    def __init__(self, metric: str, message: str) -> None:
        super().__init__(message)
        self.metric = metric
        self.message = message


def record_usage(
    db: Session,
    workspace_id: uuid.UUID,
    kind: str,
    quantity: int,
    *,
    user_id: uuid.UUID | None = None,
    provider: str | None = None,
    model: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    if quantity <= 0:
        return
    db.add(
        UsageRecord(
            workspace_id=workspace_id,
            user_id=user_id,
            kind=kind,
            quantity=quantity,
            provider=provider,
            model=model,
            details=details or {},
        )
    )


def _start_of_day() -> datetime:
    now = datetime.now(UTC)
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def _start_of_month() -> datetime:
    return _start_of_day().replace(day=1)


def _sum_usage(db: Session, workspace_id: uuid.UUID, kinds: list[str], since: datetime) -> int:
    value = db.scalar(
        select(func.coalesce(func.sum(UsageRecord.quantity), 0)).where(
            UsageRecord.workspace_id == workspace_id,
            UsageRecord.kind.in_(kinds),
            UsageRecord.created_at >= since,
        )
    )
    return int(value or 0)


def storage_bytes(db: Session, workspace_id: uuid.UUID) -> int:
    value = db.scalar(
        select(func.coalesce(func.sum(DocumentVersion.size_bytes), 0)).where(
            DocumentVersion.workspace_id == workspace_id
        )
    )
    return int(value or 0)


def document_count(db: Session, workspace_id: uuid.UUID) -> int:
    return int(db.scalar(select(func.count(Document.id)).where(Document.workspace_id == workspace_id)) or 0)


@dataclass
class Metric:
    key: str
    label: str
    used: int
    limit: int
    unit: str
    period: str

    def as_dict(self, warning_ratio: float) -> dict[str, Any]:
        ratio = (self.used / self.limit) if self.limit > 0 else 0.0
        return {
            "key": self.key,
            "label": self.label,
            "used": self.used,
            "limit": self.limit,
            "unit": self.unit,
            "period": self.period,
            "ratio": round(ratio, 4),
            "warning": ratio >= warning_ratio,
            "exceeded": self.limit > 0 and self.used >= self.limit,
        }


def usage_metrics(db: Session, workspace_id: uuid.UUID) -> list[Metric]:
    s = get_settings()
    month, day = _start_of_month(), _start_of_day()
    return [
        Metric(
            "storage",
            "Storage",
            storage_bytes(db, workspace_id),
            s.quota_storage_mb * 1024 * 1024,
            "bytes",
            "total",
        ),
        Metric(
            "documents",
            "Documents",
            document_count(db, workspace_id),
            s.quota_documents,
            "documents",
            "total",
        ),
        Metric(
            "chat_requests",
            "Chat requests",
            _sum_usage(db, workspace_id, [CHAT_REQUEST], day),
            s.quota_chat_requests_per_day,
            "requests",
            "day",
        ),
        Metric(
            "embedding_tokens",
            "Embedding tokens",
            _sum_usage(db, workspace_id, [EMBEDDING_TOKENS], month),
            s.quota_embedding_tokens_per_month,
            "tokens",
            "month",
        ),
        Metric(
            "generation_tokens",
            "AI generation tokens",
            _sum_usage(db, workspace_id, [GENERATION_INPUT_TOKENS, GENERATION_OUTPUT_TOKENS], month),
            s.quota_generation_tokens_per_month,
            "tokens",
            "month",
        ),
    ]


def usage_summary(db: Session, workspace_id: uuid.UUID) -> dict[str, Any]:
    s = get_settings()
    metrics = [m.as_dict(s.usage_warning_ratio) for m in usage_metrics(db, workspace_id)]
    month = _start_of_month()
    totals = {
        "documents_processed_month": _sum_usage(db, workspace_id, [DOCUMENT_PROCESSED], month),
        "search_requests_month": _sum_usage(db, workspace_id, [SEARCH_REQUEST], month),
        "chat_requests_month": _sum_usage(db, workspace_id, [CHAT_REQUEST], month),
    }
    return {
        "metrics": metrics,
        "totals": totals,
        "warning_ratio": s.usage_warning_ratio,
        "billing": {
            "configured": False,
            "message": "Billing and payments are a future integration. Usage is tracked against "
            "configurable quotas only; no payment processing is performed.",
        },
    }


def check_upload_quota(
    db: Session, workspace_id: uuid.UUID, incoming_bytes: int, incoming_files: int
) -> None:
    s = get_settings()
    limit_bytes = s.quota_storage_mb * 1024 * 1024
    if storage_bytes(db, workspace_id) + incoming_bytes > limit_bytes:
        raise QuotaExceededError(
            "storage", f"Workspace storage quota of {s.quota_storage_mb} MB would be exceeded."
        )
    if document_count(db, workspace_id) + incoming_files > s.quota_documents:
        raise QuotaExceededError(
            "documents", f"Workspace document quota of {s.quota_documents} would be exceeded."
        )


def check_chat_quota(db: Session, workspace_id: uuid.UUID) -> None:
    s = get_settings()
    if _sum_usage(db, workspace_id, [CHAT_REQUEST], _start_of_day()) >= s.quota_chat_requests_per_day:
        raise QuotaExceededError(
            "chat_requests", f"Daily chat request quota of {s.quota_chat_requests_per_day} reached."
        )


def check_generation_quota(db: Session, workspace_id: uuid.UUID) -> None:
    s = get_settings()
    used = _sum_usage(
        db, workspace_id, [GENERATION_INPUT_TOKENS, GENERATION_OUTPUT_TOKENS], _start_of_month()
    )
    if used >= s.quota_generation_tokens_per_month:
        raise QuotaExceededError("generation_tokens", "Monthly AI generation token quota reached.")


def check_embedding_quota(db: Session, workspace_id: uuid.UUID, estimated_tokens: int) -> None:
    s = get_settings()
    used = _sum_usage(db, workspace_id, [EMBEDDING_TOKENS], _start_of_month())
    if used + estimated_tokens > s.quota_embedding_tokens_per_month:
        raise QuotaExceededError("embedding_tokens", "Monthly embedding token quota would be exceeded.")
