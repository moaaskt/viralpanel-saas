# 02 — Arquitetura

## Visão geral

```
Usuário (front-end React)
   │  HTTP / API REST
   ▼
API FastAPI (src/viralpanel/api/) ──► PostgreSQL 16
   │                                      ▲
   │ Celery (Redis como broker)            │ grava runs, assets,
   ▼                                      │ publications, nicho
Worker Celery (src/viralpanel/tasks.py) ───┘
   │
   ├─► Discovery (garimpagem)
   ├─► Scripting (roteiro, Gemini)
   ├─► Studio (voz, renderização FFmpeg)
   ├─► Publishing (TikTok, YouTube, Facebook, Instagram)
   └─► Telegram (prévias e aprovação)
```

## Back-end — Python 3.12

- **Pacote:** `src/viralpanel/` (o nome interno continua `viralpanel`
  para não quebrar os imports; só o projeto/repo se chama
  `viralpanel-saas`).
- **API:** `src/viralpanel/api/` — FastAPI, app em
  `viralpanel.api.app:app`. Os routers são montados com o prefixo
  `/api` (`api/app.py`), então os endpoints de nichos são
  **`GET /api/niches`** e **`GET /api/niches/{niche_id}`** (não
  `GET /niches`), e o disparo da esteira é `POST /api/runs/trigger`
  com `{"niche": "<id>"}`. Na branch
  `fase-2-3-seguranca-multitenant` esses endpoints passam a exigir
  JWT (S1).
- **Banco:** `src/viralpanel/database.py`, `src/viralpanel/models.py`,
  migrations em `alembic/versions/` (001–012, cabeça única `012`).
  As fases 1 e 2–3 haviam criado migrations com o mesmo número 004 —
  reconciliadas no merge de 12/12/2026 (renumeração 005–008, ver
  `10-plano-claude-estado.md`).
- **Fila:** Celery + Redis (`src/viralpanel/celery_app.py`).
  A esteira é disparada por `trigger_daily_pipeline(niche=...)` em
  `src/viralpanel/tasks.py` — a trava é por nicho e por dia
  (`daily:<data>:<nicho>`), e o nicho é gravado em `run_metadata`.
  **Fase 4 (E1/E2, 12/12/2026):** filas separadas por tipo de tarefa
  (`discovery`, `render`, `publish`, `default`), com workers
  separados no `docker-compose.yml` (render com `--concurrency=1`,
  publish com worker dedicado); `visibility_timeout` de 4 h no Redis
  e `soft_time_limit`/`time_limit` por tarefa (a esteira tolera até
  90 min sem ser reentregue).
- **Armazenamento (E3, fase 4, 12/12/2026):** `src/viralpanel/storage.py`
  tem a abstração `StorageBackend` — disco local (padrão, comportamento
  atual) ou S3/R2 (`STORAGE_BACKEND=s3`, bucket em `STORAGE_S3_BUCKET`,
  endpoint em `STORAGE_S3_ENDPOINT_URL`). O banco guarda a chave do
  objeto (`runs/<run_id>/assets/<arquivo>`); quem precisa do arquivo
  em disco (FFmpeg, publicadores) materializa uma cópia local com
  `materialize()`; o front baixa por URL pré-assinada
  (`GET /api/media/sign`).
- **Aprovação por canal (E4, fase 4, 12/12/2026):** `channels` tem
  `approval_mode` (`manual` | `auto`), `auto_min_score` e
  `telegram_chat_id`. No modo automático, a aprovação é sozinha quando
  as regras objetivas passam (vídeo animado validado + score mínimo);
  se reprovar, cai no fluxo manual.
- **Configuração:** `.env` na raiz (nunca vai para o git) e
  `config/niches.yaml`, `config/scoring.yaml`,
  `config/channels/zunto.yaml`.

## Front-end — React + Vite

- **Pasta:** `frontend/` — React, Vite, Tailwind CSS, Shadcn UI.
- **Rotas:** `frontend/src/routes/_authenticated/` — entre elas
  `niches/`, `publications/`, `pipeline/`, `videos/`,
  `observability/`, `dashboard/`, `settings/`.
- **Serviços:** `frontend/src/services/api.ts` — `fetchNiches()`,
  `triggerPipeline()`, `fetchHealth()`, entre outros.
- **Padrão de design:** Shadcn UI + Tailwind, paleta limpa e
  profissional, Dark/Light Mode, sem neon (ver `AGENTS.md` do repo).

## Banco de dados

PostgreSQL 16 via `docker-compose.yml` (serviços `postgres` na porta
5432 e `redis` na 6379). Tabelas principais: runs, assets, scripts,
publications (histórico), **`source_videos`** (garimpagem — o nome
correto da tabela; versões anteriores desta documentação diziam
`candidates`, que não existe).

> ⚠️ **Correção (D3/D4):** a tabela `publications` tem só 7 colunas
> (`id`, `asset_id`, `platform`, `scheduled_for`, `published_at`,
> `url`, `status`). Ela **não** guarda tema, gancho, voz e avatar:
> esse contexto é montado na leitura (enriquecimento), não gravado
> na linha. **Fase 4 (E6, 12/12/2026, migration 012 — decisão: gravar,
> opção A):** a publicação agora grava `niche`, `channel_id`, `hook`,
> `voice` e `avatar`; a leitura prefere o contexto gravado e só usa
> a cadeia Asset → Script quando a linha é antiga. `GET /api/publications`
> filtra por `niche` e `channel_id` no banco.

## Esteira (resumo)

Garimpagem → roteiro → voz → renderização → validação → prévia no
Telegram/Drive → aprovação do Moacir → publicação → registro no
histórico. Detalhes em `04-esteira.md`.

## Arquivos de referência no repo

- `README.md` — subida local em 4 terminais.
- `docs/Arquitetura Sistema Autônomo de Geração de Conteúdo Viral.pdf`
  — arquitetura original do ViralPanel (documento herdado; o SaaS
  mantém essa base e acrescenta os nichos).
