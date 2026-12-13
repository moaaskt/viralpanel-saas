# ADR 0006 — Vídeo fiel ao roteiro com custo zero: prompts pro Flow + clipes gerados + b-roll grátis

- **Status:** proposto (decisão do Moacir, 12/12/2026 ~23:59 — "quero gastar nada com isso")
- **Data:** 2026-12-13
- **Branch:** `feature/saas-flow-prompts-free-broll` (a partir de `fix/saas-test-video-motion-coherence`, NÃO mergida)

## Contexto

O vídeo de teste do nicho memes ("Me at the zoo", Telegram msg 3717)
melhorou com a correção da rodada 2 (movimento real via zoompan,
coerência por título, legenda/avatar no padrão do gato 12/12) — mas o
Moacir rejeitou: as cenas do meio não fazem jus ao roteiro (máquina
steampunk durante "Jawed Karim", cachoeira durante "elephants at the
zoo", besouro durante "elephant trunk", desenho Heffer Wolfe durante
"biggest television") e o número do roteiro estava errado ("mais de
cinquenta horas enviadas por minuto" — o real é 500+/min). Causa raiz:
sem chaves Pexels/Pixabay, o b-roll vem só do Wikimedia Commons, que
não tem footage de Jawed Karim, do zoológico de 2005 nem do YouTube.
A automação via API do Veo foi descartada por custo (US$ ~5–25 por
vídeo, fora o orçamento). O Moacir tem Google AI Pro (créditos do
Flow para uso manual) e não vai gastar nada a mais com geração.

## Decisão

Duas frentes, as duas grátis, implementadas juntas:

1. **Prompts de vídeo para o Flow + entrada de clipes gerados.**
   - O roteirista (`src/viralpanel/prompts/zunto_scriptwriter.md`,
     herdado por todos os nichos) devolve por cena um
     `video_prompt_en` concreto e filmável, estilo UGC 2D selfie
     (fotorealista, vertical 9:16, assunto + ação + câmera +
     cenário, sem texto na tela), e uma `character_reference` curta
     repetida em todas as cenas do mesmo vídeo (mesmo
     personagem/animal). O `visual_query_en` continua existindo
     para o fallback de b-roll.
   - A exportação fica em `scripting/flow_prompts.py`
     (`compose_video_prompt`, `build_flow_prompts`,
     `render_flow_prompts_text`): cada prompt sai limpo (só a cena) e
     a `character_reference` vai separada, em campo próprio, para
     colar no Flow junto com o prompt como segunda peça; prompt vazio
     nunca acontece (deriva padrão do `visual_query_en`). Correção
     13/12/2026 (prévia "Me at the zoo", msgs 3718–3720): a referência
     era prefixada em cada prompt e o roteirista escrevia "A energetic"
     em vez de "An energetic" — hoje o prompt do roteirista proíbe
     repetir a referência dentro do `video_prompt_en`, o corretor de
     artigo `a`/`an` atua na validação do schema e na exportação, e a
     referência é recuperada do prefixo comum dos prompts quando o
     roteirista não a devolve separada.
   - O pipeline aceita uma pasta de clipes pré-gerados
     (`scene-00.mp4`, `scene-01.mp4`, ... — `generated_clips_dir`,
     `src/viralpanel/broll/generated.py`) e usa cada clipe como o
     visual da cena, com a mesma montagem (narração Edge-TTS,
     legenda, avatar). O clipe gerado é checado ANTES da cascata
     de b-roll.
   - O validador de clipes é fail-closed: retrato, duração mínima
     1 s, movimento (diferença média entre quadros ≥ 1,0, mesma
     régua do validador V6) e sem texto embutido persistente
     (RapidOCR nos quadros de 25% e 75%; texto nos dois frames =
     reprova, num só = aviso). Falha técnica (ffprobe/OCR
     indisponível) reprova o clipe. Clipe reprovado cai para o
     b-roll ou para o avatar naquela cena — nunca publica clipe ruim.
   - Fluxo completo: prompts → gerar no Flow (manual, créditos
     do Google AI Pro) → baixar os clipes → pasta de entrada →
     pipeline monta.
2. **B-roll de vídeo grátis no Pexels e no Pixabay.** Os provedores
   já existiam (`broll/providers/stock.py`) e estão ligados na
   cascata (Pexels → Pixabay → Wikimedia). As chaves são gratuitas,
   sem cartão (Pexels: conta free → pexels.com/api, 200 req/hora,
   20.000/mês; Pixabay: conta free → pixabay.com/api/docs, 100
   req/60 s), lidas de `PEXELS_API_KEY`/`PIXABAY_API_KEY` — só o
   Moacir pode criar. **Sem chaves, o código funciona igual:**
   os provedores reportam `available=False` e a cascata usa só o
   Wikimedia Commons; isso é registrado no QA de cada prévia
   (`preview.json`: `broll_providers`).

## Consequências

- **Positivo:** o vídeo pode ser fiel ao roteiro sem custo (Flow
  manual com os créditos que ele já tem + b-roll de vídeo real
  grátis); o roteiro passa a carregar o prompt de geração como
  dado de primeira classe, reaproveitável por qualquer provedor
  de geração futuro; o validador impede que clipe ruim chegue à
  prévia.
- **Negativo / limitação honesta:** a geração no Flow é manual —
  o pipeline não gasta os créditos do Pro sozinho, então o fluxo
  não é 100% automático enquanto os clipes não estiverem na pasta
  de entrada. Sem as chaves Pexels/Pixabay, o b-roll automático
  continua só no Wikimedia (best-effort com score + porta do
  validador).
- **Guarda de fato:** o E2E do teste "Me at the zoo" exige que a
  narração contenha "500" (ou "quinhentas") e não contenha
  "cinquenta horas" — tentativa que viola é descartada e refeita,
  nunca remendada à mão.
- **QA antes do envio:** o E2E ganhou `--no-telegram` (gera o
  vídeo + `preview.json` sem enviar) e
  `scripts/send_e2e_preview.py` envia a prévia só depois da
  conferência dos quadros.
- **Testes:** `tests/test_video_prompts.py` e
  `tests/test_generated_clips.py` (21 testes novos). Suíte sem
  regressão (baseline 643 passed / 2 skipped).
