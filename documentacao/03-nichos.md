# 03 — Nichos

## Onde os nichos vivem

- **Definição:** `config/niches.yaml` — os 9 nichos, cada um com
  tema (tópicos, hashtags, buscas), tom da voz, cor da legenda e,
  quando definido, avatar e legenda.
- **Código:** `src/viralpanel/niches.py` — `Niche`, `NicheAvatar`,
  `NicheLegenda`, `load_niches()`, `get_niche()` (falha clara para
  nicho desconhecido), `highlight_color_for_niche()`,
  `avatar_for_niche()`, `legenda_for_niche()`. Cor inválida falha
  na validação (tem que ser hexadecimal).
- **API:** `GET /api/niches` e `GET /api/niches/{niche_id}`
  (prefixo `/api` — ver correção D1 em `02-arquitetura.md`).
- **CLI:** `viralpanel niches` lista os 9; `run-pipeline --niche <id>`
  roda a esteira daquele nicho.
- **Testes:** `tests/test_niches.py` e `tests/test_niches_api.py`.

## Os 9 nichos

| Nicho | Tom da voz | Cor da legenda | Estado |
|---|---|---|---|
| curiosidades (Zunto) | rápido, surpreso, divertido | `#FFD400` | ✅ Pronto — é o que já funciona |
| natureza | calmo, contemplativo, admirado | `#22C55E` | ✅ Definido |
| animais | carinhoso, divertido, apaixonado por animais | `#FB923C` | ✅ Definido + **amostra** de avatar/legenda |
| finanças | direto, sério, didático | `#059669` | ✅ Definido |
| motivação | inspirador, firme, encorajador | `#F59E0B` | ✅ Definido |
| tecnologia | curioso, moderno, empolgado | `#3B82F6` | ✅ Definido |
| inteligência artificial | futurista, curioso, empolgado | `#8B5CF6` | ✅ Definido |
| programação | técnico, direto, leve, humor de dev | `#84CC16` | ✅ Definido |
| memes | zueiro, rápido, engraçado | `#EC4899` | ✅ Definido |

Temas (tópicos/hashtags/buscas) de cada nicho estão em
`config/niches.yaml` — por exemplo, curiosidades busca
“curiosidades que você não sabia”, animais busca “curiosidades sobre
animais” e “fatos incríveis sobre cães e gatos”, finanças busca
“curiosidades sobre dinheiro e finanças”.

## O que cada nicho personaliza

- **Tema:** `tema.topicos`, `tema.hashtags`, `tema.buscas` — usados
  pela garimpagem (`DiscoveryService(niche=...)`) e pelo roteiro.
- **Tom da voz:** `tom_da_voz` — vai para o roteiro/persona
  (`persona_for_niche()` no Gemini) e para a narração.
- **Cor da legenda:** `cor_da_legenda` — cor do texto da legenda
  inteiro (desde 12/12/2026 o texto é todo na cor do nicho, não só
  a palavra-chave — o karaokê continua existindo como timing, mas
  não muda mais a cor), aplicada no cabeçalho ASS
  (`SubtitleJobConfig.highlight_color`).
- **Avatar (amostra no nicho animais):** imagem (null = usa a do
  Zunto), tamanho 165, posição inferior-direita (x=775, y=1620,
  tipo marca d'água), borda na cor do nicho (`#FB923C`), largura 6.
  Implementado em `niches.py`
  (`NicheAvatar`, `to_avatar_kwargs()`). ⚠️ **Correção (D5):** na
  branch principal `feature/nichos-saas`, só existiam as classes e
  a validação — a esteira só repassava `highlight_color`. A
  ligação de fato à esteira foi feita na Fase 1 (B2, branch
  `fase-1-correcoes`, `StudioService` recebe o nicho e deriva
  `AvatarConfig`/`SubtitleJobConfig`), mergida em
  `feature/nichos-saas` em 12/12/2026.
- **Legenda (amostra no nicho animais):** fonte Montserrat, tamanho
  58, texto na cor do nicho (`#FB923C`), borda preta 8px, SEM caixa/
  fundo, posição inferior-esquerda, base y=1660. Implementado em
  `niches.py` (`NicheLegenda`,
  `ass_margins()`). Mesma ressalva da D5 acima: ligado à esteira
  só na branch da Fase 1.

## Fallback

Tudo o que o nicho não define usa o padrão do Zunto (12/12/2026,
substitui o v8): avatar 165px embaixo à direita (x=775, y=1620),
borda 6px `#FFD400`; legenda Montserrat Bold 58px, texto amarelo
`#FFD400` com borda preta 8px e sem caixa, embaixo à esquerda,
base y=1660, no máximo 2 linhas por cartão. O nicho `curiosidades`
reproduz exatamente esse padrão. O padrão v8 antigo (avatar 262px,
legenda 44px, texto branco, caixa preta, base y=1570) foi aposentado
em 12/12/2026 — o código (`branding.py`, `subtitles.py`,
`niches.py`) e os testes foram atualizados juntos (branch
`fix/saas-test-video-motion-coherence`).

## Vídeo de amostra

✅ **Pronto:** vídeo de amostra do nicho animais, com avatar e
legenda personalizados no estilo junto (o vídeo do gato, borda do
avatar laranja `#FB923C`, palavra-chave da legenda laranja),
conferido quadro a quadro e enviado como prévia no Telegram
(texto 3605, vídeo 3606, título 3607) e na pasta do Drive
“Zunto — Vídeos para análise”. Não publicado.
