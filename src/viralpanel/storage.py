"""Armazenamento de arquivos (E3): disco local por padrão, S3/R2 por opção.

O banco guarda a **chave do objeto** (``runs/<run_id>/assets/<arquivo>``),
não o caminho absoluto — o que permite o worker de render e o de
publicação rodarem em máquinas diferentes. Com o backend local (padrão),
a chave é o caminho relativo dentro de ``storage_dir`` e nada muda no
comportamento atual. Com ``STORAGE_BACKEND=s3``, os bytes vão para o
bucket (S3 ou R2, via endpoint customizado) e quem precisa do arquivo
em disco (FFmpeg, publicadores) materializa uma cópia local temporária
com ``materialize()``.

A limpeza por ``mtime`` após 7 dias (``cleanup_old_runs``) continua
sendo a política do backend local; com S3, a retenção é a política de
ciclo de vida do bucket — ``cleanup_old_runs`` só reconcilia o banco.
"""

import logging
import shutil
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from viralpanel.config import get_settings
from viralpanel.models import Asset

logger = logging.getLogger(__name__)


class StorageBackend(Protocol):
    """Contrato mínimo de um backend de objetos (chave -> bytes)."""

    def write_bytes(self, key: str, data: bytes) -> None: ...

    def read_bytes(self, key: str) -> bytes: ...

    def exists(self, key: str) -> bool: ...

    def delete(self, key: str) -> None: ...

    def presigned_url(self, key: str, ttl_seconds: int) -> str | None:
        """URL temporária de leitura direta; None quando não suportado."""
        ...


class LocalStorageBackend:
    """Backend local (padrão): a chave é o caminho relativo em storage/."""

    def __init__(self, base_dir: str | Path):
        self.base_dir = Path(base_dir).resolve()

    def _path(self, key: str) -> Path:
        candidate = (self.base_dir / key).resolve()
        if not candidate.is_relative_to(self.base_dir):
            raise ValueError(f"chave escapa do storage: {key!r}")
        return candidate

    def write_bytes(self, key: str, data: bytes) -> None:
        target = self._path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def read_bytes(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def presigned_url(self, key: str, ttl_seconds: int) -> str | None:
        return None  # local usa a URL assinada HMAC de /media (api/media.py)


class S3StorageBackend:
    """Backend S3-compatível (AWS S3 ou Cloudflare R2 via endpoint).

    O ``client`` pode ser injetado (testes usam um fake); sem ele, o
    boto3 é importado sob demanda — quem nunca usa S3 não precisa da
    dependência instalada. Credenciais seguem a cadeia padrão do boto3
    (env ``AWS_ACCESS_KEY_ID``/``AWS_SECRET_ACCESS_KEY``, perfil, IAM).
    """

    def __init__(
        self,
        bucket: str,
        prefix: str = "",
        endpoint_url: str | None = None,
        region: str | None = None,
        client=None,
    ):
        if not bucket:
            raise ValueError("STORAGE_S3_BUCKET é obrigatório com STORAGE_BACKEND=s3.")
        self.bucket = bucket
        self.prefix = (prefix or "").strip("/")
        self.client = client if client is not None else self._build_client(
            endpoint_url, region
        )

    @staticmethod
    def _build_client(endpoint_url: str | None, region: str | None):
        try:
            import boto3
        except ImportError as exc:
            raise RuntimeError(
                "STORAGE_BACKEND=s3 exige o pacote boto3 instalado "
                "(pip install boto3)."
            ) from exc
        return boto3.client(
            "s3", endpoint_url=endpoint_url, region_name=region
        )

    def _full_key(self, key: str) -> str:
        clean = key.lstrip("/")
        return f"{self.prefix}/{clean}" if self.prefix else clean

    def write_bytes(self, key: str, data: bytes) -> None:
        self.client.put_object(Bucket=self.bucket, Key=self._full_key(key), Body=data)

    def read_bytes(self, key: str) -> bytes:
        resp = self.client.get_object(Bucket=self.bucket, Key=self._full_key(key))
        return resp["Body"].read()

    def exists(self, key: str) -> bool:
        try:
            self.client.head_object(Bucket=self.bucket, Key=self._full_key(key))
            return True
        except Exception:  # noqa: BLE001 - qualquer erro = "não existe p/ o chamador"
            return False

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=self._full_key(key))

    def presigned_url(self, key: str, ttl_seconds: int) -> str | None:
        try:
            return self.client.generate_presigned_url(
                "get_object",
                Params={"Bucket": self.bucket, "Key": self._full_key(key)},
                ExpiresIn=ttl_seconds,
            )
        except Exception as exc:  # noqa: BLE001 - sem URL direta: o /media cobre
            logger.warning("Falha ao gerar URL pré-assinada S3: %s", exc)
            return None


