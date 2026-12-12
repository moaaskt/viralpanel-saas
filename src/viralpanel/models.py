import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from viralpanel.database import Base


def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc)


#: Tenant padrão da implantação de dono único (Zunto): as linhas
#: existentes recebem este tenant_id na migration 004 (M3).
DEFAULT_TENANT_ID = "tenant-default"


class Tenant(Base):
    """Um cliente do SaaS (M3): isola canais, runs e publicações."""

    __tablename__ = "tenants"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    users: Mapped[list["User"]] = relationship(back_populates="tenant")


class User(Base):
    """Usuário do painel (S1/M3): login por e-mail/senha, papel owner/viewer."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(
        ForeignKey("tenants.id"), nullable=False, index=True
    )
    email: Mapped[str] = mapped_column(String(256), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    role: Mapped[str] = mapped_column(String(16), default="viewer", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    tenant: Mapped["Tenant"] = relationship(back_populates="users")


class Channel(Base):
    """Um canal (M1): liga um nicho a um conjunto de contas de rede, com
    grade de horários, fuso e voz/avatar próprios.

    ``schedule`` é JSON: ``{"tiktok": ["19:00"], "youtube": ["11:00", "19:00"]}``
    (mesma grade todos os dias; sem entrada, vale a grade do perfil Zunto).
    """

    __tablename__ = "channels"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(
        ForeignKey("tenants.id"), nullable=False, index=True
    )
    niche_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    timezone: Mapped[str] = mapped_column(
        String(64), default="America/Sao_Paulo", nullable=False
    )
    schedule: Mapped[dict | None] = mapped_column(JSON, default=dict)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # E4: aprovação por canal. ``approval_mode``: "manual" (padrão — o
    # pedido vai ao Telegram e nada publica sem o dono aprovar) ou "auto"
    # (aprova sozinho quando as regras objetivas passam: vídeo animado
    # validado pelo b-roll e score >= auto_min_score, quando definido).
    # ``telegram_chat_id``: chat do dono do canal no modo manual; sem ele,
    # vale o TELEGRAM_CHAT_ID global.
    approval_mode: Mapped[str] = mapped_column(
        String(16), default="manual", nullable=False
    )
    auto_min_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    telegram_chat_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )

    tenant: Mapped["Tenant"] = relationship()


class Connection(Base):
    """Conexão de rede de um canal (M2): tokens criptografados em repouso.

    ``access_token``/``refresh_token`` são guardados CIFRADOS (Fernet, chave
    em TOKEN_ENCRYPTION_KEY) — nunca em texto puro no banco, em log ou na
    API. ``account_id`` guarda o identificador da conta na rede (ex.:
    instagram_account_id, facebook page_id). ``status``: active | expired |
    error. Uma conexão por (canal, plataforma).
    """

    __tablename__ = "connections"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    channel_id: Mapped[str] = mapped_column(
        ForeignKey("channels.id"), nullable=False, index=True
    )
    platform: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    access_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    refresh_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    scope: Mapped[str | None] = mapped_column(String(512), nullable=True)
    account_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), default="active", nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )

    __table_args__ = (
        UniqueConstraint("channel_id", "platform", name="uq_connections_channel_platform"),
    )

    channel: Mapped["Channel"] = relationship()


class NicheRecord(Base):
    """Um nicho editável pelo front (M4): o YAML vira só o conjunto padrão.

    A tabela é semeada na migration 007 a partir de config/niches.yaml;
    depois disso, a tela/API edita a tabela com a mesma validação de
    ``viralpanel.niches`` (hexadecimal, faixas de tamanho). ``tema``,
    ``avatar`` e ``legenda`` são JSON com o mesmo formato do YAML.
    """

    __tablename__ = "niches"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    tema: Mapped[dict | None] = mapped_column(JSON, default=dict)
    tom_da_voz: Mapped[str] = mapped_column(Text, default="", nullable=False)
    cor_da_legenda: Mapped[str] = mapped_column(
        String(7), default="#FFD400", nullable=False
    )
    avatar: Mapped[dict | None] = mapped_column(JSON, default=dict)
    legenda: Mapped[dict | None] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )


class SourceVideo(Base):
    __tablename__ = "source_videos"
    # Unicidade composta (009): a mesma URL pode existir em nichos
    # diferentes; dentro de um nicho, cada URL aparece uma só vez.
    __table_args__ = (
        UniqueConstraint("url", "niche", name="uq_source_videos_url_niche"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    platform: Mapped[str] = mapped_column(String(32), default="tiktok")
    url: Mapped[str] = mapped_column(String(512))
    author: Mapped[str | None] = mapped_column(String(128))
    metrics: Mapped[dict | None] = mapped_column(JSON)
    score: Mapped[float | None] = mapped_column(Float, index=True)
    collected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    reservation_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    claimed_run_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    # Nicho do SaaS (B1): a garimpagem grava aqui; a seleção filtra por ele.
    # NULL = vídeo coletado antes da coluna existir (legado, tratado como
    # o nicho padrão "curiosidades" na seleção).
    niche: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    # M3: tenant dono do vídeo.
    tenant_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)

    scripts: Mapped[list["Script"]] = relationship(back_populates="source_video")


class Script(Base):
    __tablename__ = "scripts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    source_video_id: Mapped[str] = mapped_column(ForeignKey("source_videos.id"), index=True)
    transcription: Mapped[str | None] = mapped_column(Text)
    script_text: Mapped[str | None] = mapped_column(Text)
    hook: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    metadata_json: Mapped[dict | None] = mapped_column(JSON, default=dict)
    tenant_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)

    source_video: Mapped["SourceVideo"] = relationship(back_populates="scripts")
    assets: Mapped[list["Asset"]] = relationship(back_populates="script")


class Asset(Base):
    __tablename__ = "assets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    script_id: Mapped[str] = mapped_column(ForeignKey("scripts.id"), index=True)
    asset_type: Mapped[str] = mapped_column(String(32))
    file_path: Mapped[str] = mapped_column(String(512))
    duration_seconds: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    status: Mapped[str] = mapped_column(String(32), default="active", server_default="active", index=True)
    purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    tenant_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)

    script: Mapped["Script"] = relationship(back_populates="assets")
    publications: Mapped[list["Publication"]] = relationship(back_populates="asset")


class Publication(Base):
    __tablename__ = "publications"

    # E5: índice composto do filtro de slots (migration 011) — precisa
    # existir no modelo, senão o teste de drift acusa a migration.
    __table_args__ = (
        Index(
            "ix_publications_platform_status_scheduled_for",
            "platform",
            "status",
            "scheduled_for",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    asset_id: Mapped[str] = mapped_column(ForeignKey("assets.id"), index=True)
    platform: Mapped[str] = mapped_column(String(32))
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    url: Mapped[str | None] = mapped_column(String(512))
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    # Nicho do SaaS (B1): copiado do SourceVideo do roteiro na publicação.
    niche: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    # M3: tenant dono da publicação.
    tenant_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    # E6: contexto gravado na publicação (histórico estável, filtro no
    # banco): canal, gancho, voz e avatar do vídeo publicado.
    channel_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    hook: Mapped[str | None] = mapped_column(Text, nullable=True)
    voice: Mapped[str | None] = mapped_column(String(256), nullable=True)
    avatar: Mapped[str | None] = mapped_column(String(256), nullable=True)

    asset: Mapped["Asset"] = relationship(back_populates="publications")


class PipelineRun(Base):
    __tablename__ = "runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    stage: Mapped[str] = mapped_column(String(64), default="init")
    status: Mapped[str] = mapped_column(String(16), default="running", index=True)
    error_message: Mapped[str | None] = mapped_column(Text)
    duration_seconds: Mapped[float | None] = mapped_column(Float)
    run_metadata: Mapped[dict | None] = mapped_column(JSON)
    # Nicho do SaaS (B1): id do nicho da run (ex.: "animais"); NULL = Zunto
    # legado, sem nicho explícito (equivale a "curiosidades").
    niche: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    # M3: tenant dono da run.
    tenant_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
