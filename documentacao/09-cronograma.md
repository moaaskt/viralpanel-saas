# 09 — Cronograma: o que já foi feito e o que falta

> Atualizado em 12/12/2026. Estado por item: ✅ pronto, 🔄 em
> andamento, ⏳ falta.

## ✅ Pronto

- **Repo novo:** https://github.com/moaaskt/viralpanel-saas
  (o ViralPanel original fica intacto).
- **Cópia do sistema** para o SaaS, com o fix do chunk do TikTok
  (commit `e689ccc`).
- **Nichos no back-end:** `config/niches.yaml` (9 nichos),
  `src/viralpanel/niches.py`, garimpagem e roteiro por nicho,
  legenda com a cor do nicho, CLI `niches` e
  `run-pipeline --niche <id>` (commit `a460abb`).
- **API de nichos:** `GET /niches`, `GET /niches/{niche_id}`,
  disparo da esteira com `{"niche": "<id>"}`.
- **Padrão v8 do Zunto** como base/fallback de todos os nichos
  (avatar 262px, legenda 44px, máx. 2 linhas).
- **Testes de nichos:** `tests/test_niches.py`,
  `tests/test_niches_api.py`.
- **Publicações:** histórico enriquecido (tema/gancho/voz/avatar)
  no código; mecanismo passa nos testes.
- **Abelha v8 postada 11/12 às 19h** no Facebook e no YouTube
  (TikTok manual, por causa do Sandbox — ver `07-...`).
- **Documentação:** esta pasta `documentacao/`.

## 🔄 Em andamento

- **Front-end SaaS de nichos:** página `niches/` criada (cards,
  cor da legenda, botão de disparo), em validação. Código no
  working tree, a ser commitado junto com esta documentação.
- **Vídeo de amostra (animais):** avatar e legenda personalizados
  no estilo junto — prévia no Telegram, não publicado.
- **Vídeos de cada nicho:** esteira de cada um dos 9 nichos, com
  prévia no Telegram do Moacir — em execução.
- **Token novo do Facebook:** geração em andamento no Meta for
  Developers (aguardando confirmação de senha do Moacir).
- **Tubarão 26/12 às 19h:** data confirmada; falta cortar as
  pausas de ~0,84s e fechar com pergunta antes de programar.

## ⏳ Falta

- **Seletor de nicho em produção:** validar a página de nichos
  com o Moacir e publicar.
- **Criar/editar nicho pela tela** (hoje só por `niches.yaml`).
- **Personalizar avatar e legenda pela tela** (hoje só por YAML).
- **Login multi-usuário, isolamento, cobrança/planos** — fora
  desta fase; a base (nicho = perfil de canal) já está pronta.
- **CI no repo novo:** o workflow `.github/workflows/ci.yml` foi
  removido no primeiro push (token sem escopo `workflow`); voltar
  com um token com esse escopo.
- **Provar o histórico de ponta a ponta:** backfill contra banco
  real e conferência na tela Publicações.
- **Desbloqueios externos:** TikTok produção (app auditado),
  cookies do TikTok, provedor de geração de vídeo, Edge-TTS
  estável, tokens renovados.
- **Vídeos do cronograma Zunto 12–25/12:** 1 fato por dia, lista
  de 5 só 2x/semana; estreia 12/12 às 18h30 é 1 fato sobre gatos
  (a lista de corpo humano está segurada).

## Próximos passos (ordem sugerida)

1. Moacir testa o fork SaaS em casa (`feature/nichos-saas`).
2. Validar a página de nichos e o vídeo de amostra.
3. Rodar a esteira dos 9 nichos e aprovar as prévias no Telegram.
4. Resolver o token do Facebook e a CI.
5. Decidir a próxima fase: edição de nicho pela tela ou SaaS
   multi-usuário.
