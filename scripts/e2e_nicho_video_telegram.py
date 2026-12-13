"""E2E SaaS (ponta a ponta, sem publicar): um nicho gera um video animado
com cortes de 2-4s e a previa chega no Telegram do Moacir.

Uso (do diretorio do repo SaaS, com o venv do projeto):
    python scripts/e2e_nicho_video_telegram.py --niche animais
    python scripts/e2e_nicho_video_telegram.py --niche curiosidades [...]

Caminho exercido (tudo real, nada mockado):
  roteirista Gemini/Groq (create_zunto_script_writer) ->
  StudioService real (Edge-TTS + b-roll + FFmpeg) ->
  SupervisionService em modo supervisionado (handle_post_production),
  que envia a previa e devolve 'awaiting_approval' — nada e publicado.

Fonte dos clipes: cascata de producao (build_broll_service): Pexels,
Pixabay e Wikimedia Commons (sem chave). Em producao, com a chave, o
provedor e o Pexels.

O que NAO e exercido aqui: a garimpagem do TikTok (scraping) e a
transcricao Whisper — o roteiro parte de uma transcricao construida a
mao a partir de um fato verificado (tabela FACTS, com fonte). Regra X1
(ADR 0001): o video garimpado e so sinal; o conteudo aqui e original.

Chaves: lidas do .env do ViralPanel original (chaves do proprio Moacir)
somente em memoria, nunca impressas nem gravadas. Banco e storage sao
scratch (SQLite + diretorio temporario). Uso: rodar do diretorio do
repo SaaS, com o venv do projeto.
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
os.chdir(REPO)

# --- fatos verificados, um por nicho (fonte entre parênteses) ------------
FACTS = {
    "curiosidades": {
        "titulo": "O mel nunca estraga",
        "fonte": "Smithsonian Magazine — mel de ~3.000 anos em tumbas egípcias ainda comestível",
        "transcricao": (
            "Você sabia que o mel nunca estraga? "
            "Arqueólogos encontraram potes de mel com cerca de 3 mil anos em tumbas "
            "egípcias, e o mel ainda estava perfeitamente comestível. "
            "Isso acontece porque o mel é naturalmente antibacteriano: ele tem pouquíssima "
            "água, é ácido e produz peróxido de hidrogênio, que mata micróbios. "
            "As abelhas ainda retiram a umidade do néctar batendo as asas, até o mel "
            "ficar com menos de dezoito por cento de água, e depois lacram o favo com cera. "
            "Sem água, nenhuma bactéria ou fungo consegue viver ali dentro — é um ambiente "
            "seco demais para qualquer micróbio sobreviver. "
            "Por isso, um pote de mel guardado direito dura para sempre, sem conservante "
            "nenhum: ele só cristaliza com o tempo, e basta aquecer em banho-maria para "
            "voltar ao normal. "
            "Você teria coragem de provar um mel de 3 mil anos?"
        ),
    },
    "natureza": {
        "titulo": "A Lua está fugindo da Terra",
        "fonte": "NASA / medição por laser (refletores Apollo) — afastamento de ~3,8 cm/ano",
        "transcricao": (
            "Você sabia que a Lua está fugindo da Terra? "
            "A cada ano, a Lua se afasta cerca de 3,8 centímetros de nós, e os cientistas "
            "medem isso com precisão usando lasers apontados para espelhos que os "
            "astronautas da Apollo deixaram na Lua. "
            "O motivo é a maré: a gravidade da Lua puxa os oceanos, e essa água em "
            "movimento freia a rotação da Terra e empurra a Lua para longe, como um "
            "patinador que abre os braços. "
            "Há bilhões de anos a Lua estava muito mais perto, e os dias na Terra eram "
            "bem mais curtos. "
            "Um dia, daqui a bilhões de anos, ela vai estar tão longe que não vai mais "
            "cobrir o Sol nos eclipses. "
            "Você sabia que a Lua está se afastando de nós agora mesmo?"
        ),
    },
    "animais": {
        "titulo": "Gatos não sentem gosto doce",
        "fonte": "Li et al., PLoS Genetics 2005 (PMID 16103917) — gene Tas1r2 pseudogenizado em felídeos",
        "transcricao": (
            "Você sabia que os gatos não sentem o gosto doce? "
            "Cientistas do Centro Monell descobriram em 2005 que os felinos têm "
            "uma mutação no gene Tas1r2, o receptor do sabor doce. "
            "O gene virou um pseudogene, ele não funciona, então o açúcar não tem "
            "gosto de nada para eles. "
            "O estudo testou seis felídeos, do gato doméstico ao leão, ao tigre e "
            "à chita, e todos têm o mesmo gene desativado. "
            "Eles têm só cerca de 470 papilas gustativas, contra cerca de 9 mil "
            "nos humanos. "
            "Como carnívoros obrigatórios, o paladar deles foi feito para carne, "
            "não para doce, e eles sentem muito bem o umami da carne. "
            "E por isso que o seu gato ignora o bolo e prefere a carne."
        ),
    },
    "financas": {
        "titulo": "A primeira bolsa de valores do mundo",
        "fonte": "História documentada — Bolsa de Amsterdã, 1602, Companhia Holandesa das Índias Orientais",
        "transcricao": (
            "Você sabia que a primeira bolsa de valores do mundo nasceu em 1602? "
            "Foi em Amsterdã, na Holanda, quando a Companhia Holandesa das Índias "
            "Orientais começou a vender pedaços da empresa para qualquer pessoa. "
            "Antes disso, só reis e mercadores muito ricos investiam em navios; com "
            "as ações, até um padeiro podia ser dono de um pedacinho de uma frota "
            "que cruzava o mundo atrás de especiarias. "
            "Os investidores se encontravam numa praça, gritando preços, e ali "
            "nasceram as regras que usamos até hoje: comprar barato, vender caro, "
            "e dividir o risco com muita gente. "
            "Quatrocentos anos depois, a ideia é a mesma, só mudou a tela. "
            "Você já pensou que investir começou com navios e especiarias?"
        ),
    },
    "motivacao": {
        "titulo": "Criar um hábito leva 66 dias, não 21",
        "fonte": "Lally et al., European Journal of Social Psychology 2009 (UCL) — média de 66 dias",
        "transcricao": (
            "Você sabia que criar um hábito não leva 21 dias? "
            "Essa ideia veio de um livro dos anos 60, mas um estudo da Universidade "
            "de Londres acompanhou 96 pessoas e descobriu que a média real é de "
            "66 dias — e pode variar de 18 a 254 dias, dependendo do hábito. "
            "O segredo não é a força de vontade, é a repetição no mesmo contexto: "
            "mesma hora, mesmo lugar, mesmo gatilho, todos os dias. "
            "Quem falhava um dia não estragava tudo; o que contava era voltar no "
            "dia seguinte. "
            "Então, se você desistiu de um hábito na terceira semana, não foi falta "
            "de disciplina: faltou tempo. "
            "Qual hábito você vai manter por 66 dias a partir de hoje?"
        ),
    },
    "tecnologia": {
        "titulo": "O primeiro e-mail da história",
        "fonte": "História documentada — Ray Tomlinson, 1971, ARPANET; ele escolheu o '@'",
        "transcricao": (
            "Você sabia que o primeiro e-mail foi enviado em 1971? "
            "O engenheiro Ray Tomlinson trabalhava na ARPANET, a rede que deu origem "
            "à internet, e inventou um jeito de mandar mensagens entre computadores "
            "diferentes. "
            "Ele precisava de um símbolo para separar o nome da pessoa do nome do "
            "computador, e escolheu o arroba, porque ninguém usava o @ em nomes. "
            "O primeiro e-mail da história provavelmente dizia algo como QWERTYUIOP, "
            "só teclas aleatórias para testar — ele mesmo não lembra o texto exato. "
            "Cinquenta anos depois, mandamos mais de 300 bilhões de e-mails por dia. "
            "Você imagina um mundo sem o arroba?"
        ),
    },
    "inteligencia-artificial": {
        "titulo": "A inteligência artificial nasceu em 1956",
        "fonte": "História documentada — Conferência de Dartmouth, 1956; termo criado por John McCarthy",
        "transcricao": (
            "Você sabia que a inteligência artificial nasceu em 1956? "
            "Naquele ano, um grupo de cientistas se reuniu na Universidade de "
            "Dartmouth, nos Estados Unidos, e o pesquisador John McCarthy inventou "
            "o termo inteligência artificial para o encontro. "
            "A proposta do encontro foi escrita por McCarthy junto com Marvin Minsky, "
            "Nathaniel Rochester e Claude Shannon, e dizia que todo aspecto do "
            "aprendizado pode ser descrito com tanta precisão que uma máquina pode "
            "simular. "
            "Dez pesquisadores passaram o verão de 1956 tentando provar isso, e eles "
            "acreditavam que em poucos anos as máquinas pensariam como gente — "
            "e erraram feio no prazo: foram décadas de altos e baixos, com invernos "
            "em que quase ninguém investia na área. "
            "Só agora, quase 70 anos depois, com computadores milhões de vezes mais "
            "rápidos e montanhas de dados, a ideia de 1956 virou realidade no nosso "
            "bolso. "
            "Será que em 1956 alguém imaginava que você conversaria com uma IA todo dia?"
        ),
    },
    "programacao": {
        "titulo": "O primeiro bug foi uma mariposa de verdade",
        "fonte": "História documentada — Harvard Mark II, 1947; diário de Grace Hopper (Smithsonian)",
        "transcricao": (
            "Você sabia que o primeiro bug de computador foi uma mariposa de verdade? "
            "Em 1947, o computador Harvard Mark II parou de funcionar, e os engenheiros "
            "encontraram uma mariposa presa dentro de um relé da máquina. "
            "Eles tiraram o inseto com uma pinça e colaram ele no diário de bordo, "
            "escrevendo ao lado: primeira vez que um bug de verdade foi encontrado. "
            "A cientista Grace Hopper, que trabalhava no projeto, ajudou a espalhar "
            "a história — e até hoje chamamos qualquer defeito de programa de bug. "
            "O diário com a mariposa está guardado no museu Smithsonian, em Washington. "
            "Já pensou que todo bug do seu código começou com um inseto?"
        ),
    },
    "memes": {
        "titulo": "O primeiro vídeo do YouTube",
        "fonte": "História documentada — 'Me at the zoo', 23/04/2005, Jawed Karim, 19 segundos",
        # Guarda de fato (12/12/2026, rodada 3): a 5ª tentativa do vídeo de
        # teste disse "mais de cinquenta horas enviadas por minuto" — o
        # número real é 500+/min. A transcrição acima já diz 500, mas o
        # roteirista trocou por 50; a tentativa que violar a guarda é
        # descartada e o loop tenta de novo (não remenda texto à mão).
        "must_contain_any": ["500", "quinhentas"],
        "must_not_contain": ["cinquenta horas"],
        "transcricao": (
            "Você sabia que o primeiro vídeo do YouTube tem só 19 segundos? "
            "Ele foi postado em 23 de abril de 2005 por Jawed Karim, um dos fundadores "
            "do site, e se chama Me at the zoo. "
            "No vídeo, ele está no zoológico de San Diego, na frente dos elefantes, "
            "dizendo que o legal deles é a tromba bem comprida. "
            "Ninguém imaginava que aquele site de vídeos caseiros viraria a maior "
            "televisão do mundo — hoje são mais de 500 horas de vídeo enviadas por "
            "minuto. "
            "E o vídeo original continua lá, com centenas de milhões de views, como "
            "uma peça de museu da internet. "
            "Qual foi o primeiro vídeo que você viu no YouTube?"
        ),
    },
}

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


def _fact_guard_violations(script_text: str, fact: dict) -> list[str]:
    """Guarda de fato: o roteiro não pode trocar um número da transcrição.

    ``must_contain_any``: pelo menos uma das formas tem que aparecer
    (ex.: "500" ou "quinhentas"); ``must_not_contain``: nenhuma pode
    aparecer (ex.: "cinquenta horas" no lugar de 500). Devolve a lista
    de violações (vazia = passou). A tentativa que viola é descartada e
    o loop gera outro roteiro — nunca remenda o texto à mão.
    """
    text = (script_text or "").lower()
    violations: list[str] = []
    required = fact.get("must_contain_any") or []
    if required and not any(str(item).lower() in text for item in required):
        violations.append(f"falta um de {required}")
    for forbidden in fact.get("must_not_contain") or []:
        if str(forbidden).lower() in text:
            violations.append(f"contém {forbidden!r} (número errado)")
    return violations


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--niche", required=True, choices=sorted(FACTS))
    parser.add_argument(
        "--no-telegram", action="store_true",
        help="não envia a prévia ao Telegram; grava preview.json no "
             "diretório do E2E para QA antes do envio (regra: assistir e "
             "conferir frames antes de qualquer prévia).",
    )
    parser.add_argument(
        "--generated-clips-dir", default=None,
        help="pasta com clipes pré-gerados no Google Flow (scene-00.mp4, "
             "scene-01.mp4, ...); validados fail-closed e usados no lugar "
             "do b-roll naquelas cenas.",
    )
    args = parser.parse_args()

    niche_id = args.niche
    fact = FACTS[niche_id]
    transcript_text = fact["transcricao"]
    e2e_dir = Path.home() / "workspace" / ".tmp" / "e2e-saas-1212" / niche_id
    e2e_dir.mkdir(parents=True, exist_ok=True)
    db_path = e2e_dir / "e2e.db"
    storage_dir = e2e_dir / "storage"
    run_id = f"e2e-saas-{niche_id}-20261212"

    os.environ["DATABASE_URL"] = f"sqlite:///{db_path}"
    os.environ["STORAGE_DIR"] = str(storage_dir)
    os.environ["AVATAR_IMAGE_PATH"] = "assets/zunto_mascot.png"
    os.environ["PIPELINE_MOCK_MODE"] = "false"
    os.environ["ENV"] = "development"

    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import sessionmaker

    from viralpanel.broll.service import BrollService
    from viralpanel.database import Base
    from viralpanel.media.transcriber import TranscriptionResult, TranscriptionSegment
    from viralpanel.models import Asset, PipelineRun, Publication, Script, SourceVideo
    from viralpanel.niches import get_niche
    from viralpanel.scripting.zunto import create_zunto_script_writer
    from viralpanel.studio.service import StudioService
    from viralpanel.tasks import build_broll_service
    from viralpanel.telegram.client import TelegramClient
    from viralpanel.telegram.service import SupervisionService

    if db_path.exists():
        db_path.unlink()
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    niche = get_niche(niche_id)
    print(f"nicho: {niche.id} ({niche.display_name}), cor da legenda: {niche.cor_da_legenda}")
    print(f"fato: {fact['titulo']} — fonte: {fact['fonte']}")

    from viralpanel.studio.avatar import AudioReactiveAvatarAnimator
    from viralpanel.studio.voice import FallbackVoiceSynthesizer
    from viralpanel.storage import StorageManager

    writer = create_zunto_script_writer(niche=niche_id)
    print(f"roteirista: {type(writer).__name__} com {len(writer.writers)} writers")
    transcription = TranscriptionResult(
        text=transcript_text,
        language="pt",
        segments=[
            TranscriptionSegment(start=0.0, end=5.0, text=transcript_text[:60]),
            TranscriptionSegment(start=5.0, end=10.0, text=transcript_text[60:]),
        ],
    )
    voice = FallbackVoiceSynthesizer()
    probe_wav = e2e_dir / "probe_narration.wav"
    generated = None
    script_text = ""
    voice_duration = 0.0
    # Fica com a MELHOR tentativa (na faixa 30–45s, senão a mais longa
    # até 45s) — antes ficava com a ÚLTIMA, mesmo que fosse a pior
    # (o mel: 22,9s na 1ª, 18,6s na 4ª). Se todas ficarem curtas, pede
    # 2 expansões ao roteirista via fallback_context.
    best: tuple[float, object, str] | None = None
    for attempt in range(1, 5):
        generated = writer.generate(transcription)
        script_text = generated.full_text
        violations = _fact_guard_violations(script_text, fact)
        if violations:
            print(f"tentativa {attempt}: REJEITADA pela guarda de fato "
                  f"({'; '.join(violations)}); tentando de novo...")
            continue
        _, voice_duration = voice.synthesize(script_text, probe_wav)
        print(f"tentativa {attempt}: roteiro {len(script_text)} chars, "
              f"voz {voice_duration:.1f}s, hook={generated.hook!r}")
        if best is None or voice_duration > best[0]:
            best = (voice_duration, generated, script_text)
        if 30.0 <= voice_duration <= 45.0:
            break
    if best is not None and not (30.0 <= best[0] <= 45.0):
        for extra in range(1, 3):
            hint = (
                f"O roteiro anterior ficou com apenas {best[0]:.1f}s de narração; "
                "reescreva cobrindo TODOS os detalhes da transcrição, com 30 a 45 "
                "segundos de narração, sem inventar fatos novos."
            )
            generated = writer.generate(transcription, fallback_context=hint)
            script_text = generated.full_text
            violations = _fact_guard_violations(script_text, fact)
            if violations:
                print(f"expansão {extra}: REJEITADA pela guarda de fato "
                      f"({'; '.join(violations)}); tentando de novo...")
                continue
            _, voice_duration = voice.synthesize(script_text, probe_wav)
            print(f"expansão {extra}: roteiro {len(script_text)} chars, "
                  f"voz {voice_duration:.1f}s, hook={generated.hook!r}")
            if voice_duration > best[0]:
                best = (voice_duration, generated, script_text)
            if 30.0 <= voice_duration <= 45.0:
                break
    if best is not None:
        voice_duration, generated, script_text = best
        print(f"melhor tentativa: voz {voice_duration:.1f}s")
    print(f"fatos: {len(generated.factual_claims)}; "
          f"verificacao: {[c.verification_status for c in generated.factual_claims]}")

    with factory() as db:
        source = SourceVideo(
            platform="tiktok",
            url=f"https://www.tiktok.com/@zunto.ofc/video/e2e-{niche_id}",
            author="zunto.ofc",
            score=95.0,
            status="pending",
            niche=niche_id,
        )
        db.add(source)
        db.commit()
        run = PipelineRun(
            id=run_id,
            stage="production",
            status="running",
            run_metadata={"run_date": "2026-12-12", "niche": niche_id},
            niche=niche_id,
        )
        db.add(run)
        script = Script(
            source_video_id=source.id,
            transcription=transcript_text,
            script_text=script_text,
            hook=generated.hook,
            metadata_json={
                **dict(generated.profile_data or {}),
                "scene_drafts": [s.model_dump() for s in (generated.scenes or [])],
            },
        )
        db.add(script)
        db.commit()
        script_id = script.id

    from viralpanel.config import get_settings

    settings = get_settings()
    client = TelegramClient(
        bot_token=settings.telegram_bot_token,
        default_chat_id=settings.telegram_chat_id,
    )
    supervision = SupervisionService(client=client, supervised_mode=True)

    storage = StorageManager(storage_dir)
    broll = build_broll_service(
        storage=storage, generated_clips_dir=args.generated_clips_dir
    )
    if broll is None:
        print("E2E FALHOU (sem provedor de b-roll disponivel)")
        return 1
    print(f"b-roll: {[p.name for p in broll.providers]} "
          f"(disponíveis: {[p.name for p in broll.providers if p.available]}; "
          f"sem chave Pexels/Pixabay, cai para o Wikimedia)")
    if args.generated_clips_dir:
        print(f"clipes gerados (Flow): {args.generated_clips_dir}")
    studio = StudioService(
        voice_synthesizer=voice,
        avatar_animator=AudioReactiveAvatarAnimator(),
        storage=storage,
        niche=niche,
        highlight_color=niche.cor_da_legenda,
        notifier=supervision.notifier,
        broll_service=broll,
        generated_clips_dir=args.generated_clips_dir,
    )
    with factory() as db:
        script = db.get(Script, script_id)
        final_asset = studio.produce(db=db, run_id=run_id, script=script)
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
        print("E2E FALHOU (sem b-roll animado; nada enviado ao Telegram)")
        return 1

    # Prompts de vídeo para o Flow (custo zero): um por cena, com a
    # character_reference do roteiro SEPARADA (nunca embutida no prompt).
    # Vão para o preview.json e para a mensagem do Telegram junto com a prévia.
    from viralpanel.scripting.flow_prompts import (
        build_flow_prompts,
        render_flow_prompts_text,
    )

    character_reference = (
        getattr(generated, "character_reference", None)
        or (generated.profile_data or {}).get("character_reference")
    )
    flow_prompts = build_flow_prompts(scenes, character_reference)
    flow_prompts_text = render_flow_prompts_text(flow_prompts, character_reference)
    print("prompts do Flow:")
    print(flow_prompts_text)
    preview = {
        "niche": niche_id,
        "title": fact["titulo"],
        "source": fact["fonte"],
        "hook": generated.hook or "",
        "audience_question": generated.cta or "",
        "narration": script_text,
        "verification": [
            {"claim": c.claim, "status": c.verification_status, "source": c.source_reference}
            for c in generated.factual_claims
        ],
        "video": str(final_path),
        "duration_s": duration,
        "character_reference": character_reference,
        "flow_prompts": flow_prompts,
        "flow_prompts_text": flow_prompts_text,
        "broll_providers_available": [p.name for p in broll.providers if p.available],
        "broll_providers_configured": [p.name for p in broll.providers],
        "manifest": manifest,
        "scene_plan": plan,
    }
    preview_path = e2e_dir / "preview.json"
    preview_path.write_text(json.dumps(preview, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"preview.json: {preview_path}")

    if args.no_telegram:
        # QA antes do envio: a prévia só vai ao Telegram depois de
        # assistir e conferir frames (ver scripts/send_e2e_preview.py).
        print("E2E OK (sem envio ao Telegram — --no-telegram; "
              "rode scripts/send_e2e_preview.py após o QA)")
        return 0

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
        run = db.get(PipelineRun, run_id)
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
