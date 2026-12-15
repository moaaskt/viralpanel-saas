import logging
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from viralpanel.celery_app import celery_app
from viralpanel.config import get_settings
from viralpanel.database import SessionLocal
from viralpanel.dates import today_local
from viralpanel.discovery.service import DiscoveryService
from viralpanel.discovery.tiktok import MockDiscoveryScraper, TikTokDiscoveryScraper
from viralpanel.idempotency import IdempotencyManager
from viralpanel.media.downloader import MediaDownloader, MockMediaDownloader
from viralpanel.media.transcriber import MockTranscriber, WhisperTranscriber
from viralpanel.models import (
    Asset,
    Channel,
    PipelineRun,
    Publication,
    Script,
    SourceVideo,
)
from viralpanel.publishing.base import MockPublisher
from viralpanel.publishing.service import PublishingService
from viralpanel.media.visual_gate import SourceVisualQualityError
from viralpanel.stale_runs import HEARTBEAT_KEY, touch_run_heartbeat
from viralpanel.scripting.gemini import FallbackScriptWriter, MockGeminiScriptWriter
from viralpanel.scripting.zunto import create_zunto_script_writer
from viralpanel.scripting.service import InsufficientSpeechError, ScriptingService

logger = logging.getLogger(__name__)
from viralpanel.studio.avatar import AudioReactiveAvatarAnimator, MockAvatarAnimator
from viralpanel.studio.service import StudioService
from viralpanel.studio.voice import FallbackVoiceSynthesizer, MockVoiceSynthesizer
from viralpanel.telegram.client import MockTelegramClient, TelegramClient
from viralpanel.telegram.notifier import TelegramNotifier
from viralpanel.telegram.service import SupervisionService


def _resolve_studio_layout() -> str:
    """Layout de renderização do perfil Zunto (reaction), com fallback para full_avatar."""
    try:
        from viralpanel.scripting.zunto import load_default_zunto_profile

        layout = load_default_zunto_profile().cfg.get("studio", {}).get("layout", "reaction")
        return layout if layout in ("reaction", "full_avatar") else "reaction"
    except Exception:
        return "reaction"


def _resolve_studio_layout_fallback() -> str | None:
    """Layout de fallback do perfil Zunto (full_avatar), usado só quando não há cenas."""
    try:
        from viralpanel.scripting.zunto import load_default_zunto_profile

        fallback = load_default_zunto_profile().cfg.get("studio", {}).get("layout_fallback")
        return fallback if fallback in ("reaction", "full_avatar") else None
    except Exception:
        return None


def build_broll_service(storage=None, generated_clips_dir=None):
    """B-roll da Fase 1B (V3–V6): Pexels/Pixabay + Omni com teto zero por padrão.

    O Wikimedia Commons (sem chave) é o último provedor da cascata, então
    o serviço quase sempre existe: sem chave comercial, o b-roll vem do
    Commons; sem nenhum provedor disponível e sem modelo Omni, devolve
    None — o Studio mantém o comportamento legado e o full_avatar
    continua como emergência (com alerta no Telegram, V1).

    ``generated_clips_dir`` (ou a variável GENERATED_CLIPS_DIR): pasta com
    clipes pré-gerados no Google Flow (scene-00.mp4, scene-01.mp4, ...),
    validados fail-closed e usados no lugar do b-roll naquelas cenas.
    """
    from viralpanel.broll.providers.omni import BudgetTracker, OmniProvider
    from viralpanel.broll.providers.stock import ResponseCache, default_stock_providers
    from viralpanel.broll.service import BrollService
    from viralpanel.storage import StorageManager

    settings = get_settings()
    storage = storage or StorageManager()
    cache = ResponseCache(storage.base_dir / "broll-cache")
    providers = default_stock_providers(cache=cache)
    omni = OmniProvider(
        budget=BudgetTracker(
            per_video_usd=settings.broll_budget_per_video_usd,
            per_day_usd=settings.broll_budget_per_day_usd,
            price_per_second_usd=settings.broll_omni_price_per_second_usd,
            state_path=storage.base_dir / "broll-budget.json",
        )
    )
    if not any(p.available for p in providers) and not omni.available:
        return None
    return BrollService(
        providers=providers,
        storage=storage,
        generative_provider=omni,
        max_generative_scenes_per_video=settings.broll_max_generative_scenes_per_video,
        generated_clips_dir=(
            generated_clips_dir
            if generated_clips_dir is not None
            else getattr(settings, "generated_clips_dir", None)
        ),
    )


