# ADR 0001 — Fonte de conteúdo: só original, nunca republicar vídeo de terceiro

- **Status:** aceito (decisão do Moacir, 12/12/2026)
- **Data:** 2026-12-12
- **Contexto:** a garimpagem original do ViralPanel raspava o TikTok com
  cookies de sessão de uma conta pessoal (`TIKTOK_COOKIES_PATH`) e a
  esteira recriava vídeos a partir de vídeos de terceiros. Isso expõe
  violação dos termos do TikTok e questões de direitos autorais, e as
  plataformas de destino penalizam conteúdo reutilizado ou não original.
  Vendido como SaaS, o risco passaria para cada cliente.

## Decisão

1. O vídeo garimpado é usado **só como sinal de tema e estrutura**
   (o que está em alta, como o roteiro se organiza). A transcrição dele
   alimenta o roteirista; **nenhum frame, áudio ou trecho do vídeo de
   terceiro entra no vídeo final**.
2. O vídeo final é produzido com conteúdo original: roteiro novo
   (Gemini/Groq), narração própria (Edge-TTS) e imagens/vídeos de banco
   licenciado (Pexels, Pixabay, Wikimedia Commons) ou gerados por IA
   (com orçamento, hoje zero).
3. A cascata de b-roll (`BrollService`) só aceita provedores de banco
   licenciado ou geração. Um provedor chamado `tiktok`, `youtube`,
   `scraped` ou `mined` é rejeitado na construção do serviço — a
   decisão é aplicada em código, não só em documento.
4. `CONTENT_SOURCE_MODE` só aceita `original_only`. Qualquer outro
   valor recusa a subida do sistema (fail-closed). Se um dia o Moacir
   decidir outro modo, esta ADR é revisada e o código muda junto.

## Consequências

- A garimpagem com cookies de conta pessoal deixa de ser o caminho de
  produção: sem vídeo de terceiro para baixar, a coleta por scraping
  perde o sentido — o tema pode vir de tendências públicas (busca,
  hashtags) sem baixar mídia alheia. A remoção completa do scraper
  fica como trabalho futuro (X1, pendente); o que está garantido hoje
  é que **nada do que ele coleta vira imagem ou som do vídeo final**.
- O custo de produção continua zero (banco gratuito + TTS gratuito).
- A qualidade do vídeo depende da busca no banco licenciado, não do
  vídeo original — a cascata V3–V5 (banco → IA → foto com movimento)
  existe justamente para isso.

## Alternativas consideradas

- Republicar o vídeo garimpado com edição leve: descartada (direitos
  autorais + penalização das plataformas + risco para clientes SaaS).
- Raspar TikTok só para "inspiração" mantendo o download: descartada
  como desenho — o download de mídia alheia é o próprio risco; a
  transcrição como sinal é o máximo aceito, e mesmo ela só existe
  porque o roteirista precisa de um tema real.
