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
  `viralpanel.api.app:app`. Endpoints de nichos em
  `src/viralpanel/api/routes.py` (`GET /niches`,
  `GET /niches/{niche_id}`, disparo da esteira com `{"niche": "<id>"}`).
- **Banco:** `src/viralpanel/database.py`, `src/viralpanel/models.py`,
  migrations em `alembic/versions/` (`001_initial_schema.py`,
  `002_add_metadata_json_to_scripts.py`,
  `003_add_status_to_assets.py`).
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
publications (histórico), candidates (garimpagem). A tabela
`publications` guarda, por vídeo e por rede, status, URL, data e os
campos de contexto (tema, gancho, voz, avatar).

## Esteira (resumo)

Garimpagem → roteiro → voz → renderização → validação → prévia no
Telegram/Drive → aprovação do Moacir → publicação → registro no
histórico. Detalhes em `04-esteira.md`.

## Arquivos de referência no repo

- `README.md` — subida local em 4 terminais.
- `docs/Arquitetura Sistema Autônomo de Geração de Conteúdo Viral.pdf`
  — arquitetura original do ViralPanel (documento herdado; o SaaS
  mantém essa base e acrescenta os nichos).
