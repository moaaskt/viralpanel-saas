# ViralPanel SaaS — subida local

> **Fork SaaS do ViralPanel** (projeto novo, repo `moaaskt/viralpanel-saas`): o
> ViralPanel original fica intacto. Aqui cada nicho (curiosidades, natureza,
> animais, finanças, motivação, tecnologia, IA, programação, memes) altera só
> **tema, tom da voz e cor da legenda** — ver `config/niches.yaml` e
> `src/viralpanel/niches.py`. Na esteira, escolha o nicho com
> `run-pipeline --niche <id>` (ou `niches` para listar). O pacote Python
> interno continua `viralpanel` para não quebrar os imports.

> ⚠️ **O comando `uvicorn viralpanel.main:app` está errado**: `src/viralpanel/main.py`
> NÃO existe neste projeto. O módulo correto da API é `viralpanel.api.app:app`
> (terminal 2 abaixo).

## Pré-requisitos

- Docker Compose (para PostgreSQL 16 + Redis 7) ou os dois serviços já rodando.
- Python 3.12 com o venv do projeto ativo e as dependências instaladas.
- Arquivo `.env` na raiz do projeto (ver `.env.example`).
- Node.js + npm para o frontend.

## Subida local — 4 terminais, nesta ordem

### 1) Banco de dados e Redis

```bash
docker compose up -d postgres redis
```

Sobe só os serviços `postgres` (porta 5432) e `redis` (porta 6379), definidos
em `docker-compose.yml`. Aguarde os healthchecks ficarem verdes
(`docker compose ps`) antes de subir a API e o worker.

### 2) API (FastAPI)

```bash
uvicorn viralpanel.api.app:app --host 127.0.0.1 --port 8000
```

A API sobe em <http://127.0.0.1:8000> (docs em `/docs`, health em `/api/health`).
Deixe este terminal rodando. **Não use `viralpanel.main:app`** — esse módulo
não existe.

### 3) UM único worker Celery

```bash
celery -A viralpanel.celery_app worker --loglevel=info --pool=solo
```

### 4) Frontend

```bash
cd frontend && npm run dev
```

O dashboard sobe com Vite (veja a URL impressa no terminal, por padrão
<http://localhost:5173>).

## Avisos — leia antes de mexer nos terminais

- **Só um worker por vez.** Dois workers disputam as mesmas tasks: o segundo
  pode matar a execução do primeiro.
- **Nunca feche ou reinicie o worker no meio de uma execução.** A run morre
  no meio do estágio (ex.: render) e fica presa em "Em Andamento" no
  dashboard — nenhum worker novo a retoma. Se isso acontecer, o dashboard
  marca a run como falha sozinho após 30 minutos sem progresso
  ("worker interrompido"); para rodar de novo, dispare uma run nova.
- O disparo diário automático (01:00) depende do **beat**. Opcional, num
  terminal à parte (comando igual ao do serviço `celery_beat` do
  `docker-compose.yml`):

  ```bash
  celery -A viralpanel.celery_app beat --loglevel=info
  ```

  Sem o beat, só há disparo manual (`POST /api/runs/trigger`).
