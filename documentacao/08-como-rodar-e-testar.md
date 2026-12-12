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
