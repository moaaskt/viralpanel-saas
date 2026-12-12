"""REST API Routes for ViralPanel."""

from datetime import datetime, timezone
import hmac
import json
import threading
import time
from pathlib import Path
from typing import List, Optional
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
import redis
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from viralpanel.api.auth import get_current_user, require_owner
from viralpanel.api.schemas import (
    AssetSchema,
    ChannelCreate,
    ChannelSchema,
    ChannelUpdate,
    ConnectionSchema,
    ConnectionUpsert,
    HealthResponse,
    NicheAvatarSchema,
    NicheCreate,
    NicheLegendaSchema,
    NicheSchema,
    NicheTemaSchema,
    NicheUpsert,
    PipelineRunSchema,
    PublicationSchema,
    ScriptSchema,
    SourceVideoSchema,
    StatsResponse,
    TriggerPipelineRequest,
    TriggerResponse,
)
from viralpanel.config import get_settings
from viralpanel.database import get_db_session
from viralpanel.idempotency import IdempotencyManager
from viralpanel.models import (
    Asset,
    Channel,
    Connection,
    NicheRecord,
    PipelineRun,
    Publication,
    Script,
    SourceVideo,
    User,
)
from viralpanel.niches import (
    load_niches_merged,
    niche_from_payload,
    niche_to_record_values,
    record_to_niche,
    resolve_niche,
)
from viralpanel.publishing.connections import (
    connection_tokens,
    get_connection,
    list_connections,
    token_last4,
    upsert_connection,
)
from viralpanel.publishing.service import KNOWN_PLATFORMS
from viralpanel.observability.pagination import (
    TOTAL_COUNT_HEADER,
    apply_list_query,
    resolve_list_query,
)
from viralpanel.observability.service import enrich_publication
from viralpanel.stale_runs import mark_stale_runs_failed
from viralpanel.publishing.service import PublishingService
from viralpanel.telegram.client import MockTelegramClient, TelegramClient
from viralpanel.telegram.service import SupervisionService

#: Rotas protegidas por sessão (S1): tudo aqui exige usuário autenticado;
#: a dependência é aplicada no include_router em api/app.py.
router = APIRouter()

#: Rotas públicas: /health (monitoramento) e o webhook do Telegram, que
#: tem o próprio segredo (X-Telegram-Bot-Api-Secret-Token, fail-closed).
public_router = APIRouter()

#: Ordenações aceitas por lista (nome -> colunas; a primeira é a
#: principal, as demais são desempates fixos decrescentes).
RUN_SORTS = {
    "id": (PipelineRun.id,),
    "started_at": (PipelineRun.started_at,),
    "status": (PipelineRun.status, PipelineRun.started_at.desc()),
    "stage": (PipelineRun.stage, PipelineRun.started_at.desc()),
    "duration_seconds": (PipelineRun.duration_seconds,),
}
VIDEO_SORTS = {
    "score": (SourceVideo.score, SourceVideo.collected_at.desc()),
    "collected_at": (SourceVideo.collected_at,),
    "status": (SourceVideo.status, SourceVideo.collected_at.desc()),
    "id": (SourceVideo.id,),
}
SCRIPT_SORTS = {
    "created_at": (Script.created_at,),
    "version": (Script.version,),
    "id": (Script.id,),
}
PUBLICATION_SORTS = {
    "published_at": (Publication.published_at,),
    "status": (Publication.status, Publication.published_at.desc()),
    "platform": (Publication.platform, Publication.published_at.desc()),
    "id": (Publication.id,),
}
ASSET_SORTS = {
    "created_at": (Asset.created_at,),
    "asset_type": (Asset.asset_type,),
    "id": (Asset.id,),
}

_redis_clients: dict[str, redis.Redis] = {}
_redis_clients_lock = threading.Lock()

