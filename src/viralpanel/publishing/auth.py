from dataclasses import dataclass
import re

from viralpanel.config import get_settings


#: X3/X5: sinais de token expirado/revogado nas mensagens de erro dos
#: publicadores (o corpo do erro vem sanitizado, sem o token). Meta
#: Graph devolve erro 190 ("Error validating access token"); Google
#: devolve invalid_grant quando o refresh expirou; TikTok devolve 401
#: com access_token expirado. Detectar aqui vira
#: ``connection.status = expired`` + alerta no Telegram, em vez de
#: falha silenciosa a cada publicação.
_EXPIRED_TOKEN_PATTERNS = (
    re.compile(r'"code"\s*:\s*190\b'),
    re.compile(r"error validating access token", re.IGNORECASE),
    re.compile(r"invalid_grant"),
    re.compile(r"invalid credentials", re.IGNORECASE),
    re.compile(r"access_token.{0,40}expir", re.IGNORECASE),
    re.compile(r"token.{0,30}expired", re.IGNORECASE),
)


def is_expired_token_error(error_message: str | None) -> bool:
    """True quando a mensagem indica token expirado/revogado (X3/X5)."""
    if not error_message:
        return False
    return any(p.search(error_message) for p in _EXPIRED_TOKEN_PATTERNS)


@dataclass
class PlatformCredentials:
    tiktok_access_token: str | None = None
    instagram_access_token: str | None = None
    instagram_account_id: str | None = None
    facebook_page_id: str | None = None
    facebook_page_access_token: str | None = None
    youtube_client_secret: str | None = None
    youtube_refresh_token: str | None = None

    @classmethod
    def from_settings(cls) -> "PlatformCredentials":
        settings = get_settings()
        return cls(
            tiktok_access_token=settings.tiktok_access_token,
            instagram_access_token=settings.instagram_access_token,
            instagram_account_id=settings.instagram_account_id,
            facebook_page_id=settings.facebook_page_id,
            facebook_page_access_token=settings.facebook_page_access_token,
            youtube_client_secret=settings.youtube_client_secret,
            youtube_refresh_token=settings.youtube_refresh_token,
        )

    def is_platform_configured(self, platform: str) -> bool:
        plat = platform.strip().lower()
        if plat == "tiktok":
            return bool(self.tiktok_access_token)
        elif plat in ("instagram", "reels"):
            return bool(self.instagram_access_token and self.instagram_account_id)
        elif plat in ("facebook", "fb", "facebook_pages"):
            return bool(self.facebook_page_id and self.facebook_page_access_token)
        elif plat in ("youtube", "shorts"):
            return bool(self.youtube_client_secret or self.youtube_refresh_token)
        return False

    def get_configured_platforms(self) -> list[str]:
        configured = []
        if self.is_platform_configured("tiktok"):
            configured.append("tiktok")
        if self.is_platform_configured("instagram"):
            configured.append("instagram")
        if self.is_platform_configured("facebook"):
            configured.append("facebook")
        if self.is_platform_configured("youtube"):
            configured.append("youtube")
        return configured

