import html
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from viralpanel.telegram.client import BaseTelegramClient

SUPPORTED_PLATFORMS: tuple[str, ...] = ("tiktok", "instagram", "facebook", "youtube")

# Limite de texto do Telegram é 4096 caracteres; o preview (fatos + fontes +
# captions) vai como mensagem separada porque não cabe na legenda do vídeo (1024).
MAX_PREVIEW_CHARS: int = 4000


@dataclass(frozen=True)
class ApprovalCallback:
    action: str
    run_id: str
    platform: str | None = None

    def __iter__(self) -> Iterator[str | None]:
        yield self.action
        yield self.run_id
        yield self.platform


def build_approval_inline_keyboard(run_id: str) -> dict:
    """Botões de aprovação com callback_data compacto.

    O Telegram limita callback_data a 64 bytes: o formato antigo
    (``approve_platform:instagram:<run_id>``) estoura com run_id
    longo — o E2E de inteligencia-artificial (12/12/2026) falhou no
    envio com BUTTON_DATA_INVALID (68 bytes). O formato novo usa
    códigos curtos (``ap:ig:<run_id>``); o parser aceita os dois.
    """
    _check_callback_size(f"ap:ig:{run_id}")
    _check_callback_size(f"aa:{run_id}")
    return {
        "inline_keyboard": [
            [
                {"text": "TikTok 🎵", "callback_data": f"ap:tt:{run_id}"},
                {"text": "Instagram 📸", "callback_data": f"ap:ig:{run_id}"},
                {"text": "Facebook 📘", "callback_data": f"ap:fb:{run_id}"},
                {"text": "YouTube ▶️", "callback_data": f"ap:yt:{run_id}"},
            ],
            [
                {"text": "Aprovar Todas ✅", "callback_data": f"aa:{run_id}"},
            ],
            [
                {"text": "Rejeitar ❌", "callback_data": f"rj:{run_id}"},
            ],
        ]
    }


def _check_callback_size(callback_data: str) -> None:
    if len(callback_data.encode("utf-8")) > 64:
        raise ValueError(
            f"callback_data com mais de 64 bytes ({len(callback_data.encode('utf-8'))}): "
            f"{callback_data!r} — o Telegram rejeita com BUTTON_DATA_INVALID"
        )


#: Códigos curtos de plataforma no callback_data compacto.
_SHORT_PLATFORMS = {"tt": "tiktok", "ig": "instagram", "fb": "facebook", "yt": "youtube"}


def parse_approval_callback_data(callback_data: str) -> ApprovalCallback:
    """Valida e extrai (action, run_id, platform) do callback_data do Telegram."""
    if not isinstance(callback_data, str) or ":" not in callback_data:
        raise ValueError(f"callback_data inválido: {callback_data}")

    parts = callback_data.split(":")
    prefix = parts[0]

    if prefix == "approve_platform":
        if len(parts) != 3:
            raise ValueError(f"Formato inválido para approve_platform: {callback_data}")
        _, platform, run_id = parts
        platform = platform.strip().lower()
        run_id = run_id.strip()
        if platform not in SUPPORTED_PLATFORMS or not run_id:
            raise ValueError(f"Plataforma ou run_id inválido em callback_data: {callback_data}")
        return ApprovalCallback(action="approve_platform", run_id=run_id, platform=platform)

    if prefix == "ap":
        # Formato compacto (pós-12/12/2026): ap:<tt|ig|fb|yt>:<run_id>.
        if len(parts) != 3:
            raise ValueError(f"Formato inválido para ap: {callback_data}")
        _, code, run_id = parts
        platform = _SHORT_PLATFORMS.get(code.strip().lower())
        run_id = run_id.strip()
        if platform is None or not run_id:
            raise ValueError(f"Plataforma ou run_id inválido em callback_data: {callback_data}")
        return ApprovalCallback(action="approve_platform", run_id=run_id, platform=platform)

    if prefix in ("approve_all", "approve", "aa"):
        if len(parts) != 2 or not parts[1].strip():
            raise ValueError(f"Formato inválido para {prefix}: {callback_data}")
        return ApprovalCallback(action="approve_all", run_id=parts[1].strip(), platform=None)

    if prefix in ("reject", "rj"):
        if len(parts) != 2 or not parts[1].strip():
            raise ValueError(f"Formato inválido para {prefix}: {callback_data}")
        return ApprovalCallback(action="reject", run_id=parts[1].strip(), platform=None)

    raise ValueError(f"Ação de callback inválida: {callback_data}")


def send_approval_request(
    client: BaseTelegramClient,
    run_id: str,
    video_path: Path,
    hook: str = "",
    score: float | None = None,
    preview: str = "",
    chat_id: str | None = None,
) -> dict:
    """Envia o pedido de aprovação: preview com fatos/fontes + vídeo com botões.

    O preview (quando informado) vai como mensagem de texto separada ANTES do
    vídeo, porque a legenda do vídeo é limitada a 1024 caracteres e os fatos
    com fontes não caberiam nela. Sem preview, o comportamento é o de antes
    (só o vídeo com gancho e score).

    ``chat_id`` (E4): chat do dono do canal; sem ele, vale o chat padrão
    do cliente (TELEGRAM_CHAT_ID global).
    """
    if preview and preview.strip():
        # Escapa HTML porque o texto vem do roteiro (conteúdo do LLM).
        client.send_message(
            text=html.escape(preview.strip()[:MAX_PREVIEW_CHARS]),
            chat_id=chat_id,
        )
    score_str = f"{score:.1f}" if score is not None else "N/A"
    caption = (
        f"🎥 <b>Preview — Aprovação Supervisionada</b>\n"
        f"• <b>Run ID:</b> <code>{run_id}</code>\n"
        f"• <b>Gancho:</b> {hook or 'N/A'}\n"
        f"• <b>Viral Score:</b> {score_str}\n\n"
        f"Deseja aprovar a publicação deste vídeo nas redes?"
    )
    markup = build_approval_inline_keyboard(run_id)
    return client.send_video(
        video_path=video_path, caption=caption, reply_markup=markup,
        chat_id=chat_id,
    )