# Status de Publication que ocupam um slot da grade: algo será postado naquele
# horário. "failed" NÃO ocupa — a recusa fail-closed do TikTok p/ agendamento
# futuro, por exemplo, não reserva nada e o slot fica livre p/ o próximo vídeo.
OCCUPYING_PUBLICATION_STATUSES = ("scheduled", "pending_reconciliation")
SCHEDULE_LOOKAHEAD_DAYS = 7


def _set_stage(db: Session, run: PipelineRun, stage: str, summary: dict | None = None) -> None:
    """Muda o estágio da run e carimba o heartbeat (anti stale-run).

    O heartbeat vive em ``run_metadata["last_heartbeat_at"]`` e é espelhado
    no ``summary`` em memória, para sobreviver à reescrita de
    ``run_metadata = summary`` no estágio de supervisão.
    """
    run.stage = stage
    touch_run_heartbeat(db, run, summary)


def _normalize_slot_instant(value: datetime, tz) -> datetime:
    """Instante absoluto (UTC) de um horário agendado, p/ comparar slots.

    O banco pode devolver o valor sem tzinfo (ex.: SQLite); nesse caso o
    horário foi gravado no fuso do perfil.
    """
    if value.tzinfo is None:
        value = value.replace(tzinfo=tz)
    return value.astimezone(timezone.utc)


def _occupied_publication_slots(db: Session, tz, now: datetime | None = None) -> set[tuple[str, datetime]]:
    """Slots (plataforma, instante) já reservados por publicações agendadas.

    E5: o filtro por ``status`` e por ``scheduled_for >= agora`` é feito
    no SQL (com o índice composto (platform, status, scheduled_for) da
    migration 011) — a tabela não é mais varrida inteira. No SQLite, o
    filtro de data no SQL é pulado (o banco grava datetimes sem tz e a
    comparação com um instante aware diverge entre dialetos); o filtro
    por instante continua em Python, na comparação com o candidato.
    """
    occupied: set[tuple[str, datetime]] = set()
    if db is None:
        return occupied
    now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    stmt = select(Publication).where(
        Publication.status.in_(OCCUPYING_PUBLICATION_STATUSES),
        Publication.scheduled_for.is_not(None),
    )
    bind = db.get_bind()
    if bind is not None and getattr(bind.dialect, "name", "") == "postgresql":
        stmt = stmt.where(Publication.scheduled_for >= now_utc)
    rows = db.scalars(stmt).all()
    for row in rows:
        instant = _normalize_slot_instant(row.scheduled_for, tz)
        if instant < now_utc:
            continue  # slot passado não ocupa nada no futuro
        occupied.add((row.platform, instant))
    return occupied


def _resolve_publish_schedule(
    video_id: str,
    now: datetime | None = None,
    db: Session | None = None,
    channel=None,
) -> dict[str, datetime]:
    """Próximo slot livre por plataforma como datetimes aware.

    Com ``channel`` (M1), a grade e o fuso vêm do canal
    (``schedule`` JSON: ``{"tiktok": ["19:00"], ...}``). Sem canal, vale a
    grade do perfil Zunto (comportamento atual).

    Cada plataforma recebe o primeiro slot futuro ainda não ocupado por uma
    publicação agendada (tabela publications, status scheduled /
    pending_reconciliation). Slots passados ou ocupados são pulados; se todos
    os slots de hoje estiverem passados ou ocupados, usa o primeiro slot livre
    dos dias seguintes (até 7 dias à frente). Nunca agenda no passado.

    ``video_id`` é mantido p/ compatibilidade de assinatura; o slot é escolhido
    pela ocupação da grade, não pelo índice do vídeo. Sem ``db`` não há consulta
    de ocupação (comportamento p/ o primeiro vídeo do dia).

    Facebook NÃO entra no schedule: a publicação no Facebook é feita pelo Muse
    via conector (o token do pipeline expirou) e nunca pelo pipeline automático.
    """
    from zoneinfo import ZoneInfo

    if channel is not None and channel.schedule:
        tz = ZoneInfo(channel.timezone or "America/Sao_Paulo")
        now_local = (now or datetime.now(timezone.utc)).astimezone(tz)
        # E5: o "agora" da ocupação é o mesmo do cálculo de slots (não o
        # relógio real), para o teste com data simulada funcionar.
        occupied = _occupied_publication_slots(db, tz, now=now_local)

        def slots_for_day(_day) -> dict[str, list[str]]:
            return {
                platform: list(slots)
                for platform, slots in (channel.schedule or {}).items()
            }

    else:
        from viralpanel.scripting.zunto import load_default_zunto_profile

        profile = load_default_zunto_profile()
        tz = ZoneInfo(profile.cfg.get("timezone", "America/Sao_Paulo"))
        now_local = (now or datetime.now(timezone.utc)).astimezone(tz)
        # E5: o "agora" da ocupação é o mesmo do cálculo de slots (não o
        # relógio real), para o teste com data simulada funcionar.
        occupied = _occupied_publication_slots(db, tz, now=now_local)

        def slots_for_day(day) -> dict[str, list[str]]:
            return profile.slots_for_day(day)

    schedule: dict[str, datetime] = {}
    for day_offset in range(SCHEDULE_LOOKAHEAD_DAYS):
        day = now_local.date() + timedelta(days=day_offset)
        day_slots = slots_for_day(day)
        for platform, slots in day_slots.items():
            if platform in schedule:
                continue
            for slot in slots:
                hour, minute = (int(part) for part in str(slot).split(":"))
                candidate = datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz)
                if candidate <= now_local:
                    continue
                if (platform, _normalize_slot_instant(candidate, tz)) in occupied:
                    continue
                schedule[platform] = candidate
                break
        if day_slots and len(schedule) == len(day_slots):
            break
    return schedule