#: E5: cache curto do /stats por (tenant, engine) por 30 s. Os counts
#: varrem 6 tabelas; o painel chama /stats a cada refresh e não precisa
#: de precisão de segundo. A chave inclui o engine para que bancos
#: diferentes (ex.: cada teste com seu SQLite em memória) nunca
#: compartilhem o cache; em produção há um único engine e o cache vale.
#: TTL lido a cada chamada p/ o teste poder encurtá-lo sem reiniciar.
STATS_CACHE_TTL_SECONDS = 30
_stats_cache: dict = {}
_stats_cache_lock = threading.Lock()


def _stats_cache_get(db: Session, tenant_id: str) -> "StatsResponse | None":
    with _stats_cache_lock:
        entry = _stats_cache.get((tenant_id, db.get_bind()))
    if entry is None:
        return None
    cached_at, response = entry
    if time.monotonic() - cached_at > STATS_CACHE_TTL_SECONDS:
        return None
    return response


def _stats_cache_set(db: Session, tenant_id: str, response: "StatsResponse") -> None:
    with _stats_cache_lock:
        if len(_stats_cache) > 128:
            _stats_cache.clear()
        _stats_cache[(tenant_id, db.get_bind())] = (time.monotonic(), response)

#: config/niches.yaml do repo (caminho absoluto: a API não depende do CWD).
_NICHES_PATH = Path(__file__).resolve().parents[3] / "config" / "niches.yaml"


def _niche_to_schema(niche) -> NicheSchema:
    """Converte o dataclass Niche (viralpanel.niches) para o schema da API."""
    return NicheSchema(
        id=niche.id,
        display_name=niche.display_name,
        tema=NicheTemaSchema(
            topicos=list(niche.tema.topicos),
            hashtags=list(niche.tema.hashtags),
            buscas=list(niche.tema.buscas),
        ),
        tom_da_voz=niche.tom_da_voz,
        cor_da_legenda=niche.cor_da_legenda,
        avatar=NicheAvatarSchema(
            imagem=niche.avatar.imagem,
            tamanho=niche.avatar.tamanho,
            posicao=niche.avatar.posicao,
            borda_cor=niche.avatar.borda_cor,
            borda_largura=niche.avatar.borda_largura,
        ),
        legenda=NicheLegendaSchema(
            fonte=niche.legenda.fonte,
            tamanho=niche.legenda.tamanho,
            cor_texto=niche.legenda.cor_texto,
            cor_fundo=niche.legenda.cor_fundo,
            posicao=niche.legenda.posicao,
        ),
    )


def _get_redis_client(redis_url: str) -> redis.Redis:
    """Return a cached Redis client keyed by URL with explicit timeouts."""
    with _redis_clients_lock:
        client = _redis_clients.get(redis_url)
        if client is None:
            client = redis.Redis.from_url(
                redis_url,
                socket_connect_timeout=1.0,
                socket_timeout=1.0,
            )
            _redis_clients[redis_url] = client
        return client


class _LazyWebhookPublishingService:
    """Instancia PublishingService apenas quando um callback aprovado exigir publicação."""

    def __init__(self, notifier):
        self._notifier = notifier
        self._instance = None

    def publish_asset(
        self,
        db: Session,
        asset: Asset,
        script: Script,
        platforms: list[str] | None = None,
    ):
        if self._instance is None:
            self._instance = PublishingService(notifier=self._notifier)
        return SupervisionService._dispatch_publish_asset(
            publishing_service=self._instance,
            db=db,
            asset=asset,
            platforms=platforms,
        )


def _build_webhook_supervision(settings) -> tuple[SupervisionService, object]:
    if not settings.telegram_chat_id or not str(settings.telegram_chat_id).strip():
        raise PermissionError("TELEGRAM_CHAT_ID não configurado (fail-closed).")

    locker = IdempotencyManager(client=_get_redis_client(settings.redis_url))
    if getattr(settings, "pipeline_mock_mode", False):
        tg_client = MockTelegramClient(default_chat_id=str(settings.telegram_chat_id))
    else:
        tg_client = TelegramClient(
            bot_token=settings.telegram_bot_token,
            default_chat_id=str(settings.telegram_chat_id),
        )
    supervision = SupervisionService(
        client=tg_client,
        supervised_mode=getattr(settings, "telegram_supervised_mode", True),
        authorized_chat_id=str(settings.telegram_chat_id),
        locker=locker,
    )
    publishing = _LazyWebhookPublishingService(notifier=supervision.notifier)
    return supervision, publishing



