from __future__ import annotations

import argparse
from pathlib import Path
import sys

from viralpanel.studio.inspection import InspectionRunner


def _list_niches_safe() -> list:
    """Ids dos nichos do SaaS para o --help/choices do CLI; [] se o YAML faltar."""
    try:
        from viralpanel.niches import list_niches

        return list_niches()
    except Exception:
        return []


def _cmd_list_niches(args: argparse.Namespace) -> int:
    from viralpanel.niches import list_niches

    for niche in list_niches():
        print(
            f"- {niche.id} ({niche.display_name}): "
            f"tema={', '.join(niche.tema.topicos)}; "
            f"tom={niche.tom_da_voz}; cor_da_legenda={niche.cor_da_legenda}"
        )
    return 0


def _cmd_calibrate_audio(args: argparse.Namespace) -> int:
    output_dir = Path(args.output_dir)
    runs = int(args.runs)

    print(f"=== ZUNTO! Calibração Empírica Prévia de Áudio ({runs} runs) ===")
    runner = InspectionRunner()
    result = runner.run_calibration(output_dir=output_dir, runs=runs)

    print(f"Relatório de Calibração gerado em: {result['calibration_report']}")
    print(f"Hash SHA-256 do Áudio Mestre: {result['master_sha256']}")
    print(f"Duração Mestre: {result['master_duration']:.4f}s")
    stats = result["stats"]
    print(f"Dispersão Pearson (Norm vs Fallback): min={stats['pearson_nf']['min']:.6f}, max={stats['pearson_nf']['max']:.6f}, std={stats['pearson_nf']['std']:.6f}")
    print(f"Dispersão NMAE (Norm vs Fallback): min={stats['nmae_nf']['min']:.6f}, max={stats['nmae_nf']['max']:.6f}, std={stats['nmae_nf']['std']:.6f}")
    return 0


def _cmd_validate_e2e(args: argparse.Namespace) -> int:
    output_dir = Path(args.output_dir)
    report_path = Path(args.report_path)
    voice_mode = args.voice_mode

    runner = InspectionRunner()
    results = runner.run_all(output_dir=output_dir, report_path=report_path, voice_mode=voice_mode)

    all_passed = True
    print(f"=== ZUNTO! E2E Inspection & Technical Validation (voice_mode={voice_mode}) ===")
    for item in results:
        v_val = item["video_validation"]
        a_val = item["avatar_validation"]
        p_val = item["pixel_inspection"]
        scenario_ok = v_val.is_valid and a_val.is_valid and p_val.passed
        if not scenario_ok:
            all_passed = False

        status_label = "PASS" if scenario_ok else "FAIL"
        print(f"[{status_label}] {item['title']}")
        print(f"       Video: {item['video_path']} ({item['file_size_bytes']} bytes)")
        print(
            f"       Specs: {v_val.metrics.get('width')}x{v_val.metrics.get('height')} | "
            f"fps={v_val.metrics.get('fps')} | codec={v_val.metrics.get('video_codec')}/{v_val.metrics.get('pix_fmt')} | "
            f"audio={v_val.metrics.get('audio_codec')}@{v_val.metrics.get('sample_rate')}Hz"
        )
        print(
            f"       Avatar: {a_val.metrics.get('video_codec')}/{a_val.metrics.get('pix_fmt')} | "
            f"Pixels checked={p_val.details.get('distributed_points_checked')} "
            f"(failed={p_val.details.get('distributed_points_failed')}) | "
            f"Border #FFD400={p_val.details.get('yellow_border_rays_confirmed')}"
        )
        if not scenario_ok:
            for err in v_val.errors + a_val.errors + p_val.errors:
                print(f"       ERROR: {err}", file=sys.stderr)

    print(f"Report written to: {report_path.resolve()}")
    print("Visual status: [PENDENTE DE INSPEÇÃO HUMANA]")
    return 0 if all_passed else 1


def _cmd_run_pipeline(args: argparse.Namespace) -> int:
    from viralpanel.tasks import trigger_daily_pipeline

    kwargs: dict = {"stop_after": args.stop_after}
    if getattr(args, "run_date", None):
        kwargs["run_date"] = args.run_date
    if getattr(args, "niche", None):
        kwargs["niche"] = args.niche

    result = trigger_daily_pipeline(**kwargs)
    print(f"Pipeline execution finished: {result}")
    return 0 if result.get("status") in ("completed", "success", "skipped") else 1


class _LazyCliPublishingService:
    """Instancia PublishingService apenas quando um callback aprovado exigir publicação."""

    def __init__(self, notifier):
        self._notifier = notifier
        self._instance = None

    def publish_asset(self, db, asset, script, platforms=None):
        from viralpanel.publishing.service import PublishingService
        from viralpanel.telegram.service import SupervisionService

        if self._instance is None:
            self._instance = PublishingService(notifier=self._notifier)
        return SupervisionService._dispatch_publish_asset(
            publishing_service=self._instance,
            db=db,
            asset=asset,
            platforms=platforms,
        )


