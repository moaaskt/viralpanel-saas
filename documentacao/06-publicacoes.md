# 06 — Publicações e histórico

## Princípio

Tudo o que for postado tem que aparecer no painel Publicações do
ViralPanel, independente de ser pelo sistema ou manual. Se for
manual, regista-se depois com o backfill, para não ficar buraco no
histórico.

## Onde fica

- **Tela:** Publicações (`frontend/src/features/publications/`,
  rota `/_authenticated/publications/`).
- **O que mostra:** por vídeo e por rede — status (published,
  scheduled, cancelled, failed), título, gancho, voz, avatar, data
  e hora, URL do post.
- **API:** `GET /publications` (`src/viralpanel/api/routes.py`).
- **Registo:** `src/viralpanel/publishing/record.py` — `record.py`
  faz upsert por asset + plataforma; `PublishingService` regista as
  publicações do pipeline.

## Como cada rede regista

| Rede | Registo automático | Observação |
|---|---|---|
| YouTube | ✅ Sim, pelo pipeline | Agendamento nativo |
| TikTok | ✅ Sim, pelo dispatch (`publish_tiktok_slot.py`) | Best-effort: se o banco estiver fora do ar, o post sai mas a linha fica para o backfill. **Fase 5 (X4, 12/12/2026):** o dispatch também existe como task do Celery `viralpanel.tasks.publish_tiktok_slot` (fila `publish`, `eta`) |
| Facebook | ⚠️ Ver D2 em `04-esteira.md` | Existe `FacebookPublisher` no `PublishingService`; o post da abelha das 19h de 11/12 foi agendado via CLI, não por run do pipeline. Confirmar no merge da Fase 1 |
| Instagram | ❌ Não | Manual pelo Moacir — só entra via backfill |

## Backfill (posts manuais)

- **Script:** `scripts/backfill_manual_publications.py`
  (idempotente — pode rodar de novo sem duplicar).
- **Comandos prontos:** no ViralPanel original, em
  `goals/zunto-instagram-growth-and-video-production/hidden_files/backfill-historico-comandos.md`.
- **Regra:** confirmar a hora exata da publicação antes de
  registar — nunca inventar hora ou link.

## Estado

- ✅ Mecanismo existe e passa nos testes
  (`tests/test_publication_recording.py`).
- ✅ Enriquecimento com tema/gancho/voz/avatar já está no código
  (commit na `developer` do ViralPanel original e copiado para cá).
  **Fase 4 (E6, 12/12/2026, migration 012 — decisão: gravar):** a
  tabela agora guarda `niche`, `channel_id`, `hook`, `voice` e
  `avatar`; a leitura prefere o contexto gravado e só usa o
  enriquecimento (Asset → Script) p/ linhas antigas. `GET
  /api/publications` aceita filtros `niche` e `channel_id`.
- 🔄 Para provar de ponta a ponta, falta rodar o backfill contra
  um banco real com dados reais e conferir a tela — ver
  `09-cronograma.md`.
