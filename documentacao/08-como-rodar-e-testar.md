# 08 — Como rodar e testar

## Pré-requisitos

- Docker Desktop aberto (PostgreSQL 16 + Redis 7) ou os dois
  serviços já rodando.
- Python 3.12 com o venv do projeto e as dependências instaladas.
- Arquivo `.env` na raiz do projeto (copiar o `.env` do ViralPanel
  original para cá — ele **não** vai para o git).
- Node.js + npm para o front-end.
- Git, com acesso ao repo https://github.com/moaaskt/viralpanel-saas

## Baixar o projeto

```bash
git clone https://github.com/moaaskt/viralpanel-saas.git
cd viralpanel-saas
git checkout feature/nichos-saas
```

## Subir o sistema — 4 terminais, nesta ordem

### 1) Banco e Redis

```bash
docker compose up -d postgres redis
```

### 2) API (FastAPI)

```bash
uvicorn viralpanel.api.app:app --host 127.0.0.1 --port 8000
```

API em http://127.0.0.1:8000 (docs em `/docs`).
**Não usar `viralpanel.main:app`** — esse módulo não existe.

### 3) Worker Celery (outro terminal)

```bash
celery -A viralpanel.celery_app worker --loglevel=info --pool=solo
```

No Linux, `--pool=solo` pode ser omitido.

**Fase 4 (E1, 12/12/2026):** em produção (compose), são 3 workers
separados por fila — `celery_worker_discovery` (`-Q discovery`,
concorrência 2), `celery_worker_render` (`-Q render`, concorrência 1)
e `celery_worker_publish` (`-Q publish`, concorrência 2). O comando
acima (sem `-Q`) continua válido p/ desenvolvimento — atende a fila
`default`.

### 4) Front-end (outro terminal)

```bash
cd frontend && npm run dev
```

