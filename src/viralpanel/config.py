from functools import lru_cache

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

#: Senha padrão do banco que NUNCA pode subir em produção (S4).
DEFAULT_DB_PASSWORD = "viralpass"
#: Segredo de autenticação padrão — só vale em desenvolvimento (S4).
DEFAULT_AUTH_SECRET_KEY = "dev-only-change-me-in-production"


class Settings(BaseSettings):
    env: str = "development"
    database_url: str = "postgresql+psycopg2://viraluser:viralpass@127.0.0.1:5432/viralpanel"
    redis_url: str = "redis://127.0.0.1:6379/0"
    celery_broker_url: str = "redis://127.0.0.1:6379/0"
    celery_result_backend: str = "redis://127.0.0.1:6379/0"
    storage_dir: str = "./storage"
    # E3: backend de armazenamento ("local" | "s3"). "local" é o padrão e
    # mantém o comportamento atual; "s3" usa bucket S3 ou R2 (endpoint)
    # e o banco passa a guardar a chave do objeto. Sem bucket, a subida
    # falha (fail-closed) — ver _fail_closed_in_production e o validador
    # abaixo, que vale em qualquer ambiente.
    storage_backend: str = "local"
    storage_s3_bucket: str | None = None
    storage_s3_endpoint_url: str | None = None
    storage_s3_region: str | None = None
    storage_s3_prefix: str = ""
    timezone: str = "America/Sao_Paulo"
    log_level: str = "INFO"
    # CORS (S3): lista explícita de origens, separadas por vírgula.
    # Nunca "*" com credentials — a app recusa subir nessa combinação.
    cors_origins: str = "http://127.0.0.1:5173,http://localhost:5173"
    # Autenticação (S1): segredo HMAC dos JWTs de sessão.
    auth_secret_key: str = DEFAULT_AUTH_SECRET_KEY
    auth_token_ttl_hours: int = 12
    # Criptografia de tokens por canal (M2): chave Fernet (base64 urlsafe).
    # Em produção é obrigatória; em dev, uma chave efêmera é gerada.
    token_encryption_key: str | None = None
    # Bootstrap do primeiro dono (M3/S1): cria o usuário owner na subida
    # quando as duas variáveis estão definidas. Sem elas, nada é criado.
    admin_email: str | None = None
    admin_password: str | None = None
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-3.5-flash"
    gemini_fallback_model: str = "gemini-3.5-flash-lite"
    groq_api_key: str | None = None
    # Groq (12/12/2026): llama-3.3-70b-versatile foi aposentado pela Groq
    # em 16/08/2026 (HTTP 404 model_not_found) e o substituto recomendado
    # é openai/gpt-oss-120b — verificado ao vivo nesta fase. O .env do
    # Moacir já trazia GROQ_MODEL=openai/gpt-oss-120b; o padrão do código
    # agora é o mesmo, para não quebrar em silêncio sem a variável.
    groq_model: str = "openai/gpt-oss-120b"
    openrouter_api_key: str | None = None
    openrouter_model: str = "meta-llama/llama-3.3-70b-instruct:free"
    whisper_model: str = "small"
    # X1 (ADR 0001): fonte de conteúdo. Só "original_only" existe: o
    # vídeo garimpado é só sinal de tema/estrutura; o final é original
    # (roteiro novo + banco licenciado ou gerado). Qualquer outro valor
    # recusa a subida — a decisão vive em código, não só em documento.
    content_source_mode: str = "original_only"
    # X2 (ADR 0002): provedor de voz. Só "edge" (ativo) e "xtts" (local,
    # quando configurado) existem; um provedor contratado
    # (elevenlabs/azure/google) só entra com implementação + teste —
    # pedir um deles sem implementar cairia em silêncio no Edge.
    tts_provider: str = "edge"
    edge_tts_voice: str = "pt-BR-AntonioNeural"
    edge_tts_rate: str = "+8%"
    speaker_wav_path: str | None = "assets/creator_voice.wav"
    avatar_image_path: str = "assets/creator_avatar.png"
    pipeline_mock_mode: bool = False
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None
    telegram_supervised_mode: bool = True
    telegram_webhook_secret: str | None = None
    tiktok_cookies_path: str | None = None
    # B-roll Fase 1B (V3/V4): chaves de banco de vídeos e teto de IA.
    # Padrão ZERO de orçamento: sem orçamento configurado, nenhuma chamada
    # paga de geração acontece. O modelo de vídeo vem de variável de
    # ambiente porque a Google já descontinuou um modelo antes.
    pexels_api_key: str | None = None
    pixabay_api_key: str | None = None
    # Clipes pré-gerados no Google Flow (custo zero): pasta com um arquivo
    # por cena (scene-00.mp4, ...). None = sem clipes gerados; a cascata
    # começa no b-roll. Ver viralpanel.broll.generated.
    generated_clips_dir: str | None = None
    broll_omni_model: str | None = None
    broll_omni_api_key: str | None = None
    broll_budget_per_video_usd: float = 0.0
    broll_budget_per_day_usd: float = 0.0
    broll_omni_price_per_second_usd: float = 0.07
    broll_max_generative_scenes_per_video: int = 2
    tiktok_access_token: str | None = None
    tiktok_refresh_token: str | None = None
    tiktok_client_key: str | None = None
    tiktok_client_secret: str | None = None
    tiktok_open_id: str | None = None
    tiktok_token_expires_at: str | None = None
    tiktok_refresh_expires_at: str | None = None
    tiktok_scope: str | None = None
    instagram_access_token: str | None = None
    instagram_account_id: str | None = None
    facebook_page_id: str | None = None
    facebook_page_access_token: str | None = None
    youtube_client_id: str | None = None
    youtube_client_secret: str | None = None
    youtube_refresh_token: str | None = None

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def cors_origins_list(self) -> list[str]:
        """Origens CORS explícitas (S3); lista vazia = só mesmo site."""
        return [o.strip() for o in (self.cors_origins or "").split(",") if o.strip()]

    @property
    def is_production(self) -> bool:
        return self.env.strip().lower() == "production"

    @model_validator(mode="after")
    def _validate_content_and_tts(self) -> "Settings":
        """X1/X2: modo de conteúdo e provedor de voz fail-closed."""
        if (self.content_source_mode or "").strip().lower() != "original_only":
            raise ValueError(
                "CONTENT_SOURCE_MODE inválido: só 'original_only' é aceito "
                "(ADR 0001 — nunca republicar vídeo de terceiro)."
            )
        if (self.tts_provider or "").strip().lower() not in ("edge", "xtts"):
            raise ValueError(
                f"TTS_PROVIDER inválido: {self.tts_provider!r} (use 'edge' ou "
                "'xtts'; um provedor contratado exige implementação — ADR 0002)."
            )
        return self

    @model_validator(mode="after")
    def _validate_storage_backend(self) -> "Settings":
        """E3: backend desconhecido ou S3 sem bucket falha na subida."""
        backend = (self.storage_backend or "local").strip().lower()
        if backend not in ("local", "s3"):
            raise ValueError(
                f"STORAGE_BACKEND inválido: {backend!r} (use 'local' ou 's3')."
            )
        if backend == "s3" and not (self.storage_s3_bucket or "").strip():
            raise ValueError(
                "STORAGE_BACKEND=s3 sem STORAGE_S3_BUCKET: defina o bucket "
                "(S3 ou R2) antes de subir."
            )
        return self

    @model_validator(mode="after")
    def _fail_closed_in_production(self) -> "Settings":
        """S4: em produção, recusar subir com credenciais padrão.

        Cobre a senha padrão do banco, o segredo de sessão padrão e a
        ausência da chave de criptografia dos tokens por canal (M2).
        Em desenvolvimento nada muda.
        """
        if not self.is_production:
            return self
        if DEFAULT_DB_PASSWORD in (self.database_url or ""):
            raise ValueError(
                "ENV=production com a senha padrão do banco (viralpass): "
                "defina DATABASE_URL com uma senha forte."
            )
        if self.auth_secret_key == DEFAULT_AUTH_SECRET_KEY:
            raise ValueError(
                "ENV=production com AUTH_SECRET_KEY padrão: defina um segredo forte."
            )
        if not self.token_encryption_key:
            raise ValueError(
                "ENV=production sem TOKEN_ENCRYPTION_KEY: defina a chave Fernet "
                "para criptografar os tokens por canal."
            )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