def build_default_services(
    mock: bool | None = None,
    stop_after: str | None = None,
    niche: str | None = None,
    niche_obj=None,
) -> tuple[
    DiscoveryService,
    ScriptingService,
    StudioService,
    SupervisionService | None,
    PublishingService | None,
]:
    if stop_after is not None and stop_after != "production":
        raise ValueError(f"Unsupported stop_after stage: {stop_after}")

    settings = get_settings()
    effective_mock = settings.pipeline_mock_mode if mock is None else mock

    # Nicho do SaaS (só tema, tom da voz e cor da legenda mudam vs o Zunto).
    # ``niche_obj`` (M4) já vem resolvido do banco quando há; senão o id é
    # resolvido no YAML, como antes.
    if niche_obj is None and niche is not None:
        from viralpanel.niches import get_niche

        niche_obj = get_niche(niche)
    script_writer_profile = None
    if niche_obj is not None:
        from viralpanel.profiles.zunto_profile import ChannelProfile

        script_writer_profile = ChannelProfile.from_niche(niche_obj)

    if effective_mock:
        discovery = DiscoveryService(scraper=MockDiscoveryScraper(), niche=niche_obj)
        scripting = ScriptingService(MockMediaDownloader(), MockTranscriber(), MockGeminiScriptWriter())
        mock_notifier = TelegramNotifier(client=MockTelegramClient())
        studio = StudioService(
            voice_synthesizer=MockVoiceSynthesizer(),
            avatar_animator=MockAvatarAnimator(),
            layout=_resolve_studio_layout(),
            layout_fallback=_resolve_studio_layout_fallback(),
            highlight_color=niche_obj.cor_da_legenda if niche_obj else None,
            # B2: avatar e legenda do nicho ligados à esteira.
            niche=niche_obj,
            notifier=mock_notifier,
            # Mock fica hermético: sem b-roll real (sem rede). O b-roll é
            # testado direto via BrollService + StudioService com fake (V6).
            broll_service=None,
        )
        if stop_after == "production":
            return (discovery, scripting, studio, None, None)

        supervision = SupervisionService(
            client=MockTelegramClient(),
            supervised_mode=settings.telegram_supervised_mode,
        )
        publishing = PublishingService(
            publishers={
                "tiktok": MockPublisher("tiktok"),
                "instagram": MockPublisher("instagram"),
                "youtube": MockPublisher("youtube"),
            },
            notifier=supervision.notifier,
        )
        return (
            discovery,
            scripting,
            studio,
            supervision,
            publishing,
        )

    discovery = DiscoveryService(scraper=TikTokDiscoveryScraper(use_fallback=False), niche=niche_obj)
    scripting = ScriptingService(
        MediaDownloader(),
        WhisperTranscriber(model_size=settings.whisper_model),
        create_zunto_script_writer(
            profile=script_writer_profile,
            niche=None if script_writer_profile is not None else niche,
        ),
    )
    studio = StudioService(
        voice_synthesizer=FallbackVoiceSynthesizer(),
        avatar_animator=AudioReactiveAvatarAnimator(),
        layout=_resolve_studio_layout(),
        layout_fallback=_resolve_studio_layout_fallback(),
        highlight_color=niche_obj.cor_da_legenda if niche_obj else None,
        # B2: avatar e legenda do nicho ligados à esteira.
        niche=niche_obj,
        broll_service=build_broll_service(),
    )
    if stop_after == "production":
        return (discovery, scripting, studio, None, None)

    if not settings.telegram_bot_token:
        raise ValueError("TELEGRAM_BOT_TOKEN is required when PIPELINE_MOCK_MODE=false")

    tg_client = TelegramClient(
        bot_token=settings.telegram_bot_token,
        default_chat_id=settings.telegram_chat_id,
    )
    supervision = SupervisionService(
        client=tg_client,
        supervised_mode=settings.telegram_supervised_mode,
    )
    # V1/V6: o alerta de fallback full_avatar usa o mesmo notifier da supervisão.
    studio.notifier = supervision.notifier
    publishing = PublishingService(notifier=supervision.notifier)
    return (
        discovery,
        scripting,
        studio,
        supervision,
        publishing,
    )