def build_backend(settings=None) -> StorageBackend:
    """Backend escolhido por ``STORAGE_BACKEND`` (local | s3)."""
    settings = settings or get_settings()
    backend = (settings.storage_backend or "local").strip().lower()
    if backend == "local":
        return LocalStorageBackend(settings.storage_dir)
    if backend == "s3":
        return S3StorageBackend(
            bucket=settings.storage_s3_bucket or "",
            prefix=settings.storage_s3_prefix or "",
            endpoint_url=settings.storage_s3_endpoint_url,
            region=settings.storage_s3_region,
        )
    raise ValueError(
        f"STORAGE_BACKEND inválido: {backend!r} (use 'local' ou 's3')."
    )


class StorageManager:
    def __init__(
        self,
        base_dir: str | Path | None = None,
        backend: StorageBackend | None = None,
    ):
        self.base_dir = Path(base_dir or get_settings().storage_dir).resolve()
        self.backend = backend or build_backend()

    @property
    def runs_dir(self) -> Path:
        return self.base_dir / "runs"

    def _safe(self, path: Path) -> Path:
        resolved = path.resolve()
        if not resolved.is_relative_to(self.base_dir):
            raise ValueError(f"path escapes storage dir: {path}")
        return resolved

    def get_run_dir(self, run_id: str) -> Path:
        run_dir = self._safe(self.runs_dir / run_id / "assets")
        run_dir.mkdir(parents=True, exist_ok=True)
        return run_dir

    def save_bytes(self, run_id: str, filename: str, data: bytes) -> Path:
        target = self._safe(self.get_run_dir(run_id) / filename)
        target.write_bytes(data)
        return target

    # -- E3: chaves de objeto e materialização -------------------------

    @staticmethod
    def object_key_for(run_id: str, filename: str) -> str:
        """Chave de objeto de um arquivo de run (o que vai no banco)."""
        return f"runs/{run_id}/assets/{filename}"

    def upload_file(self, local_path: str | Path, key: str) -> str:
        """Envia um arquivo local para o backend e devolve a chave."""
        data = Path(local_path).read_bytes()
        self.backend.write_bytes(key, data)
        return key

    def key_exists(self, key: str) -> bool:
        return self.backend.exists(key)

    def presigned_url(self, key: str, ttl_seconds: int = 3600) -> str | None:
        """URL direta de leitura (S3) ou None (local: usar /media)."""
        return self.backend.presigned_url(key, ttl_seconds)

    def materialize(self, file_path: str, dest_dir: str | Path | None = None) -> Path:
        """Devolve um caminho local legível para um ``Asset.file_path``.

        Backend local: o próprio caminho (absoluto ou relativo ao
        storage). Backend S3: baixa a chave para um diretório temporário
        e devolve o caminho da cópia — FFmpeg e publicadores sempre
        trabalham com arquivo local.
        """
        path = Path(file_path)
        if isinstance(self.backend, LocalStorageBackend):
            if path.is_absolute():
                return path
            return self._safe(self.base_dir / file_path)
        # S3: file_path é a chave do objeto.
        dest = Path(dest_dir) if dest_dir else Path(tempfile.mkdtemp(prefix="viralpanel-s3-"))
        dest.mkdir(parents=True, exist_ok=True)
        local = dest / Path(file_path).name
        local.write_bytes(self.backend.read_bytes(file_path))
        return local

    def cleanup_old_runs(self, days_retention: int = 7, db: Session | None = None) -> int:
        removed_dirs: list[Path] = []
        if self.runs_dir.exists():
            cutoff = time.time() - days_retention * 86400
            for d in self.runs_dir.iterdir():
                if d.is_dir() and d.stat().st_mtime < cutoff:
                    safe_dir = self._safe(d)
                    shutil.rmtree(safe_dir)
                    removed_dirs.append(safe_dir)

        if db is not None:
            self._reconcile_purged_assets(db=db, removed_dirs=removed_dirs)

        return len(removed_dirs)

    def _reconcile_purged_assets(self, db: Session, removed_dirs: list[Path]) -> None:
        try:
            assets = db.scalars(
                select(Asset).where(Asset.status.is_distinct_from("purged"))
            ).all()
            now = datetime.now(timezone.utc)
            updated = False

            for asset in assets:
                if not asset.file_path:
                    continue
                path = Path(asset.file_path)
                if not path.is_absolute():
                    continue
                try:
                    resolved = path.resolve()
                except OSError:
                    continue
                if not resolved.is_relative_to(self.base_dir):
                    continue

                in_removed_dir = any(resolved.is_relative_to(rd) for rd in removed_dirs)
                if in_removed_dir or not resolved.exists():
                    asset.status = "purged"
                    asset.purged_at = now
                    updated = True

            if updated:
                db.commit()
        except Exception as exc:
            db.rollback()
            logger.warning("Failed to update purged asset lifecycle in database: %s", exc)
