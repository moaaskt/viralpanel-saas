# 04 — Esteira (pipeline)

A esteira é o ciclo completo: garimpar → roteirizar → narrar →
renderizar → validar → prévia → aprovar → publicar → registrar.
Ela roda por nicho: `run-pipeline --niche <id>` ou pelo botão na
página de nichos do front-end.

## 1. Garimpagem (Discovery)

- **Código:** `src/viralpanel/discovery/` — `service.py`
  (`DiscoveryService`, `collect_and_rank()`,
  `select_best_candidate()`, `run_discovery_cycle()`),
  `tiktok.py` (scraper do TikTok), `scoring.py` e
  `config/scoring.yaml`.
- **Por nicho:** `DiscoveryService(niche=...)` usa as hashtags e
  buscas do nicho escolhido em vez das globais. Sem nicho, usa o
  Zunto (curiosidades). ⚠️ **Fase 1 (B1, branch
  `fase-1-correcoes`):** a seleção antes pegava o vídeo pendente de
  maior score sem filtrar por nicho. A correção adiciona a coluna
  `niche` (indexada) em `source_videos`, `runs` e `publications`
  (migration 004) e filtra `select_best_candidate()` por nicho.
  Antes do merge (12/12/2026), o nicho só existia dentro do JSON
  `run_metadata`; desde o merge ele é coluna indexada.
- **Regra:** usa o vídeo garimpado só se não tiver marca d'água nem
  legenda embutida; senão, recria o vídeo.
- **Bloqueio conhecido:** a garimpagem do TikTok precisa dos cookies
  de sessão do tiktok.com, que ainda não foram exportados (ver
  `07-tokens-apis-bloqueios.md`). Sem eles, a descoberta é limitada.
- **Decisão (X1, fase 5, 12/12/2026, ADR 0001 — decisão do Moacir):**
  o vídeo garimpado é só sinal de tema e estrutura; o vídeo final é
  conteúdo original (roteiro novo + banco licenciado Pexels/Pixabay/
  Wikimedia ou gerado). Nunca republicar vídeo de terceiro nem
  reutilizar frames/áudio do vídeo garimpado. Em código:
  `CONTENT_SOURCE_MODE` só aceita `original_only` e a cascata de
  b-roll rejeita provedores de vídeo de terceiro. **Honestidade:**
  o scraper do TikTok continua existindo em código (a remoção total
  dele não foi feita nesta fase); o que está garantido é que nada do
  que ele coleta vira imagem ou som do vídeo final.

## 2. Roteiro (Scripting)

- **Código:** `src/viralpanel/scripting/` — `gemini.py`
  (Gemini 2.5 Flash, `persona_for_niche()`),
  `zunto.py`, `service.py`; `ChannelProfile.from_niche()` e
  `load_niche_profile()` em `src/viralpanel/profiles/`.
- **Por nicho:** o roteiro usa o tema e o tom da voz do nicho. A
  persona-base continua genérica, sem o “ZUNTO!” fixo no prompt.
- **Regras do Zunto (valem para todos os nichos):** verificar o fato
  numa fonte confiável antes de gerar; terminar com uma pergunta ao
  público; 1 fato por vídeo (lista de 5 só de vez em quando, por
  decisão do Moacir/Coragem).

## 3. Narração (voz)

- **Código:** `src/viralpanel/studio/voice.py`, `edge_ws.py`.
- **Voz padrão:** a voz original do ViralPanel (narrador do vídeo da
  tartaruga). Edge-TTS (`pt-BR-AntonioNeural`) é usado em partes do
  fluxo e tem apresentado 403 intermitente — ver bloqueios.
- **Por nicho:** o tom da voz do nicho guia a narração; a voz em si
  continua a padrão, salvo decisão futura do Moacir.

## 4. Renderização (Studio)

- **Código:** `src/viralpanel/studio/` — `renderer.py`,
  `subtitles.py`, `avatar.py`, `validator.py`, `inspection.py`,
  `service.py`.
- **Padrão v8 (base para todos os nichos):** 1080x1920, avatar 262px
  embaixo à direita, legenda caixa preta embaixo à esquerda, base
  y=1570, Montserrat Bold 44px, texto branco, palavra-chave na cor
  do nicho, no máximo 2 linhas por cartão, cartões por frase, sem
  gancho no topo, sem legenda dupla.
- **Por nicho:** a cor da legenda vem do nicho
  (`highlight_color`); avatar e legenda personalizáveis quando o
  nicho define (amostra: animais) — ligados à esteira na Fase 1
  (B2, branch `fase-1-correcoes`), mergida em
  `feature/nichos-saas` em 12/12/2026 (ver D5 em
  `03-nichos.md`).
- **Validação:** antes de qualquer prévia, o vídeo é conferido
  quadro a quadro (legenda, avatar, pausas, silêncio no final).

