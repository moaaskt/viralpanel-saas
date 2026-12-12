#!/usr/bin/env python3
"""Dispatch cronometrado: publica um vídeo pronto no TikTok via Content Posting API.

Uso (a partir de ~/workspace/viralpanel, com o venv ativo):
    python scripts/publish_tiktok_slot.py \
        --video /caminho/video.mp4 \
        --title "TÍTULO" \
        --caption "legenda..." \
        --hashtags curiosidades,vocenaosabia,zunto,ciencia,fatos \
        [--dry-run]

--dry-run valida arquivo, metadados e expiração do token SEM tocar na API.
Sem --dry-run, publica imediatamente (o publisher recusa scheduled_for
futuro por design; o agendamento é feito pelo cron que chama este script
no horário do slot). O publisher renova o access token sozinho quando
expirado. Resultado em JSON no stdout; log em JSON no arquivo --log.

X4: o caminho suportado para o dispatch agendado é a task do Celery
``viralpanel.tasks.publish_tiktok_slot`` (fila ``publish``) com ``eta`` —
use ``--enqueue-at <ISO 8601>`` para enfileirar em vez de publicar
agora. O script direto continua valendo para vídeos avulsos (sem asset
no banco).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Permite rodar de qualquer cwd: garante que src/ do repo esteja no path.
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))


def build_metadata(title: str, caption: str, hashtags: list[str]):
    from viralpanel.publishing.metadata import PostMetadata

    tags = [t.strip().lstrip("#") for t in hashtags if t.strip()]
    hash_str = " ".join(f"#{t}" for t in tags)
    formatted = caption.strip()
    if hash_str and hash_str not in formatted:
        formatted = f"{formatted} {hash_str}".strip()
    return PostMetadata(
        platform="tiktok",
        title=(title.strip() or "Você não sabia. Agora sabe.")[:120],
        description=caption.strip(),
        hashtags=tags,
        formatted_caption=formatted,
    )


def _record_dispatch_publication(video: Path, url: str | None) -> dict:
    """Grava a linha de Publication do dispatch (best-effort).

    Localiza o Asset pelo caminho do vídeo; se não existir (vídeo fora do
    pipeline), só avisa no resultado — a publicação já foi feita e o
    histórico pode ser completado depois com o backfill.
    """
    from datetime import datetime, timezone

    from viralpanel.database import SessionLocal
    from viralpanel.publishing.record import find_asset_by_video_path, record_publication

    try:
        with SessionLocal() as db:
            asset = find_asset_by_video_path(db, video)
            if asset is None:
                return {
                    "db_recorded": False,
                    "db_warning": "asset não encontrado no banco; "
                    "publicação não registrada (use o backfill)",
                }
            pub = record_publication(
                db,
                asset,
                "tiktok",
                status="published",
                url=url,
                published_at=datetime.now(timezone.utc),
            )
            db.commit()
            return {"db_recorded": True, "db_publication_id": pub.id if pub else None}
    except Exception as exc:  # noqa: BLE001 - registro nunca pode falhar o dispatch
        return {"db_recorded": False, "db_warning": f"falha ao registrar no banco: {exc}"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--video", required=True, help="Caminho do MP4 (1080x1920).")
    parser.add_argument("--title", required=True)
    parser.add_argument("--caption", required=True)
    parser.add_argument("--hashtags", default="", help="Separadas por vírgula, sem #.")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--log", default="", help="Arquivo JSON para gravar o resultado.")
    parser.add_argument(
        "--enqueue-at",
        default="",
        help="ISO 8601 (ex.: 2026-12-12T19:00:00-03:00): enfileira a task "
        "viralpanel.tasks.publish_tiktok_slot no Celery (fila publish) "
        "para esse horário, em vez de publicar agora. Exige que o vídeo "
        "tenha asset no banco (produzido pelo pipeline).",
    )
    args = parser.parse_args()

    video = Path(args.video)
    result: dict = {"video": str(video), "dry_run": args.dry_run}
    try:
        if not video.exists():
            result.update({"success": False, "error": f"Arquivo não encontrado: {video}"})
            print(json.dumps(result, ensure_ascii=False))
            return 1

        if args.enqueue_at:
            from datetime import datetime

            from viralpanel.database import SessionLocal
            from viralpanel.publishing.record import find_asset_by_video_path
            from viralpanel.tasks import publish_tiktok_slot

            try:
                eta = datetime.fromisoformat(args.enqueue_at)
            except ValueError:
                result.update({"success": False, "error": f"--enqueue-at inválido: {args.enqueue_at!r} (use ISO 8601)."})
                print(json.dumps(result, ensure_ascii=False))
                return 1
            with SessionLocal() as db:
                asset = find_asset_by_video_path(db, video)
            if asset is None:
                result.update({"success": False, "error": "Vídeo sem asset no banco; --enqueue-at exige vídeo produzido pelo pipeline."})
                print(json.dumps(result, ensure_ascii=False))
                return 1
            task = publish_tiktok_slot.apply_async(args=[asset.id], eta=eta)
            result.update({"success": True, "status": "enqueued", "task_id": str(task.id), "eta": eta.isoformat(), "asset_id": asset.id})
            print(json.dumps(result, ensure_ascii=False))
            return 0

        metadata = build_metadata(args.title, args.caption, args.hashtags.split(","))
        result["formatted_caption"] = metadata.formatted_caption

        from viralpanel.config import get_settings
        from viralpanel.publishing.tiktok import TikTokPublisher

        settings = get_settings()
        result["token_expires_at"] = str(settings.tiktok_token_expires_at)
        result["refresh_expires_at"] = str(settings.tiktok_refresh_expires_at)

        publisher = TikTokPublisher()
        if args.dry_run:
            result.update({"success": True, "status": "dry_run_ok"})
            print(json.dumps(result, ensure_ascii=False))
            return 0

        res = publisher.publish(video_path=video, metadata=metadata)
        result.update(
            {
                "success": res.success,
                "status": res.status,
                "url": res.url,
                "publication_id": res.publication_id,
                "error": res.error_message,
            }
        )
        if res.success and res.status == "published":
            # Registra a publicação no banco para a página "Publicações
            # Oficiais" (o publish_asset do pipeline faz isso; o dispatch
            # não fazia — era o motivo do histórico vazio). Best-effort:
            # uma falha aqui nunca derruba a publicação, que já aconteceu.
            result.update(_record_dispatch_publication(video, res.url))
        print(json.dumps(result, ensure_ascii=False))
        return 0 if res.success else 1
    finally:
        if args.log:
            try:
                Path(args.log).write_text(
                    json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
                )
            except Exception:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