@public_router.get("/health", response_model=HealthResponse)
def get_health(db: Session = Depends(get_db_session)) -> HealthResponse:
    """Return system health status."""
    db_status = "connected"
    try:
        db.execute(select(1)).scalar()
    except Exception as exc:
        db_status = f"error: {exc}"

    redis_status = "connected"
    try:
        settings = get_settings()
        _get_redis_client(settings.redis_url).ping()
    except Exception as exc:
        redis_status = f"error: {exc}"

    return HealthResponse(
        status="healthy" if db_status == "connected" else "degraded",
        database=db_status,
        redis=redis_status,
        timestamp=datetime.now(timezone.utc),
    )


@router.get("/stats", response_model=StatsResponse)
def get_stats(
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> StatsResponse:
    """Return aggregated platform metrics (só do tenant do usuário — M3).

    E5: resposta em cache por tenant por 30 s (os counts varrem 6 tabelas).
    """
    cached = _stats_cache_get(db, user.tenant_id)
    if cached is not None:
        return cached
    total_runs = (
        db.scalar(
            select(func.count(PipelineRun.id)).where(
                PipelineRun.tenant_id == user.tenant_id
            )
        )
        or 0
    )
    successful_runs = (
        db.scalar(
            select(func.count(PipelineRun.id)).where(
                PipelineRun.status == "completed",
                PipelineRun.tenant_id == user.tenant_id,
            )
        )
        or 0
    )
    failed_runs = (
        db.scalar(
            select(func.count(PipelineRun.id)).where(
                PipelineRun.status == "failed",
                PipelineRun.tenant_id == user.tenant_id,
            )
        )
        or 0
    )
    total_videos = (
        db.scalar(
            select(func.count(SourceVideo.id)).where(
                SourceVideo.tenant_id == user.tenant_id
            )
        )
        or 0
    )
    total_scripts = (
        db.scalar(
            select(func.count(Script.id)).where(Script.tenant_id == user.tenant_id)
        )
        or 0
    )
    total_publications = (
        db.scalar(
            select(func.count(Publication.id)).where(
                Publication.tenant_id == user.tenant_id
            )
        )
        or 0
    )

    pub_by_platform_rows = db.execute(
        select(Publication.platform, func.count(Publication.id))
        .where(Publication.tenant_id == user.tenant_id)
        .group_by(Publication.platform)
    ).all()
    pubs_dict = {str(platform): count for platform, count in pub_by_platform_rows}

    response = StatsResponse(
        total_runs=total_runs,
        total_videos=total_videos,
        total_scripts=total_scripts,
        total_publications=total_publications,
        successful_runs=successful_runs,
        failed_runs=failed_runs,
        publications_by_platform=pubs_dict,
    )
    _stats_cache_set(db, user.tenant_id, response)
    return response


@router.get("/runs", response_model=List[PipelineRunSchema])
def list_runs(
    response: Response,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    page: int | None = Query(default=None, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=100),
    sort_by: str | None = Query(default=None),
    sort_dir: str = Query(default="desc"),
    status_filter: Optional[str] = Query(default=None, alias="status"),
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> List[PipelineRun]:
    """List execution pipeline runs ordered by start time desc.

    Antes de listar, reconcilia runs travadas (sem progresso há mais de
    30 min): elas passam a aparecer como falha com o motivo, em vez de
    ficarem "Em Andamento" para sempre. O total vai no header
    ``X-Total-Count``. Só as runs do tenant do usuário (M3).
    """
    mark_stale_runs_failed(db, tenant_id=user.tenant_id)
    list_query = resolve_list_query(
        page=page,
        page_size=page_size,
        sort_by=sort_by,
        sort_dir=sort_dir,
        limit=limit,
        offset=offset,
        allowed_sorts=RUN_SORTS,
        default_sort="started_at",
    )
    stmt = select(PipelineRun).where(PipelineRun.tenant_id == user.tenant_id)
    if status_filter:
        stmt = stmt.where(PipelineRun.status == status_filter)
    rows, total = apply_list_query(db, stmt, list_query)
    response.headers[TOTAL_COUNT_HEADER] = str(total)
    return rows


@router.get("/runs/{run_id}", response_model=PipelineRunSchema)
def get_run(
    run_id: str,
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> PipelineRun:
    """Get single pipeline run detail (404 se for de outro tenant — M3)."""
    run = db.get(PipelineRun, run_id)
    if not run or run.tenant_id != user.tenant_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Pipeline run {run_id} not found",
        )
    return run


@router.get("/niches", response_model=List[NicheSchema])
def list_niches_api(
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> List[NicheSchema]:
    """Lista os nichos: a tabela quando semeada, senão o YAML (M4)."""
    return [
        _niche_to_schema(niche) for niche in load_niches_merged(db, _NICHES_PATH)
    ]


@router.get("/niches/{niche_id}", response_model=NicheSchema)
def get_niche_api(
    niche_id: str,
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> NicheSchema:
    """Detalhe de um nicho pelo id; 404 se desconhecido (tabela, senão YAML)."""
    try:
        niche = resolve_niche(niche_id, db=db, path=_NICHES_PATH)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        )
    return _niche_to_schema(niche)


@router.post(
    "/niches",
    response_model=NicheSchema,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_owner)],
)
def create_niche_api(
    body: NicheCreate,
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> NicheSchema:
    """Cria um nicho na tabela (M4, só owner).

    A validação é a mesma do YAML (hex, faixas, posições); erro vira 400.
    O nicho já pode disparar a esteira sem editar arquivo nem reiniciar.
    """
    payload = body.model_dump()
    try:
        niche = niche_from_payload(payload)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )
    existing = db.get(NicheRecord, niche.id)
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Nicho {niche.id!r} já existe.",
        )
    record = NicheRecord(**niche_to_record_values(niche))
    db.add(record)
    db.commit()
    db.refresh(record)
    return _niche_to_schema(record_to_niche(record))


