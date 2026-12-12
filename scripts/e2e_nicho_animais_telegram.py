"""E2E SaaS (ponta a ponta, sem publicar): nicho 'animais' gera um video
animado com cortes de 2-4s e a previa chega no Telegram do Moacir.

Caminho exercido (tudo real, nada mockado):
  roteirista Gemini/Groq (create_zunto_script_writer) ->
  StudioService real (Edge-TTS + b-roll + FFmpeg) ->
  SupervisionService em modo supervisionado (handle_post_production),
  que envia a previa e devolve 'awaiting_approval' — nada e publicado.

Fonte dos clipes: Wikimedia Commons (sem chave), porque nao existe
nenhuma chave Pexels/Pixabay neste ambiente — a cascata de b-roll
(V3-V6), a montagem 1080x1920, os cortes de 2-4s e o validador sao os
de producao; so a origem dos clipes e substituida por um provedor
compativel com o contrato BrollProvider. Em producao, com a chave, o
provedor e o Pexels.

O que NAO e exercido aqui: a garimpagem do TikTok (scraping) e a
transcricao Whisper — o roteiro parte de uma transcricao construida a
mao a partir de um fato verificado (gatos nao sentem gosto doce,
Li et al., PLoS Genetics 2005, PMID 16103917).

Chaves: lidas do .env do ViralPanel original (chaves do proprio Moacir)
somente em memoria, nunca impressas nem gravadas. Banco e storage sao
scratch (SQLite + diretorio temporario). Uso: rodar do diretorio do
repo SaaS, com o venv do projeto.
"""

import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
os.chdir(REPO)

E2E_DIR = Path.home() / "workspace" / ".tmp" / "e2e-saas-1212"
E2E_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = E2E_DIR / "e2e.db"
STORAGE_DIR = E2E_DIR / "storage"

# --- chaves do .env do ViralPanel original (so em memoria) -----------------
WANTED = ("GEMINI_API_KEY", "GROQ_API_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")
orig_env = Path.home() / "workspace" / "viralpanel" / ".env"
for line in orig_env.read_text(encoding="utf-8").splitlines():
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    key, _, value = line.partition("=")
    key, value = key.strip(), value.strip().strip("\"'")
    if key in WANTED and value:
        os.environ[key] = value

missing = [k for k in WANTED if not os.environ.get(k)]
if missing:
    print(f"ERRO: chaves ausentes no .env original: {missing}")
    sys.exit(2)

os.environ["DATABASE_URL"] = f"sqlite:///{DB_PATH}"
os.environ["STORAGE_DIR"] = str(STORAGE_DIR)
# Igual ao .env de producao do Moacir: o avatar padrao e o mascote oficial
# (o default do repo, assets/creator_avatar.png, e um placeholder).
os.environ["AVATAR_IMAGE_PATH"] = "assets/zunto_mascot.png"
os.environ["PIPELINE_MOCK_MODE"] = "false"
os.environ["ENV"] = "development"

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from viralpanel.broll.providers import BrollProvider, Clip
from viralpanel.broll.service import BrollService
from viralpanel.database import Base
from viralpanel.media.transcriber import TranscriptionResult, TranscriptionSegment
from viralpanel.models import Asset, PipelineRun, Publication, Script, SourceVideo
from viralpanel.niches import get_niche
from viralpanel.scripting.zunto import create_zunto_script_writer
from viralpanel.studio.service import StudioService
from viralpanel.telegram.client import TelegramClient
from viralpanel.telegram.service import SupervisionService

NICHE = "animais"
RUN_ID = "e2e-saas-animais-20261212"
UA = {"User-Agent": "ViralPanel-SaaS-E2E/0.1 (teste interno; contato: moacirneto59@gmail.com)"}

# Fato verificado (o mesmo da estreia Zunto 12/12): gatos nao sentem gosto
# doce — gene Tas1r2 pseudogenizado (Li et al., PLoS Genetics 2005,
# PMID 16103917; Centro Monell). Detalhes de apoio: o estudo testou 6
# felideos (gato domestico, leao, tigre, leopardo, onca e chita) e todos
# tem o Tas1r2 desativado; felinos tem cerca de 470 papilas gustativas
# (humanos tem cerca de 9 mil) e sao carnivoros obrigatorios — o paladar
# deles privilegia carne e umami (receptores Tas1r1/Tas1r3).
TRANSCRIPT_TEXT = (
    "Voce sabia que os gatos nao sentem o gosto doce? "
    "Cientistas do Centro Monell descobriram em 2005 que os felinos tem "
    "uma mutacao no gene Tas1r2, o receptor do sabor doce. "
    "O gene virou um pseudogene, ele nao funciona, entao o acucar nao tem "
    "gosto de nada para eles. "
    "O estudo testou seis felideos, do gato domestico ao leao, ao tigre e "
    "a chita, e todos tem o mesmo gene desativado. "
    "Eles tem so cerca de 470 papilas gustativas, contra cerca de 9 mil "
    "nos humanos. "
    "Como carnivoros obrigatorios, o paladar deles foi feito para carne, "
    "nao para doce, e eles sentem muito bem o umami da carne. "
    "E por isso que o seu gato ignora o bolo e prefere a carne."
)