O front-end sobe com Vite na porta **3000**
(http://localhost:3000, `frontend/vite.config.ts`), não na 5173
padrão do Vite.

## Migrations

Se o banco estiver desatualizado (ou na primeira subida):

```bash
alembic upgrade head
```

⚠️ **Antes do merge das fases 1 e 2–3, NÃO rode `alembic upgrade
head` com as branches misturadas:** a Fase 1 e as Fases 2–3
criaram, cada uma, uma migration **004** diferente (ver
`README.md` e `10-plano-claude-estado.md`). **O merge foi
aplicado em 12/12/2026:** as migrations agora são 004 (nicho),
005 (tenants), 006 (canais), 007 (conexões), 008 (tabela
`niches`) e 009 (unicidade composta url+niche), com cabeça única
em 009 — `alembic upgrade head` pode rodar normalmente. **Fases
4–6 (12/12/2026):** 010 (aprovação por canal), 011 (índice
`publications`) e 012 (contexto da publicação); cabeça única
`012`.

## Testar os nichos

```bash
# listar os 9 nichos
python -m viralpanel.cli niches

# rodar a esteira de um nicho (ex.: animais)
python -m viralpanel.cli run-pipeline --niche animais

# testes dos nichos
pytest tests/test_niches.py tests/test_niches_api.py -q
```

Pelo front-end: abrir a página **Nichos**, escolher o card do nicho
e clicar em disparar a esteira.

## Gerar um vídeo de teste e mandar a prévia no Telegram

```bash
# um vídeo E2E do nicho (ex.: memes), com prévia no Telegram do Moacir
python scripts/e2e_nicho_video_telegram.py --niche memes

# QA antes do envio (recomendado): gera sem enviar e grava preview.json
python scripts/e2e_nicho_video_telegram.py --niche memes --no-telegram
# ... assistir o vídeo, conferir os quadros (ver abaixo) ...
python scripts/send_e2e_preview.py --preview-json <caminho/preview.json>
```

O script monta o vídeo pela esteira real (roteiro, voz, b-roll,
renderização, validador) e envia a prévia no Telegram. **Conferir
os quadros antes de considerar pronto:** legenda e avatar no
padrão 12/12, coerência do visual com a narração em cada cena,
sem legenda dupla, movimento visível em cada plano. Se o validador
reprovar (cena incoerente ou parada), a run cai no `full_avatar`
com alerta no Telegram — não é prévia válida.

**Clipes gerados no Flow (custo zero, 13/12/2026):** o roteirista
devolve por cena um `video_prompt_en` (estilo UGC 2D selfie,
vertical 9:16, sem texto na tela) + `character_reference`
consistente — os prompts saem no `preview.json`
(`flow_prompts`/`flow_prompts_text`) e na mensagem da prévia.
Para montar o vídeo com os clipes gerados pelo Moacir no Flow
(Google AI Pro), baixar os clipes como `scene-00.mp4`,
`scene-01.mp4`, ... numa pasta e passar
`--generated-clips-dir <pasta>` ao E2E (ou
`generated_clips_dir` no `.env`/settings). Cada clipe é validado
(retrato, ≥ 1 s, movimento, sem texto embutido persistente);
clipe reprovado cai para o b-roll ou para o avatar naquela cena.

**B-roll grátis (Pexels/Pixabay):** com `PEXELS_API_KEY` e/ou
`PIXABAY_API_KEY` no `.env`, a cascata busca vídeo neles antes do
Wikimedia (ver `07-tokens-apis-bloqueios.md` para criar as chaves
grátis). Sem as chaves, o b-roll vem só do Wikimedia — isso fica
registrado no `preview.json` (`broll_providers`) e no QA da
prévia. O E2E imprime os provedores disponíveis vs configurados
no início da run.

**QA antes do envio (recomendado):** gerar com pausa antes do
Telegram — o driver `/tmp/e2e_memes_qa.py` (não versionado; replica
o script E2E e para antes de enviar) deixa o vídeo final e o
estado (`qa-state.json`: manifesto de clipes + plano de cenas) em
`~/workspace/.tmp/e2e-saas-1212/memes/`. Extrair quadros a 1 fps,
conferir cada cena contra a narração e medir o movimento por cena
(`extract_frame_rgb` + `mean_abs_diff_rgb`, em
`broll/kenburns.py` — tem que ser >> 1,0 em todas). Só depois de
aprovado, enviar pelo mesmo caminho do E2E
(`SupervisionService.handle_post_production`, modo supervisionado
→ `awaiting_approval`, 0 publicações). Foi assim que a prévia do
memes de 12/12/2026 foi validada (msg 3717): 3 gerações foram
reprovadas na QA antes do envio (gancho com torta/rosto,
fallback `full_avatar` por poucos clipes distintos, gancho com
formulário/rosto/Modi) e só a 5ª foi enviada.

**Falhas transitórias conhecidas na geração (12/12/2026):**
- *Edge-TTS fecha a conexão* após ~2 sínteses rápidas seguidas
  ("Conexão fechada pelo servidor" — throttle do endpoint; o
  `edge-tts`/aiohttp falha junto com SSL). Não é bug do código:
  esperar e tentar de novo (o driver de QA tem retry com pausa
  de 20 s). O `DirectEdgeTTSVoiceSynthesizer` (WebSocket stdlib
  via CONNECT no proxy) é o primeiro da cadeia por funcionar
  atrás do proxy de saída da VM; conexão direta sem proxy falha
  com `WRONG_VERSION_NUMBER` (a VM só sai pelo proxy).
- *Gemini com cota esgotada (429):* o roteirista cai para o
  fallback Groq (`openai/gpt-oss-120b`) — o roteiro sai, mas o
  plano de cenas tende a ser pior (queries abstratas). Se a
  geração falhar fechado por isso, esperar a cota ou aceitar o
  plano do Groq e conferir os quadros com mais rigor.

## Rodar os testes

```bash
# /tmp da VM é tmpfs pequeno: usar TMPDIR do workspace
TMPDIR=/home/hatch/workspace/tmp-pytest python -m pytest tests/ -q
```

Testes do b-roll e do padrão de legenda/avatar:

```bash
TMPDIR=/home/hatch/workspace/tmp-pytest python -m pytest \
  tests/test_broll_v6_montage.py tests/test_broll_v3_stock.py \
  tests/test_broll_wikimedia.py tests/test_branding.py \
  tests/test_studio_subtitles.py tests/test_studio_avatar.py \
  tests/test_studio_renderer.py tests/test_e2e_inspection.py \
  tests/test_video_prompts.py tests/test_generated_clips.py -q
```

⚠️ O `MockAvatarAnimator` gera o vídeo do avatar em 166x166
(dimensão par exigida pelo libx264 + yuv420p) — o renderer escala
de volta para 165 no overlay. O avatar real (`png`/`rgba`) aceita
165 ímpar. Não "corrigir" o 166 para 165: o encode quebra
(erro 187 do ffmpeg).

## Testar uma publicação (Facebook)

- Usar um vídeo **reserva** (ex.: cavalo-marinho), nunca a abelha
  das 19h nem um vídeo já agendado.
- Postar, conferir no painel Publicações, depois apagar o post.
- Se o token do Facebook estiver expirado, o teste falha — renovar
  o token primeiro (ver `07-tokens-apis-bloqueios.md`).

## Contribuir

- Trabalhar sempre numa branch (`feature/...`), nunca direto na
  `master`/`developer`.
- Commits por fase, com testes passando.
- Nunca commitar `.env`, tokens, vídeos ou `celerybeat-schedule.db`.
- Nunca force-push. Master só muda depois de testado.
- Nada publica sem aprovação do Moacir para o vídeo exato.
