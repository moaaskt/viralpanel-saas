# 05 — Front-end SaaS

## Objetivo

Tudo no front-end profissional, com botão, seguindo o padrão de
design do painel — nada de comando para o usuário final. Máxima
experiência do usuário: escolher o nicho, ver a personalização,
disparar a esteira e acompanhar o resultado.

## Stack e padrão

- React + Vite + Tailwind CSS + Shadcn UI, Dark/Light Mode, sem neon.
- Componentes em `frontend/src/components/ui/`, layout em
  `frontend/src/components/layout/`.
- Rotas em `frontend/src/routes/_authenticated/`.

## Telas

| Tela | Rota | Estado |
|---|---|---|
| Dashboard | `dashboard/` | ✅ Pronto (herdado) |
| **Nichos** | `niches/` | ✅ Pronto (commit `4796ddc`) — página criada, em validação pelo Moacir |
| Publicações | `publications/` | ✅ Pronto |
| Pipeline / Esteira | `pipeline/` | ✅ Pronto (herdado) |
| Vídeos | `videos/` | ✅ Pronto (herdado) |
| Observabilidade | `observability/` | ✅ Pronto — saúde, fila, falhas, retry |
| Configurações | `settings/` | ✅ Pronto (herdado) |

## Página de nichos — o que ela faz

Arquivo: `frontend/src/features/niches/index.tsx`
(rota em `frontend/src/routes/_authenticated/niches/index.tsx`).

- **Lista os 9 nichos** como cards/botões, via `GET /api/niches`
  (`fetchNiches()` em `frontend/src/services/api.ts`) — correção
  D1: a rota tem o prefixo `/api`; versões anteriores desta
  documentação escreviam `GET /nichos`.
- **Mostra por nicho:** nome, tema (tópicos e hashtags), tom da voz
  e cor da legenda — com a cor aplicada visualmente no card.
- **Prévia da personalização (12/12/2026):** o card do nicho
  selecionado mostra um **quadro 9:16** de como a personalização
  aparece no vídeo: caixa de legenda preta embaixo à esquerda (texto
  branco, palavra-chave na cor do nicho) e avatar em círculo embaixo
  à direita, com a borda na cor do nicho e o tamanho real em px
  (262 px no vídeo, ~52 px na prévia) — medidas do padrão v8. Abaixo
  do quadro, as medidas (avatar: tamanho/posição/borda; legenda:
  fonte/tamanho/posição). Antes era só uma caixa de legenda estática.
- **Avatar e legenda no card (12/12/2026):** cada card de nicho tem
  a linha "Avatar e legenda" (ponto com a cor da borda do avatar +
  tamanho/posição + fonte/tamanho da legenda), além da linha "Cor da
  legenda".
- **Disparar a esteira:** botão por nicho (com diálogo de
  confirmação) que chama `triggerPipeline()` — sem comando.
- **Estados:** carregamento (skeleton), erro claro, sucesso com
  toast. O nicho curiosidades/Zunto é marcado como o perfil nº 1.
  **12/12/2026:** o texto de erro foi corrigido — dizia para verificar
  "o endpoint GET /niches", que não existe (a rota é `GET /api/niches`).
- **Saúde da API:** a página consulta `fetchHealth()` antes de
  disparar.

## Fluxo do usuário

1. Abre a página **Nichos**.
2. Escolhe o nicho pelo card/botão.
3. Vê tema, tom da voz e cor da legenda daquele nicho.
4. Clica em disparar a esteira.
5. Acompanha o andamento em Pipeline/Observabilidade e recebe a
   prévia no Telegram.
6. Aprova (ou pede ajuste) e o vídeo é publicado no horário.

## O que falta no front-end

- 🔄 Criar/editar nicho pela tela: implementado na branch
  `fase-2-3-seguranca-multitenant` (M4, botão "Novo nicho",
  editar/excluir por card), mergida em 12/12/2026. Os nichos
  agora vivem na tabela `niches` (migration 008), semeada do
  YAML.
- ⏳ Personalizar avatar e legenda pela tela (hoje só por YAML,
  com amostra no nicho animais). **12/12/2026:** a prévia 9:16 e as
  medidas de avatar/legenda já aparecem no card (ver acima); a
  edição continua só por YAML.
- 🔄 Login real no front-end: implementado na mesma branch (S2 —
  auth-store reescrito, cookie HttpOnly, `beforeLoad` protege
  `_authenticated`, sem sessão vai para `/sign-in`), ainda sem
  merge e sem verificação end-to-end no navegador. Na branch
  principal, o login continua sendo o do template (cookie
  `thisisjustarandomstring`, sem validação real).

## Revisão do front-end (12/12/2026)

- Build (`npm run build`, tsc + vite) passa após as mudanças da
  página de Nichos.
- Não houve verificação end-to-end no navegador (Playwright/Chromium
  bloqueado na VM — mesma ressalva da fase de merge, S2).
