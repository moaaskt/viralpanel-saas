from datetime import datetime, timedelta, timezone
from typing import Any
import uuid

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from viralpanel.discovery.base import BaseScraper, ScrapedVideoMetadata
from viralpanel.discovery.scoring import ScoringConfig, calculate_viral_score, load_scoring_config
from viralpanel.discovery.tiktok import TikTokDiscoveryScraper, normalize_tiktok_url
from viralpanel.models import SourceVideo


class StaleReservationError(RuntimeError):
    """Raised when a worker attempts to mutate a SourceVideo whose reservation_token changed."""


def fenced_update_source_in_tx(
    db: Session,
    source: SourceVideo,
    expected_token: str | None,
    **values: Any,
) -> None:
    """Update SourceVideo in the current transaction only if reservation_token matches."""
    if not values:
        raise ValueError("fenced_update_source_in_tx requires at least one field to update")

    token_predicate = (
        SourceVideo.reservation_token == expected_token
        if expected_token is not None
        else SourceVideo.reservation_token.is_(None)
    )
    stmt = (
        update(SourceVideo)
        .where(SourceVideo.id == source.id, token_predicate)
        .values(**values)
    )
    result = db.execute(stmt)
    if result.rowcount == 0:
        db.rollback()
        raise StaleReservationError(
            f"Stale reservation_token for SourceVideo {source.id}: lease taken by another worker"
        )
    for field_name, field_value in values.items():
        setattr(source, field_name, field_value)


def update_candidate_with_fencing(
    db: Session,
    source_id: str,
    expected_token: str | None,
    **values: Any,
) -> SourceVideo:
    """Atomically update a SourceVideo using fencing token validation and commit."""
    if not values:
        raise ValueError("update_candidate_with_fencing requires at least one field to update")

    token_predicate = (
        SourceVideo.reservation_token == expected_token
        if expected_token is not None
        else SourceVideo.reservation_token.is_(None)
    )
    stmt = (
        update(SourceVideo)
        .where(SourceVideo.id == source_id, token_predicate)
        .values(**values)
    )
    result = db.execute(stmt)
    if result.rowcount == 0:
        db.rollback()
        raise StaleReservationError(
            f"Stale reservation_token for SourceVideo {source_id}: lease taken by another worker"
        )
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise

    updated = db.get(SourceVideo, source_id)
    if updated is None:
        raise StaleReservationError(f"SourceVideo {source_id} not found after fenced update")
    db.refresh(updated)
    return updated


