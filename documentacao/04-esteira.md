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
- **Prompts de vídeo para o Flow (custo zero, 13/12/2026):** o
  roteirista devolve por cena um `video_prompt_en` concreto e
  filmável, estilo UGC 2D selfie (fotorealista, vertical 9:16,
  assunto + ação + câmera + cenário, sem texto na tela), e uma
  `character_reference` curta em campo separado, igual no vídeo
  inteiro (mesmo personagem/animal — consistência de personagem na
  geração). A referência NUNCA vai embutida no prompt da cena: a
  exportação (`scripting/flow_prompts.py`:
  `build_flow_prompts`/`render_flow_prompts_text`) devolve o prompt
  limpo + a referência separada, para colar no Flow como duas peças
  (correção de 13/12/2026 — antes a referência era prefixada em cada
  prompt e o roteirista escrevia "A energetic" em vez de "An
  energetic"; o corretor de artigo `a`/`an` atua na validação do
  schema e na exportação, e a referência é recuperada do prefixo
  comum dos prompts quando o roteirista não a devolve separada). O
  `visual_query_en` continua existindo para o fallback de b-roll. Os
  prompts saem no `preview.json` do E2E e na mensagem da prévia do
  Telegram — o Moacir gera os clipes no Flow (Google AI Pro) e o
  pipeline monta o vídeo a partir deles (ver item 4, rodada 3).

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
- **Padrão do Zunto (12/12/2026, substitui o v8):** 1080x1920,
  avatar 165px embaixo à direita (x=775, y=1620, borda amarela 6px,
  tipo marca d'água), legenda amarela (`#FFD400`, ou a cor do nicho)
  com borda preta 8px e SEM caixa/fundo, Montserrat Bold 58px, base
  y=1660, no máximo 2 linhas por cartão, cartões por frase, sem
  gancho no topo, sem legenda dupla. O v8 (caixa preta, texto branco,
  palavra-chave na cor do nicho, avatar 262px) foi aposentado em
  12/12/2026 — ver `03-nichos.md`.
- **Por nicho:** a cor da legenda vem do nicho
  (`highlight_color`); avatar e legenda personalizáveis quando o
  nicho define (amostra: animais) — ligados à esteira na Fase 1
  (B2, branch `fase-1-correcoes`), mergida em
  `feature/nichos-saas` em 12/12/2026 (ver D5 em
  `03-nichos.md`). A cor muda por nicho; o layout (sem caixa,
  borda preta, geometria do avatar) é o mesmo para todos.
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
>
> **Correção 12/12/2026 (branch
> `fix/saas-test-video-motion-coherence`, commits `2380ca7`,
> `2e3e3bb`, `e9ff860`, `f613998`):** o vídeo de teste do nicho memes
> ("Me at the zoo", 31,46 s) saiu como slides estáticos e
> incoerentes — e a legenda estava no v8 antigo. Diagnóstico:
> (1) a montagem forçava `slow_zoom_in` em todas as cenas e o zoom
> era de 0,15%/frame (~10% em 3 s), imperceptível; clipes de vídeo
> não ganhavam movimento nenhum; (2) o `pick_best_clip` escolhia
> por folga de duração e altura, descartando o ranking de
> relevância do provedor — o clipe certo existia na lista, mas um
> computador de museu e uma abelha ganharam a cena sobre
> elefantes; a busca relaxava até 1 palavra genérica ("first",
> "video") e não havia limiar mínimo de relevância; (3) o
> padrão de legenda/avatar do código ainda era o v8. Correções:
> (a) movimento visível por cena — o movimento planejado da cena
> (`Scene.movement`, ciclado pelo planejador) chega ao segmento;
> zoom 0,4%/frame (cap 1,35x, ~25–30% por cena de 3 s) e pan com
> janela animada por frame (`broll/kenburns.py:
> video_motion_filter`, `broll/montage.py: _segment_filter`);
> (b) coerência — o pick ordena por relevância do título x query
> primeiro (`title_match_score`, `broll/providers/wikimedia.py`),
> só para provedores cujo id é o título; a busca nunca relaxa
> abaixo de 2 palavras; cena sem candidato coerente quebra para o
> próximo provedor (e o reuso de buraco prefere relevância, não
> proximidade); (c) legenda/avatar no padrão 12/12 (ver item 4
> acima). O validador (`broll/validator.py`) agora reprova cena
> incoerente (score 0) e cena parada (diferença média < 1,0 entre
> o início e o fim do plano) — falhar fechado: build reprovado
> cai no `full_avatar` com alerta no Telegram. Detalhe de
> implementação: a duração do segmento é controlada por
> `-frames:v` (contagem exata), não por `-t` — o `-t` cortava o
> último frame e o vídeo saía 39,83 s em vez de 40 s, o que fazia
> a medição da última cena cair fora do fim do vídeo. Limitação
> honesta: sem chaves Pexels/Pixabay, o b-roll vem só do Wikimedia
> Commons e alguma cena pode continuar fora do tema — a relevância
> é best-effort com score + porta do validador.
>
> **Rodada 2 da correção (mesma noite, commits `505c700`,
> `ace8910`):** a 2ª tentativa do vídeo de teste (31,4 s, 12 cenas)
> confirmou movimento (dif. 25–63 por cena) e o padrão 12/12
> (legenda rosa do nicho memes, borda preta, sem caixa; avatar
> 165px) — mas o gancho ainda trazia rosto aleatório e torta
> Watergate para a query "old youtube video": o score contava
> qualquer palavra da query, e "youtube"/"video"/"old" casam com
> qualquer título. Correções: (a) `title_match_score` só conta
> palavras COM ASSUNTO (`GENERIC_TITLE_WORDS` em
> `broll/providers/wikimedia.py` — video, youtube, photo, image,
> old, new, preposições...); (b) `min_title_match_score(query)`:
> 2 acertos para query com 3+ palavras de assunto, 1 para query
> curta — query só com palavras genéricas não casa com nada e a
> cena fica sem resolução (reuso de clipe próximo) em vez de
> ganhar lixo; o gate vale no pick, no fallback de foto e no
> validador (`clip_matches_scene` centraliza a regra);
> (c) o prompt do roteirista
> (`src/viralpanel/prompts/zunto_scriptwriter.md`, herdado por
> todos os nichos via `ChannelProfile.from_niche`) agora exige
> `visual_query_en` CONCRETA e pesquisável (animal, lugar, objeto)
> e proíbe conceito abstrato ("historic moment", "screenshot",
> "servers loading") e palavra genérica sozinha — o problema
> nascia no roteirista, não na escolha do clipe: a 4ª tentativa
> trouxe formulário hebraico, rosto aleatório e o Modi descendo do
> trem para "old computer screen" / "historic youtube screenshot".
> **Caso fail-closed visto ao vivo:** a 3ª tentativa (plano fraco
> do roteirista reserva, Gemini com cota esgotada) resolveu só 5
> clipes distintos para 14 cenas e o validador reprovou
> ("Poucos clipes distintos: 5, mínimo 6") — o studio caiu no
> `full_avatar` de emergência, como desenhado, em vez de publicar
> um vídeo repetitivo. **Resultado final:** 5ª tentativa (prompt
> novo) — 31,3 s, 11 cenas, 11/11 resolvidas, zero reuso,
> movimento 18,8–63,8 por cena, legenda/avatar no padrão 12/12,
> fato verificado; prévia enviada ao Telegram do Moacir (msg
> 3717, `awaiting_approval`, 0 publicações). Ressalvas honestas
> da QA: cena 4 mostra um besouro do San Diego Zoo (não o
> elefante da narração); cena 6 é o desenho Heffer Wolfe
> (personagem de TV, fraco mas no gênero do nicho memes); o
> roteiro diz "mais de cinquenta horas enviadas por minuto"
> (o número real é 500+/min — "mais de cinquenta" é verdade,
> mas subestima). Falso positivo conhecido do score por título:
> a borboleta "Question Mark" casa com "question mark neon" —
> só entendimento de imagem resolveria.
>
> **Rodada 3 — custo zero (13/12/2026, branch
> `feature/saas-flow-prompts-free-broll`, NÃO mergida — decisão
> do Moacir de 12/12/2026: "quero gastar nada com isso"):**
> o vídeo da msg 3717 melhorou (movimento real, padrão 12/12),
> mas o Moacir rejeitou — as cenas do meio não fazem jus ao
> roteiro (máquina steampunk, cachoeira, besouro, desenho Heffer
> Wolfe) e o número do roteiro estava errado ("cinquenta horas"
> em vez de 500+). Causa raiz: só o Wikimedia Commons tem b-roll
> grátis sem chave, e ele não tem footage de Jawed Karim, do
> zoológico de 2005 nem do YouTube. Duas frentes, as duas grátis:
> (A) **prompts de vídeo para o Flow** — o roteirista devolve
> `video_prompt_en` por cena + `character_reference` consistente
> (ver item 2 acima); o Moacir gera os clipes no Flow com os
> créditos do Google AI Pro (manual, no app web do Flow) e o
> pipeline aceita uma pasta de clipes pré-gerados
> (`scene-00.mp4`, `scene-01.mp4`, ... — `generated_clips_dir`,
> `src/viralpanel/broll/generated.py`): o clipe é usado como o
> visual da cena, com a mesma montagem (narração Edge-TTS,
> legenda, avatar). O validador confere cada clipe — retrato,
> duração mínima 1 s, movimento (diferença média entre quadros
> ≥ 1,0) e sem texto embutido persistente (OCR nos quadros de
> 25% e 75%; texto nos dois = reprova, num só = aviso) — e é
> fail-closed: clipe ruim é descartado e a cena cai para o
> b-roll ou para o avatar, nunca publica clipe ruim. (B) **b-roll
> de vídeo grátis no Pexels e no Pixabay** — os provedores já
> existiam e estão ligados na cascata (Pexels → Pixabay →
> Wikimedia, `broll/providers/stock.py`); as chaves são grátis
> (ver `07-tokens-apis-bloqueios.md`) e lidas de
> `PEXELS_API_KEY`/`PIXABAY_API_KEY`. **Sem chaves, o código
> funciona igual** — só o Wikimedia fica disponível e isso é
> registrado no QA da prévia. O roteiro do teste ("Me at the
> zoo") tem guarda de fato no E2E: a narração precisa conter
> "500" (ou "quinhentas") e não pode conter "cinquenta horas" —
> tentativa que viola é descartada e refeita, nunca remendada à
> mão. O fluxo Flow completo: prompts → gerar no Flow → baixar
> os clipes → pasta de entrada → pipeline monta. Ver ADR 0006.

## 5. Prévia e aprovação

- Prévia vai para o **Telegram** do Moacir (bot do ViralPanel) e
  para a pasta do Google Drive “Zunto — Vídeos para análise”, para
  o Coragem analisar e atualizar o documento-ponte.
- **Nada publica sem a aprovação do Moacir para o vídeo exato.**
- **QA antes do envio (13/12/2026):** o E2E aceita
  `--no-telegram` — gera o vídeo e escreve `preview.json` (vídeo,
  roteiro, prompts do Flow, manifesto de clipes, provedores de
  b-roll) sem enviar nada; a prévia só vai ao Telegram depois de
  assistir o vídeo e conferir os quadros, por
  `scripts/send_e2e_preview.py --preview-json <path>` (texto +
  vídeo + prompts do Flow). Ver `08-como-rodar-e-testar.md`.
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