> **Vídeo animado — Fase 1B (branch `fase-1b-video-animado`,
> V1–V7, mergida em `feature/nichos-saas` em 12/12/2026):** o vídeo que a esteira entregava era
> um mascote parado sobre fundo da marca (`full_avatar` como
> fallback quando não há `source.mp4`). A Fase 1B acrescenta
> planejador de cenas (`broll/planner.py`, 8–14 cenas por roteiro
> de 40 s), provedor de banco de vídeos (`broll/providers/stock.py`,
> Pexels primeiro, Pixabay de reserva, chaves só em variável de
> ambiente), geração por IA opcional com teto de custo
> (`broll/providers/omni.py`, orçamento padrão **zero** — nenhuma
> chamada paga com orçamento zero), foto com movimento (`zoompan`)
> como último recurso, montagem 1080x1920 com cortes a cada 2–4 s
> e validador (≥6 clipes distintos, nenhum plano parado >4 s), e
> créditos/rastreio em `run_metadata`. O `full_avatar` fica só
> como emergência, com alerta no Telegram. Diagnóstico detalhado
> em `docs/broll-fase-1b.md` (na branch 1B). Ressalva: o provedor
> Omni não foi validado ao vivo (sem chave) — revalidar
> endpoint/modelo antes do primeiro uso real.

## 5. Prévia e aprovação

- Prévia vai para o **Telegram** do Moacir (bot do ViralPanel) e
  para a pasta do Google Drive “Zunto — Vídeos para análise”, para
  o Coragem analisar e atualizar o documento-ponte.
- **Nada publica sem a aprovação do Moacir para o vídeo exato.**
- **Aprovação por canal (E4, fase 4, 12/12/2026):** cada canal tem
  `approval_mode` (`manual` | `auto`), `auto_min_score` e
  `telegram_chat_id`. No modo automático, a aprovação é sozinha quando
  as regras objetivas passam (vídeo animado validado pelo b-roll +
  score ≥ mínimo do canal); se reprovar qualquer regra, cai no fluxo
  manual no Telegram (nunca publica por engano). No modo manual, o
  pedido de aprovação vai para o `telegram_chat_id` do canal (ou o
  global, se vazio).

## 6. Publicação

- **Código:** `src/viralpanel/publishing/` — `service.py`
  (`PublishingService.publish_asset()`), `tiktok.py`,
  `youtube.py`, `facebook.py`, `instagram.py`, `metadata.py`,
  `record.py`.
- **Como publica:** YouTube agenda nativamente (`publishAt`);
  TikTok não aceita agendar pela API — usa disparo programado na
  hora exata (`scripts/publish_tiktok_slot.py`); Instagram é manual
  pelo Moacir. **Fase 5 (X4, 12/12/2026):** o disparo do TikTok é a
  task do Celery `viralpanel.tasks.publish_tiktok_slot` (fila
  `publish`, `eta` no horário do slot); o script ganhou
  `--enqueue-at <ISO 8601>` para enfileirar em vez de publicar na
  hora. **Fase 5 (X3/X5, 12/12/2026):** falha com token expirado
  (Meta 190, Google `invalid_grant`, TikTok 401) marca a conexão do
  canal como `expired` + alerta no Telegram.
- **Facebook:** ⚠️ **Correção (D2):** versões anteriores desta
  documentação se contradiziam — `04` dizia que o Facebook agenda
  nativamente no pipeline e `06` dizia que o pipeline não publica
  no Facebook. O que o código mostra: existe um
  `FacebookPublisher` em `src/viralpanel/publishing/` (usado pelo
  `PublishingService`), e a grade de distribuição vem do perfil do
  canal (`profiles/zunto_profile.py`). Na prática, o post do
  Facebook da abelha das 19h de 11/12 foi agendado nativamente via
  CLI, não por uma run do pipeline. Antes de afirmar que o pipeline
  agenda Facebook, confirmar no merge da Fase 1.
- **Registo:** cada publicação (ou tentativa) é registada em
  `publications` — ver `06-publicacoes.md`.

## 7. Disparo

- **CLI:** `python -m viralpanel.cli run-pipeline --niche <id>` e
  `python -m viralpanel.cli niches`.
- **API:** disparo da esteira com `{"niche": "<id>"}`.
- **Front-end:** botão “Rodar esteira” na página de nichos.
- **Agendamento:** ⚠️ **Correção (D6):** na branch principal há
  uma única entrada no Beat (`daily-pipeline-trigger`, 01:00, sem
  nicho) — não há "horários por nicho". A Fase 1 (B5, branch
  `fase-1-correcoes`) troca isso por um despachante
  (`dispatch_daily_pipelines`, 01:00) que enfileira uma run por
  nicho ativo do `niches.yaml`. As Fases 2–3 (M1) trocam o
  despachante por um por canal, a cada 15 min — os dois
  despachantes precisam ser reconciliados no merge. A trava é por
  nicho e por dia (`daily:<data>:<nicho>`); a Fase 1 (B3) libera a
  trava em qualquer falha após `acquire_lock` (antes ela ficava
  presa 6 h se `build_default_services()` falhasse), e a Fase 1
  (B4) usa `today_local()` com o fuso do perfil em vez de
  `date.today()` do servidor.
- **Filas (E1/E2, fase 4, 12/12/2026):** `discovery`, `render`,
  `publish` e `default`, com workers separados no compose
  (`celery_worker_discovery` 2 workers, `celery_worker_render` 1
  worker — renderização não roda em paralelo, `celery_worker_publish`
  2 workers). `visibility_timeout` de 4 h e limites de tempo por
  tarefa; uma esteira longa não é reentregue no meio.
