# Documentação — ViralPanel SaaS

> **Projeto:** ViralPanel SaaS — fork SaaS do ViralPanel original
> **Repo:** https://github.com/moaaskt/viralpanel-saas
> **Branch de implementação:** `feature/nichos-saas`
> **ViralPanel original:** https://github.com/moaaskt/viralpanel — fica **intacto**, nada é alterado lá.
> **Última atualização desta documentação:** 12/12/2026 (noite — correção
do vídeo de teste: movimento/coerência do b-roll + padrão de
legenda/avatar 12/12, branch `fix/saas-test-video-motion-coherence`)

## Estado atual — leia isto primeiro

Esta documentação foi atualizada em 12/12/2026 para refletir o
estado **do jeito que está**, antes de ser mostrada ao Claude.
Nada foi mergeado e nenhuma fase nova foi feita nesta atualização —
só documentação.

- ✅ **Fases 1, 1B, 2 e 3 aplicadas** (B1–B5, V1–V7, S1–S4, M1–M4),
  mas em **branches separadas, NÃO mergeadas** em
  `feature/nichos-saas`:
  - `fase-1-correcoes` — B1 a B5
  - `fase-1b-video-animado` — V1 a V7
  - `fase-2-3-seguranca-multitenant` — S1 a S4, M1 a M4
- ⚠️ **Conflito conhecido antes do merge:** a Fase 1 e as Fases
  2–3 criaram, cada uma, uma migration **004** diferente
  (Fase 1: nicho em `source_videos`/`runs`/`publications`;
  Fases 2–3: `tenants`/`users`/`tenant_id`). É preciso renumerar
  e reconciliar as migrations na ordem Fase 1 → Fase 1B →
  Fases 2–3. Também há sobreposição no Beat (despachante por
  nicho da B5 × despachante por canal da M1, a cada 15 min).
- ⏳ **Fases 4, 5 e 6 NÃO feitas** (E1–E6, X1–X6, D1–D8 como
  código): aguardando confirmação do Moacir. As correções de
  documentação D1–D8 foram aplicadas **nesta pasta**, tanto quanto
  dá sem mudar código — ver `10-plano-claude-estado.md`.
- ⏳ **Decisões do dono do produto pendentes:** X1 (fonte de
  conteúdo — garimpagem de vídeos de terceiros) e o orçamento por
  vídeo do V4 (hoje padrão zero, nenhuma chamada paga acontece).
- 🔄 **Rodada 3 — custo zero (13/12/2026, branch
  `feature/saas-flow-prompts-free-broll`, NÃO mergida):** decisão
  do Moacir — nada de API paga do Veo. O roteirista devolve
  `video_prompt_en` por cena + `character_reference` para gerar
  os clipes no Flow (Google AI Pro); o pipeline aceita a pasta de
  clipes pré-gerados com validação fail-closed; e o b-roll de vídeo
  grátis no Pexels/Pixabay (chaves grátis, sem elas cai para o
  Wikimedia). Ver ADR 0006, `04-esteira.md` e
  `10-plano-claude-estado.md` (rodada 3).

Detalhe item a item em `10-plano-claude-estado.md`.

## O que é

O ViralPanel SaaS é o ViralPanel transformado numa plataforma de vídeos
virais por nicho. O usuário escolhe um nicho (curiosidades, animais,
finanças, memes…) e o sistema garimpa vídeos virais daquele nicho,
cria o roteiro, renderiza o vídeo e publica — tudo com a cara daquele
nicho: tema, tom da voz e cor da legenda (e, como amostra, avatar e
legenda personalizáveis no nicho animais).

O nicho **curiosidades é o Zunto** (perfil nº 1): ele reproduz exatamente
o que já funciona hoje, com o padrão de legenda/avatar do Zunto
(12/12/2026: texto amarelo com borda preta, sem caixa, avatar 165px —
ver `03-nichos.md` e ADR 0005). Os outros 8 nichos copiam esse padrão
e mudam só o que o nicho define.

## Índice

| Arquivo | Assunto |
|---|---|
| `01-visao-geral.md` | Objetivo, o que é SaaS aqui, o que muda para o usuário |
| `02-arquitetura.md` | Back-end, front-end, banco, fila, esteira |
| `03-nichos.md` | Os 9 nichos e o que cada um personaliza |
| `04-esteira.md` | Garimpagem, roteiro, renderização, publicação |
| `05-frontend.md` | Telas, botões, UX do SaaS |
| `06-publicacoes.md` | Publicações e histórico |
| `07-tokens-apis-bloqueios.md` | Tokens, APIs e bloqueios conhecidos |
| `08-como-rodar-e-testar.md` | Como rodar, testar e contribuir |
| `09-cronograma.md` | O que já foi feito e o que falta |
| `10-plano-claude-estado.md` | Plano do Claude item a item (B, V, S, M, E, X, D) e o estado de cada um |

## Como ler os estados

- ✅ **Pronto** — existe no código, testado.
- 🔄 **Em andamento** — existe em parte ou está sendo feito agora.
- ⏳ **Falta** — ainda não foi feito.

## Regra de ouro

Nada publica sem a aprovação do Moacir para o vídeo exato. Prévias vão
para o Telegram dele e para a pasta do Google Drive
“Zunto — Vídeos para análise”, para o Coragem analisar. O sistema só
publica depois de aprovado.
