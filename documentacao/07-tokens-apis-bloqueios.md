# 07 — Tokens, APIs e bloqueios conhecidos

> ⚠️ **Nunca colar tokens, senhas ou chaves no chat, no doc ou no
> git.** Tokens vivem no `.env` (que nunca vai para o git) e são
> renovados pelos fluxos de cada plataforma.

## Tokens e APIs por rede

| Rede | API / forma de postar | Estado (12/12/2026) |
|---|---|---|
| TikTok | Content Posting API v2 (init + chunked PUT + status poll) — `src/viralpanel/publishing/tiktok.py` | App em **Sandbox, não auditado**: pela API só posta como privado (`SELF_ONLY`). Post público via API exige aprovação do app / token de produção (domínio verificado, ToS/Privacidade, revisão). Até lá, post público é manual (TikTok Studio/app). **X4 (fase 5, 12/12/2026):** o dispatch cronometrado virou a task do Celery `viralpanel.tasks.publish_tiktok_slot` (fila `publish`, com `eta`); o script solto continua só para vídeos avulsos. |
| YouTube | YouTube Data API v3 — `src/viralpanel/publishing/youtube.py` | Funciona; agendamento nativo. O refresh token expira em ~7 dias porque o app Google está em modo de teste — precisa publicar/verificar o app Google para um token durável. Cota padrão: 10.000 unidades/dia; um upload custa 1.600 unidades (~6 vídeos/dia por projeto). **X3 (fase 5):** erro de token expirado (`invalid_grant`) marca a conexão como `expired` + alerta no Telegram (ver abaixo). |
| Facebook | Meta Graph API — `src/viralpanel/publishing/facebook.py` | Token de Página expirou em 09/12/2026 (erro OAuth 190). Geração de token novo em andamento no Meta for Developers (app Zunto!, Graph API Explorer). **X5 (fase 5, 12/12/2026):** o erro 190 agora marca a conexão como `expired` com alerta no Telegram (antes falhava em silêncio a cada publicação). Token de longa duração ainda pendente: gerar token de usuário de longa duração e derivar dele o token de Página (que não expira). |
| Instagram | Meta Graph API — `src/viralpanel/publishing/instagram.py` | Bloqueado no checkpoint do Facebook; postagem é manual pelo Moacir. **X5 (fase 5):** erro 190 também marca a conexão como `expired` + alerta. |

## Outras chaves

Ver `.env.example` (sem valores): `GEMINI_API_KEY`,
`GROQ_API_KEY`, `OPENROUTER_API_KEY`, `DATABASE_URL`, `REDIS_URL`,
`TIKTOK_*`, `FACEBOOK_PAGE_ID`, `FACEBOOK_PAGE_ACCESS_TOKEN`,
`TELEGRAM_*`, `EDGE_TTS_VOICE`, `AVATAR_IMAGE_PATH`,
`TIKTOK_COOKIES_PATH`.

**Groq (fase 5, 12/12/2026):** o modelo padrão era
`llama-3.3-70b-versatile`, aposentado pela Groq em 16/08/2026 (HTTP
404 `model_not_found` em todas as execuções do E2E). O padrão agora é
`openai/gpt-oss-120b`, o substituto recomendado pela Groq — verificado
ao vivo em 12/12/2026 (HTTP 200). Ver ADR 0004.

**Chaves grátis de b-roll — Pexels e Pixabay (custo zero,
13/12/2026):** o b-roll de vídeo vem da cascata Pexels → Pixabay →
Wikimedia. As chaves são **gratuitas, sem cartão**, e só o Moacir
pode criar (conta free em cada site, ~2 minutos cada):

- **Pexels:** criar conta free em `https://www.pexels.com` →
  `https://www.pexels.com/api` → solicitar a chave (emitida na
  hora). Limite free: 200 requisições/hora, 20.000/mês. A chave vai
  no header `Authorization` (o código já faz isso). Env:
  `PEXELS_API_KEY`.
- **Pixabay:** criar conta free em `https://pixabay.com` →
  `https://pixabay.com/api/docs` → a chave aparece na própria
  página de docs quando logado. Limite free: 100 requisições/60 s,
  resultados em cache de 24 h. A chave vai como parâmetro `key`
  (o código já faz isso). Env: `PIXABAY_API_KEY`.

**Sem as chaves, o sistema funciona igual** — os provedores
reportam `available=False` e a cascata usa só o Wikimedia Commons
(sem chave, licença livre). Isso é registrado no QA de cada prévia
de teste (provedores disponíveis vs configurados no
`preview.json`). Nunca inventar chave nem colar chave em chat/doc/
git — as chaves vivem no `.env` (ver o aviso no topo desta página).

**Fonte de conteúdo (fase 5, 12/12/2026, ADR 0001 — decisão do
Moacir):** o vídeo garimpado é só sinal de tema/estrutura; o vídeo
final é original (roteiro novo + banco licenciado Pexels/Pixabay/
Wikimedia ou gerado). Nunca republicar vídeo de terceiro. A decisão
vive em código: `CONTENT_SOURCE_MODE` só aceita `original_only` e a
cascata de b-roll rejeita provedores de vídeo de terceiro.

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
   **zero**. Sem chave real commitada. **Fase 5 (X6, 12/12/2026, ADR
   0003):** o orçamento continua zero por decisão do Moacir — nenhuma
   chamada paga acontece; o endpoint/modelo do Omni nunca foi validado
   ao vivo e precisa ser revalidado antes do primeiro uso pago.
   **Fase 5 (12/12/2026):** o Wikimedia Commons entrou como terceiro
   provedor da cascata (sem chave, licença livre), então o b-roll
   funciona mesmo sem chave Pexels/Pixabay. **Cota do Gemini
   esgotada em 12/12/2026:** a API devolveu 429 na verificação de
   fatos (cota 20, `retryDelay` ~20h); a geração caiu p/ o Groq, que
   funcionou — ver `10-plano-claude-estado.md` (vídeos de teste).
4. **Edge-TTS instável** — 403 intermitente; quando cai, não dá
   para regravar narração com a mesma voz (foi o caso do fato 5 do
   vídeo de 12/12). **Fase 5 (X2, 12/12/2026, ADR 0002):** decisão do
   Moacir — nenhum TTS pago contratado nesta fase; o Edge segue como
   único provedor ativo (custo zero) e `TTS_PROVIDER` só aceita
   `edge`/`xtts` (pedir outro sem implementação recusa a subida).
5. **Tokens que expiram** — Facebook expirou 09/12; YouTube em
   modo de teste (~7 dias). Renovar antes de cada bateria de testes.
   ⚠️ **Fase 2–3 (M2, mergida em 12/12/2026):** conexões por canal com
   token criptografado (Fernet), renovação centralizada e alerta
   quando expirado. **Fase 5 (X3/X5, 12/12/2026):** erro de token
   expirado na publicação (Meta 190, Google `invalid_grant`, TikTok
   401) marca a conexão como `expired` + alerta no Telegram
   (`publishing/auth.is_expired_token_error` +
   `publishing/connections.mark_connection_expired`).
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
