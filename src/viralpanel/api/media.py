"""Mídia protegida (S3): /media só serve arquivo com sessão ou URL assinada.

O mount estático antigo servia ``storage/`` inteira sem checagem. Agora:

- ``GET /api/media/sign?path=<relativo>`` (autenticado) devolve uma URL
  assinada com expiração (HMAC-SHA256 do caminho + expiração).
- ``GET /media/<relativo>?exp=...&sig=...`` serve o arquivo quando a
  assinatura é válida; sem assinatura válida, só com sessão ativa.
- Sem nenhuma das duas, a resposta é 403 (nunca 404, para não vazar
  existência de arquivo). Traversal (``..``) também é 403.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from viralpanel.api.auth import get_current_user, try_get_current_user
from viralpanel.config import get_settings
from viralpanel.database import get_db_session
from viralpanel.models import User

#: Validade padrão das URLs assinadas de mídia.
MEDIA_URL_TTL_SECONDS = 3600


def sign_media_path(path: str, expires_at: int, secret: str) -> str:
    """Assinatura HMAC-SHA256 de ``<caminho>:<expiração>``."""
    msg = f"{path}:{expires_at}".encode("utf-8")
    return hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def verify_media_signature(path: str, exp: int, sig: str, secret: str) -> bool:
    """Assinatura válida e dentro da validade (comparação em tempo constante)."""
    if not sig or exp < int(time.time()):
        return False
    expected = sign_media_path(path, exp, secret)
    return hmac.compare_digest(expected, sig)


def signed_media_url(path: str, ttl_seconds: int = MEDIA_URL_TTL_SECONDS) -> str:
    """URL assinada de um arquivo relativo ao storage.

    E3: com backend S3, devolve a URL pré-assinada do bucket (leitura
    direta, sem passar pela API); com backend local, a URL HMAC de
    /media, como antes.
    """
    settings = get_settings()
    if (settings.storage_backend or "local").strip().lower() == "s3":
        from viralpanel.storage import StorageManager

        url = StorageManager().presigned_url(path, ttl_seconds)
        if url:
            return url
    expires_at = int(time.time()) + ttl_seconds
    sig = sign_media_path(path, expires_at, settings.auth_secret_key)
    return f"/media/{path}?exp={expires_at}&sig={sig}"


def _resolve_storage_file(file_path: str) -> Path:
    """Caminho absoluto dentro do storage; 403 em traversal ou fora dele.

    E3: com backend S3, só verifica a existência da chave (o download é
    feito por quem serve; o /media local continua servindo só o disco).
    """
    settings = get_settings()
    if (settings.storage_backend or "local").strip().lower() == "s3":
        from viralpanel.storage import StorageManager

        if not StorageManager().key_exists(file_path):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Arquivo de mídia não encontrado.",
            )
        # Sem arquivo local: quem pediu usa a URL pré-assinada de /sign.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Backend S3: use a URL pré-assinada de /api/media/sign.",
        )
    storage_root = Path(settings.storage_dir).resolve()
    candidate = (storage_root / file_path).resolve()
    if storage_root not in candidate.parents and candidate != storage_root:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Caminho de mídia inválido.",
        )
    if not candidate.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Arquivo de mídia não encontrado.",
        )
    return candidate


#: GET /api/media/sign (incluído sob /api com auth — ver api/app.py).
sign_router = APIRouter(tags=["media"])


@sign_router.get("/media/sign")
def sign_media(
    path: str = Query(..., description="Caminho relativo dentro de storage/"),
    user: User = Depends(get_current_user),
) -> dict:
    """Devolve uma URL assinada temporária para um arquivo do storage.

    E3: com backend S3, a URL é a pré-assinada do bucket (a chave é
    verificada no backend); com backend local, a URL HMAC de /media.
    """
    settings = get_settings()
    if (settings.storage_backend or "local").strip().lower() == "s3":
        from viralpanel.storage import StorageManager

        manager = StorageManager()
        if not manager.key_exists(path):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Arquivo de mídia não encontrado.",
            )
        url = manager.presigned_url(path, MEDIA_URL_TTL_SECONDS)
        if not url:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Não foi possível gerar a URL pré-assinada.",
            )
        return {"url": url, "expires_at": int(time.time()) + MEDIA_URL_TTL_SECONDS}
    _resolve_storage_file(path)  # 404 se não existir; 403 em traversal
    expires_at = int(time.time()) + MEDIA_URL_TTL_SECONDS
    return {
        "url": signed_media_url(path),
        "expires_at": expires_at,
    }


#: GET /media/{path} (montado na raiz — ver api/app.py).
serve_router = APIRouter(tags=["media"])


@serve_router.get("/media/{file_path:path}")
def serve_media(
    request: Request,
    file_path: str,
    exp: int | None = Query(default=None),
    sig: str | None = Query(default=None),
    db: Session = Depends(get_db_session),
):
    """Serve um arquivo do storage com assinatura válida ou sessão ativa.

    Sem assinatura e sem sessão: 403 (S3). A sessão é verificada sem
    levantar 401 — o 403 é a resposta única para "não autorizado aqui".
    """
    settings = get_settings()
    authorized = False
    if exp is not None and sig is not None:
        authorized = verify_media_signature(
            file_path, exp, sig, settings.auth_secret_key
        )
    if not authorized:
        authorized = try_get_current_user(request, db) is not None
    if not authorized:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Mídia protegida: use uma URL assinada ou autentique-se.",
        )
    return FileResponse(_resolve_storage_file(file_path))