class DiscoveryService:
    def __init__(
        self,
        scraper: BaseScraper | None = None,
        scoring_config: ScoringConfig | None = None,
        niche: "Niche | str | None" = None,
    ):
        from viralpanel.niches import get_niche

        self.niche = get_niche(niche) if isinstance(niche, str) else niche
        self.scoring_config = scoring_config or load_scoring_config()
        if self.niche is not None:
            # Garimpagem do nicho escolhido: hashtags e buscas do nicho
            # substituem as globais; o resto do scoring não muda.
            cfg = self.scoring_config.model_copy(deep=True)
            if self.niche.tema.hashtags:
                cfg.discovery.hashtags = [
                    h.lstrip("#") for h in self.niche.tema.hashtags
                ]
            if self.niche.tema.buscas:
                cfg.discovery.search_queries = list(self.niche.tema.buscas)
            self.scoring_config = cfg
        self.scraper = scraper or TikTokDiscoveryScraper()

    def collect_and_rank(
        self,
        db: Session,
        limit: int | None = None,
        now: datetime | None = None,
    ) -> list[SourceVideo]:
        target_limit = limit or self.scoring_config.discovery.default_limit
        hashtags = self.scoring_config.discovery.hashtags
        seed_accounts = self.scoring_config.discovery.seed_accounts
        search_queries = self.scoring_config.discovery.search_queries

        scraped_items: list[ScrapedVideoMetadata] = self.scraper.discover_trending(
            hashtags=hashtags,
            limit=target_limit,
            seed_accounts=seed_accounts,
            search_queries=search_queries,
        )

        ref_now = now or datetime.now(timezone.utc)
        persisted_map: dict[str, SourceVideo] = {}

        for item in scraped_items:
            norm_url = normalize_tiktok_url(item.url, default_author=item.author)
            score = calculate_viral_score(item, config=self.scoring_config, now=ref_now)
            # Dedupe por (url, nicho) (009): a mesma URL pode existir noutro
            # nicho; dentro deste nicho, atualiza o registro existente.
            niche_id = self.niche.id if self.niche is not None else None
            existing = persisted_map.get((norm_url, niche_id))
            if existing is None:
                existing = db.scalar(
                    select(SourceVideo).where(
                        (SourceVideo.url == item.url) | (SourceVideo.url == norm_url),
                        SourceVideo.niche == niche_id,
                    )
                )
            if existing is not None:
                existing.url = norm_url
                existing.author = item.author
                existing.metrics = item.to_metrics_dict()
                existing.score = score
                existing.collected_at = ref_now
                persisted_map[(norm_url, niche_id)] = existing
            else:
                record = SourceVideo(
                    platform=item.platform,
                    url=norm_url,
                    author=item.author,
                    metrics=item.to_metrics_dict(),
                    score=score,
                    collected_at=ref_now,
                    status="pending",
                    # B1: o nicho da coleta; sem nicho, fica NULL (legado).
                    niche=niche_id,
                )
                db.add(record)
                persisted_map[(norm_url, niche_id)] = record

        db.commit()
        persisted = list(persisted_map.values())
        for record in persisted:
            db.refresh(record)

        persisted.sort(key=lambda v: v.score or 0.0, reverse=True)
        return persisted

    def select_best_candidate(
        self,
        db: Session,
        lease_seconds: int = 900,
        run_id: str | None = None,
        niche: "str | None" = None,
    ) -> SourceVideo | None:
        """Melhor candidato pendente do nicho (B1).

        O nicho efetivo é o parâmetro, o nicho do serviço ou o padrão
        "curiosidades" (o Zunto). Vídeos sem nicho (NULL, coletados antes
        da coluna existir) só são elegíveis para o nicho padrão — um vídeo
        de outro nicho nunca é entregue a esta run.
        """
        from viralpanel.niches import DEFAULT_NICHE_ID

        effective_niche = niche or (self.niche.id if self.niche is not None else None)
        if effective_niche is None:
            effective_niche = DEFAULT_NICHE_ID
        niche_predicate = (SourceVideo.niche == effective_niche) | (
            (SourceVideo.niche.is_(None)) & (effective_niche == DEFAULT_NICHE_ID)
        )
        now = datetime.now(timezone.utc)
        stmt = (
            select(SourceVideo)
            .where(
                SourceVideo.score > 0.0,
                niche_predicate,
                (SourceVideo.status == "pending")
                | (
                    (SourceVideo.status == "analyzing")
                    & (SourceVideo.lease_expires_at.is_not(None))
                    & (SourceVideo.lease_expires_at < now)
                ),
            )
            .order_by(SourceVideo.score.desc())
            .limit(1)
        )
        bind = db.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            stmt = stmt.with_for_update(skip_locked=True)

        candidate = db.scalar(stmt)
        if candidate is None:
            return None

        candidate.status = "analyzing"
        candidate.reservation_token = uuid.uuid4().hex
        candidate.lease_expires_at = now + timedelta(seconds=lease_seconds)
        candidate.claimed_run_id = run_id
        try:
            db.commit()
            db.refresh(candidate)
        except Exception:
            db.rollback()
            raise
        return candidate

    def update_candidate_fenced(
        self,
        db: Session,
        source_id: str,
        expected_token: str | None,
        **values: Any,
    ) -> SourceVideo:
        return update_candidate_with_fencing(
            db=db,
            source_id=source_id,
            expected_token=expected_token,
            **values,
        )

    def release_candidate(
        self,
        db: Session,
        source_id: str,
        expected_token: str | None,
        *,
        status: str = "pending",
    ) -> SourceVideo:
        return update_candidate_with_fencing(
            db=db,
            source_id=source_id,
            expected_token=expected_token,
            status=status,
            reservation_token=None,
            lease_expires_at=None,
            claimed_run_id=None,
        )

    def renew_lease_fenced(
        self,
        db: Session,
        source_id: str,
        expected_token: str | None,
        *,
        lease_seconds: int = 900,
        run_id: str | None = None,
    ) -> SourceVideo:
        now = datetime.now(timezone.utc)
        values: dict[str, Any] = {
            "reservation_token": expected_token or uuid.uuid4().hex,
            "lease_expires_at": now + timedelta(seconds=lease_seconds),
        }
        if run_id is not None:
            values["claimed_run_id"] = run_id
        return update_candidate_with_fencing(
            db=db,
            source_id=source_id,
            expected_token=expected_token,
            **values,
        )

    def run_discovery_cycle(
        self,
        db: Session,
        limit: int | None = None,
        now: datetime | None = None,
        lease_seconds: int = 900,
        run_id: str | None = None,
    ) -> tuple[list[SourceVideo], SourceVideo | None]:
        candidates = self.collect_and_rank(db=db, limit=limit, now=now)
        best = self.select_best_candidate(db=db, lease_seconds=lease_seconds, run_id=run_id)
        return candidates, best