@router.put(
    "/niches/{niche_id}",
    response_model=NicheSchema,
    dependencies=[Depends(require_owner)],
)
def update_niche_api(
    niche_id: str,
    body: NicheUpsert,
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> NicheSchema:
    """Atualiza um nicho na tabela (M4, só owner).

    Nicho que só existe no YAML é materializado na tabela antes de
    atualizar, para a edição valer sem tocar no arquivo.
    """
    try:
        current = resolve_niche(niche_id, db=db, path=_NICHES_PATH)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        )
    payload = {"id": niche_id, **body.model_dump()}
    try:
        niche = niche_from_payload(payload)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )
    record = db.get(NicheRecord, niche_id)
    values = niche_to_record_values(niche)
    if record is None:
        record = NicheRecord(**values)
        db.add(record)
    else:
        for key, value in values.items():
            if key != "id":
                setattr(record, key, value)
    db.commit()
    db.refresh(record)
    return _niche_to_schema(record_to_niche(record))


@router.delete(
    "/niches/{niche_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_owner)],
)
def delete_niche_api(
    niche_id: str,
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> None:
    """Remove um nicho da tabela (M4, só owner).

    Recusa quando há canais usando o nicho, e quando o nicho só existe
    no YAML (a API não edita o arquivo).
    """
    record = db.get(NicheRecord, niche_id)
    if record is None:
        try:
            resolve_niche(niche_id, db=db, path=_NICHES_PATH)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Nicho {niche_id!r} só existe no YAML; remova-o de "
                "config/niches.yaml para excluí-lo."
            ),
        )
    in_use = db.scalar(
        select(func.count(Channel.id)).where(Channel.niche_id == niche_id)
    )
    if in_use:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Nicho {niche_id!r} está em uso por {in_use} canal(is).",
        )
    db.delete(record)
    db.commit()


# ------------------------------------------------------------------ Canais (M1)


