# ADR 0005 — Padrão de legenda/avatar do Zunto (12/12) e portas de movimento/coerência no b-roll

- **Status:** aceito (decisão do Moacir, 12/12/2026 — o padrão visual
  veio do gato v7, aprovado por ele; as portas do validador seguem a
  regra da casa de nunca aprovar prévia com cena parada ou incoerente)
- **Data:** 2026-12-12
- **Contexto:** o vídeo de teste do nicho memes ("Me at the zoo",
  msg 3666) saiu como slides estáticos e incoerentes, com legenda no
  padrão v8 antigo. O padrão visual atual do Zunto (gato v7,
  12/12/2026) existia só nos vídeos feitos à mão — nunca tinha sido
  portado para o código. O validador do b-roll não media movimento nem
  relevância, então o vídeo ruim passou e foi para a prévia.

## Decisão

1. **Legenda/avatar (substitui o v8 em todo o sistema):** texto
   amarelo (`#FFD400`, ou a cor do nicho) com borda preta 8px e SEM
   caixa/fundo, Montserrat Bold 58px, base y=1660, no máximo 2 linhas
   por cartão; avatar 165px embaixo à direita (x=775, y=1620, borda
   amarela 6px, tipo marca d'água). A cor muda por nicho; o layout
   (sem caixa, borda, geometria) é o mesmo para todos. O karaokê
   continua como timing palavra a palavra, mas não muda mais a cor:
   o texto inteiro fica na cor do nicho.
2. **Movimento visível por cena:** o movimento planejado da cena
   (`Scene.movement`) chega ao segmento; zoom 0,4%/frame (cap 1,35x)
   e pan com janela animada por frame. Clipes de vídeo ganham o mesmo
   filtro — nenhum plano pode ficar parado.
3. **Coerência título x query:** a escolha do clipe ordena por
   relevância do título primeiro (só para provedores cujo id é o
   título — Wikimedia Commons); a busca nunca relaxa abaixo de 2
   palavras. O validador reprova cena incoerente e cena parada
   (diferença média < 1,0 entre o início e o fim do plano).
   Falhar fechado: build reprovado cai no `full_avatar` com alerta
   no Telegram — nunca vai para prévia.
   **Rodada 2 (mesma noite, commits `505c700`, `88feb84`):**
   (a) o score só conta palavras COM ASSUNTO
   (`GENERIC_TITLE_WORDS`: video, youtube, photo, image, old, new,
   preposições... — "youtube"/"video"/"old" casavam com qualquer
   título e colocaram torta e rosto aleatório no gancho);
   (b) `min_title_match_score`: 2 acertos para query com 3+
   palavras de assunto, 1 para query curta — query só com palavras
   genéricas não casa com nada e a cena fica sem resolução (reuso
   de clipe próximo) em vez de ganhar lixo; o gate vale no pick,
   no fallback de foto e no validador;
   (c) o prompt do roteirista exige `visual_query_en` CONCRETA e
   pesquisável (animal, lugar, objeto) e proíbe conceito abstrato
   ("historic moment", "screenshot", "servers loading") e palavra
   genérica sozinha — o problema nascia no roteirista, não na
   escolha do clipe. Falso positivo conhecido: a borboleta
   "Question Mark" casa com "question mark neon" por título — só
   entendimento de imagem resolveria, fora do escopo desta ADR.
4. **Duração exata do segmento:** controlada por `-frames:v`
   (contagem exata), não por `-t` — o `-t` cortava o último frame
   e o vídeo saía 39,83 s em vez de 40 s.
5. **Avatar 165px e encode:** 165 é ímpar e não codifica em libx264
   + yuv420p (erro 187). O vídeo sintético do avatar (`MockAvatarAnimator`)
   é gerado em 166x166 e o renderer escala de volta para 165 no
   overlay; o avatar real (`png`/`rgba`) aceita 165 ímpar.

## Consequências

- Os 9 nichos passam a renderizar no padrão 12/12; o v8 (caixa preta,
  texto branco, avatar 262px) não existe mais no código — os testes
  de regressão usam os 8 cartões reais do gato v7 (o cartão 4 é a
  fronteira 58/60px).
- Sem chave Pexels/Pixabay, o b-roll vem só do Wikimedia Commons e
  alguma cena pode continuar fora do tema — a relevância é
  best-effort com score + porta do validador, não garantia.
- Se o Moacir mudar o padrão visual de novo, esta ADR é revisada e
  o código (`branding.py`, `subtitles.py`, `niches.py`) e os testes
  mudam juntos, como foi feito aqui.
