# 09 — Cronograma: o que já foi feito e o que falta

> Atualizado em 12/12/2026 — **merge das 3 branches aplicado**
> (Fase 1 → 1B → 2–3, cabeça Alembic única 009, suíte 572
> passed; ver `10-plano-claude-estado.md`). Estado por item:
> ✅ pronto, 🔄 em andamento, ⏳ falta.
>
> ⚠️ **Correção (D8):** versões anteriores marcavam itens como
> "testados" sem confirmação. Os números de testes abaixo são os
> **reportados pelos agentes de cada fase**, não foram rodados de
> novo nesta atualização (só documentação). A suíte completa
> (`pytest`) ainda precisa ser rodada e anexada ao PR no merge.

## ✅ Pronto (na branch principal `feature/nichos-saas`)

- **Repo novo:** https://github.com/moaaskt/viralpanel-saas
  (o ViralPanel original fica intacto).
- **Cópia do sistema** para o SaaS, com o fix do chunk do TikTok
  (commit `e689ccc`).
- **Nichos no back-end:** `config/niches.yaml` (9 nichos),
  `src/viralpanel/niches.py`, garimpagem e roteiro por nicho,
  legenda com a cor do nicho, CLI `niches` e
  `run-pipeline --niche <id>`.
- **API de nichos:** `GET /api/niches`, `GET /api/niches/{niche_id}`,
  disparo da esteira com `{"niche": "<id>"}` (prefixo `/api` — D1).
- **Front-end SaaS de nichos:** página `niches/` (cards, cor da
  legenda, botão de disparo), commit `4796ddc`, em validação.
- **Avatar e legenda personalizáveis por nicho** (classes e
  validação em `niches.py`; amostra no nicho animais).
- **Padrão v8 do Zunto** como base/fallback de todos os nichos
  (avatar 262px, legenda 44px, máx. 2 linhas).
- **Vídeo de amostra (animais):** pronto, prévia no Telegram
  (3605/3606/3607) e no Drive — não publicado.
- **Vídeos dos 9 nichos:** esteira de cada nicho rodada, prévias
  no Telegram do Moacir (3581–3631) — não publicados.
- **Abelha v8 postada 11/12 às 19h** no Facebook e no YouTube
  (TikTok manual, por causa do Sandbox — ver `07-...`).
- **Documentação:** esta pasta `documentacao/`, atualizada em
  12/12/2026 com as correções D1–D8 (ver
  `10-plano-claude-estado.md`).

## 🔄 Em andamento (em branches separadas, NÃO mergeadas)

- **Fase 1 — Correções P0 (B1–B5), branch `fase-1-correcoes`:**
  nicho isolado nos dados, avatar/legenda ligados à esteira,
  trava liberada em falha, fuso do perfil, Beat por nicho.
  Testes reportados: suíte 449 passed, 5 failed, 1 skipped —
  os 5 falhos são pré-existentes na base (falta de
  `GEMINI_API_KEY`/`GROQ_API_KEY`), 15 testes novos passando.
- **Fase 1B — Vídeo animado (V1–V7), branch
  `fase-1b-video-animado`:** planejador de cenas, Pexels/Pixabay,
  IA opcional com orçamento zero, foto com movimento, montagem e
  validador, créditos/rastreio. 44 testes novos de b-roll
  reportados como passando. Omni não validado ao vivo.
- **Fases 2–3 — Segurança e multi-tenant (S1–S4, M1–M4), branch
  `fase-2-3-seguranca-multitenant`:** JWT, login do front, CORS
  restrito, `/media` por URL assinada, canais, conexões
  criptografadas, tenants, nicho editável pela tela. Testes
  reportados: back-end 503 passed, 2 skipped, 7 failed (5
  pré-existentes, 2 regressões corrigidas); front `npm run build`
  passa. S2 sem verificação end-to-end no navegador.
