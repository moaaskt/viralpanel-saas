"""Conexões de rede por canal (M2): tokens cifrados, renovação centralizada.

Os publicadores recebem a conexão do canal por parâmetro (nunca os tokens
globais do ``.env`` quando há canal). Nenhum token aparece em log nem na
API: as respostas da API expõem só ``has_access_token`` e os últimos 4
caracteres do token de acesso.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from viralpanel.config import get_settings
from viralpanel.models import Connection
from viralpanel.publishing.crypto import decrypt_token, encrypt_token
from viralpanel.publishing.facebook import FacebookPublisher
from viralpanel.publishing.instagram import InstagramPublisher
from viralpanel.publishing.tiktok import TikTokPublisher
from viralpanel.publishing.youtube import YouTubePublisher

logger = logging.getLogger(__name__)

#: Plataformas com renovação centralizada por refresh_token (M2).
REFRESHABLE_PLATFORMS = ("youtube", "tiktok")

YOUTUBE_TOKEN_URL = "https://oauth2.googleapis.com/token"
TIKTOK_TOKEN_URL = "https://open.tiktokapis.com/v2/oauth/token/"


def token_last4(token: str | None) -> str | None:
    """Últimos 4 caracteres de um token (para exibição na API, sem vazar)."""
    if not token:
        return None
    return token[-4:]


def get_connection(
    db: Session, channel_id: str, platform: str
) -> Connection | None:
    """Conexão de (canal, plataforma), ou None."""
    return db.scalar(
        select(Connection).where(
            Connection.channel_id == channel_id,
            Connection.platform == platform.strip().lower(),
        )
    )


def list_connections(db: Session, channel_id: str) -> list[Connection]:
    """Todas as conexões de um canal, ordenadas por plataforma."""
    return db.scalars(
        select(Connection)
        .where(Connection.channel_id == channel_id)
        .order_by(Connection.platform)
    ).all()


def upsert_connection(
    db: Session,
    *,
    channel_id: str,
    platform: str,
    access_token: str | None = None,
    refresh_token: str | None = None,
    expires_at: datetime | None = None,
    scope: str | None = None,
    account_id: str | None = None,
) -> Connection:
    """Cria ou atualiza a conexão de (canal, plataforma).

    Os tokens são cifrados antes de persistir. Só os campos enviados
    mudam; um token não enviado mantém o valor anterior. O status vira
    ``expired`` quando ``expires_at`` já passou.
    """
    platform = platform.strip().lower()
    conn = get_connection(db, channel_id, platform)
    if conn is None:
        conn = Connection(channel_id=channel_id, platform=platform)
        db.add(conn)
    if access_token is not None:
        conn.access_token = encrypt_token(access_token)
    if refresh_token is not None:
        conn.refresh_token = encrypt_token(refresh_token)
    if expires_at is not None:
        conn.expires_at = expires_at
    if scope is not None:
        conn.scope = scope
    if account_id is not None:
        conn.account_id = account_id
    if conn.expires_at is not None and conn.expires_at <= datetime.now(timezone.utc):
        conn.status = "expired"
    elif conn.status == "expired" and conn.access_token:
        conn.status = "active"
    db.commit()
    db.refresh(conn)
    return conn


def connection_tokens(conn: Connection) -> tuple[str | None, str | None]:
    """(access_token, refresh_token) decifrados — só em memória, nunca em log."""
    return decrypt_token(conn.access_token), decrypt_token(conn.refresh_token)


def _post_token_refresh(url: str, payload: dict, opener=None) -> dict:
    """POST urlencoded p/ renovação de token; devolve o JSON da resposta."""
    opener = opener or urllib.request.urlopen
    data = urllib.parse.urlencode(payload).encode("utf-8")
    request = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/x-www-form-urlencoded"}
    )
    with opener(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def refresh_connection(
    db: Session, conn: Connection, opener=None
) -> bool:
    """Renovação centralizada do token de acesso (M2).

    YouTube e TikTok renovam por refresh_token; Facebook/Instagram não
    têm renovação centralizada (ver X5: token de longa duração) e voltam
    como expirados. Sucesso persiste o novo token cifrado; falha marca
    ``status = error`` sem apagar o refresh_token.
    """
    access_token, refresh_token = connection_tokens(conn)
    if not refresh_token:
        logger.warning(
            "Conexão %s/%s sem refresh_token: marcada como expirada.",
            conn.channel_id, conn.platform,
        )
        conn.status = "expired"
        db.commit()
        return False
    settings = get_settings()
    try:
        if conn.platform == "youtube":
            payload = {
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_id": settings.youtube_client_id or "",
                "client_secret": settings.youtube_client_secret or "",
            }
            data = _post_token_refresh(YOUTUBE_TOKEN_URL, payload, opener=opener)
        elif conn.platform == "tiktok":
            payload = {
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_key": settings.tiktok_client_key or "",
                "client_secret": settings.tiktok_client_secret or "",
            }
            data = _post_token_refresh(TIKTOK_TOKEN_URL, payload, opener=opener)
        else:
            logger.warning(
                "Conexão %s/%s não tem renovação centralizada: marcada como expirada.",
                conn.channel_id, conn.platform,
            )
            conn.status = "expired"
            db.commit()
            return False
    except (urllib.error.URLError, OSError, ValueError, KeyError) as exc:
        logger.warning(
            "Falha ao renovar token %s/%s: %s", conn.channel_id, conn.platform, exc
        )
        conn.status = "error"
        db.commit()
        return False

    new_access = data.get("access_token")
    if not new_access:
        logger.warning(
            "Renovação %s/%s sem access_token na resposta.", conn.channel_id, conn.platform
        )
        conn.status = "error"
        db.commit()
        return False
    conn.access_token = encrypt_token(new_access)
    if data.get("refresh_token"):
        conn.refresh_token = encrypt_token(data["refresh_token"])
    expires_in = data.get("expires_in")
    if expires_in:
        conn.expires_at = datetime.now(timezone.utc) + timedelta(seconds=int(expires_in))
    if data.get("scope"):
        conn.scope = str(data["scope"])
    conn.status = "active"
    db.commit()
    logger.info("Token renovado %s/%s.", conn.channel_id, conn.platform)
    return True


def mark_connection_expired(
    db: Session, channel_id: str, platform: str, notifier=None
) -> Connection | None:
    """Marca a conexão (canal, plataforma) como expirada (X3/X5).

    Chamado quando um publicador devolve erro de token expirado (Meta
    190, Google invalid_grant, TikTok 401): a conexão sai do caminho
    das próximas publicações e o dono do canal é alertado (Telegram,
    quando há notifier). Não apaga tokens — a reconexão é manual.
    Devolve a conexão marcada, ou None quando não existe.
    """
    conn = get_connection(db, channel_id, platform)
    if conn is None:
        return None
    if conn.status == "expired":
        return conn
    conn.status = "expired"
    db.commit()
    logger.warning(
        "Conexão expirada por erro de token: canal %s, plataforma %s.",
        channel_id, platform,
    )
    if notifier is not None:
        try:
            notifier.notify_error(
                f"conexao-{channel_id}-{platform}",
                "connection_expired",
                f"Token da plataforma {platform} do canal {channel_id} "
                "expirou ou foi revogado; reconectar o canal.",
            )
        except Exception:
            logger.warning("Falha ao notificar expiração de conexão.")
    return conn


def mark_expired_connections(db: Session, notifier=None) -> list[Connection]:
    """Marca como expiradas as conexões com expires_at passado (M2).

    Tenta renovar as que têm refresh_token (YouTube/TikTok); as demais
    viram ``expired`` e geram alerta (log + Telegram, quando houver
    notifier). Devolve as conexões marcadas como expiradas.
    """
    now = datetime.now(timezone.utc)
    expired: list[Connection] = []
    stale = db.scalars(
        select(Connection).where(
            Connection.status == "active",
            Connection.expires_at.is_not(None),
            Connection.expires_at <= now,
        )
    ).all()
    for conn in stale:
        _, refresh_token = connection_tokens(conn)
        renewed = False
        if refresh_token and conn.platform in REFRESHABLE_PLATFORMS:
            renewed = refresh_connection(db, conn)
        if not renewed and conn.status == "active":
            conn.status = "expired"
            db.commit()
        if conn.status == "expired":
            expired.append(conn)
            logger.warning(
                "Conexão expirada: canal %s, plataforma %s.",
                conn.channel_id, conn.platform,
            )
            if notifier is not None:
                try:
                    notifier.notify_error(
                        f"conexao-{conn.channel_id}-{conn.platform}",
                        "connection_expired",
                        f"Token da plataforma {conn.platform} do canal "
                        f"{conn.channel_id} expirou; reconectar o canal.",
                    )
                except Exception:
                    logger.warning("Falha ao notificar expiração de conexão.")
    return expired


def build_publishers_for_channel(
    db: Session, channel_id: str, notifier=None
) -> dict:
    """Publicadores do canal, com os tokens da conexão de cada plataforma.

    Conexão expirada é renovada (YouTube/TikTok) ou pulada com alerta;
    plataforma sem conexão utilizável não entra no dict (o pipeline
    publica só onde há credencial do canal).
    """
    mark_expired_connections(db, notifier=notifier)
    publishers: dict = {}
    for conn in list_connections(db, channel_id):
        if conn.status != "active":
            continue
        access_token, refresh_token = connection_tokens(conn)
        if not access_token and not refresh_token:
            continue
        expires_ts = conn.expires_at.timestamp() if conn.expires_at else None
        try:
            if conn.platform == "tiktok":
                publishers["tiktok"] = TikTokPublisher(
                    access_token=access_token,
                    refresh_token=refresh_token,
                    expires_at=expires_ts,
                )
            elif conn.platform == "youtube":
                publishers["youtube"] = YouTubePublisher(
                    access_token=access_token,
                    refresh_token=refresh_token,
                    expires_at=expires_ts,
                )
            elif conn.platform == "instagram":
                publishers["instagram"] = InstagramPublisher(
                    access_token=access_token, account_id=conn.account_id
                )
            elif conn.platform == "facebook":
                publishers["facebook"] = FacebookPublisher(
                    access_token=access_token, page_id=conn.account_id
                )
        except Exception as exc:
            logger.warning(
                "Não foi possível montar publicador %s do canal %s: %s",
                conn.platform, channel_id, exc,
            )
    return publishers
