"""Pydantic schemas for the ViralPanel REST API matching SQLAlchemy models."""

from datetime import datetime
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, ConfigDict


class HealthResponse(BaseModel):
    status: str
    database: str
    redis: str
    timestamp: datetime


class StatsResponse(BaseModel):
    total_runs: int
    total_videos: int
    total_scripts: int
    total_publications: int
    successful_runs: int
    failed_runs: int
    publications_by_platform: Dict[str, int]


class PipelineRunSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    started_at: datetime
    stage: str
    status: str
    error_message: Optional[str] = None
    duration_seconds: Optional[float] = None
    run_metadata: Optional[Dict[str, Any]] = None


class SourceVideoSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    platform: str
    url: str
    author: Optional[str] = None
    metrics: Optional[Dict[str, Any]] = None
    score: Optional[float] = None
    collected_at: datetime
    status: str


class ScriptSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    source_video_id: str
    transcription: Optional[str] = None
    script_text: Optional[str] = None
    hook: Optional[str] = None
    version: int
    created_at: datetime
    metadata_json: Optional[Dict[str, Any]] = None


class AssetSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    script_id: str
    asset_type: str
    file_path: str
    duration_seconds: Optional[float] = None
    created_at: datetime


class PublicationSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    asset_id: str
    platform: str
    scheduled_for: Optional[datetime] = None
    published_at: Optional[datetime] = None
    url: Optional[str] = None
    status: str
    # Enriquecimento da cadeia Asset -> Script (pode ser None quando o
    # asset não tem script associado): tema, gancho, voz e avatar.
    title: Optional[str] = None
    hook: Optional[str] = None
    voice: Optional[str] = None
    avatar: Optional[str] = None
    # E6: contexto gravado na publicação (filtro no banco).
    niche: Optional[str] = None
    channel_id: Optional[str] = None


class TriggerResponse(BaseModel):
    task_id: str
    message: str


class NicheTemaSchema(BaseModel):
    """Tema do nicho: o que a garimpagem busca."""

    topicos: List[str] = []
    hashtags: List[str] = []
    buscas: List[str] = []


class NicheAvatarSchema(BaseModel):
    """Avatar do nicho (padrão = padrão do Zunto quando não definido)."""

    imagem: Optional[str] = None
    tamanho: int = 165
    posicao: str = "inferior-direita"
    borda_cor: str = "#FFD400"
    borda_largura: int = 6


class NicheLegendaSchema(BaseModel):
    """Legenda do nicho (padrão = padrão do Zunto quando não definido)."""

    fonte: str = "Montserrat"
    tamanho: int = 58
    cor_texto: str = "#FFFFFF"
    cor_fundo: str = "#000000"
    posicao: str = "inferior-esquerda"


class NicheSchema(BaseModel):
    """Um nicho do ViralPanel SaaS: só tema, tom da voz e cor da legenda."""

    id: str
    display_name: str
    tema: NicheTemaSchema
    tom_da_voz: str
    cor_da_legenda: str
    avatar: NicheAvatarSchema = NicheAvatarSchema()
    legenda: NicheLegendaSchema = NicheLegendaSchema()


class NicheUpsert(BaseModel):
    """Criação/edição de nicho (M4): os mesmos campos do YAML.

    A validação é a de ``viralpanel.niches`` (hexadecimal, faixas de
    tamanho, posições válidas); erro vira 400 na rota.
    """

    display_name: str
    tema: NicheTemaSchema = NicheTemaSchema()
    tom_da_voz: str = ""
    cor_da_legenda: str = "#FFD400"
    avatar: NicheAvatarSchema = NicheAvatarSchema()
    legenda: NicheLegendaSchema = NicheLegendaSchema()


class NicheCreate(NicheUpsert):
    """Criação de nicho: como o upsert, mais o id (slug)."""

    id: str


class TriggerPipelineRequest(BaseModel):
    """Body opcional de POST /runs/trigger.

    ``niche`` é o id de um nicho conhecido (config/niches.yaml). Sem ele,
    a esteira roda no comportamento atual (Zunto/curiosidades). A
    existência do nicho é validada na rota (get_niche -> 400), e não
    num validador Pydantic, porque falha de validador viraria 422.

    ``channel_id`` (M1) dispara a esteira de um canal: o nicho, o fuso e
    a grade vêm do canal, e o ``niche`` do body é ignorado.
    """

    niche: Optional[str] = None
    channel_id: Optional[str] = None


class ChannelSchema(BaseModel):
    """Um canal (M1): nicho + grade de horários + fuso, por tenant.

    E4: ``approval_mode`` ("manual" | "auto"), ``auto_min_score`` e
    ``telegram_chat_id`` do canal.
    """

    model_config = ConfigDict(from_attributes=True)

    id: str
    tenant_id: str
    niche_id: str
    name: str
    timezone: str
    schedule: Optional[Dict[str, List[str]]] = None
    active: bool
    approval_mode: str = "manual"
    auto_min_score: Optional[float] = None
    telegram_chat_id: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class ChannelCreate(BaseModel):
    """Criação de canal; a grade é opcional (sem ela, vale o perfil Zunto)."""

    niche_id: str
    name: str
    timezone: str = "America/Sao_Paulo"
    schedule: Optional[Dict[str, List[str]]] = None
    active: bool = True
    approval_mode: str = "manual"
    auto_min_score: Optional[float] = None
    telegram_chat_id: Optional[str] = None


class ChannelUpdate(BaseModel):
    """Atualização parcial de canal (só os campos enviados mudam)."""

    name: Optional[str] = None
    timezone: Optional[str] = None
    schedule: Optional[Dict[str, List[str]]] = None
    active: Optional[bool] = None
    approval_mode: Optional[str] = None
    auto_min_score: Optional[float] = None
    telegram_chat_id: Optional[str] = None


class ConnectionSchema(BaseModel):
    """Uma conexão de rede do canal (M2): nunca expõe tokens.

    Só indica se há token e os últimos 4 caracteres do token de acesso.
    """

    id: str
    channel_id: str
    platform: str
    expires_at: Optional[datetime] = None
    scope: Optional[str] = None
    account_id: Optional[str] = None
    status: str
    has_access_token: bool = False
    access_token_last4: Optional[str] = None
    has_refresh_token: bool = False
    created_at: datetime
    updated_at: datetime


class ConnectionUpsert(BaseModel):
    """Criação/atualização de conexão; só os campos enviados mudam."""

    platform: str
    access_token: Optional[str] = None
    refresh_token: Optional[str] = None
    expires_at: Optional[datetime] = None
    scope: Optional[str] = None
    account_id: Optional[str] = None
