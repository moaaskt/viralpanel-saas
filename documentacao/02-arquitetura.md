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
  migrations em `alembic/versions/` (`001_initial_schema.py`,
  `002_add_metadata_json_to_scripts.py`,
  `003_add_status_to_assets.py`). ⚠️ As fases 1 e 2–3 criaram
  migrations novas em branches separadas, com o **mesmo número
  004** — ver `README.md` e `10-plano-claude-estado.md`. Não rode
  `alembic upgrade head` misturando as branches antes de
  reconciliar as migrations no merge.
- **Fila:** Celery + Redis (`src/viralpanel/celery_app.py`).
  A esteira é disparada por `trigger_daily_pipeline(niche=...)` em
  `src/viralpanel/tasks.py` — a trava é por nicho e por dia
  (`daily:<data>:<nicho>`), e o nicho é gravado em `run_metadata`.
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
> na linha. A Fase 4 (E6, ainda não feita) decide se grava esses
> campos na publicação ou se mantém o enriquecimento na leitura e
> corrige a documentação — esta correção já foi feita aqui.

## Esteira (resumo)

Garimpagem → roteiro → voz → renderização → validação → prévia no
Telegram/Drive → aprovação do Moacir → publicação → registro no
histórico. Detalhes em `04-esteira.md`.

## Arquivos de referência no repo

- `README.md` — subida local em 4 terminais.
- `docs/Arquitetura Sistema Autônomo de Geração de Conteúdo Viral.pdf`
  — arquitetura original do ViralPanel (documento herdado; o SaaS
  mantém essa base e acrescenta os nichos).
