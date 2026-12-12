# Fase 1B — Vídeo animado (V1–V7)

Plano: `~/workspace/user/files/ViralPanel_SaaS_plano_de_correc_o_es_e_evoluc_a_o.md`,
seção "P0: o vídeo final precisa ser animado". Branch: `fase-1b-video-animado`.

## V1 — Diagnóstico: por que saía imagem estática

O layout `reaction` (`config/channels/zunto.yaml`, `layout: reaction`)
precisa de um vídeo-fonte real em `storage/runs/<run>/source/source.mp4`.
Quando ele não existe, o estúdio cai no `full_avatar` — e o próprio
`studio/renderer.py` documenta esse layout como "nenhum frame do vídeo-fonte
entra": fundo preto da marca, mascote no centro e legenda por cima.

O vídeo-fonte não existia porque:

1. O vídeo garimpado é descartado quando tem marca d'água ou legenda
   embutida (portão visual), e a recriação da cena não tinha provedor.
2. Sem fonte e sem fallback, `StudioService._ensure_source_video` fabricava
   um quadro cinza de 360x640 como placeholder — um quadro parado esticado
   pela duração da narração.
3. O roteiro já trazia `facts[].scene`, mas nada transformava a descrição
   em imagem ou vídeo.

## A cascata (V2–V7)

Para cada cena, a esteira tenta, nesta ordem:

1. **Banco de vídeos gratuito** (V3): Pexels primeiro, Pixabay de reserva.
   Chaves só em variável de ambiente, cache 24h, download local, 429 com
   espera e nova tentativa.
2. **Geração por IA** (V4): Gemini Omni Flash, só gancho e cenas-chave,
   com teto de custo. Orçamento padrão **zero** — com orçamento zero,
   nenhuma chamada paga acontece.
3. **Foto com movimento** (V5): foto de banco com zoom/pan em FFmpeg
   (`zoompan`). Nunca um quadro parado.

Depois monta o vídeo 1080x1920 com cortes a cada 2–4s (V6), valida
(≥6 clipes distintos, nenhum plano parado > 4s, legenda na área segura) e
grava em `run_metadata` a origem de cada clipe e o custo estimado (V7).
O resultado vira o `source.mp4` real que o layout `reaction` já espera.

O `full_avatar` fica só como emergência e dispara alerta no Telegram
(`TelegramNotifier.notify_full_avatar_fallback`). Nunca silencioso.

## Regras duras

- Nenhuma chave real de API no código, em teste ou em commit. Chaves só
  em variável de ambiente.
- Orçamento de IA padrão zero: sem orçamento configurado, nada pago é
  chamado — nem por engano.
- Nenhum vídeo real é publicado por esta fase: só montagem e validação
  locais, com prévia via Telegram quando o pipeline rodar.
