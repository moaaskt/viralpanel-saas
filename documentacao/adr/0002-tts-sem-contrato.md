# ADR 0002 — Voz (TTS): Edge-TTS segue como único provedor ativo

- **Status:** aceito (decisão do Moacir, 12/12/2026)
- **Data:** 2026-12-12
- **Contexto:** o plano pedia contratar um TTS com SLA (ElevenLabs,
  Azure ou Google) porque o Edge-TTS usa um websocket não oficial e dá
  403 intermitente — comportamento esperado de uma API sem contrato.
  Contratar é gasto mensal, e o orçamento de IA de vídeo continua zero
  até o Moacir liberar valor.

## Decisão

1. **Nenhum provedor pago é contratado nesta fase.** O Edge-TTS
   continua como único provedor ativo (custo zero), com a cadeia de
   fallback interna que já existe (`FallbackVoiceSynthesizer`: XTTS
   local quando configurado → Edge direto → Edge via `edge-tts` →
   mock em modo mock).
2. `TTS_PROVIDER` só aceita `edge` ou `xtts`. Qualquer outro valor
   (`elevenlabs`, `azure`, `google`, ...) recusa a subida com erro
   claro — em vez de cair em silêncio no Edge fingindo que o provedor
   contratado está ativo. Quando o Moacir contratar um provedor, a
   implementação dele entra junto com o valor aceito aqui.
3. O 403 intermitente do Edge continua sendo tratado como falha
   transitória com retry/fallback dentro da cadeia (não é erro fatal
   da run).

## Consequências

- Custo zero mantido; a voz continua sendo a do Edge-TTS
  (`pt-BR-AntonioNeural`), que é a voz padrão do Zunto hoje.
- Se o Edge ficar indisponível por muito tempo, a run falha (com
  retry) em vez de publicar vídeo mudo — fail-closed, por desenho.
- A troca futura por um provedor contratado é um trabalho delimitado:
  um sintetizador novo na cadeia + o valor em `TTS_PROVIDER` + teste.
