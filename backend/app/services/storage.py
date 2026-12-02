"""Private document storage backends.

* ``database`` (default) - bytes in the ``file_blobs`` table. Persistent on any PostgreSQL host,
  including Render's free tier, whose web-service filesystem is ephemeral.
* ``local`` - a private directory on disk (local development / Docker volume).
* ``s3`` - any S3-compatible private bucket (AWS S3, Cloudflare R2, Backblaze B2, MinIO).

Storage keys are generated server-side (``<workspace>/<document>/<version>``); user-supplied file
names never touch the filesystem, which rules out path traversal.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Protocol

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import FileBlob


class StorageError(Exception):
    pass


def make_storage_key(workspace_id: uuid.UUID, document_id: uuid.UUID, version_id: uuid.UUID) -> str:
    return f"{workspace_id}/{document_id}/{version_id}"


class Storage(Protocol):
    name: str

    def put(self, db: Session, key: str, workspace_id: uuid.UUID, data: bytes) -> None: ...

    def get(self, db: Session, key: str) -> bytes: ...

    def delete(self, db: Session, key: str) -> None: ...

    def presigned_url(self, key: str, filename: str, inline: bool, mime_type: str) -> str | None: ...


class DatabaseStorage:
    name = "database"

    def put(self, db: Session, key: str, workspace_id: uuid.UUID, data: bytes) -> None:
        db.add(FileBlob(storage_key=key, workspace_id=workspace_id, content=data, size_bytes=len(data)))

    def get(self, db: Session, key: str) -> bytes:
        content = db.scalar(select(FileBlob.content).where(FileBlob.storage_key == key))
        if content is None:
            raise StorageError("Stored file not found")
        return bytes(content)

    def delete(self, db: Session, key: str) -> None:
        db.execute(delete(FileBlob).where(FileBlob.storage_key == key))

    def presigned_url(self, key: str, filename: str, inline: bool, mime_type: str) -> str | None:
        return None


class LocalStorage:
    name = "local"

    def __init__(self, root: str) -> None:
        self.root = Path(root).resolve()

    def _path(self, key: str) -> Path:
        parts = key.split("/")
        if len(parts) != 3:
            raise StorageError("Invalid storage key")
        for part in parts:
            uuid.UUID(part)  # keys are always three UUIDs; anything else is rejected
        path = (self.root / Path(*parts)).resolve()
        if not path.is_relative_to(self.root):
            raise StorageError("Invalid storage key")
        return path

    def put(self, db: Session, key: str, workspace_id: uuid.UUID, data: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(path)

    def get(self, db: Session, key: str) -> bytes:
        path = self._path(key)
        if not path.exists():
            raise StorageError("Stored file not found")
        return path.read_bytes()

    def delete(self, db: Session, key: str) -> None:
        path = self._path(key)
        path.unlink(missing_ok=True)

    def presigned_url(self, key: str, filename: str, inline: bool, mime_type: str) -> str | None:
        return None


class S3Storage:
    name = "s3"

    def __init__(self) -> None:
        import boto3
        from botocore.config import Config

        s = get_settings()
        self.bucket = s.object_storage_bucket
        self.client = boto3.client(
            "s3",
            endpoint_url=s.object_storage_endpoint or None,
            aws_access_key_id=s.object_storage_access_key,
            aws_secret_access_key=s.object_storage_secret_key,
            region_name=s.object_storage_region,
            config=Config(signature_version="s3v4", retries={"max_attempts": 3, "mode": "standard"}),
        )
        self.ttl = s.download_url_ttl_seconds

    def put(self, db: Session, key: str, workspace_id: uuid.UUID, data: bytes) -> None:
        try:
            self.client.put_object(
                Bucket=self.bucket, Key=key, Body=data, ContentType="application/octet-stream"
            )
        except Exception as exc:  # botocore raises many types
            raise StorageError(f"Object storage upload failed: {type(exc).__name__}") from exc

    def get(self, db: Session, key: str) -> bytes:
        try:
            obj = self.client.get_object(Bucket=self.bucket, Key=key)
            return bytes(obj["Body"].read())
        except Exception as exc:
            raise StorageError(f"Object storage download failed: {type(exc).__name__}") from exc

    def delete(self, db: Session, key: str) -> None:
        try:
            self.client.delete_object(Bucket=self.bucket, Key=key)
        except Exception as exc:
            raise StorageError(f"Object storage delete failed: {type(exc).__name__}") from exc

    def presigned_url(self, key: str, filename: str, inline: bool, mime_type: str) -> str | None:
        disposition = "inline" if inline else "attachment"
        safe_name = filename.replace('"', "").replace("\r", "").replace("\n", "")
        return str(
            self.client.generate_presigned_url(
                "get_object",
                Params={
                    "Bucket": self.bucket,
                    "Key": key,
                    "ResponseContentDisposition": f'{disposition}; filename="{safe_name}"',
                    "ResponseContentType": mime_type,
                },
                ExpiresIn=self.ttl,
            )
        )


_instances: dict[str, Storage] = {}


def get_storage(name: str | None = None) -> Storage:
    backend = name or get_settings().storage_backend
    if backend not in _instances:
        if backend == "database":
            _instances[backend] = DatabaseStorage()
        elif backend == "local":
            _instances[backend] = LocalStorage(get_settings().local_storage_path)
        elif backend == "s3":
            _instances[backend] = S3Storage()
        else:
            raise StorageError(f"Unknown storage backend {backend!r}")
    return _instances[backend]