def _run_pipeline(
    run: PipelineRun,
    db: Session,
    discovery_service: DiscoveryService,
    scripting_service: ScriptingService | None,
    studio_service: StudioService | None,
    supervision_service: SupervisionService | None,
    publishing_service: PublishingService | None,
    stop_after: str | None = None,
    channel=None,
) -> dict:
    if stop_after is not None and stop_after != "production":
        raise ValueError(f"Unsupported stop_after stage: {stop_after}")

    summary: dict = dict(run.run_metadata or {})
    if stop_after is not None:
        summary["stop_after"] = stop_after

    if supervision_service:
        supervision_service.notifier.notify_pipeline_started(run.id, summary.get("run_date", ""))

    resumed_candidate = db.scalar(
        select(SourceVideo)
        .where(
            SourceVideo.claimed_run_id == run.id,
            SourceVideo.status.in_(("analyzing", "scripted")),
        )
        .order_by(SourceVideo.score.desc())
        .limit(1)
    )

    if resumed_candidate is not None:
        best = discovery_service.renew_lease_fenced(
            db=db,
            source_id=resumed_candidate.id,
            expected_token=resumed_candidate.reservation_token,
            run_id=run.id,
        )
        candidates = [best]
        summary.update(
            selected_video_id=best.id,
            selected_video_url=best.url,
            selected_video_score=best.score,
            resumed_from_status=best.status,
        )
    else:
        _set_stage(db, run, "discovery", summary)
        candidates, best = discovery_service.run_discovery_cycle(db=db, run_id=run.id)
        summary.update(
            collected_count=len(candidates),
            selected_video_id=best.id if best else None,
            selected_video_url=best.url if best else None,
            selected_video_score=best.score if best else None,
        )
        if supervision_service:
            supervision_service.notifier.notify_stage_completed(
                run.id,
                "discovery",
                {"collected": len(candidates), "selected_score": best.score if best else None},
            )

    if best is None or scripting_service is None:
        return summary

    script = None
    if resumed_candidate is not None and best.status == "scripted":
        script = db.scalar(
            select(Script)
            .where(Script.source_video_id == best.id)
            .order_by(Script.version.desc())
            .limit(1)
        )

    if script is None:
        _set_stage(db, run, "scripting", summary)

        selected_candidate = best
        skipped_urls: list[str] = []
        max_candidate_attempts = 15

        for attempt in range(1, max_candidate_attempts + 1):
            if selected_candidate is None:
                break
            try:
                script = scripting_service.process(db=db, run_id=run.id, source=selected_candidate)
                best = selected_candidate
                summary.update(
                    selected_video_id=best.id,
                    selected_video_url=best.url,
                    selected_video_score=best.score,
                    candidate_attempts=attempt,
                )
                break
            except SourceVisualQualityError as exc:
                logger.warning("Tentativa %d/%d rejeitada (triagem visual: %s)", attempt, max_candidate_attempts, exc)
                skipped_urls.append(selected_candidate.url)
                selected_candidate = discovery_service.select_best_candidate(db=db, run_id=run.id)
            except InsufficientSpeechError as exc:
                logger.warning("Tentativa %d/%d rejeitada (sem fala suficiente): %s", attempt, max_candidate_attempts, exc)
                skipped_urls.append(selected_candidate.url)
                selected_candidate = discovery_service.select_best_candidate(db=db, run_id=run.id)
            except Exception as exc:
                logger.warning(
                    "Tentativa %d/%d falhou no vídeo %s: %s. Tentando próximo candidato...",
                    attempt,
                    max_candidate_attempts,
                    selected_candidate.url,
                    exc,
                )
                skipped_urls.append(selected_candidate.url)
                selected_candidate = discovery_service.select_best_candidate(db=db, run_id=run.id)

        if skipped_urls:
            summary["skipped_candidates"] = skipped_urls

        if script is None:
            raise RuntimeError(
                f"Nenhum candidato válido pôde ser roteirizado após {len(skipped_urls)} tentativas (rejeitados: {skipped_urls})"
            )

        summary.update(script_id=script.id, script_hook=script.hook)
        if supervision_service:
            supervision_service.notifier.notify_stage_completed(
                run.id, "scripting", {"script_id": script.id, "hook": script.hook}
            )
    else:
        summary.update(script_id=script.id, script_hook=script.hook)

    if studio_service is None:
        return summary

    _set_stage(db, run, "production", summary)
    final_asset = studio_service.produce(db=db, run_id=run.id, script=script)
    summary.update(
        final_asset_id=final_asset.id,
        final_video_path=final_asset.file_path,
        final_video_duration=final_asset.duration_seconds,
    )
    # V7: origem de cada clipe + custo estimado vão para run_metadata.
    broll_manifest = getattr(studio_service, "last_broll_manifest", None)
    if broll_manifest:
        summary["broll"] = broll_manifest
    if supervision_service:
        supervision_service.notifier.notify_stage_completed(
            run.id,
            "production",
            {"final_asset_id": final_asset.id, "duration": final_asset.duration_seconds},
        )

    if stop_after == "production" or supervision_service is None:
        return summary

    _set_stage(db, run, "supervision", summary)
    run.run_metadata = summary
    db.commit()
    # E4: o canal define o modo de aprovação; broll_ok diz se o vídeo é
    # animado e validado (manifesto presente) — regra do modo automático.
    approval_status = supervision_service.handle_post_production(
        db=db,
        run=run,
        final_asset=final_asset,
        hook=script.hook or "",
        score=best.score,
        channel=channel,
        broll_ok=broll_manifest is not None,
    )
    summary["approval_status"] = approval_status

    # Se aprovado (modo automático ou pré-aprovado), avança diretamente para a publicação oficial
    if approval_status == "approved" and publishing_service:
        _set_stage(db, run, "publishing", summary)
        # Um slot livre por plataforma (grade do perfil Zunto): nunca publicar
        # tudo junto imediatamente; a ocupação vem das publicações já agendadas.
        publish_schedule = _resolve_publish_schedule(
            final_asset.id, db=db, channel=channel
        )
        publications = publishing_service.publish_asset(
            db=db,
            asset=final_asset,
            script=script,
            schedule=publish_schedule,
            channel_id=channel.id if channel is not None else None,
        )
        summary["published_count"] = len(publications)
        summary["published_urls"] = [p.url for p in publications if p.url]
        summary["scheduled_slots"] = {k: v.isoformat() for k, v in publish_schedule.items()}
        summary["publication_outcomes"] = [
            {"platform": p.platform, "status": p.status, "url": p.url}
            for p in publications
        ]
        # TikTok: a Content Posting API não suporta agendamento — um slot futuro
        # é recusado fail-closed pelo publicador (nada é publicado na hora).
        # O slot fica registrado em scheduled_slots como horário pretendido p/
        # dispatch cronometrado no horário ou agendamento manual no TikTok Studio.
        # Como o publicador recusa ANTES de qualquer chamada de rede, toda falha
        # do TikTok com slot futuro é essa recusa (nunca uma falha de upload).
        pending_dispatch = [
            {
                "platform": "tiktok",
                "intended_slot": publish_schedule["tiktok"].isoformat(),
                "reason": (
                    "TikTok Content Posting API não suporta agendamento: "
                    "usar dispatch cronometrado no horário do slot ou TikTok Studio."
                ),
            }
            for outcome in summary["publication_outcomes"]
            if outcome["platform"] == "tiktok"
            and outcome["status"] == "failed"
            and "tiktok" in publish_schedule
        ]
        if pending_dispatch:
            summary["pending_dispatch"] = pending_dispatch
        supervision_service.notifier.notify_stage_completed(
            run.id,
            "publishing",
            {"published_count": len(publications), "platforms": [p.platform for p in publications]},
        )

    supervision_service.notifier.notify_pipeline_success(run.id, summary)
    return summary


