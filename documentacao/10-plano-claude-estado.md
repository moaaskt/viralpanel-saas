# 10 — Plano do Claude: estado item a item

> Fonte: `ViralPanel_SaaS_plano_de_correc_o_es_e_evoluc_a_o.md`
> (revisão de arquitetura de 12/12/2026, feita pelo Claude sobre
> esta pasta `documentacao/` e o código da branch
> `feature/nichos-saas`).
>
> Este arquivo registra **o que o plano pediu, o que foi feito, em
> que branch, e o que falta** — para o Moacir mostrar ao Claude
> sem precisar reexplicar. Atualizado em 12/12/2026 com o **merge
> aplicado**: as três branches foram mescladas em
> `feature/nichos-saas` (ver "Merge aplicado" abaixo).
>
> Prioridades do plano: **P0** — corrigir antes de rodar mais de
> um nicho ou expor a API fora do localhost; **P1** — necessário
> para ser SaaS multiusuário; **P2** — escala e robustez.
> IDs: B = bug, V = vídeo, S = segurança, M = multi-tenant,
> E = escala, X = externo, D = documentação.

## Fase 1 — Correções P0 ✅ aplicada e MERGIDA em `feature/nichos-saas` (12/12/2026, commit `78488ac`)

| ID | O que o plano pediu | Estado |
|---|---|---|
| B1 | Coluna `niche` indexada em `source_videos`, `runs` e `publications` (migration 004); nicho gravado na coleta; `select_best_candidate()` filtrado por nicho | ✅ Feito (commits `e6b8a6f` e seguintes). Teste com 2 nichos |
| B2 | Passar `NicheAvatar` e `NicheLegenda` ao `StudioService` e usá-los em `studio/avatar.py` e `studio/subtitles.py`; fallback v8 | ✅ Feito. Render real do nicho animais conferido por pixel (anel laranja #FB923C); curiosidades idêntico ao v8 |
| B3 | Liberar a trava de duplicata em qualquer falha após `acquire_lock` (antes ficava presa 6 h) | ✅ Feito, com teste |
| B4 | Função única `today_local()` com `ZoneInfo(settings.timezone)` em `tasks.py`, `observability/retry.py` e `profiles/zunto_profile.py` | ✅ Feito, com teste (relógio simulado às 22h de Brasília) |
| B5 | Despachante do Beat: uma run por nicho ativo do `niches.yaml` (a entrada única sem nicho foi removida) | ✅ Feito (`dispatch_daily_pipelines`, 01:00). Teste: 3 nichos → 3 runs distintas |

Testes reportados pela fase: suíte 449 passed, 5 failed, 1 skipped;
os 5 falhos eram um bug de setup de teste, não falta de chave
(ver "Merge aplicado" — hoje passam com mocks, sem chave);
15 testes novos passando.

## Fase 1B — Vídeo animado ✅ aplicada e MERGIDA em `feature/nichos-saas` (12/12/2026, commit `5c91289`)

| ID | O que o plano pediu | Estado |
|---|---|---|
| V1 | Diagnóstico: vídeo final era mascote parado (`full_avatar`); `full_avatar` só como emergência, com alerta no Telegram | ✅ Feito; diagnóstico em `docs/broll-fase-1b.md` (na branch 1B) |
| V2 | Planejador de cenas com durações dos tempos reais da voz; roteiro de 40 s → 8–14 cenas, soma fecha em ±0,3 s | ✅ Feito (`broll/planner.py`); roteiro de 40 s → 12 cenas, soma 40,0 s |
| V3 | Provedor de banco de vídeos: Pexels primeiro, Pixabay reserva, chaves só em env, cache 24 h, HTTP 429 com retry | ✅ Feito (`broll/providers/stock.py`) |
| V4 | Geração por IA (Gemini Omni Flash) opcional, com teto de custo; orçamento padrão zero | ✅ Feito (`broll/providers/omni.py`); com orçamento zero, nenhuma chamada paga. ⚠️ Omni não validado ao vivo (sem chave) — revalidar endpoint/modelo antes do primeiro uso real |
| V5 | Foto com movimento (`zoompan`) como último recurso; nenhuma cena parada | ✅ Feito |
| V6 | Montagem 1080x1920, cortes a cada 2–4 s, validador (≥6 clipes distintos, ≥8 cortes, nenhum plano >4 s, legenda na área segura) | ✅ Feito |
| V7 | Créditos/rastreio em `run_metadata` (provedor, id, URL, autor, licença) e custo estimado | ✅ Feito |

Testes reportados: 44 testes novos de b-roll, todos passando.
Estimativa do plano (preços de terceiros, não confirmados na
Google): vídeo de 40 s só de banco custa zero; com 5 s de gancho
gerado em 720p, cerca de US$ 0,35; 100% gerado, cerca de US$ 2,80.

## Fases 2–3 — Segurança e multi-tenant ✅ aplicadas e MERGIDAS em `feature/nichos-saas` (12/12/2026, commit `87427be`, migrations renumeradas 005–008)

| ID | O que o plano pediu | Estado |
|---|---|---|
| S1 | Auth por sessão/JWT no `APIRouter` inteiro (exceto `/health` e webhook); papéis owner/viewer; sem token → 401 | ✅ Feito (`/api/auth/login\|logout\|me`, bootstrap de admin por env) |
| S2 | Front ligado ao login real; token em cookie HttpOnly/Secure/SameSite; `_authenticated` protegido no `beforeLoad` | ✅ Feito (auth-store reescrito, cookie `thisisjustarandomstring` removido). ⚠️ Sem verificação end-to-end no navegador (Playwright/Chromium bloqueado na VM) — rodar antes do merge |
| S3 | CORS com lista explícita em env; `/media` por rota autenticada ou URL assinada | ✅ Feito (HMAC + expiração; sem assinatura → 403) |
| S4 | Falhar na subida com `ENV=production` + senha padrão; `celerybeat-schedule*` no `.gitignore` | ✅ Feito (`.gitignore` agora tem `celerybeat-schedule*`) |
| M1 | Tabela `channels` (`id`, `tenant_id`, `niche_id`, `name`, `timezone`, `schedule`, `active`); trigger por `channel_id`; grade lida do canal | ✅ Feito (migration 006) |
| M2 | Tabela `connections` com tokens criptografados (Fernet), renovação centralizada, alerta quando expirado, token nunca em log/API | ✅ Feito (migration 007) |
| M3 | Tabelas `tenants`/`users`, `tenant_id` em `channels`, `runs`, `source_videos`, `scripts`, `assets` e `publications`; filtro por tenant em toda consulta | ✅ Feito (migration 005 — ver renumeração abaixo); teste de isolamento A × B |
| M4 | Tabela `niches` semeada do YAML; tela edita a tabela, com a mesma validação de `niches.py` | ✅ Feito (migration 008, CRUD na API e na tela; nicho criado na tela dispara sem editar arquivo nem reiniciar) |

Testes reportados: back-end 503 passed, 2 skipped, 7 failed (5
pré-existentes, 2 regressões corrigidas); front `npm run build`
passa; auth-store 6/6.

## Merge aplicado (12/12/2026, branch `feature/nichos-saas`)

Ordem do merge (commits no topo da branch, do mais antigo ao
mais novo):

| Passo | Commit | O que foi feito |
|---|---|---|
| Fase 1 | `78488ac` | Merge limpo de `fase-1-correcoes` (migration 004: coluna `niche`) |
| Renumeração 2–3 | `20ea194` | Migrations da fase 2–3 renumeradas 004–007 → 005–008, encadeadas a partir de 004, sem recriar a coluna `niche` (branch `fase-2-3-renumerada`) |
| Fase 2–3 | `87427be` | Merge de `fase-2-3-seguranca-multitenant` (renumerada) |
| Fase 1B | `5c91289` | Merge de `fase-1b-video-animado` (aditivo) |
| Unicidade url+niche | `1a78d04` | `SourceVideo.url` deixa de ser única sozinha; passa a valer a unicidade composta `(url, niche)` (migration 009; dedupe da descoberta filtra por `(url, niche)`) |
| Arquivo lixo `-` | `d291dea` | `git rm` do arquivo `-` (conteúdo `RIFFFAKEWAVEHEADER_FOR_TEST`) |
| 5 testes com chave | `55c5c50` | Os 5 testes que o plano atribuía à falta de `GEMINI_API_KEY`/`GROQ_API_KEY` eram bug de setup: `create_zunto_script_writer` lê settings em dois módulos (`scripting.zunto` e `scripting.gemini`) e os testes só mockavam um — corrigido com mocks nos dois, sem chave e sem rede |
| Arquivo lixo `-` (reincidência) | `14f3136` | Causa raiz: `test_edge_ws.py` escrevia `Path(cmd[-1])` sem checar; a chamada de silencedetect termina com `-` (stdout). Adicionado o mesmo guarda `if cmd[-1] != "-"` já usado em `test_studio_voice.py`; o arquivo não volta após a suíte |

### Conflitos resolvidos no merge

- **`models.py`:** `SourceVideo`/`Publication`/`PipelineRun` mantêm
  `niche` (B1) **e** `tenant_id` (M3).
- **`publishing/service.py`:** a publicação grava `niche` (do
  vídeo-fonte) **e** `tenant_id` (do asset).
- **`tasks.py`:** mantidos o `try` externo da Fase 1 (B3: libera a
  trava em qualquer falha) e o despachante por nicho
  (`dispatch_daily_pipelines`, B5); encaixados a resolução de
  canal/nicho da fase 2–3 (M1/M4), `tenant_id` na run,
  `_stamp_run_tenant` e `dispatch_due_channels` (o Beat tem os
  dois despachantes).
- **`studio/service.py` (1B):** `StudioService` aceita `niche`
  (B2) **e** `notifier`/`broll_service` (V1/V6).
- **`tasks.py` (1B):** `StudioService` (mock e real) recebe
  `niche=niche_obj` junto com `notifier`/`broll_service`.

### Alembic — cabeça única e upgrades verificados

- `alembic heads`: **uma única cabeça, `009`**.
- `upgrade head` num banco SQLite vazio → 009.
- `upgrade head` num banco em 003 com uma linha semeada por tabela
  (`source_videos`, `scripts`, `assets`, `runs`, `publications`)
  → 009; `tenant_id` preenchido com `tenant-default`, colunas
  `niche` presentes, 9 nichos semeados.
- Nota: `alembic -x sqlalchemy.url=...` **não** sobrescreve a URL
  (`env.py` lê a opção principal); usar `Config` +
  `set_main_option` em Python, como fazem os testes.

### Suíte completa após o merge

**572 passed, 2 skipped, 0 failed** (19:02 min, 12/12/2026).
Rodar com `TMPDIR=/home/hatch/workspace/.tmp` e
`--basetemp=/home/hatch/workspace/.tmp/pytest` com caminhos
absolutos: `/tmp` é tmpfs de 512 MB e encheu na primeira
execução (falsos falhos); `~` em `--basetemp` não é expandido.

### Teste de ponta a ponta (nicho animais, Telegram)

Script `scripts/e2e_nicho_animais_telegram.py` (roteiro real via
Gemini, Edge-TTS, b-roll do Wikimedia Commons — não há chaves
Pexels/Pixabay no `.env` — montagem FFmpeg, supervisão em modo
supervisionado, prévia no Telegram do Moacir via
`moa_hermes_agent_bot`, **0 publicações**).

Resultado final (5ª execução, após corrigir GIF no b-roll,
duração da narração e avatar): **E2E OK** — vídeo 35,4 s,
1080x1920 h264, layout `reaction` (animado), 13 cenas com
durações 2,12–3,73 s (cortes de 2–4 s), 9 cenas resolvidas
(8 fotos + 1 vídeo) e 4 reutilizando clipes, fato "gatos não
sentem gosto doce" (Li et al., PLoS Genetics 2005),
`approval_status: awaiting_approval`, 0 publicações, prévia no
Telegram **message_id 3638**. Quadros conferidos (1 s, 15 s,
30 s): mascote real, legenda na caixa preta inferior esquerda
com palavra-chave em laranja `#FB923C` (animais), avatar no
canto inferior direito. Uma cena (15 s) usa foto de carta
manuscrita do Commons — pouco relacionada ao tema; é qualidade
da busca do Commons, não bug do sistema.

Prévias anteriores no Telegram (ignorar): 3633 (fallback
estático), 3635 (animado, avatar placeholder), 3636 (fallback
estático, GIF quebrou a montagem), 3637 (fallback estático,
narração fora de 30–45 s). **Só a 3638 é a prévia válida.**

Ressalvas do E2E:

- **Groq:** verificação do fato falhou em todas as execuções —
  `llama-3.3-70b-versatile` HTTP 404 `model_not_found`. O modelo
  foi aposentado pela Groq em 16/08/2026 para tiers gratuitos; o
  substituto recomendado pela Groq é `openai/gpt-oss-120b`. O
  pipeline trata como `unverified` (fail-safe, por desenho). A
  troca do modelo padrão **não foi feita** — decisão do Moacir.
- **Gemini:** 503 transitório (alta demanda) numa execução; o
  `FallbackScriptWriter` regenerou e concluiu.
- **Avatar:** `assets/creator_avatar.png` no repo é um
  placeholder (quadrado branco sobre preto); o mascote real é
  `assets/zunto_mascot.png`. O E2E espelha a produção e usa
  `AVATAR_IMAGE_PATH=assets/zunto_mascot.png` (como o `.env` de
  produção). Nenhum código foi mudado por isso.
- Nenhum token ou segredo aparece nos logs do E2E nem nas
  respostas da API (verificado por busca de padrão de token no
  log da execução final).

## ⚠️ Conflito conhecido antes do merge — RESOLVIDO no merge

- **Migration 004 duplicada:** a Fase 1 criou
  `004_add_niche_to_source_videos_runs_publications.py` e as
  Fases 2–3 criaram `004_tenants_users_tenant_id.py`. Renumerar
  e reconciliar na ordem Fase 1 → Fase 1B → Fases 2–3.
  → **Resolvido:** renumeração 005–008 (commit `20ea194`),
  cabeça única 009, upgrades verificados (ver "Merge aplicado").
- **Beat em conflito:** B5 (despachante por nicho, 01:00) × M1
  (despachante por canal, a cada 15 min).
  → **Resolvido:** o Beat mantém os dois despachantes
  (`dispatch_daily_pipelines` por nicho e
  `dispatch_due_channels` por canal); testes atualizados.

## Fases 4–6 — FEITAS em 12/12/2026 ✅

Aplicadas em `feature/nichos-saas` (commits `aae9984`…`1693b86`),
com teste por item, sem force-push, sem gasto e sem publicação.
Alembic cabeça única `012`. O trabalho foi feito por um subagente
(Xico) com autorização explícita do Moacir para trabalhar sozinho
até o final, sem aprovação por item.

### E1–E6 — Escala (P1/P2, fase 4)

| ID | O que foi feito | Commit |
|---|---|---|
| E1 | Filas separadas `discovery`, `render`, `publish`, `default` com `task_routes`; workers separados no compose (render `--concurrency=1`, publish dedicado). Whisper do Groq avaliado e **não implementado** — Whisper local em CPU continua; avaliar de novo quando houver latência real | `4cb7c54` |
| E2 | `visibility_timeout` 4 h no Redis; `soft_time_limit`/`time_limit` por tarefa (pipeline até 90 min) | `4cb7c54` |
| E3 | Abstração de storage (`storage.py`: `StorageBackend`, local + S3/R2 via boto3, import preguiçoso); banco guarda a chave do objeto; `materialize()` p/ FFmpeg/publicadores; `GET /api/media/sign` com URL pré-assinada no S3; validação fail-closed na subida | `d1b6175` |
| E4 | Aprovação por canal: `channels.approval_mode` (`manual`/`auto`), `auto_min_score`, `telegram_chat_id` (migration 010); auto só aprova com vídeo animado validado + score ≥ mínimo; reprovação cai no manual | `bda49df` |
| E5 | Filtro SQL por `status` + `scheduled_for >= now` (no SQLite, o filtro de data fica no Python — datetimes ingênuos); índice `(platform, status, scheduled_for)` (migration 011); cache de 30 s no `/stats` por (tenant, engine) | `1bae696` |
| E6 | **Decisão: gravar (opção A)** — `niche`, `channel_id`, `hook`, `voice`, `avatar` nas publicações (migration 012); `GET /api/publications` filtra por `niche` e `channel_id` no SQL; leitura prefere o contexto gravado e só usa Asset → Script p/ linhas antigas | `8f7df03` |

### X1–X6 — Externos (fase 5)

| ID | O que foi feito / decisão | Commit |
|---|---|---|
| X1 | **Decisão do Moacir (ADR 0001):** conteúdo original — o vídeo garimpado é só sinal de tema/estrutura; nada de terceiro vira imagem/som do vídeo final. `CONTENT_SOURCE_MODE` só aceita `original_only`; b-roll rejeita provedores de vídeo de terceiro. **Honestidade:** o scraper do TikTok continua em código; a remoção total não foi feita | `ff1a884` |
| X2 | **Decisão do Moacir (ADR 0002):** nenhum TTS pago contratado; Edge-TTS continua o único ativo (custo zero); `TTS_PROVIDER` só aceita `edge`/`xtts` — pedir outro recusa a subida | `ff1a884` |
| X3 | Não concluído (depende da conta Google do Moacir). Feito o que dá p/ fazer em código: erro `invalid_grant` marca a conexão `expired` + alerta no Telegram; cota registrada: 10.000 unidades/dia, 1.600 por upload | `ff1a884` |
| X4 | Não concluído (depende de domínio verificado, ToS/Privacidade e revisão do TikTok). Feito o que dá p/ fazer em código: disparo virou task do Celery `viralpanel.tasks.publish_tiktok_slot` (fila `publish`, `eta`); script ganhou `--enqueue-at` | `ff1a884` |
| X5 | Não concluído (depende do Moacir gerar o token no Meta). Feito o que dá p/ fazer em código: erro 190 marca a conexão `expired` + alerta no Telegram (Meta, Google e TikTok 401) | `ff1a884` |
| X6 | **Decisão do Moacir (ADR 0003):** orçamento de IA de vídeo continua **zero** — nenhuma chamada paga. O Omni (Gemini) nunca foi validado ao vivo; revalidar antes do primeiro uso pago. Wikimedia Commons entrou como 3º provedor de b-roll (sem chave, licença livre) | `ff1a884`, `9511504` |

**Groq (fase 5, ADR 0004):** `llama-3.3-70b-versatile` aposentado em
16/08/2026 (HTTP 404 `model_not_found`); o padrão virou
`openai/gpt-oss-120b`, substituto recomendado pela Groq, verificado
ao vivo em 12/12/2026 (HTTP 200). Commit `aae9984`.

**B-roll (12/12/2026):** o E2E do nicho animais falhou no início
porque o roteirista devolveu `visual_query_en` com 6 palavras e o
validador derrubava o b-roll inteiro (vídeo caía no `full_avatar`
estático). Correção: o validador agora trunca p/ 4 palavras em vez
de rejeitar (commit `1693b86` — inclui a prévia 9:16 da página de
Nichos; o build do front passa).

## Vídeos de teste por nicho — 12/12/2026 ✅ (9/9 no Telegram)

Um vídeo animado por nicho, via `scripts/e2e_nicho_video_telegram.py`
(roteiro Gemini/Groq → Edge-TTS → b-roll Wikimedia → FFmpeg →
prévia supervisionada no Telegram, `awaiting_approval`, **0
publicações**). Todos em 1080x1920, layout reaction (animado, cortes
2–4s), padrão v8 de legenda/avatar — **o v8 foi substituído pelo
padrão 12/12 na noite de 12/12 (ver seção "Correção do vídeo de
teste" abaixo); o vídeo de memes (3666) foi rejeitado pelo Moacir
e será refeito.** Mensagens no Telegram do Moacir
(bot moa_hermes_agent_bot):

| Nicho | Fato | Duração | Cenas | Telegram msg |
|---|---|---|---|---|
| animais | Gatos não sentem gosto doce (Li et al., 2005) | 32,9s | 11 | 3658 (a 1ª prévia, 3657, tinha b-roll fora do tema — refeita) |
| curiosidades | O mel nunca estraga (Smithsonian) | 37,9s | 16 | 3664 |
| natureza | A Lua se afasta 3,8 cm/ano (NASA) | 33,6s | 11 | 3659 |
| financas | Primeira bolsa de valores, Amsterdã 1602 | 37,2s | 14 | 3660 |
| motivacao | Hábito leva 66 dias, não 21 (Lally et al., 2009) | 35,0s | 12 | 3661 |
| tecnologia | Primeiro e-mail, 1971, Ray Tomlinson | 30,7s | 11 | 3662 |
| inteligencia-artificial | IA nasceu em Dartmouth, 1956 | 33,4s | 12 | 3665 |
| programacao | Primeiro bug foi uma mariposa, 1947 | 30,2s | 9 | 3663 |
| memes | Primeiro vídeo do YouTube, "Me at the zoo", 2005 | 31,5s | 11 | 3666 |

**Falhas encontradas e corrigidas durante a bateria (commits
`6ab6fee`, `2deab61`, `b669d27`):**
- *Relevância do b-roll:* a busca full-text do Commons devolvia
  retrato de marajá, aquário de 1893 e sobremesa p/ um fato sobre
  gatos. O provedor agora ordena pelo título do arquivo (palavras
  da busca no título primeiro).
- *Busca sem resultado:* a busca do Commons é AND — "vintage retro
  computer 1950s" devolvia zero páginas (IA 2/9, programação 5/11
  cenas resolvidas). O provedor agora relaxa a query tirando a
  última palavra até achar algo.
- *Roteiro curto:* o roteirista devolvia ~400 chars (≈20s) e o
  validador exige 30–45s (mel: 4 tentativas, 18,6–22,9s). O E2E
  agora guarda a melhor tentativa e pede 2 expansões ao roteirista;
  as transcrições do mel e de Dartmouth ganharam detalhe verificado
  da própria fonte citada.
- *Telegram BUTTON_DATA_INVALID:* o botão de aprovação
  `approve_platform:instagram:e2e-saas-inteligencia-artificial-20261212`
  tinha 68 bytes (limite: 64) e o envio falhava — o vídeo da IA
  estava pronto, só a prévia não chegou. Callback_data agora é
  compacto (`ap:ig:<run_id>`); o parser aceita os dois formatos e o
  builder recusa run_id que estouraria 64 bytes.
- *Cota do Gemini esgotada:* em 12/12 a API Gemini devolveu 429
  (cota 20, `retryDelay` ~20h) na verificação de fatos; o verificador
  já degradava p/ "uncertain" e a geração caiu p/ o Groq
  (`openai/gpt-oss-120b`), que funcionou. O verificador do Gemini
  também refutou uma frase do roteiro de memes ("mostra apenas
  elefantes") — refutação correta da frase, não do fato; o
  roteiro foi refeito na nova tentativa.

**Limitação honesta:** sem chave Pexels/Pixabay, o b-roll vem só do
Wikimedia Commons — algumas cenas ficam fora do tema (ex.: abelha e
estação de metrô no vídeo de memes; página de diário manuscrito no
de animais). Layout, voz, fato e animação estão certos; a relevância
das imagens melhora com chave de banco comercial. O Moacir valida
os vídeos em 13/12/2026.

## Correção do vídeo de teste — 12/12/2026 (noite) ✅ concluída (aguardando validação do Moacir)

O Moacir rejeitou o vídeo de teste do memes (msg 3666) na noite de
12/12: sequência de imagens estáticas sem animação, visuais sem
relação com a narração (computador de museu, abelha, estação de
metrô de Berlim, lago por satélite, balança de cozinha — só os
elefantes tinham relação) e legenda no padrão v8 antigo (caixa
preta, texto branco, palavra-chave rosa, avatar 262px). Ele pediu
para pausar os vídeos Zunto e focar no painel do SaaS.

Branch de trabalho: `fix/saas-test-video-motion-coherence`
(a partir de `feature/nichos-saas`, **sem merge** na branch padrão
até ele pedir). Commits: `2380ca7` (movimento + coerência),
`2e3e3bb` (legenda/avatar no padrão 12/12), `e9ff860` (testes no
novo padrão + regressão do vídeo de teste), `f613998` (zoom real
por zoompan + padrão 12/12 sem furos), `505c700` (score de
relevância só com palavras de assunto + mínimo 2), `88feb84`
(prompt do roteirista: só query concreta e pesquisável).

**Diagnóstico (confirmado nos quadros do vídeo e nos artefatos da
run):**
- *Estático:* a montagem forçava `slow_zoom_in` em todas as cenas
  e o zoom era 0,15%/frame (~10% em 3 s), imperceptível; clipes de
  vídeo não ganhavam movimento nenhum; o `clip_has_motion` só
  existia nos testes, nunca no validador de produção.
- *Incoerente:* o `pick_best_clip` escolhia por folga de duração e
  altura, descartando o ranking de relevância do provedor; a busca
  relaxava até 1 palavra genérica; não havia limiar mínimo de
  relevância.
- *Legenda/avatar v8:* o padrão 12/12 (gato v7, feito à mão) nunca
  tinha sido portado para o código do sistema.

**O que mudou:**
- *Movimento:* o movimento planejado da cena chega ao segmento;
  zoom 0,4%/frame (cap 1,35x, ~25–30% por cena de 3 s), pan com
  janela animada; clipes de vídeo ganham o mesmo filtro
  (`video_motion_filter`). Duração do segmento controlada por
  `-frames:v` (o `-t` cortava o último frame e o vídeo saía
  39,83 s em vez de 40 s). **Achado dos testes de regressão:** o
  filtro de zoom por `crop` com w/h animado por `n` era no-op
  silencioso no ffmpeg 8.1 — o crop só reavalia x/y por frame,
  w/h são fixos na inicialização — então o zoom não animava nada
  (diferença medida 0,01 num clipe estático, mesmo com zoom
  "dramático"). O zoom foi refeito com `zoompan` (d=1, `z` por
  `on`); o pan por crop com x animado funcionava (dif. 69) e
  também migrou para o zoompan para unificar. Verificado ao vivo:
  clipe estático texturizado ganha movimento nos 4 movimentos
  (zoom in/out, pan esq/dir).
- *Coerência:* pick ordena por relevância do título x query
  primeiro (só para provedores cujo id é o título — Wikimedia);
  busca nunca relaxa abaixo de 2 palavras; cena sem candidato
  coerente quebra para o próximo provedor; validador reprova cena
  incoerente (score 0) e cena parada (dif. média < 1,0) — falhar
  fechado, com fallback `full_avatar` + alerta no Telegram.
- *Padrão 12/12 no código:* legenda 58px amarela com borda preta 8
  e sem caixa, base y=1660; avatar 165px em (775, 1620); a cor muda
  por nicho, o layout é o mesmo para todos. Dois bugs reais
  achados pelos testes: o fallback sem config do `build_ass_header`
  ainda usava Outline 16, e o default de largura útil do
  `fit_chunk_to_two_lines` ainda era 600px (v8) em vez de 680px —
  o cartão 4 do gato v7 caía para 50px sem necessidade.
- *Detalhe de encode:* o avatar padrão (165px, ímpar) não codifica
  em libx264 + yuv420p (erro 187) — o `MockAvatarAnimator` gera o
  vídeo em 166x166 e o renderer escala de volta para 165 no
  overlay; o avatar real (`png`/`rgba`) aceita 165 ímpar.

**Rodada 2 — coerência do gancho (mesma noite, commits `505c700`,
`88feb84`):** a 2ª tentativa do vídeo (34,1 s, 12 cenas) confirmou
movimento (dif. 25–63 por cena) e o padrão 12/12, mas o gancho
ainda trazia rosto aleatório e torta Watergate para a query "old
youtube video" — o score contava qualquer palavra da query, e
"youtube"/"video"/"old" casam com qualquer título. Correções:
`title_match_score` só conta palavras COM ASSUNTO
(`GENERIC_TITLE_WORDS` — video, youtube, photo, image, old, new,
preposições...); `min_title_match_score`: 2 acertos para query
com 3+ palavras de assunto, 1 para query curta; o gate vale no
pick, no fallback de foto e no validador. E o prompt do roteirista
(`zunto_scriptwriter.md`, herdado por todos os nichos) passou a
exigir `visual_query_en` CONCRETA e pesquisável e a proibir
conceito abstrato — o problema nascia no roteirista: a 4ª
tentativa trouxe formulário hebraico, rosto aleatório e o Modi
descendo do trem para "old computer screen" / "historic youtube
screenshot". **Caso fail-closed visto ao vivo:** a 3ª tentativa
(plano fraco do roteirista reserva, Gemini com cota esgotada)
resolveu só 5 clipes distintos para 14 cenas e o validador
reprovou ("Poucos clipes distintos: 5, mínimo 6") — o studio caiu
no `full_avatar` de emergência, como desenhado.

**Resultado final — prévia enviada (msg 3717):** 5ª tentativa,
31,3 s, 11 cenas, **11/11 resolvidas, zero reuso**, movimento
18,8–63,8 por cena, legenda rosa do nicho memes com borda preta
sem caixa (58px, base y=1660), avatar 165px, fato verificado,
gancho com elefantes no zoológico ("elephants zoo") e CTA final
("Qual foi o primeiro vídeo que você viu no YouTube?").
Enviada ao Telegram do Moacir em 12/12/2026 ~22:15 pela
`SupervisionService` (modo supervisionado): **mensagem 3717**,
`approval_status: awaiting_approval`, **0 publicações** — nada
publicou em nenhuma rede. Ressalvas honestas da QA (conferir
antes de aprovar): cena 4 mostra um besouro do San Diego Zoo (não
o elefante da narração); cena 6 é o desenho Heffer Wolfe
(personagem de TV, fraco mas no gênero do nicho memes); o roteiro
diz "mais de cinquenta horas enviadas por minuto" (o número real
é 500+/min — "mais de cinquenta" é verdade, mas subestima).
Falso positivo conhecido: a borboleta "Question Mark" casa com
"question mark neon" por título — só entendimento de imagem
resolveria.

**Pendente:** push da branch (sem force-push, sem merge até ele
pedir); validação do Moacir da prévia (msg 3717). Suíte final
após todos os commits: **643 passed, 2 skipped, 0 failed**
(21:43 min, 12/12/2026; baseline 616 passed — +27 testes novos).

## Rodada 3 — custo zero: prompts pro Flow + b-roll grátis — 13/12/2026 ✅ MERGIDA em `feature/nichos-saas` (15/12/2026, merge `a47ce80`)

> **Atualização 15/12/2026 (Xico):** rodada 3 mergida na branch
> principal `feature/nichos-saas` (default do repo no GitHub; não
> existe `master`/`main` neste repo — regra do Moacir de manter a
> principal sempre atualizada vale para ela). Merge limpo, sem
> conflitos (a branch de custo zero estava 14 commits à frente e
> 0 atrás). Auditoria de segurança antes do merge: nenhum segredo,
> cookie ou token versionado (`.env` e `cookies/*.txt|json` nunca
> entraram no histórico; `.env.example` só com valores vazios e a
> senha padrão de desenvolvimento do Postgres local). Suíte
> completa pós-merge: **673 passed, 2 skipped, 0 failed**
> (rodada em 4 shards paralelos por limite de CPU/tmpfs da VM).
> Próximos passos na ordem combinada com o Coragem: rodar na
> máquina do Moacir; portar gate OCR/mineração multirrede/
> Biblioteca do original; Zero Terminal.

**Decisão do Moacir (12/12/2026 ~23:59):** "quero gastar nada com
isso". O vídeo da msg 3717 foi rejeitado por ele: as cenas do meio
não fazem jus ao roteiro e o número do roteiro estava errado
("cinquenta horas" em vez de 500+). Nada de API paga do Veo.
Duas frentes, as duas grátis:

- **(A) Prompts de vídeo pro Flow:** o roteirista devolve
  `video_prompt_en` por cena (UGC 2D selfie, fotorealista,
  vertical 9:16, sem texto na tela) + `character_reference`
  consistente no vídeo inteiro (`scripting/flow_prompts.py`,
  `scripting/gemini.py`, `broll/planner.py`). O Moacir gera os
  clipes no Flow com os créditos do Google AI Pro; o pipeline
  aceita a pasta de clipes (`scene-00.mp4`, ...,
  `generated_clips_dir`) e monta o vídeo com a mesma montagem.
  Validador fail-closed por clipe (`broll/generated.py`):
  retrato, ≥ 1 s, movimento, sem texto embutido persistente —
  clipe ruim cai para o b-roll ou para o avatar.
- **(B) B-roll de vídeo grátis no Pexels e no Pixabay:** provedores
  já existiam e estão ligados na cascata (Pexels → Pixabay →
  Wikimedia). Chaves grátis, sem cartão — só o Moacir pode criar
  (ver `07-tokens-apis-bloqueios.md`). **Sem chaves, o código
  funciona igual** (só o Wikimedia fica disponível) e isso é
  registrado no QA da prévia.
- **Guarda de fato no E2E:** a narração do teste "Me at the zoo"
  precisa conter "500" (ou "quinhentas") e não pode conter
  "cinquenta horas" — tentativa que viola é descartada e refeita,
  nunca remendada à mão.
- **QA antes do envio:** o E2E ganhou `--no-telegram` (gera o
  vídeo + `preview.json` sem enviar) e `scripts/send_e2e_preview.py`
  envia a prévia (texto + vídeo + prompts do Flow) só depois da
  conferência dos quadros.
- **Testes novos:** `tests/test_video_prompts.py` e
  `tests/test_generated_clips.py` (21 testes).
- **Prévia enviada (13/12/2026 ~00:40, Telegram msgs 3718–3720):**
  vídeo "Me at the zoo" regenerado (35,33 s, 1080x1920, 10 cenas,
  `awaiting_approval`, 0 publicações). A 1ª tentativa falhou
  fechado (Gemini 429 com cota esgotada + Groq sem metadata); a
  2ª passou pelo Groq — a tentativa 3 do roteiro foi REJEITADA
  pela guarda de fato (faltava "500") e refeita. Narração com
  "quinhentas horas por minuto" (500+), verificado (YouTube
  Official Blog). Movimento real em todas as cenas (9,9–78,1);
  legenda/avatar no padrão 12/12. B-roll SÓ Wikimedia (sem chaves
  Pexels/Pixabay): gancho com logo aleatório (Mario Mazza), cena 3
  com escultura de elefante, cena 8 com altar de museu, cenas 4 e 7
  sem resolução (clipe reutilizado) — registrado na mensagem da
  prévia. Os 10 prompts do Flow foram junto (msgs 3719) para ele
  gerar os clipes no Flow. Ressalva: o LLM não devolveu
  `character_reference` no nível do roteiro (None no preview.json)
  — a referência está embutida no início de cada `video_prompt_en`
  e o `compose_video_prompt` não duplica; e o `character_reference`
  gerado ("A energetic young male mascot...") tem erro de artigo
  ("A" em vez de "An") — corrigir no prompt ou na revisão do
  roteiro antes de gerar em massa.
- **Correção dos 2 defeitos dos prompts (13/12/2026, mesma branch):**
  (1) corretor geral de artigo `a`/`an` em inglês
  (`fix_english_articles` em `scripting/flow_prompts.py`, aplicado na
  validação do schema e na exportação — "A energetic" vira
  "An energetic", e o inverso também); (2) a referência do personagem
  NÃO vai mais embutida no prompt de cada cena — vai separada, em campo
  próprio, para colar no Flow como segunda peça (o prompt do roteirista
  proíbe repetir a referência dentro do `video_prompt_en`; a exportação
  tira a referência do início quando o roteirista a repete lá, e a
  recupera do prefixo comum dos prompts quando ele não a devolve
  separada). Prompts corrigidos do mesmo teste "Me at the zoo" em
  `documentacao/flow-prompts-me-at-the-zoo.md` (referência "An energetic
  young male mascot..." separada, 10 prompts limpos, verificado). A
  regeneração ao vivo do roteiro pelo LLM não foi possível nesta sessão
  (egress da sessão bloqueia POST p/ Gemini/Groq — `policy_denied`,
  `proactivity_read_only_preparation`); os prompts corrigidos foram
  regenerados do `preview.json` da prévia 3718–3720 com o código
  corrigido, mesmo roteiro/cenas — para um roteiro novo, rodar o E2E
  numa sessão sem o bloqueio. Suíte após a correção: **673 passed,
  2 skipped, 0 failed** (40:02 min, 13/12/2026; baseline 643 da
  rodada 2 — +6 testes novos desta correção).
- **Pendente:** chaves Pexels/Pixabay (só o Moacir cria);
  validação do Moacir da prévia (msgs 3718–3720) e decisão de
  merge. Ver ADR 0006 e `04-esteira.md` (rodada 3).

### D1–D8 — Documentação (fase 6)

As divergências foram corrigidas **nesta pasta**, nesta
atualização, sem mudar código. O que ainda depende de código
está marcado.

| ID | Arquivo | A documentação dizia | O código mostra | Estado agora |
|---|---|---|---|---|
| D1 | 05-frontend | `GET /nichos` | A rota é `GET /api/niches` (prefixo `/api` em `api/app.py`) | ✅ Corrigido na documentação (02, 03, 05, 09) |
| D2 | 04-esteira | O Facebook agenda nativamente no pipeline | Existe `FacebookPublisher` no `PublishingService`, mas o post da abelha de 11/12 foi agendado via CLI, não por run do pipeline | ✅ Documentação alinhada (04 e 06); confirmar no merge da Fase 1 |
| D3 | 02-arquitetura | Tabela `candidates` | A tabela é `source_videos` | ✅ Corrigido |
| D4 | 02-arquitetura | `publications` guarda tema, gancho, voz e avatar | Só tem 7 colunas; o contexto é montado na leitura | ✅ Corrigido (02 e 06); **decisão E6 tomada na Fase 4 (12/12/2026): gravar — migration 012** |
| D5 | 03-nichos, 04-esteira | Avatar e legenda por nicho "implementados" | Na base só existiam classes e validação | ✅ Ligados à esteira na Fase 1 (B2) e MERGIDOS em 12/12/2026 — registrado em 03 e 04 |
| D6 | 04-esteira | Celery Beat por horário de cada nicho | Uma única entrada, sem nicho, na base | ✅ Corrigido; despachante por nicho existe na base e foi MERGIDO (B5) — registrado em 04 |
| D7 | 01-visao-geral, 09-cronograma | "A base (nicho = perfil de canal) já está pronta" | Não havia entidade canal nem credenciais por canal | ✅ Corrigido; canal/conexões MERGIDOS em 12/12/2026 (M1/M2) — registrado em 01 e 09 |
| D8 | 09-cronograma | Itens marcados como testados | Não confirmados: testes não foram rodados nesta revisão | ✅ Corrigido: números de testes marcados como reportados, não re-rodados aqui (09) |

**Melhorias estruturais do plano (ainda não feitas):** separar a
documentação de produto do diário de operação (hoje mistura nomes
internos — Coragem, Xico, Muse, "abelha das 19h"); acrescentar o
modelo de dados (diagrama das tabelas) e o contrato da API (o
`/docs` do FastAPI já gera, basta linkar); registrar decisões de
arquitetura em ADRs curtos, começando por X1 e M1.

## Ordem de execução (do plano)

| Fase | Itens | Estado |
|---|---|---|
| 1. Correção | B1–B5 | ✅ Feita e MERGIDA em 12/12/2026 (`78488ac`) |
| 1B. Vídeo animado | V1–V7 | ✅ Feita e MERGIDA em 12/12/2026 (`5c91289`) |
| 2. Segurança | S1–S4 | ✅ Feita e MERGIDA em 12/12/2026 (`87427be`) |
| 3. Multi-tenant | M1–M4 | ✅ Feita e MERGIDA em 12/12/2026 (`87427be`) |
| 4. Escala | E1–E6 | ✅ Feita em 12/12/2026 (`4cb7c54`, `d1b6175`, `bda49df`, `1bae696`, `8f7df03`) |
| 5. Externos | X1–X6 | ✅ Feita em 12/12/2026 (`aae9984`, `ff1a884`, `9511504`, `1693b86`) — X3/X4/X5 parcialmente: o que depende das contas do Moacir (Google, TikTok, Meta) está pendente |
| 6. Documentação | D1–D8 | ✅ Atualizada com o estado real das Fases 4–6 em 12/12/2026 (esta revisão); D2 (Facebook) continua com confirmação pendente no merge |

**Como entregar (do plano):** uma branch por fase, a partir de
`feature/nichos-saas`, e um PR por item com o ID no título (por
exemplo, "B1: filtrar candidatos por nicho"). Cada PR traz teste
automatizado cobrindo o critério de aceite. Migrations numeradas
em sequência (004 em diante), sem alterar as já existentes — o
conflito de 004 acima é exatamente o que precisa ser resolvido
no merge.