class WikimediaCommonsProvider(BrollProvider):
    """Provedor de b-roll sem chave (E2E): Wikimedia Commons, licenca livre.

    Implementa o contrato BrollProvider (search/search_photos/download).
    Videos: busca filetype:video e filtra retrato (o pick_best_clip so
    aceita retrato); fotos: qualquer orientacao (a montagem corta p/ 9:16).
    """

    name = "wikimedia"

    @property
    def available(self) -> bool:
        return True

    def _query(self, query: str, namespace: int, limit: int, filetype: str):
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": f"{query} filetype:{filetype}",
            "gsrnamespace": str(namespace),
            "gsrlimit": str(limit),
            "prop": "imageinfo|videoinfo",
            "iiprop": "url|size|mime",
            "viprop": "derivatives",
        }
        url = "https://commons.wikimedia.org/w/api.php?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _clips(self, query: str, filetype: str, is_photo: bool, limit: int):
        data = self._query(query, 6, limit, filetype)
        pages = (data.get("query") or {}).get("pages") or {}
        clips: list[Clip] = []
        for page in pages.values():
            info = (page.get("imageinfo") or [{}])[0]
            url = info.get("url") or ""
            mime = info.get("mime") or ""
            if not url:
                continue
            if is_photo and not mime.startswith("image/"):
                continue
            if is_photo and mime not in ("image/jpeg", "image/png"):
                # GIF/WebP quebram o zoompan da montagem (o Pexels so
                # devolve JPG); fora.
                continue
            if not is_photo and not mime.startswith("video/"):
                continue
            width = int(info.get("width") or 0)
            height = int(info.get("height") or 0)
            duration = 0.0
            for v in page.get("videoinfo") or []:
                duration = float(v.get("duration") or 0.0)
                break
            title = page.get("title") or url
            clips.append(
                Clip(
                    provider=self.name,
                    clip_id=title.replace("File:", "").replace(" ", "_"),
                    page_url=f"https://commons.wikimedia.org/wiki/{urllib.parse.quote(title)}",
                    author=str((info.get("extmetadata") or {}).get("Artist", {}).get("value", "Wikimedia Commons")),
                    license="CC BY-SA / domínio público (ver página do arquivo)",
                    file_url=url,
                    width=width,
                    height=height,
                    duration=duration,
                    is_photo=is_photo,
                )
            )
        return clips

    def search(self, query, orientation="portrait", per_page=10, min_duration=None):
        clips = self._clips(query, "video", False, per_page * 2)
        # Retrato primeiro (o pick_best_clip exige retrato); paisagem fica
        # fora — igual ao comportamento com Pexels.
        clips.sort(key=lambda c: (not c.is_portrait, abs(c.height - 1080)))
        return clips[:per_page]

    def search_photos(self, query, orientation="portrait", per_page=5):
        clips = self._clips(query, "bitmap", True, per_page * 2)
        clips.sort(key=lambda c: (not c.is_portrait, abs(c.height - 1080)))
        return clips[:per_page]

    def download(self, clip: Clip, dest_path: Path) -> Path:
        req = urllib.request.Request(clip.file_url, headers=UA)
        with urllib.request.urlopen(req, timeout=120) as resp, open(dest_path, "wb") as fh:
            fh.write(resp.read())
        return dest_path


