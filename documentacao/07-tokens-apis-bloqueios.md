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
   precisa escolher/fornecer um. ⚠️ **Fase 1B (V3–V4, branch
   `fase-1b-video-animado`, mergida em 12/12/2026):** banco de vídeos gratuito
   (Pexels/Pixabay) como fonte principal e IA opcional
   (Gemini Omni Flash) só com teto de custo — orçamento padrão
   **zero**. Sem chave real commitada.
4. **Edge-TTS instável** — 403 intermitente; quando cai, não dá
   para regravar narração com a mesma voz (foi o caso do fato 5 do
   vídeo de 12/12). ⚠️ **Plano do Claude (X2, fase 5, não feito):**
   contratar TTS com SLA (ElevenLabs, Azure ou Google) e manter o
   Edge só como último fallback.
5. **Tokens que expiram** — Facebook expirou 09/12; YouTube em
   modo de teste (~7 dias). Renovar antes de cada bateria de testes.
   ⚠️ **Fase 2–3 (M2, mergida em 12/12/2026):** conexões por canal com
   token criptografado (Fernet), renovação centralizada e alerta
   quando expirado.
6. **Instagram em checkpoint** — código vai para o 06, sem opção
   de WhatsApp; postagem manual.

## Segurança — Fase 2 (branch `fase-2-3-seguranca-multitenant`, mergida em 12/12/2026)

- **S1:** API sem autenticação na branch principal; na branch da
  Fase 2, JWT por sessão (cookie HttpOnly), papéis owner/viewer,
  `/api/auth/login|logout|me`, sem token → 401.
- **S2:** login do front-end é o do template na branch principal
  (cookie `thisisjustarandomstring`); na branch da Fase 2, ligado
  ao login real, sem verificação end-to-end no navegador.
- **S3:** CORS aberto (`allow_origins=["*"]` com credenciais) e
  `/media` público na branch principal; na branch da Fase 2, CORS
  com lista explícita em env e `/media` por URL assinada (sem
  assinatura → 403).
- **S4:** `viraluser`/`viralpass` como padrão no código e no
  compose; na branch da Fase 2, a aplicação se recusa a iniciar
  com `ENV=production` e senha padrão, e o `.gitignore` passa a
  cobrir `celerybeat-schedule*`.

## O que fazer quando um bloqueio aparecer

Registar no documento-ponte (Xico ↔ Coragem) e no `09-cronograma.md`,
com data, erro exato e próximo passo — nunca inventar que funcionou.