def _stamp_run_tenant(db: Session, run: PipelineRun, tenant_id: str | None) -> None:
    """M3: carimba tenant_id nas linhas criadas pela run (vídeo, roteiro,
    asset, publicação), pela cadeia claimed_run_id -> script -> asset.

    A esteira cria as linhas sem saber de tenant; o carimbo acontece no
    fim da execução da task (e no retry), sem tocar em linhas que já
    tenham tenant (nunca sobrescreve).
    """
    if not tenant_id:
        return
    video_ids = db.scalars(
        select(SourceVideo.id).where(SourceVideo.claimed_run_id == run.id)
    ).all()
    if video_ids:
        db.execute(
            SourceVideo.__table__.update()
            .where(SourceVideo.id.in_(video_ids))
            .where(SourceVideo.tenant_id.is_(None))
            .values(tenant_id=tenant_id)
        )
        script_ids = db.scalars(
            select(Script.id).where(Script.source_video_id.in_(video_ids))
        ).all()
    else:
        script_ids = []
    if script_ids:
        db.execute(
            Script.__table__.update()
            .where(Script.id.in_(script_ids))
            .where(Script.tenant_id.is_(None))
            .values(tenant_id=tenant_id)
        )
        asset_ids = db.scalars(
            select(Asset.id).where(Asset.script_id.in_(script_ids))
        ).all()
    else:
        asset_ids = []
    if asset_ids:
        db.execute(
            Asset.__table__.update()
            .where(Asset.id.in_(asset_ids))
            .where(Asset.tenant_id.is_(None))
            .values(tenant_id=tenant_id)
        )
        db.execute(
            Publication.__table__.update()
            .where(Publication.asset_id.in_(asset_ids))
            .where(Publication.tenant_id.is_(None))
            .values(tenant_id=tenant_id)
        )