def main() -> int:
    if DB_PATH.exists():
        DB_PATH.unlink()
    engine = create_engine(f"sqlite:///{DB_PATH}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    niche = get_niche(NICHE)
    print(f"nicho: {niche.id} ({niche.display_name}), cor da legenda: {niche.cor_da_legenda}")

    # 1. Roteiro real (Gemini + verificacao cruzada Groq). O roteirista e
    # nao-deterministico e o validador de b-roll exige narracao de 30-45s:
    # mede a duracao da voz antes de produzir e regenera (ate 4 vezes)
    # ate cair na janela.
    from viralpanel.studio.avatar import AudioReactiveAvatarAnimator
    from viralpanel.studio.voice import FallbackVoiceSynthesizer
    from viralpanel.storage import StorageManager

    writer = create_zunto_script_writer(niche=NICHE)
    print(f"roteirista: {type(writer).__name__} com {len(writer.writers)} writers")
    transcription = TranscriptionResult(
        text=TRANSCRIPT_TEXT,
        language="pt",
        segments=[
            TranscriptionSegment(start=0.0, end=5.0, text=TRANSCRIPT_TEXT[:60]),
            TranscriptionSegment(start=5.0, end=10.0, text=TRANSCRIPT_TEXT[60:]),
        ],
    )
    voice = FallbackVoiceSynthesizer()
    probe_wav = E2E_DIR / "probe_narration.wav"
    generated = None
    script_text = ""
    voice_duration = 0.0
    for attempt in range(1, 5):
        generated = writer.generate(transcription)
        script_text = generated.full_text
        _, voice_duration = voice.synthesize(script_text, probe_wav)
        print(f"tentativa {attempt}: roteiro {len(script_text)} chars, "
              f"voz {voice_duration:.1f}s, hook={generated.hook!r}")
        if 30.0 <= voice_duration <= 45.0:
            break
    print(f"fatos: {len(generated.factual_claims)}; "
          f"verificacao: {[c.verification_status for c in generated.factual_claims]}")

    with factory() as db:
        source = SourceVideo(
            platform="tiktok",
            url="https://www.tiktok.com/@zunto.ofc/video/e2e-gatos-sem-gosto-doce",
            author="zunto.ofc",
            score=95.0,
            status="pending",
            niche=NICHE,
        )
        db.add(source)
        db.commit()
        run = PipelineRun(
            id=RUN_ID,
            stage="production",
            status="running",
            run_metadata={"run_date": "2026-12-12", "niche": NICHE},
            niche=NICHE,
        )
        db.add(run)
        script = Script(
            source_video_id=source.id,
            transcription=TRANSCRIPT_TEXT,
            script_text=script_text,
            hook=generated.hook,
            # Igual ao ScriptingService.process: scene_drafts e a chave que
            # o build_source_video le para o plano de cenas do roteirista.
            metadata_json={
                **dict(generated.profile_data or {}),
                "scene_drafts": [s.model_dump() for s in (generated.scenes or [])],
            },
        )
        db.add(script)
        db.commit()
        script_id = script.id

    # 2. Studio real (Edge-TTS + b-roll Wikimedia + FFmpeg). A supervisao
    # e criada antes, como em build_default_services: o notifier dela vai
    # para o studio (alerta de fallback full_avatar, V1).
    from viralpanel.config import get_settings

    settings = get_settings()
    client = TelegramClient(
        bot_token=settings.telegram_bot_token,
        default_chat_id=settings.telegram_chat_id,
    )
    supervision = SupervisionService(client=client, supervised_mode=True)

    storage = StorageManager(STORAGE_DIR)
    broll = BrollService(
        providers=[WikimediaCommonsProvider()],
        storage=storage,
        generative_provider=None,
    )
    studio = StudioService(
        voice_synthesizer=voice,
        avatar_animator=AudioReactiveAvatarAnimator(),
        storage=storage,
        niche=niche,
        highlight_color=niche.cor_da_legenda,
        notifier=supervision.notifier,
        broll_service=broll,
    )
    with factory() as db:
        script = db.get(Script, script_id)
        final_asset = studio.produce(db=db, run_id=RUN_ID, script=script)
        db.commit()
        final_path = Path(final_asset.file_path)
        duration = final_asset.duration_seconds
    print(f"video final: {final_path} ({duration:.1f}s)")
    manifest = studio.last_broll_manifest or {}
    plan = studio.last_scene_plan or {}
    scenes = plan.get("scenes") or []
    print(f"cenas: {len(scenes)}; duracoes: "
          f"{[round(s.get('end', 0) - s.get('start', 0), 2) for s in scenes]}")
    print("manifesto (clipes): " + json.dumps(
        [{k: c.get(k) for k in ("scene_index", "provider", "source", "resolved")}
         for c in (manifest.get("clips") or [])], ensure_ascii=False))
    print(f"layout efetivo: {'reaction (animado)' if manifest else 'full_avatar (EMERGENCIA)'}")
    if not manifest:
        # Nao envia previa de fallback ao Moacir: aborta sem Telegram.
        print("E2E FALHOU (sem b-roll animado; nada enviado ao Telegram)")
        return 1

    # 3. Previa no Telegram (modo supervisionado: nada e publicado).
    sent: list[dict] = []

    def _recorded_send_video(*args, **kwargs):
        res = client.__class__.send_video(client, *args, **kwargs)
        sent.append({"tipo": "video", "resposta": res})
        return res

    def _recorded_send_message(*args, **kwargs):
        res = client.__class__.send_message(client, *args, **kwargs)
        sent.append({"tipo": "mensagem", "resposta": res})
        return res

    client.send_video = _recorded_send_video  # type: ignore[method-assign]
    client.send_message = _recorded_send_message  # type: ignore[method-assign]
    with factory() as db:
        run = db.get(PipelineRun, RUN_ID)
        final_asset = db.scalars(
            select(Asset).where(Asset.script_id == script_id)
            .where(Asset.asset_type == "final_video")
        ).first()
        status = supervision.handle_post_production(
            db=db, run=run, final_asset=final_asset,
            hook=generated.hook or "", score=95.0,
        )
        db.commit()
        pubs = db.scalars(select(Publication)).all()
    message_ids = [
        (s["resposta"] or {}).get("result", {}).get("message_id")
        for s in sent
    ]
    print(f"approval_status: {status}")
    print(f"mensagens enviadas ao Telegram: {len(sent)}; message_ids: {message_ids}")
    print(f"publicacoes no banco: {len(pubs)} (esperado 0)")
    print(f"video: {final_path}")
    ok = status == "awaiting_approval" and not pubs and bool(manifest)
    print("E2E OK" if ok else "E2E FALHOU")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
