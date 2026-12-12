# ADR 0004 — Modelo padrão da Groq: openai/gpt-oss-120b

- **Status:** aceito (decisão do Moacir, 12/12/2026)
- **Data:** 2026-12-12
- **Contexto:** o `llama-3.3-70b-versatile` foi aposentado pela Groq em
  16/08/2026 para tiers gratuitos e retornava HTTP 404
  `model_not_found` em todas as execuções do E2E de 12/12/2026. O
  pipeline tratava a falha como `unverified` (fail-safe), mas o
  sistema ficava sem verificação cruzada do fato — quebrado em
  silêncio.

## Decisão

1. O modelo padrão passa a ser **`openai/gpt-oss-120b`**, o substituto
   recomendado pela Groq — o mesmo que o `.env` de produção do Moacir
   já trazia em `GROQ_MODEL`.
2. O padrão vive no código (`config.py` e o fallback em
   `scripting/gemini.py`), não só na variável de ambiente: sem
   `GROQ_MODEL` definido, o sistema usa o substituto.
3. Verificado ao vivo em 12/12/2026 com a chave do Moacir: HTTP 200,
   modelo `openai/gpt-oss-120b`, 87 tokens numa chamada de teste
   (a resposta veio vazia porque o teto de 10 tokens foi gasto com
   reasoning — o modelo respondeu, não falhou).
4. Um teste (`test_fase456_groq_model.py`) garante que o modelo
   aposentado não volta como valor de código.

## Consequências

- A verificação cruzada do fato volta a funcionar (Groq como segundo
  provedor do roteirista).
- Se a Groq aposentar este modelo também, o sintoma volta a ser 404 —
  o próximo passo então é trocar o padrão de novo (e o teste acima
  força a decisão explícita).
