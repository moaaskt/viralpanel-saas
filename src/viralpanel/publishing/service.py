import logging
import socket
import urllib.error
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from viralpanel.config import get_settings
from viralpanel.idempotency import IdempotencyManager
from viralpanel.models import Asset, Publication, Script
from viralpanel.storage import StorageManager
from viralpanel.publishing.auth import PlatformCredentials
from viralpanel.publishing.base import BasePublisher, MockPublisher, PublicationResult
from viralpanel.publishing.facebook import FacebookPublisher
from viralpanel.publishing.instagram import InstagramPublisher
from viralpanel.publishing.metadata import MetadataGenerator, PostMetadata, with_broll_credits
from viralpanel.publishing.record import publication_context
from viralpanel.publishing.tiktok import TikTokPublisher
from viralpanel.publishing.youtube import YouTubePublisher
from viralpanel.telegram.notifier import TelegramNotifier

logger = logging.getLogger(__name__)

KNOWN_PLATFORMS = frozenset({"tiktok", "instagram", "facebook", "youtube"})
BLOCKING_PUBLICATION_STATUSES = ("published", "pending_reconciliation")
PUBLICATION_LOCK_TTL_SECONDS = 3600


def _clean_hashtags(tags: object) -> list[str]:
    cleaned: list[str] = []
    if isinstance(tags, (list, tuple)):
        for tag in tags:
            text = str(tag).lstrip("#").strip()
            if text:
                cleaned.append(text)
    return cleaned


def _metadata_from_profile(script: Script, platform: str) -> PostMetadata | None:
    """Metadados por plataforma salvos pelo roteirista (script.metadata_json['profile']).

    O roteirista do perfil (Zunto) já gera título/descrição/caption/hashtags por
    plataforma; usar o que foi salvo (e aprovado) em vez de regenerar.
    Retorna None quando não há metadados salvos — o gerador é usado então.
    """
    profile_data = (script.metadata_json or {}).get("profile") or {}
    meta = (profile_data.get("metadata") or {}).get(platform)
    if not isinstance(meta, dict):
        return None
    caption = str(meta.get("caption") or meta.get("description") or "").strip()
    # O hook do perfil salvo tem precedência sobre o hook da linha Script:
    # os metadados salvos (e aprovados) são a fonte de verdade por plataforma.
    title = str(
        meta.get("title") or profile_data.get("hook") or script.hook or caption
    ).strip()[:120]
    description = str(meta.get("description") or caption).strip()
    hashtags = _clean_hashtags(meta.get("hashtags"))
    if not caption and not title:
        return None
    hash_str = " ".join(f"#{tag}" for tag in hashtags)
    formatted = caption
    if hash_str and hash_str not in formatted:
        formatted = f"{formatted} {hash_str}".strip()
    return PostMetadata(
        platform=platform,
        title=title or "Você não sabia. Agora sabe.",
        description=description,
        hashtags=hashtags,
        formatted_caption=formatted,
    )


def _normalize_platform_name(platform: str) -> str:
    plat = platform.strip().lower()
    if plat in ("reels", "insta"):
        return "instagram"
    if plat in ("fb", "facebook_pages"):
        return "facebook"
    if plat in ("shorts", "yt"):
        return "youtube"
    return plat


def _is_uncertain_timeout(exc: BaseException) -> bool:
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return True
    if isinstance(exc, urllib.error.URLError) and isinstance(
        exc.reason, (TimeoutError, socket.timeout)
    ):
        return True
    return False


def _get_dialect_name(db: Session) -> str:
    try:
        bind = db.get_bind()
        if bind is not None and getattr(bind, "dialect", None) is not None:
            return str(bind.dialect.name).lower()
    except Exception:
        pass
    bind_attr = getattr(db, "bind", None)
    if bind_attr is not None and getattr(bind_attr, "dialect", None) is not None:
        return str(bind_attr.dialect.name).lower()
    return ""


class PublishingService:
    """Orquestra a publicação multiplataforma (TikTok, Instagram Reels, YouTube Shorts)."""

    def __init__(
        self,
        publishers: dict[str, BasePublisher] | None = None,
        metadata_generator: MetadataGenerator | None = None,
        notifier: TelegramNotifier | None = None,
        locker: IdempotencyManager | None = None,
        storage: StorageManager | None = None,
    ):
        self.metadata_generator = metadata_generator or MetadataGenerator()
        self.notifier = notifier
        self._locker = locker
        self.storage = storage or StorageManager()
        self.publishers = (
            publishers if publishers is not None else self._build_default_publishers()
        )

    def _get_locker(self, locker: IdempotencyManager | None = None) -> IdempotencyManager:
        if locker is not None:
            return locker
        if self._locker is None:
            self._locker = IdempotencyManager()
        return self._locker

    def _build_default_publishers(self) -> dict[str, BasePublisher]:
        settings = get_settings()
        creds = PlatformCredentials.from_settings()
        pubs: dict[str, BasePublisher] = {}

        if settings.pipeline_mock_mode:
            pubs["tiktok"] = (
                TikTokPublisher()
                if creds.is_platform_configured("tiktok")
                else MockPublisher("tiktok")
            )
            pubs["instagram"] = (
                InstagramPublisher()
                if creds.is_platform_configured("instagram")
                else MockPublisher("instagram")
            )
            pubs["facebook"] = (
                FacebookPublisher(
                    access_token=creds.facebook_page_access_token,
                    page_id=creds.facebook_page_id,
                )
                if creds.is_platform_configured("facebook")
                else MockPublisher("facebook")
            )
            pubs["youtube"] = (
                YouTubePublisher()
                if creds.is_platform_configured("youtube")
                else MockPublisher("youtube")
            )
            return pubs

        if creds.is_platform_configured("tiktok"):
            pubs["tiktok"] = TikTokPublisher()
        if creds.is_platform_configured("instagram"):
            pubs["instagram"] = InstagramPublisher()
        if creds.is_platform_configured("facebook"):
            pubs["facebook"] = FacebookPublisher(
                access_token=creds.facebook_page_access_token,
                page_id=creds.facebook_page_id,
            )
        if creds.is_platform_configured("youtube"):
            pubs["youtube"] = YouTubePublisher()

        if not pubs:
            raise ValueError(
                "At least one publishing platform must be configured when PIPELINE_MOCK_MODE=false"
            )

        return pubs

    def _resolve_target_platforms(
        self, platforms: list[str] | None, publishers: dict | None = None
    ) -> list[str]:
        publishers = publishers if publishers is not None else self.publishers
        if platforms is None:
            return list(publishers.keys())

        resolved: list[str] = []
        seen: set[str] = set()
        for raw in platforms:
            if not isinstance(raw, str) or not raw.strip():
                raise ValueError(f"Nome de plataforma inválido: {raw!r}")
            plat = _normalize_platform_name(raw)
            if plat not in publishers and plat not in KNOWN_PLATFORMS:
                raise ValueError(f"Plataforma desconhecida: {plat}")
            if plat in publishers and plat not in seen:
                seen.add(plat)
                resolved.append(plat)
        return resolved

    def publish_asset(
        self,
        db: Session,
        asset: Asset,
        script: Script,
        scheduled_for: datetime | None = None,
        platforms: list[str] | None = None,
        locker: IdempotencyManager | None = None,
        schedule: dict[str, datetime] | None = None,
        channel_id: str | None = None,
    ) -> list[Publication]:
        """Publica (ou agenda) o asset nas plataformas-alvo.

        ``schedule`` dá um horário por plataforma (slots do perfil): cada
        plataforma é agendada no seu próprio horário e nunca há publicação
        imediata em massa. Quando ``schedule`` é passado, plataformas sem slot
        são puladas. Sem ``schedule``, ``scheduled_for`` (único) vale para
        todas as plataformas; sem nenhum dos dois, publica imediatamente.

        ``channel_id`` (M2): os publicadores são montados a partir das
        conexões do canal (tokens cifrados); sem canal, valem os
        publicadores globais (credenciais do ``.env``).
        """
        if asset is None or script is None:
            raise ValueError("Asset e Script são obrigatórios para publicação.")

        publishers = self.publishers
        if channel_id is not None:
            from viralpanel.publishing.connections import (
                build_publishers_for_channel,
            )

            channel_publishers = build_publishers_for_channel(
                db, channel_id, notifier=self.notifier
            )
            if channel_publishers:
                publishers = channel_publishers

        target_platforms = self._resolve_target_platforms(platforms, publishers)
        if not target_platforms:
            return []

        active_locker = self._get_locker(locker)
        dialect_name = _get_dialect_name(db)
        # E3: com backend S3, file_path é a chave do objeto — o publicador
        # precisa do arquivo em disco; materialize baixa a cópia local.
        # Com backend local, devolve o próprio caminho (sem cópia).
        video_path = self.storage.materialize(asset.file_path)
        persisted_publications: list[Publication] = []
        published_links: list[str] = []

        for platform in target_platforms:
            if schedule is not None:
                if platform not in schedule:
                    logger.info(
                        "Plataforma %s sem slot no plano de distribuição; pulando.",
                        platform,
                    )
                    continue
                platform_scheduled_for = schedule[platform]
            else:
                platform_scheduled_for = scheduled_for

            publisher = publishers[platform]
            lock_key = f"pub:{asset.id}:{platform}"
            if not active_locker.acquire_lock(
                lock_key, ttl_seconds=PUBLICATION_LOCK_TTL_SECONDS
            ):
                continue

            try:
                if dialect_name == "postgresql":
                    db.execute(
                        select(Asset).where(Asset.id == asset.id).with_for_update()
                    ).scalar_one_or_none()

                existing_blocking = db.scalars(
                    select(Publication).where(
                        Publication.asset_id == asset.id,
                        Publication.platform == platform,
                        Publication.status.in_(BLOCKING_PUBLICATION_STATUSES),
                    )
                ).first()
                if existing_blocking is not None:
                    continue

                try:
                    metadata = _metadata_from_profile(
                        script=script, platform=platform
                    ) or self.metadata_generator.generate(
                        script=script, platform=platform
                    )
                    # V7: créditos do b-roll (Pexels/Pixabay/IA) na descrição.
                    metadata = with_broll_credits(
                        metadata, (script.metadata_json or {}).get("broll_manifest")
                    )
                    res = publisher.publish(
                        video_path=video_path,
                        metadata=metadata,
                        scheduled_for=platform_scheduled_for,
                    )
                except Exception as exc:
                    status_on_exc = (
                        "pending_reconciliation"
                        if _is_uncertain_timeout(exc)
                        else "failed"
                    )
                    res = PublicationResult(
                        success=False,
                        platform=platform,
                        status=status_on_exc,
                        error_message=str(exc) or exc.__class__.__name__,
                        scheduled_for=platform_scheduled_for,
                    )

                if res.status == "pending_reconciliation":
                    final_status = "pending_reconciliation"
                elif not res.success:
                    final_status = "failed"
                    # X3/X5: erro de token expirado/revogado com canal —
                    # marca a conexão como expirada e alerta, em vez de
                    # falhar silenciosamente a cada publicação.
                    if channel_id is not None and res.error_message:
                        from viralpanel.publishing.auth import (
                            is_expired_token_error,
                        )
                        from viralpanel.publishing.connections import (
                            mark_connection_expired,
                        )

                        if is_expired_token_error(res.error_message):
                            mark_connection_expired(
                                db, channel_id, platform,
                                notifier=self.notifier,
                            )
                else:
                    final_status = res.status

                now_utc = datetime.now(timezone.utc)
                pub_record = Publication(
                    asset_id=asset.id,
                    platform=platform,
                    scheduled_for=platform_scheduled_for,
                    published_at=now_utc if final_status == "published" else None,
                    url=res.url,
                    status=final_status,
                    # M3: a publicação herda o tenant do asset.
                    tenant_id=getattr(asset, "tenant_id", None),
                    # E6: contexto gravado (nicho, canal, gancho, voz, avatar).
                    **publication_context(asset, channel_id),
                )
                try:
                    db.add(pub_record)
                    db.commit()
                    db.refresh(pub_record)
                except Exception:
                    db.rollback()
                    raise

                persisted_publications.append(pub_record)
                if res.success and final_status in ("published", "scheduled"):
                    if res.url:
                        published_links.append(f"{platform.capitalize()}: {res.url}")
                    else:
                        when = (
                            platform_scheduled_for.isoformat()
                            if platform_scheduled_for
                            else "horário do plano"
                        )
                        published_links.append(
                            f"{platform.capitalize()}: agendado para {when}"
                        )
            finally:
                active_locker.release_lock(lock_key)

        if self.notifier and published_links:
            links_text = "\n".join(f"• {link}" for link in published_links)
            msg = (
                f"🎉 <b>Vídeo Publicado com Sucesso!</b>\n\n"
                f"{links_text}"
            )
            self.notifier.client.send_message(text=msg)

        return persisted_publications