- **Token novo do Facebook:** geração em andamento no Meta for
  Developers (aguardando confirmação de senha do Moacir).
- **Tubarão 26/12 às 19h:** data confirmada; falta cortar as
  pausas de ~0,84s e fechar com pergunta antes de programar.

## ✅ Bloqueio antes do merge — RESOLVIDO em 12/12/2026

- **Migration 004 duplicada:** a Fase 1 e as Fases 2–3 criaram,
  cada uma, uma migration 004 diferente. → Renumerada 005–008
  (commit `20ea194`), cabeça única 009.
- **Beat em conflito:** despachante por nicho (B5, 01:00) ×
  despachante por canal (M1, a cada 15 min). → Beat mantém os
  dois despachantes.
- **5 falhas pré-existentes na base** (`test_phase17_fail_closed`
  ×3, `test_zunto_profile` ×2) — **resolvidas no merge**: eram
  bug de setup de teste (settings lidas em dois módulos), não
  falta de chave; hoje passam com mocks (commit `55c5c50`).

## ✅ Fases 4–6 — FEITAS em 12/12/2026

- **E1–E6 (escala):** filas separadas, `visibility_timeout` 4 h,
  storage local/S3, aprovação por canal, índice + cache no `/stats`,
  contexto gravado na publicação. Commits `4cb7c54`, `d1b6175`,
  `bda49df`, `1bae696`, `8f7df03`.
- **X1–X6 (externos):** decisões do Moacir em ADRs 0001–0004
  (conteúdo original, TTS Edge, orçamento zero, Groq
  `openai/gpt-oss-120b`); token expirado marca conexão `expired` +
  alerta; dispatch TikTok no Celery; Wikimedia Commons como 3º
  provedor de b-roll. Commits `aae9984`, `ff1a884`, `9511504`.
- **D1–D8 (documentação):** esta pasta atualizada com o estado real
  das Fases 4–6 (ver `10-plano-claude-estado.md`).
- **Decisões do dono do produto:** X1 e orçamento do V4 **decididos**
  em 12/12/2026 (ADRs 0001 e 0003) — ver `07-tokens-apis-bloqueios.md`.

## ⏳ Falta

- **CI no repo novo:** o workflow `.github/workflows/ci.yml` foi
  removido no primeiro push (token sem escopo `workflow`); voltar
  com um token com esse escopo.
- **Provar o histórico de ponta a ponta:** backfill contra banco
  real e conferência na tela Publicações.
- **Desbloqueios externos:** TikTok produção (app auditado),
  cookies do TikTok, Edge-TTS estável, tokens renovados; X3 (app
  Google publicar/verificar), X4 (auditoria TikTok), X5 (token de
  longa duração do Facebook) — dependem das contas do Moacir.
- **Vídeos do cronograma Zunto 12–25/12:** 1 fato por dia, lista
  de 5 só 2x/semana; estreia 12/12 às 18h30 é 1 fato sobre gatos
  (a lista de corpo humano está segurada).

## Próximos passos (ordem sugerida)

1. ~~Moacir confirma se continua as fases 4–6.~~ ✅ Feito em
   12/12/2026 — Moacir autorizou trabalhar sozinho até o final.
2. ~~Merge das 3 branches (Fase 1 → 1B → 2–3), reconciliando
   migration 004 e o Beat; rodar a suíte completa e anexar o
   resultado ao PR.~~ ✅ Feito em 12/12/2026 (suíte 572 passed,
   2 skipped, 0 failed; E2E animais no Telegram, msg 3638).
3. Moacir testa o fork SaaS em casa (`feature/nichos-saas`).
4. Validar a página de nichos e o vídeo de amostra.
5. Resolver o token do Facebook e a CI.
6. ~~Decidir X1 e o orçamento de vídeo antes de qualquer cobrança.~~
   ✅ Decidido em 12/12/2026 (ADRs 0001 e 0003); orçamento zero —
   nenhuma cobrança acontece.