@celery_app.task(
    name="viralpanel.tasks.trigger_daily_pipeline",
    bind=True,
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_backoff_max=600,
    max_retries=5,
)
def trigger_daily_pipeline(
    self,
    run_date: str | None = None,
    session_factory=None,
    locker=None,
    discovery_service: DiscoveryService | None = None,
    scripting_service: ScriptingService | None = None,
    studio_service: StudioService | None = None,
    supervision_service: SupervisionService | None = None,
    publishing_service: PublishingService | None = None,
    stop_after: str | None = None,
    existing_run_id: str | None = None,
    force: bool = False,
    niche: str | None = None,
    tenant_id: str | None = None,
    channel_id: str | None = None,
):
    """Executa a esteira diária (ou retoma/retenta uma run existente).

    ``force=True`` ignora a trava de duplicata diária: só o retry
    explícito do operador usa (ver ``observability/retry.py``). O Beat
    e o disparo manual continuam com a trava.

    ``niche`` é o id de um nicho do SaaS (config/niches.yaml): a esteira
    garimpa, roteiriza e legenda com tema, tom da voz e cor da legenda
    daquele nicho. Sem nicho, usa o Zunto (curiosidades).

    ``channel_id`` (M1) dispara a esteira de um canal: o nicho, o fuso e
    a grade vêm do canal (o ``niche`` do argumento é ignorado). A trava
    diária leva o canal, para dois canais do mesmo nicho não colidirem.

    ``tenant_id`` (M3) isola a run e as linhas que ela cria no tenant do
    usuário que disparou; a trava diária também leva o tenant, para dois
    tenants dispararem o mesmo nicho no mesmo dia sem colidir.
    """
    if stop_after is not None and stop_after != "production":
        raise ValueError(f"Unsupported stop_after stage: {stop_after}")

    run_date = run_date or today_local().isoformat()
    locker = locker or IdempotencyManager()
    key = f"daily:{run_date}"
    if tenant_id is not None:
        key = f"{key}:{tenant_id}"
    if channel_id is not None:
        key = f"{key}:channel:{channel_id}"
    elif niche is not None:
        key = f"{key}:{niche}"
    lock_acquired = False
    try:
        if not force:
            lock_acquired = locker.acquire_lock(key, ttl_seconds=6 * 3600)
            if not lock_acquired:
                return {"status": "skipped", "reason": "duplicate", "run_date": run_date}

        # M1/M4: resolver canal e nicho ANTES de montar os serviços.
        # A sessão curta só lê; a run usa a sessão principal abaixo. O nicho
        # é resolvido no banco primeiro (nicho criado na tela/API funciona
        # sem editar arquivo nem reiniciar) e cai no YAML como fallback.
        # A trava é liberada pelo `except` externo (B3) em qualquer falha.
        resolved_niche = None
        if channel_id is not None or niche is not None:
            resolve_factory = session_factory or SessionLocal
            with resolve_factory() as resolve_db:
                if channel_id is not None:
                    channel_row = resolve_db.get(Channel, channel_id)
                    if channel_row is None:
                        raise ValueError(f"Canal desconhecido: {channel_id!r}")
                    niche = channel_row.niche_id
                    if tenant_id is not None and tenant_id != channel_row.tenant_id:
                        raise ValueError("tenant_id não corresponde ao canal.")
                    tenant_id = channel_row.tenant_id
                from viralpanel.niches import resolve_niche

                resolved_niche = resolve_niche(niche, db=resolve_db)

        if discovery_service is None:
            (
                discovery_service,
                default_scripting,
                default_studio,
                default_supervision,
                default_publishing,
            ) = build_default_services(
                stop_after=stop_after, niche=niche, niche_obj=resolved_niche
            )
            scripting_service = scripting_service or default_scripting
            studio_service = studio_service or default_studio
            supervision_service = supervision_service or default_supervision
            publishing_service = publishing_service or default_publishing

        if stop_after == "production":
            supervision_service = None
            publishing_service = None

        factory = session_factory or SessionLocal
        start = time.monotonic()
        with factory() as db:
            req_id = getattr(getattr(self, "request", None), "id", None)
            retries = getattr(getattr(self, "request", None), "retries", 0) or 0
            run: PipelineRun | None = None
            if existing_run_id:
                run = db.get(PipelineRun, existing_run_id)
            elif retries > 0 and req_id:
                failed_runs = db.scalars(
                    select(PipelineRun)
                    .where(PipelineRun.status == "failed")
                    .order_by(PipelineRun.started_at.desc())
                ).all()
                for candidate_run in failed_runs:
                    if (candidate_run.run_metadata or {}).get("celery_task_id") == req_id:
                        run = candidate_run
                        break

            if run is not None:
                run.status = "running"
                run.error_message = None
                if niche is not None:
                    run.niche = niche
                db.commit()
            else:
                init_meta = {"run_date": run_date, HEARTBEAT_KEY: datetime.now(timezone.utc).isoformat()}
                if niche is not None:
                    init_meta["niche"] = niche
                if channel_id is not None:
                    init_meta["channel_id"] = channel_id
                if stop_after is not None:
                    init_meta["stop_after"] = stop_after
                if req_id:
                    init_meta["celery_task_id"] = req_id
                run = PipelineRun(
                    stage="init",
                    status="running",
                    run_metadata=init_meta,
                    niche=niche,
                    tenant_id=tenant_id,
                )
                db.add(run)
                db.commit()

            # M1: o canal (re)carregado na sessão principal, p/ a grade da publicação.
            channel = db.get(Channel, channel_id) if channel_id is not None else None
            try:
                run.run_metadata = _run_pipeline(
                    run,
                    db,
                    discovery_service,
                    scripting_service,
                    studio_service,
                    supervision_service,
                    publishing_service,
                    stop_after=stop_after,
                    channel=channel,
                )
                run.status = "completed"
            except Exception as exc:
                db.rollback()
                run.status = "failed"
                run.error_message = str(exc)
                if supervision_service:
                    supervision_service.notifier.notify_error(run.id, run.stage, str(exc))
                raise
            finally:
                run.duration_seconds = time.monotonic() - start
                _stamp_run_tenant(db, run, tenant_id)
                db.commit()
            meta = run.run_metadata or {}
            return {
                "status": run.status,
                "run_id": run.id,
                "run_date": run_date,
                "selected_video_id": meta.get("selected_video_id"),
                "script_id": meta.get("script_id"),
                "final_asset_id": meta.get("final_asset_id"),
                "approval_status": meta.get("approval_status"),
                "published_count": meta.get("published_count", 0),
            }

    except Exception:
        # B3: qualquer falha depois da trava (ex.: build_default_services()
        # sem TELEGRAM_BOT_TOKEN) libera a trava, senão ela fica presa por
        # 6h e os retries voltam como `skipped: duplicate` sem rodar nada.
        # Só libera se esta execução a adquiriu (force=True nunca segurou).
        if lock_acquired:
            try:
                locker.release_lock(key)
            except Exception:  # noqa: BLE001 - liberar a trava não pode mascarar o erro
                logger.warning("Falha ao liberar trava diária %s", key)
        raise


