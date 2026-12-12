# 10 — Plano do Claude: estado item a item

> Fonte: `ViralPanel_SaaS_plano_de_correc_o_es_e_evoluc_a_o.md`
> (revisão de arquitetura de 12/12/2026, feita pelo Claude sobre
> esta pasta `documentacao/` e o código da branch
> `feature/nichos-saas`).
>
> Este arquivo registra **o que o plano pediu, o que foi feito, em
> que branch, e o que falta** — para o Moacir mostrar ao Claude
> sem precisar reexplicar. Atualizado em 12/12/2026, só com
> documentação: nenhuma fase nova foi feita aqui.
>
> Prioridades do plano: **P0** — corrigir antes de rodar mais de
> um nicho ou expor a API fora do localhost; **P1** — necessário
> para ser SaaS multiusuário; **P2** — escala e robustez.
> IDs: B = bug, V = vídeo, S = segurança, M = multi-tenant,
> E = escala, X = externo, D = documentação.

## Fase 1 — Correções P0 ✅ aplicada (branch `fase-1-correcoes`, sem merge)

| ID | O que o plano pediu | Estado |
|---|---|---|
| B1 | Coluna `niche` indexada em `source_videos`, `runs` e `publications` (migration 004); nicho gravado na coleta; `select_best_candidate()` filtrado por nicho | ✅ Feito (commits `e6b8a6f` e seguintes). Teste com 2 nichos |
| B2 | Passar `NicheAvatar` e `NicheLegenda` ao `StudioService` e usá-los em `studio/avatar.py` e `studio/subtitles.py`; fallback v8 | ✅ Feito. Render real do nicho animais conferido por pixel (anel laranja #FB923C); curiosidades idêntico ao v8 |
| B3 | Liberar a trava de duplicata em qualquer falha após `acquire_lock` (antes ficava presa 6 h) | ✅ Feito, com teste |
| B4 | Função única `today_local()` com `ZoneInfo(settings.timezone)` em `tasks.py`, `observability/retry.py` e `profiles/zunto_profile.py` | ✅ Feito, com teste (relógio simulado às 22h de Brasília) |
| B5 | Despachante do Beat: uma run por nicho ativo do `niches.yaml` (a entrada única sem nicho foi removida) | ✅ Feito (`dispatch_daily_pipelines`, 01:00). Teste: 3 nichos → 3 runs distintas |

Testes reportados pela fase: suíte 449 passed, 5 failed, 1 skipped;
os 5 falhos são pré-existentes na base (falta de
`GEMINI_API_KEY`/`GROQ_API_KEY`); 15 testes novos passando.

## Fase 1B — Vídeo animado ✅ aplicada (branch `fase-1b-video-animado`, sem merge)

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

## Fases 2–3 — Segurança e multi-tenant ✅ aplicadas (branch `fase-2-3-seguranca-multitenant`, sem merge)

| ID | O que o plano pediu | Estado |
|---|---|---|
| S1 | Auth por sessão/JWT no `APIRouter` inteiro (exceto `/health` e webhook); papéis owner/viewer; sem token → 401 | ✅ Feito (`/api/auth/login\|logout\|me`, bootstrap de admin por env) |
| S2 | Front ligado ao login real; token em cookie HttpOnly/Secure/SameSite; `_authenticated` protegido no `beforeLoad` | ✅ Feito (auth-store reescrito, cookie `thisisjustarandomstring` removido). ⚠️ Sem verificação end-to-end no navegador (Playwright/Chromium bloqueado na VM) — rodar antes do merge |
| S3 | CORS com lista explícita em env; `/media` por rota autenticada ou URL assinada | ✅ Feito (HMAC + expiração; sem assinatura → 403) |
| S4 | Falhar na subida com `ENV=production` + senha padrão; `celerybeat-schedule*` no `.gitignore` | ✅ Feito (`.gitignore` agora tem `celerybeat-schedule*`) |
| M1 | Tabela `channels` (`id`, `tenant_id`, `niche_id`, `name`, `timezone`, `schedule`, `active`); trigger por `channel_id`; grade lida do canal | ✅ Feito (migration 005) |
| M2 | Tabela `connections` com tokens criptografados (Fernet), renovação centralizada, alerta quando expirado, token nunca em log/API | ✅ Feito (migration 006) |
| M3 | Tabelas `tenants`/`users`, `tenant_id` em `channels`, `runs`, `source_videos`, `scripts`, `assets` e `publications`; filtro por tenant em toda consulta | ✅ Feito (migration 004 — ver conflito abaixo); teste de isolamento A × B |
| M4 | Tabela `niches` semeada do YAML; tela edita a tabela, com a mesma validação de `niches.py` | ✅ Feito (migration 007, CRUD na API e na tela; nicho criado na tela dispara sem editar arquivo nem reiniciar) |

Testes reportados: back-end 503 passed, 2 skipped, 7 failed (5
pré-existentes, 2 regressões corrigidas); front `npm run build`
passa; auth-store 6/6.

## ⚠️ Conflito conhecido antes do merge

- **Migration 004 duplicada:** a Fase 1 criou
  `004_add_niche_to_source_videos_runs_publications.py` e as
  Fases 2–3 criaram `004_tenants_users_tenant_id.py`. Renumerar
  e reconciliar na ordem Fase 1 → Fase 1B → Fases 2–3.
- **Beat em conflito:** B5 (despachante por nicho, 01:00) × M1
  (despachante por canal, a cada 15 min).

## Fases 4–6 — NÃO feitas ⏳ aguardando confirmação do Moacir

Nada aplicado. O agente da fase 4–6 parou antes de editar, por
bloqueio de segurança do runtime no clone
`~/workspace/tmp-saas-fase4-6`.

### E1–E6 — Escala (P1/P2, fase 4)

| ID | O que falta |
|---|---|
| E1 | Três filas no Celery (`discovery`, `render`, `publish`), workers separados, prioridade na fila `publish`; avaliar Whisper do Groq no lugar do Whisper local em CPU |
| E2 | `visibility_timeout` do Redis maior que a pior run, mais `soft_time_limit`/`time_limit` por tarefa (hoje, run >1 h pode ser reentregue e rodar duas vezes) |
| E3 | Armazenamento de objetos (S3/R2) no lugar de disco local; banco guarda a chave do objeto; front baixa por URL assinada |
| E4 | Aprovação por canal e modo automático com regras objetivas; a "regra de ouro" (nada publica sem aprovação) vira configuração do canal |
| E5 | Filtrar `publications` por `status` e `scheduled_for` no SQL, índice composto `(platform, status, scheduled_for)`; cache curto no `/stats` |
| E6 | Decidir: gravar `niche`, `channel_id`, `hook`, `voice` e `avatar` na publicação, ou manter o enriquecimento na leitura (a documentação já foi corrigida para o segundo caso — ver D4) |

### X1–X6 — Externos (fase 5)

| ID | O que falta / decisão |
|---|---|
| X1 | **Decisão do dono do produto, antes da fase 3 em produção:** fonte de conteúdo — garimpagem raspa o TikTok com cookies de conta pessoal e recria vídeos de terceiros (termos do TikTok, direitos autorais). Direção proposta: usar o vídeo garimpado só como sinal de tema/estrutura e produzir conteúdo original. Registrar em ADR |
| X2 | Contratar TTS com SLA (ElevenLabs, Azure ou Google); Edge-TTS só como último fallback (o 403 intermitente é comportamento esperado de API sem contrato) |
| X3 | Publicar/verificar o app Google e passar na auditoria da YouTube Data API; confirmar cota diária e custo por upload |
| X4 | Concluir a auditoria do app TikTok (domínio verificado, termos e privacidade); disparo cronometrado como job do Celery com `eta`, não script solto |
| X5 | Token de usuário de longa duração do Facebook e derivar o token de Página (que não expira); erro 190 vira `connection.status = expired` com alerta no Telegram; Instagram via API com conta Business/Creator |
| X6 | Resolvido pela seção V (banco gratuito primeiro, IA paga só como complemento, com teto). O orçamento por vídeo é decisão do dono do produto |

### D1–D8 — Documentação (fase 6)

As divergências foram corrigidas **nesta pasta**, nesta
atualização, sem mudar código. O que ainda depende de código
está marcado.

| ID | Arquivo | A documentação dizia | O código mostra | Estado agora |
|---|---|---|---|---|
| D1 | 05-frontend | `GET /nichos` | A rota é `GET /api/niches` (prefixo `/api` em `api/app.py`) | ✅ Corrigido na documentação (02, 03, 05, 09) |
| D2 | 04-esteira | O Facebook agenda nativamente no pipeline | Existe `FacebookPublisher` no `PublishingService`, mas o post da abelha de 11/12 foi agendado via CLI, não por run do pipeline | ✅ Documentação alinhada (04 e 06); confirmar no merge da Fase 1 |
| D3 | 02-arquitetura | Tabela `candidates` | A tabela é `source_videos` | ✅ Corrigido |
| D4 | 02-arquitetura | `publications` guarda tema, gancho, voz e avatar | Só tem 7 colunas; o contexto é montado na leitura | ✅ Corrigido (02 e 06); decisão E6 pendente |
| D5 | 03-nichos, 04-esteira | Avatar e legenda por nicho "implementados" | Na base só existiam classes e validação | ✅ Ligados à esteira na Fase 1 (B2), branch sem merge — registrado em 03 e 04 |
| D6 | 04-esteira | Celery Beat por horário de cada nicho | Uma única entrada, sem nicho, na base | ✅ Corrigido; despachante por nicho existe na branch da Fase 1 (B5) — registrado em 04 |
| D7 | 01-visao-geral, 09-cronograma | "A base (nicho = perfil de canal) já está pronta" | Não havia entidade canal nem credenciais por canal | ✅ Corrigido; canal/conexões existem na branch das Fases 2–3 (M1/M2), sem merge — registrado em 01 e 09 |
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
| 1. Correção | B1–B5 | ✅ Feita, branch separada, sem merge |
| 1B. Vídeo animado | V1–V7 | ✅ Feita, branch separada, sem merge |
| 2. Segurança | S1–S4 | ✅ Feita, branch separada, sem merge |
| 3. Multi-tenant | M1–M4 | ✅ Feita, branch separada, sem merge |
| 4. Escala | E1–E6 | ⏳ Não feita |
| 5. Externos | X1–X6 | ⏳ Não feita (X1 e orçamento do V4 são decisões do Moacir) |
| 6. Documentação | D1–D8 | 🔄 Corrigida na documentação; falta a parte que depende de código (E6, D2) |

**Como entregar (do plano):** uma branch por fase, a partir de
`feature/nichos-saas`, e um PR por item com o ID no título (por
exemplo, "B1: filtrar candidatos por nicho"). Cada PR traz teste
automatizado cobrindo o critério de aceite. Migrations numeradas
em sequência (004 em diante), sem alterar as já existentes — o
conflito de 004 acima é exatamente o que precisa ser resolvido
no merge.