def run_telegram_poll(
    timeout: int = 30,
    once: bool = False,
    initial_offset: int | None = None,
    max_cycles: int | None = None,
    client=None,
    supervision_service=None,
    publishing_service=None,
    session_factory=None,
    locker=None,
) -> dict:
    import logging

    from viralpanel.config import get_settings
    from viralpanel.database import SessionLocal
    from viralpanel.idempotency import IdempotencyManager
    from viralpanel.telegram.client import TelegramClient
    from viralpanel.telegram.service import SupervisionService

    logger = logging.getLogger(__name__)
    settings = get_settings()

    active_locker = locker or IdempotencyManager()
    if client is None:
        client = TelegramClient(
            bot_token=settings.telegram_bot_token,
            default_chat_id=settings.telegram_chat_id,
        )
    if supervision_service is None:
        supervision_service = SupervisionService(
            client=client,
            authorized_chat_id=settings.telegram_chat_id,
            locker=active_locker,
        )
    if publishing_service is None:
        publishing_service = _LazyCliPublishingService(notifier=supervision_service.notifier)
    factory = session_factory or SessionLocal

    offset = initial_offset
    cycles = 0
    processed_count = 0
    limit = 1 if once else max_cycles

    try:
        while True:
            updates = client.get_updates(offset=offset, timeout=timeout)
            cycles += 1
            for update in updates:
                uid = update.get("update_id") if isinstance(update, dict) else None
                if uid is not None:
                    next_candidate = int(uid) + 1
                    offset = next_candidate if offset is None else max(offset, next_candidate)
                try:
                    with factory() as db:
                        supervision_service.process_telegram_update(
                            db=db,
                            update=update,
                            publishing_service=publishing_service,
                            locker=active_locker,
                        )
                    processed_count += 1
                except PermissionError as exc:
                    logger.warning("Update %s bloqueado por autorização: %s", uid, exc)
                except ValueError as exc:
                    logger.warning("Update %s ignorado por formato inválido: %s", uid, exc)

            if limit is not None and cycles >= limit:
                break
    except KeyboardInterrupt:
        pass

    return {
        "cycles": cycles,
        "processed": processed_count,
        "next_offset": offset,
    }


def _cmd_telegram_poll(args: argparse.Namespace) -> int:
    result = run_telegram_poll(
        timeout=int(args.timeout),
        once=bool(args.once),
        initial_offset=getattr(args, "offset", None),
        max_cycles=getattr(args, "max_cycles", None),
    )
    print(
        f"Telegram polling finished: cycles={result['cycles']} "
        f"processed={result['processed']} next_offset={result['next_offset']}"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="viralpanel", description="ViralPanel CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    val_parser = subparsers.add_parser(
        "validate-e2e",
        help="Executa os cenários E2E (Normal e Fallback) e gera os vídeos e relatório de inspeção.",
    )
    val_parser.add_argument(
        "--output-dir",
        default="storage/inspection",
        help="Diretório de saída isolado para os vídeos de inspeção.",
    )
    val_parser.add_argument(
        "--report-path",
        default=".planning/phases/13-valida-o-t-cnica-automatizada-e-inspe-o-audiovisual-e2e/INSPECTION-REPORT.md",
        help="Caminho do relatório Markdown de inspeção.",
    )
    val_parser.add_argument(
        "--voice-mode",
        choices=["neural", "mock"],
        default="neural",
        help="Modo de síntese de voz: 'neural' (Edge-TTS) ou 'mock' (offline).",
    )
    val_parser.set_defaults(func=_cmd_validate_e2e)

    calib_parser = subparsers.add_parser(
        "calibrate-audio",
        help="Executa a Calibração Empírica Prévia de Áudio (N runs controlados).",
    )
    calib_parser.add_argument(
        "--output-dir",
        default="storage/inspection",
        help="Diretório onde o CALIBRATION-REPORT.md será salvo.",
    )
    calib_parser.add_argument(
        "--runs",
        type=int,
        default=3,
        help="Número de execuções controladas para medição de dispersão (default: 3).",
    )
    calib_parser.set_defaults(func=_cmd_calibrate_audio)

    run_parser = subparsers.add_parser(
        "run-pipeline",
        help="Executa o pipeline diário diretamente no processo local (com suporte a parada controlada).",
    )
    run_parser.add_argument(
        "--stop-after",
        choices=["production"],
        default=None,
        help="Estágio em que o pipeline deve encerrar de forma controlada (ex.: 'production').",
    )
    run_parser.add_argument(
        "--run-date",
        default=None,
        help="Data/chave de execução opcional (formato YYYY-MM-DD ou identificador de run).",
    )
    run_parser.add_argument(
        "--niche",
        default=None,
        choices=[n.id for n in _list_niches_safe()],
        help="Nicho do SaaS para esta run (config/niches.yaml). Sem ele, usa o Zunto (curiosidades).",
    )
    run_parser.set_defaults(func=_cmd_run_pipeline)

    poll_parser = subparsers.add_parser(
        "telegram-poll",
        help="Consome callbacks interativos do Telegram via getUpdates (polling para dev local).",
    )
    poll_parser.add_argument(
        "--timeout",
        type=int,
        default=30,
        help="Timeout de long-polling em segundos para getUpdates (default: 30).",
    )
    poll_parser.add_argument(
        "--once",
        action="store_true",
        help="Executa apenas um ciclo de getUpdates e encerra.",
    )
    poll_parser.add_argument(
        "--offset",
        type=int,
        default=None,
        help="Offset inicial opcional para getUpdates.",
    )
    poll_parser.add_argument(
        "--max-cycles",
        type=int,
        default=None,
        help="Limite opcional de ciclos de polling antes de encerrar.",
    )
    poll_parser.set_defaults(func=_cmd_telegram_poll)

    niches_parser = subparsers.add_parser(
        "niches",
        help="Lista os nichos do SaaS (config/niches.yaml) com tema, tom da voz e cor da legenda.",
    )
    niches_parser.set_defaults(func=_cmd_list_niches)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