def _niches_config_path() -> Path:
    """Caminho padrão de config/niches.yaml a partir da raiz do repo."""
    return Path(__file__).resolve().parents[2] / "config" / "niches.yaml"


@celery_app.task(
    name="viralpanel.tasks.dispatch_daily_pipelines",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_backoff_max=600,
    max_retries=3,
)
def dispatch_daily_pipelines(
    run_date: str | None = None,
    niches_path: str | Path | None = None,
) -> dict:
    """Despachante do Beat (B5): enfileira uma run por nicho ativo.

    Lê os nichos de ``config/niches.yaml`` (enquanto M1 — entidade Canal —
    não existe) e dispara ``trigger_daily_pipeline`` uma vez por nicho, no
    mesmo ``run_date``. Cada nicho tem sua própria trava diária
    (``daily:<data>:<nicho>``), então as runs não colidem entre si.
    """
    from viralpanel.niches import load_niches

    day = run_date or today_local().isoformat()
    niches = load_niches(niches_path or _niches_config_path())
    dispatched: list[dict] = []
    for niche in niches:
        task = trigger_daily_pipeline.delay(run_date=day, niche=niche.id)
        dispatched.append({"niche": niche.id, "task_id": str(task.id)})
        logger.info("Despachada run diária do nicho %s (task %s)", niche.id, task.id)
    return {"status": "dispatched", "run_date": day, "niches": dispatched}


