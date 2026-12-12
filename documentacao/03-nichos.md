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
- **API:** `GET /niches` e `GET /niches/{niche_id}`.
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
- **Cor da legenda:** `cor_da_legenda` — cor de destaque da legenda
  (palavra-chave), aplicada no cabeçalho ASS e na palavra de destaque
  (`SubtitleJobConfig.highlight_color`).
- **Avatar (amostra no nicho animais):** imagem (null = usa a do
  Zunto), tamanho 262, posição inferior-direita, borda na cor do
  nicho (`#FB923C`), largura 6. Implementado em `niches.py`
  (`NicheAvatar`, `to_avatar_kwargs()`).
- **Legenda (amostra no nicho animais):** fonte Montserrat, tamanho
  44, texto branco `#FFFFFF`, fundo preto `#000000`, posição
  inferior-esquerda. Implementado em `niches.py` (`NicheLegenda`,
  `ass_margins()`).

## Fallback

Tudo o que o nicho não define usa o padrão v8 do Zunto:
avatar 262px embaixo à direita, borda 6px `#FFD400`; legenda
Montserrat Bold 44px, texto branco, fundo preto, embaixo à esquerda,
base y=1570, no máximo 2 linhas por cartão. O nicho `curiosidades`
reproduz exatamente esse padrão.

## Vídeo de amostra

🔄 **Em andamento:** um vídeo de amostra do nicho animais, com
avatar e legenda personalizados no estilo junto, para o Moacir ver
como fica. Ele é enviado como prévia no Telegram, não é publicado.
