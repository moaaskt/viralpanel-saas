# 07 — Tokens, APIs e bloqueios conhecidos

> ⚠️ **Nunca colar tokens, senhas ou chaves no chat, no doc ou no
> git.** Tokens vivem no `.env` (que nunca vai para o git) e são
> renovados pelos fluxos de cada plataforma.

## Tokens e APIs por rede

| Rede | API / forma de postar | Estado (12/12/2026) |
|---|---|---|
| TikTok | Content Posting API v2 (init + chunked PUT + status poll) — `src/viralpanel/publishing/tiktok.py` | App em **Sandbox, não auditado**: pela API só posta como privado (`SELF_ONLY`). Post público via API exige aprovação do app / token de produção (domínio verificado, ToS/Privacidade, revisão). Até lá, post público é manual (TikTok Studio/app). |
| YouTube | YouTube Data API v3 — `src/viralpanel/publishing/youtube.py` | Funciona; agendamento nativo. O refresh token expira em ~7 dias porque o app Google está em modo de teste — precisa publicar/verificar o app Google para um token durável. |
| Facebook | Meta Graph API — `src/viralpanel/publishing/facebook.py` | Token de Página expirou em 09/12/2026 (erro OAuth 190). Geração de token novo em andamento no Meta for Developers (app Zunto!, Graph API Explorer). Sem refresh automático no código. |
| Instagram | Meta Graph API — `src/viralpanel/publishing/instagram.py` | Bloqueado no checkpoint do Facebook; postagem é manual pelo Moacir. |

## Outras chaves

Ver `.env.example` (sem valores): `GEMINI_API_KEY`,
`GROQ_API_KEY`, `OPENROUTER_API_KEY`, `DATABASE_URL`, `REDIS_URL`,
`TIKTOK_*`, `FACEBOOK_PAGE_ID`, `FACEBOOK_PAGE_ACCESS_TOKEN`,
`TELEGRAM_*`, `EDGE_TTS_VOICE`, `AVATAR_IMAGE_PATH`,
`TIKTOK_COOKIES_PATH`.

## Bloqueios conhecidos

1. **TikTok Sandbox não auditado** — só posta privado via API.
   Saída: aprovação do app TikTok / token de produção.
2. **Garimpagem sem cookies do TikTok** — os cookies de sessão do
   tiktok.com ainda não foram exportados; sem eles, a descoberta é
   limitada. Exportação manual no Chrome do Moacir.
3. **Sem provedor de geração de vídeo** — a recriação de cenas
   dentro do sistema não tem provedor/chave no `.env`; o Moacir
   precisa escolher/fornecer um.
4. **Edge-TTS instável** — 403 intermitente; quando cai, não dá
   para regravar narração com a mesma voz (foi o caso do fato 5 do
   vídeo de 12/12).
5. **Tokens que expiram** — Facebook expirou 09/12; YouTube em
   modo de teste (~7 dias). Renovar antes de cada bateria de testes.
6. **Instagram em checkpoint** — código vai para o 06, sem opção
   de WhatsApp; postagem manual.

## O que fazer quando um bloqueio aparecer

Registar no documento-ponte (Xico ↔ Coragem) e no `09-cronograma.md`,
com data, erro exato e próximo passo — nunca inventar que funcionou.