#: Janela do despachante (M1): um slot é considerado "devido" até 15 min
#: depois do horário marcado — o Beat roda a cada 15 min.
DISPATCH_SLOT_WINDOW_MINUTES = 15

def _channel_slot_due(channel: Channel, now_utc: datetime) -> bool:
    """True se algum slot de hoje do canal caiu na janela de despacho.

    Sem grade no canal, nada é devido (o canal usa a grade do perfil só
    quando a esteira roda; o despachante só enfileira canais com grade).
    """
    from zoneinfo import ZoneInfo

    schedule = channel.schedule or {}
    if not schedule:
        return False
    try:
        tz = ZoneInfo(channel.timezone or "America/Sao_Paulo")
    except Exception:
        return False
    now_local = now_utc.astimezone(tz)
    for slots in schedule.values():
        for slot in slots or []:
            try:
                hour, minute = (int(part) for part in str(slot).split(":"))
            except (ValueError, AttributeError):
                continue
            slot_dt = datetime(
                now_local.year, now_local.month, now_local.day,
                hour, minute, tzinfo=tz,
            )
            delta_minutes = (now_local - slot_dt).total_seconds() / 60
            if 0 <= delta_minutes <= DISPATCH_SLOT_WINDOW_MINUTES:
                return True
    return False


@celery_app.task(name="viralpanel.tasks.dispatch_due_channels")
def dispatch_due_channels(
    now: datetime | None = None,
    session_factory=None,
):
    """Despachante do Beat (M1/B5): enfileira uma run por canal ativo
    cujo slot de hoje caiu na janela de despacho.

    A trava diária de cada canal (``daily:<data>:<tenant>:channel:<id>``)
    impede duplicata se o Beat rodar duas vezes na mesma janela.
    """
    factory = session_factory or SessionLocal
    now_utc = now or datetime.now(timezone.utc)
    dispatched: list[str] = []
    with factory() as db:
        channels = db.scalars(
            select(Channel).where(Channel.active.is_(True))
        ).all()
        for channel in channels:
            if _channel_slot_due(channel, now_utc):
                trigger_daily_pipeline.delay(
                    channel_id=channel.id, tenant_id=channel.tenant_id
                )
                dispatched.append(channel.id)
    return {"status": "ok", "dispatched": dispatched}


@celery_app.task(
    name="viralpanel.tasks.publish_tiktok_slot",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_backoff_max=600,
    max_retries=3,
)
def publish_tiktok_slot(
    asset_id: str,
    session_factory=None,
    publishing_service: PublishingService | None = None,
    dry_run: bool = False,
    channel_id: str | None = None,
) -> dict:
    """Dispatch cronometrado do TikTok (X4): publica um asset pronto.

    A Content Posting API não suporta agendamento — quem agenda é quem
    enfileira esta task com ``eta`` = horário do slot (fila ``publish``,
    E1). Sem ``eta``, publica imediatamente. ``dry_run`` valida
    asset/roteiro sem tocar na API. O asset precisa existir no banco
    com roteiro (os metadados vêm do roteiro, como no pipeline); vídeos
    avulsos continuam pelo script ``scripts/publish_tiktok_slot.py``.
    """
    factory = session_factory or SessionLocal
    with factory() as db:
        asset = db.get(Asset, asset_id)
        if asset is None:
            raise ValueError(f"Asset desconhecido: {asset_id!r}")
        script = asset.script
        if script is None:
            raise ValueError(f"Asset {asset_id} sem roteiro vinculado.")
        if dry_run:
            return {
                "status": "dry_run_ok",
                "asset_id": asset.id,
                "platform": "tiktok",
                "hook": script.hook,
            }
        service = publishing_service or PublishingService()
        pubs = service.publish_asset(
            db=db,
            asset=asset,
            script=script,
            platforms=["tiktok"],
            channel_id=channel_id,
        )
        if not pubs:
            return {
                "status": "skipped",
                "asset_id": asset.id,
                "platform": "tiktok",
                "reason": "nenhum publicador TikTok disponível",
            }
        pub = pubs[0]
        return {
            "status": pub.status,
            "asset_id": asset.id,
            "platform": "tiktok",
            "publication_id": pub.id,
            "url": pub.url,
        }
