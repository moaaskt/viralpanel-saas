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
- **Prévia da personalização:** o card mostra como fica a legenda
  na cor do nicho.
- **Disparar a esteira:** botão por nicho (com diálogo de
  confirmação) que chama `triggerPipeline()` — sem comando.
- **Estados:** carregamento (skeleton), erro claro, sucesso com
  toast. O nicho curiosidades/Zunto é marcado como o perfil nº 1.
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
  com amostra no nicho animais).
- 🔄 Login real no front-end: implementado na mesma branch (S2 —
  auth-store reescrito, cookie HttpOnly, `beforeLoad` protege
  `_authenticated`, sem sessão vai para `/sign-in`), ainda sem
  merge e sem verificação end-to-end no navegador. Na branch
  principal, o login continua sendo o do template (cookie
  `thisisjustarandomstring`, sem validação real).
