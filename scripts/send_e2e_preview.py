"""Envia a prévia de um E2E SaaS ao Telegram do Moacir — SÓ DEPOIS DO QA.

Uso:
    python scripts/send_e2e_preview.py --preview-json /caminho/preview.json

Lê o preview.json gravado por scripts/e2e_nicho_video_telegram.py
(--no-telegram) e envia: (1) mensagem de texto com fato/fonte/narração,
de onde veio cada cena do b-roll e os prompts de vídeo para o Flow;
(2) o vídeo. Não publica em nenhuma plataforma — só prévia.

Regra: rodar este script SOMENTE depois de assistir ao vídeo e conferir
frames (legenda/avatar/movimento) — a prévia nunca vai antes do QA.
"""

from __future__ import annotations

import argparse
import html
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from viralpanel.telegram.client import TelegramClient  # noqa: E402


def _broll_lines(preview: dict) -> list[str]:
    manifest = preview.get("manifest") or {}
    clips = manifest.get("clips") or []
    available = preview.get("broll_providers_available") or []
    lines = ["<b>B-roll por cena:</b>"]
    for clip in clips:
        provider = clip.get("provider") or "?"
        source = clip.get("source") or "?"
        resolved = "✅" if clip.get("resolved") else "❌"
        lines.append(
            f"  {resolved} cena {clip.get('scene_index')}: "
            f"{provider} ({source})"
        )
    missing = [p for p in ("pexels", "pixabay") if p not in available]
    if missing:
        lines.append(
            "  (sem chaves Pexels/Pixabay configuradas — b-roll veio só "
            "do Wikimedia Commons; crie as chaves grátis para usar "
            "Pexels/Pixabay — ver "
            "documentacao/07-tokens-apis-bloqueios.md)"
        )
    return lines


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--preview-json", required=True)
    ap.add_argument(
        "--qa-notes",
        default="",
        help="Ressalvas honestas da QA (texto livre), incluídas na mensagem.",
    )
    args = ap.parse_args()

    preview = json.loads(Path(args.preview_json).read_text(encoding="utf-8"))
    video_path = Path(preview["video"])
    if not video_path.exists():
        print(f"ERRO: vídeo não encontrado: {video_path}", file=sys.stderr)
        return 2

    claim_lines = []
    for c in preview.get("verification", []):
        claim_lines.append(
            f"✅ <b>FATO:</b> {html.escape(c.get('claim', ''))}\n"
            f"🔗 <b>FONTE:</b> {html.escape(c.get('source', ''))}\n"
            f"✔️ <b>VERIFICAÇÃO:</b> {html.escape(c.get('status', ''))}"
        )
    narration = html.escape(preview.get("narration", ""))
    flow_text = html.escape(preview.get("flow_prompts_text", ""))

    head = (
        "🧪 <b>PRÉVIA DE TESTE — ViralPanel SaaS (não publicado)</b>\n\n"
        f"🎬 <b>{html.escape(preview.get('title', ''))}</b>\n"
        f"❓ <b>Gancho:</b> {html.escape(preview.get('hook', ''))}\n\n"
        f"📜 <b>Narração:</b>\n{narration}\n\n"
        + "\n\n".join(claim_lines)
        + f"\n\n❓ <b>PERGUNTA FINAL:</b> {html.escape(preview.get('audience_question', ''))}\n"
        f"⏱️ Duração: {float(preview.get('duration_s') or 0):.1f}s\n\n"
        + "\n".join(_broll_lines(preview))
    )
    if args.qa_notes:
        head += f"\n\n🔍 <b>QA (conferido quadro a quadro):</b>\n{html.escape(args.qa_notes)}"
    prompts_part = (
        "🎥 <b>PROMPTS DE VÍDEO PARA O FLOW (custo zero — gerar com "
        "os créditos do Google AI Pro, um clipe por cena):</b>\n"
        + flow_text
    )

    client = TelegramClient()
    # O Telegram limita a mensagem a 4096 caracteres; os prompts do
    # Flow sozinhos já passam de 3000 — divide em duas mensagens.
    if len(head) + len(prompts_part) + 2 <= 4000:
        msg = client.send_message(head + "\n\n" + prompts_part)
        print(f"TEXT message_id={(msg or {}).get('result', {}).get('message_id')}")
    else:
        msg = client.send_message(head)
        print(f"TEXT(1/2) message_id={(msg or {}).get('result', {}).get('message_id')}")
        msg = client.send_message(prompts_part)
        print(f"TEXT(2/2) message_id={(msg or {}).get('result', {}).get('message_id')}")

    video = client.send_video(
        video_path,
        caption=f"🎬 Prévia de teste — {preview.get('title', '')} (SaaS, não publicado)",
    )
    vid_id = (video or {}).get("result", {}).get("message_id")
    print(f"VIDEO message_id={vid_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