def _validate_channel_schedule(schedule: dict | None) -> dict | None:
    """Valida a grade do canal: {plataforma: ["HH:MM", ...]}.

    Plataformas conhecidas e horários válidos; qualquer desvio vira 400.
    """
    if schedule is None:
        return None
    if not isinstance(schedule, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="schedule deve ser um objeto {plataforma: [\"HH:MM\", ...]}.",
        )
    for platform, slots in schedule.items():
        if platform not in KNOWN_PLATFORMS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Plataforma desconhecida na grade: {platform!r}.",
            )
        if not isinstance(slots, list):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"slots de {platform} devem ser uma lista de horários.",
            )
        for slot in slots:
            try:
                hour, minute = (int(part) for part in str(slot).split(":"))
            except (ValueError, AttributeError):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Horário inválido na grade: {slot!r} (use HH:MM).",
                ) from None
            if not (0 <= hour <= 23 and 0 <= minute <= 59):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Horário inválido na grade: {slot!r} (use HH:MM).",
                )
    return schedule


def _validate_channel_timezone(timezone_name: str) -> str:
    from zoneinfo import ZoneInfo

    try:
        ZoneInfo(timezone_name)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Fuso horário inválido: {timezone_name!r}.",
        ) from None
    return timezone_name


def _get_channel_for_tenant(db: Session, channel_id: str, tenant_id: str) -> Channel:
    """Canal do tenant; 404 se inexistente ou de outro tenant (M3)."""
    channel = db.get(Channel, channel_id)
    if channel is None or channel.tenant_id != tenant_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Canal {channel_id} não encontrado.",
        )
    return channel


@router.get("/channels", response_model=List[ChannelSchema])
def list_channels(
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> List[Channel]:
    """Lista os canais do tenant do usuário (M1/M3)."""
    return db.scalars(
        select(Channel)
        .where(Channel.tenant_id == user.tenant_id)
        .order_by(Channel.created_at)
    ).all()


def _validate_channel_approval(
    approval_mode: str | None, auto_min_score: float | None
) -> tuple[str | None, float | None]:
    """Valida o modo de aprovação do canal (E4)."""
    if approval_mode is None and auto_min_score is None:
        return None, None
    mode = (approval_mode or "manual").strip().lower()
    if mode not in ("manual", "auto"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"approval_mode inválido: {approval_mode!r} (use 'manual' ou 'auto').",
        )
    if auto_min_score is not None and not (0 <= auto_min_score <= 100):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="auto_min_score deve estar entre 0 e 100.",
        )
    return mode, auto_min_score


@router.post(
    "/channels",
    response_model=ChannelSchema,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_owner)],
)
def create_channel(
    body: ChannelCreate,
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> Channel:
    """Cria um canal no tenant do usuário (só owner)."""
    try:
        resolve_niche(body.niche_id, db=db, path=_NICHES_PATH)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )
    _validate_channel_timezone(body.timezone)
    approval_mode, auto_min_score = _validate_channel_approval(
        body.approval_mode, body.auto_min_score
    )
    channel = Channel(
        tenant_id=user.tenant_id,
        niche_id=body.niche_id,
        name=body.name,
        timezone=body.timezone,
        schedule=_validate_channel_schedule(body.schedule),
        active=body.active,
        approval_mode=approval_mode or "manual",
        auto_min_score=auto_min_score,
        telegram_chat_id=body.telegram_chat_id,
    )
    db.add(channel)
    db.commit()
    db.refresh(channel)
    return channel


