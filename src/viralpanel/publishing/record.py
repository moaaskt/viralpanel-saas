"""Registro de publicações fora do ``PublishingService.publish_asset``.

Usado pelo dispatch cronometrado do TikTok (``scripts/publish_tiktok_slot.py``)
e pelo backfill de publicações manuais (``scripts/backfill_manual_publications.py``):
ambos precisam criar a linha de ``Publication`` sem republicar o vídeo.

Regras:

- ``record_publication`` é um upsert por ``(asset_id, platform)``:
  já existe uma linha ``published`` -> devolve a existente (idempotente,
  sem duplicar); existe uma linha ``scheduled`` e o novo status é
  ``published`` -> atualiza a linha (preenche ``published_at``/``url``)
  em vez de criar outra; existe uma linha ``scheduled`` e o novo status é
  ``cancelled`` -> atualiza a linha para ``cancelled`` (mantém
  ``scheduled_for``) em vez de criar outra; caso contrário, insere uma
  linha nova. "cancelled" cobre agendamento suspenso/cancelado (ex.:
  tubarão 11/12 e lua 12/12, que foram agendados e depois cancelados
  antes de ir ao ar).
- ``record_publication`` só faz ``add``/``flush`` — quem chama dá o commit.
  Assim, uma falha no registro nunca derruba a publicação em si.
- ``ensure_manual_asset_chain`` cria a cadeia ``SourceVideo -> Script ->
  Asset`` para um vídeo que foi postado fora do pipeline, marcada com
  ``origin="manual_backfill"`` para ser rastreável. Também é idempotente:
  reutiliza o ``Asset`` se já existir um com o mesmo ``file_path``.
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from viralpanel.models import Asset, Publication, Script, SourceVideo

logger = logging.getLogger(__name__)


def publication_context(asset: Asset, channel_id: str | None = None) -> dict:
    """Contexto E6 de uma publicação, a partir da cadeia Asset -> Script.

    ``voice``/``avatar`` vêm de ``Script.metadata_json`` (strings, como
    o backfill grava); ``niche`` do SourceVideo do roteiro; ``hook`` da
    linha Script. Valores ausentes ficam None — a leitura ainda pode
    enriquecer pela cadeia (ver ``enrich_publication``).
    """

    def _as_str(value):
        return str(value) if value is not None else None

    script = getattr(asset, "script", None)
    meta = (script.metadata_json or {}) if script is not None else {}
    source = getattr(script, "source_video", None) if script is not None else None
    return {
        "niche": getattr(source, "niche", None),
        "channel_id": channel_id,
        "hook": getattr(script, "hook", None),
        "voice": _as_str(meta.get("voice")),
        "avatar": _as_str(meta.get("avatar")),
    }


def _fill_missing_context(
    pub: Publication, asset: Asset, channel_id: str | None
) -> None:
    """Preenche o contexto E6 de uma linha existente quando vazio."""
    ctx = publication_context(asset, channel_id)
    for field, value in ctx.items():
        if getattr(pub, field, None) is None and value is not None:
            setattr(pub, field, value)


def find_asset_by_video_path(db: Session, video_path: Path | str) -> Asset | None:
    """Localiza o Asset pelo caminho do arquivo.

    Primeiro tenta o ``file_path`` exato; se não achar, tenta pelo nome
    base do arquivo (o caminho absoluto pode diferir entre máquinas).
    """
    video_path = str(video_path)
    asset = db.scalars(select(Asset).where(Asset.file_path == video_path)).first()
    if asset is not None:
        return asset
    basename = Path(video_path).name
    for candidate in db.scalars(select(Asset)).all():
        if Path(candidate.file_path).name == basename:
            return candidate
    return None


def record_publication(
    db: Session,
    asset: Asset,
    platform: str,
    *,
    status: str,
    url: str | None = None,
    published_at: datetime | None = None,
    scheduled_for: datetime | None = None,
    channel_id: str | None = None,
) -> Publication | None:
    """Registra (upsert) uma publicação para ``(asset, platform)``.

    Retorna ``None`` se ``asset`` for ``None``. Não dá commit: quem chama
    decide quando persistir. Linhas novas já nascem com o contexto E6
    (nicho, canal, gancho, voz, avatar); na atualização de uma linha
    ``scheduled`` -> ``published``/``cancelled``, o contexto é
    preenchido quando ainda está vazio.
    """
    if asset is None:
        return None

    existing = db.scalars(
        select(Publication).where(
            Publication.asset_id == asset.id,
            Publication.platform == platform,
        )
    ).all()

    for row in existing:
        if row.status == "published":
            logger.info(
                "Publicação %s/%s já registrada como published (%s); sem duplicar.",
                asset.id,
                platform,
                row.id,
            )
            return row

    if status == "published":
        scheduled = next((r for r in existing if r.status == "scheduled"), None)
        if scheduled is not None:
            scheduled.status = "published"
            scheduled.url = url or scheduled.url
            scheduled.published_at = published_at
            _fill_missing_context(scheduled, asset, channel_id)
            db.flush()
            logger.info(
                "Publicação %s/%s atualizada de scheduled para published (%s).",
                asset.id,
                platform,
                scheduled.id,
            )
            return scheduled

    if status == "cancelled":
        scheduled = next((r for r in existing if r.status == "scheduled"), None)
        if scheduled is not None:
            scheduled.status = "cancelled"
            scheduled.url = url or scheduled.url
            _fill_missing_context(scheduled, asset, channel_id)
            db.flush()
            logger.info(
                "Publicação %s/%s atualizada de scheduled para cancelled (%s).",
                asset.id,
                platform,
                scheduled.id,
            )
            return scheduled

    pub = Publication(
        asset_id=asset.id,
        platform=platform,
        scheduled_for=scheduled_for,
        published_at=published_at,
        url=url,
        status=status,
        # M3: a publicação herda o tenant do asset.
        tenant_id=getattr(asset, "tenant_id", None),
        # E6: contexto gravado na publicação.
        **publication_context(asset, channel_id),
    )
    db.add(pub)
    db.flush()
    logger.info(
        "Publicação registrada: %s/%s status=%s (%s).", asset.id, platform, status, pub.id
    )
    return pub


def ensure_manual_asset_chain(
    db: Session,
    *,
    video_file: Path | str,
    title: str,
    hook: str | None,
    script_text: str | None,
    source_url: str,
    duration_seconds: float | None = None,
    voice: str | None = None,
    avatar: str | None = None,
) -> Asset:
    """Cria (ou reutiliza) a cadeia SourceVideo -> Script -> Asset.

    ``source_url`` vira o ``SourceVideo.url`` (único): usar a primeira URL
    pública conhecida do vídeo. Tudo é marcado com
    ``origin="manual_backfill"``. ``voice`` e ``avatar`` (quando
    informados) ficam em ``Script.metadata_json`` para a tela de
    Publicações mostrar quem narrou e qual selo foi usado. Não dá commit:
    quem chama decide quando persistir.
    """
    asset = find_asset_by_video_path(db, video_file)
    if asset is not None:
        return asset

    source = db.scalars(
        select(SourceVideo).where(SourceVideo.url == source_url)
    ).first()
    if source is None:
        source = SourceVideo(
            platform="tiktok",
            url=source_url,
            author="zunto",
            status="approved",
            metrics={"origin": "manual_backfill"},
        )
        db.add(source)
        db.flush()

    script_metadata: dict = {"origin": "manual_backfill", "title": title}
    if voice:
        script_metadata["voice"] = voice
    if avatar:
        script_metadata["avatar"] = avatar
    script = Script(
        source_video_id=source.id,
        hook=hook,
        script_text=script_text,
        metadata_json=script_metadata,
    )
    db.add(script)
    db.flush()

    asset = Asset(
        script_id=script.id,
        asset_type="final_video",
        file_path=str(video_file),
        duration_seconds=duration_seconds,
        status="active",
    )
    db.add(asset)
    db.flush()
    return asset