@router.get("/channels/{channel_id}", response_model=ChannelSchema)
def get_channel(
    channel_id: str,
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> Channel:
    """Detalhe de um canal do tenant."""
    return _get_channel_for_tenant(db, channel_id, user.tenant_id)


@router.patch(
    "/channels/{channel_id}",
    response_model=ChannelSchema,
    dependencies=[Depends(require_owner)],
)
def update_channel(
    channel_id: str,
    body: ChannelUpdate,
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> Channel:
    """Atualiza nome, fuso, grade ou ativo do canal (só owner)."""
    channel = _get_channel_for_tenant(db, channel_id, user.tenant_id)
    if body.name is not None:
        channel.name = body.name
    if body.timezone is not None:
        channel.timezone = _validate_channel_timezone(body.timezone)
    if body.schedule is not None:
        channel.schedule = _validate_channel_schedule(body.schedule)
    if body.active is not None:
        channel.active = body.active
    if body.approval_mode is not None or body.auto_min_score is not None:
        mode, min_score = _validate_channel_approval(
            body.approval_mode if body.approval_mode is not None
            else channel.approval_mode,
            body.auto_min_score if body.auto_min_score is not None
            else channel.auto_min_score,
        )
        channel.approval_mode = mode or channel.approval_mode
        channel.auto_min_score = min_score
    if body.telegram_chat_id is not None:
        channel.telegram_chat_id = body.telegram_chat_id
    db.commit()
    db.refresh(channel)
    return channel


@router.delete(
    "/channels/{channel_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_owner)],
)
def delete_channel(
    channel_id: str,
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> None:
    """Remove um canal do tenant (só owner).

    Recusa quando há conexões vinculadas (M2): remova as conexões antes.
    """
    channel = _get_channel_for_tenant(db, channel_id, user.tenant_id)
    if list_connections(db, channel_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Canal tem conexões vinculadas; remova-as antes de excluir.",
        )
    db.delete(channel)
    db.commit()


# ------------------------------------------------------------------ Conexões (M2)


def _connection_to_schema(conn: Connection) -> ConnectionSchema:
    """Resposta da API para uma conexão — sem nenhum token (M2)."""
    access_token, refresh_token = connection_tokens(conn)
    return ConnectionSchema(
        id=conn.id,
        channel_id=conn.channel_id,
        platform=conn.platform,
        expires_at=conn.expires_at,
        scope=conn.scope,
        account_id=conn.account_id,
        status=conn.status,
        has_access_token=bool(access_token),
        access_token_last4=token_last4(access_token),
        has_refresh_token=bool(refresh_token),
        created_at=conn.created_at,
        updated_at=conn.updated_at,
    )


@router.get(
    "/channels/{channel_id}/connections",
    response_model=List[ConnectionSchema],
)
def list_channel_connections(
    channel_id: str,
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> List[ConnectionSchema]:
    """Lista as conexões de um canal do tenant (sem tokens — M2)."""
    _get_channel_for_tenant(db, channel_id, user.tenant_id)
    return [_connection_to_schema(c) for c in list_connections(db, channel_id)]


@router.post(
    "/channels/{channel_id}/connections",
    response_model=ConnectionSchema,
    dependencies=[Depends(require_owner)],
)
def upsert_channel_connection(
    channel_id: str,
    body: ConnectionUpsert,
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> ConnectionSchema:
    """Cria ou atualiza a conexão de uma plataforma do canal (só owner).

    Os tokens são cifrados em repouso; a resposta nunca os devolve.
    """
    _get_channel_for_tenant(db, channel_id, user.tenant_id)
    platform = body.platform.strip().lower()
    if platform not in KNOWN_PLATFORMS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Plataforma desconhecida: {body.platform!r}.",
        )
    conn = upsert_connection(
        db,
        channel_id=channel_id,
        platform=platform,
        access_token=body.access_token,
        refresh_token=body.refresh_token,
        expires_at=body.expires_at,
        scope=body.scope,
        account_id=body.account_id,
    )
    return _connection_to_schema(conn)


@router.delete(
    "/channels/{channel_id}/connections/{platform}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_owner)],
)
def delete_channel_connection(
    channel_id: str,
    platform: str,
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> None:
    """Remove a conexão de uma plataforma do canal (só owner)."""
    _get_channel_for_tenant(db, channel_id, user.tenant_id)
    conn = get_connection(db, channel_id, platform)
    if conn is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Conexão {platform} não encontrada.",
        )
    db.delete(conn)
    db.commit()


@router.post(
    "/runs/trigger",
    response_model=TriggerResponse,
    dependencies=[Depends(require_owner)],
)
def trigger_pipeline(
    body: Optional[TriggerPipelineRequest] = None,
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> TriggerResponse:
    """Trigger the daily automation pipeline manually via Celery.

    Antes de disparar, reconcilia runs travadas, para o novo disparo
    começar limpo (a run antiga morta não fica "Em Andamento" ao lado).
    Usa a sessão injetada (mesmo padrão dos outros endpoints) para o
    teste não depender do banco real.

    Body opcional ``{"niche": "<id>"}``: repassa o nicho para
    trigger_daily_pipeline; nicho desconhecido retorna 400 sem
    disparar a esteira. Sem body/nicho, o comportamento é o atual
    (Zunto/curiosidades).
    """
    niche = body.niche if body is not None else None
    channel_id = body.channel_id if body is not None else None
    # Validação ANTES do try/except abaixo: um HTTPException levantado
    # dentro dele seria convertido em 500 pelo handler genérico.
    if channel_id is not None:
        # M1: o canal define nicho/fuso/grade; o nicho do body é ignorado.
        _get_channel_for_tenant(db, channel_id, user.tenant_id)
    elif niche is not None:
        try:
            resolve_niche(niche, db=db, path=_NICHES_PATH)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            )
    try:
        mark_stale_runs_failed(db, tenant_id=user.tenant_id)
        from viralpanel.tasks import trigger_daily_pipeline
        if channel_id is not None:
            task = trigger_daily_pipeline.delay(
                channel_id=channel_id, tenant_id=user.tenant_id
            )
        elif niche is not None:
            task = trigger_daily_pipeline.delay(
                niche=niche, tenant_id=user.tenant_id
            )
        else:
            task = trigger_daily_pipeline.delay(tenant_id=user.tenant_id)
        return TriggerResponse(
            task_id=str(task.id),
            message="Esteira diária disparada com sucesso na fila Celery.",
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Falha ao disparar tarefa no Celery: {exc}",
        )


@router.get("/videos", response_model=List[SourceVideoSchema])
def list_videos(
    response: Response,
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0),
    page: int | None = Query(default=None, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=100),
    sort_by: str | None = Query(default=None),
    sort_dir: str = Query(default="desc"),
    status_filter: Optional[str] = Query(None, alias="status"),
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> List[SourceVideo]:
    """List discovered source videos (só do tenant do usuário — M3)."""
    list_query = resolve_list_query(
        page=page,
        page_size=page_size,
        sort_by=sort_by,
        sort_dir=sort_dir,
        limit=limit,
        offset=offset,
        allowed_sorts=VIDEO_SORTS,
        default_sort="score",
    )
    stmt = select(SourceVideo).where(SourceVideo.tenant_id == user.tenant_id)
    if status_filter:
        stmt = stmt.where(SourceVideo.status == status_filter)
    rows, total = apply_list_query(db, stmt, list_query)
    response.headers[TOTAL_COUNT_HEADER] = str(total)
    return rows


@router.get("/scripts", response_model=List[ScriptSchema])
def list_scripts(
    response: Response,
    source_video_id: Optional[str] = Query(None),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    page: int | None = Query(default=None, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=100),
    sort_by: str | None = Query(default=None),
    sort_dir: str = Query(default="desc"),
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> List[Script]:
    """List generated scripts (só do tenant do usuário — M3)."""
    list_query = resolve_list_query(
        page=page,
        page_size=page_size,
        sort_by=sort_by,
        sort_dir=sort_dir,
        limit=limit,
        offset=offset,
        allowed_sorts=SCRIPT_SORTS,
        default_sort="created_at",
    )
    stmt = select(Script).where(Script.tenant_id == user.tenant_id)
    if source_video_id:
        stmt = stmt.where(Script.source_video_id == source_video_id)
    rows, total = apply_list_query(db, stmt, list_query)
    response.headers[TOTAL_COUNT_HEADER] = str(total)
    return rows


@router.get("/publications", response_model=List[PublicationSchema])
def list_publications(
    response: Response,
    asset_id: Optional[str] = Query(None),
    platform: Optional[str] = Query(None),
    status_filter: Optional[str] = Query(default=None, alias="status"),
    niche: Optional[str] = Query(None),
    channel_id: Optional[str] = Query(None),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    page: int | None = Query(default=None, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=100),
    sort_by: str | None = Query(default=None),
    sort_dir: str = Query(default="desc"),
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> List[PublicationSchema]:
    """List publications and schedules (só do tenant do usuário — M3).

    E6: filtros por nicho e canal rodam no banco (colunas gravadas na
    publicação), com paginação. O enriquecimento (tema, gancho, voz e
    avatar) prefere o contexto gravado; a cadeia Asset -> Script só é
    usada quando a linha é antiga.
    O total vai no header ``X-Total-Count``.
    """
    list_query = resolve_list_query(
        page=page,
        page_size=page_size,
        sort_by=sort_by,
        sort_dir=sort_dir,
        limit=limit,
        offset=offset,
        allowed_sorts=PUBLICATION_SORTS,
        default_sort="published_at",
    )
    stmt = select(Publication).where(Publication.tenant_id == user.tenant_id)
    if asset_id:
        stmt = stmt.where(Publication.asset_id == asset_id)
    if platform:
        stmt = stmt.where(Publication.platform == platform)
    if status_filter:
        stmt = stmt.where(Publication.status == status_filter)
    if niche:
        stmt = stmt.where(Publication.niche == niche)
    if channel_id:
        stmt = stmt.where(Publication.channel_id == channel_id)
    rows, total = apply_list_query(db, stmt, list_query)
    response.headers[TOTAL_COUNT_HEADER] = str(total)
    return [enrich_publication(db, pub) for pub in rows]


@router.get("/assets", response_model=List[AssetSchema])
def list_assets(
    response: Response,
    script_id: Optional[str] = Query(None),
    asset_type: Optional[str] = Query(None),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    page: int | None = Query(default=None, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=100),
    sort_by: str | None = Query(default=None),
    sort_dir: str = Query(default="desc"),
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> List[Asset]:
    """List generated assets (só do tenant do usuário — M3)."""
    list_query = resolve_list_query(
        page=page,
        page_size=page_size,
        sort_by=sort_by,
        sort_dir=sort_dir,
        limit=limit,
        offset=offset,
        allowed_sorts=ASSET_SORTS,
        default_sort="created_at",
    )
    stmt = select(Asset).where(Asset.tenant_id == user.tenant_id)
    if script_id:
        stmt = stmt.where(Asset.script_id == script_id)
    if asset_type:
        stmt = stmt.where(Asset.asset_type == asset_type)
    rows, total = apply_list_query(db, stmt, list_query)
    response.headers[TOTAL_COUNT_HEADER] = str(total)
    return rows


@public_router.post("/telegram/webhook")
async def telegram_webhook(
    request: Request,
    db: Session = Depends(get_db_session),
    x_telegram_bot_api_secret_token: Optional[str] = Header(
        default=None, alias="X-Telegram-Bot-Api-Secret-Token"
    ),
) -> dict:
    """Receive and process interactive Telegram callback updates (fail-closed)."""
    settings = get_settings()
    configured_secret = settings.telegram_webhook_secret
    if not configured_secret or not str(configured_secret).strip():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Telegram webhook secret is not configured (fail-closed).",
        )
    if not x_telegram_bot_api_secret_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-Telegram-Bot-Api-Secret-Token header.",
        )
    if not hmac.compare_digest(
        str(x_telegram_bot_api_secret_token), str(configured_secret)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid X-Telegram-Bot-Api-Secret-Token header.",
        )

    raw_body = await request.body()
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid Telegram Update JSON payload.",
        )

    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Telegram Update payload must be a JSON object.",
        )

    try:
        supervision, publishing = _build_webhook_supervision(settings)
        return supervision.process_telegram_update(
            db=db,
            update=payload,
            publishing_service=publishing,
        )
    except PermissionError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )

