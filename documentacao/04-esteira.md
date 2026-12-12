# 04 — Esteira (pipeline)

A esteira é o ciclo completo: garimpar → roteirizar → narrar →
renderizar → validar → prévia → aprovar → publicar → registrar.
Ela roda por nicho: `run-pipeline --niche <id>` ou pelo botão na
página de nichos do front-end.

## 1. Garimpagem (Discovery)

- **Código:** `src/viralpanel/discovery/` — `service.py`
  (`DiscoveryService`, `collect_and_rank()`,
  `select_best_candidate()`, `run_discovery_cycle()`),
  `tiktok.py` (scraper do TikTok), `scoring.py` e
  `config/scoring.yaml`.
- **Por nicho:** `DiscoveryService(niche=...)` usa as hashtags e
  buscas do nicho escolhido em vez das globais. Sem nicho, usa o
  Zunto (curiosidades).
- **Regra:** usa o vídeo garimpado só se não tiver marca d'água nem
  legenda embutida; senão, recria o vídeo.
- **Bloqueio conhecido:** a garimpagem do TikTok precisa dos cookies
  de sessão do tiktok.com, que ainda não foram exportados (ver
  `07-tokens-apis-bloqueios.md`). Sem eles, a descoberta é limitada.

## 2. Roteiro (Scripting)

- **Código:** `src/viralpanel/scripting/` — `gemini.py`
  (Gemini 2.5 Flash, `persona_for_niche()`),
  `zunto.py`, `service.py`; `ChannelProfile.from_niche()` e
  `load_niche_profile()` em `src/viralpanel/profiles/`.
- **Por nicho:** o roteiro usa o tema e o tom da voz do nicho. A
  persona-base continua genérica, sem o “ZUNTO!” fixo no prompt.
- **Regras do Zunto (valem para todos os nichos):** verificar o fato
  numa fonte confiável antes de gerar; terminar com uma pergunta ao
  público; 1 fato por vídeo (lista de 5 só de vez em quando, por
  decisão do Moacir/Coragem).

## 3. Narração (voz)

- **Código:** `src/viralpanel/studio/voice.py`, `edge_ws.py`.
- **Voz padrão:** a voz original do ViralPanel (narrador do vídeo da
  tartaruga). Edge-TTS (`pt-BR-AntonioNeural`) é usado em partes do
  fluxo e tem apresentado 403 intermitente — ver bloqueios.
- **Por nicho:** o tom da voz do nicho guia a narração; a voz em si
  continua a padrão, salvo decisão futura do Moacir.

## 4. Renderização (Studio)

- **Código:** `src/viralpanel/studio/` — `renderer.py`,
  `subtitles.py`, `avatar.py`, `validator.py`, `inspection.py`,
  `service.py`.
- **Padrão v8 (base para todos os nichos):** 1080x1920, avatar 262px
  embaixo à direita, legenda caixa preta embaixo à esquerda, base
  y=1570, Montserrat Bold 44px, texto branco, palavra-chave na cor
  do nicho, no máximo 2 linhas por cartão, cartões por frase, sem
  gancho no topo, sem legenda dupla.
- **Por nicho:** a cor da legenda vem do nicho
  (`highlight_color`); avatar e legenda personalizáveis quando o
  nicho define (amostra: animais).
- **Validação:** antes de qualquer prévia, o vídeo é conferido
  quadro a quadro (legenda, avatar, pausas, silêncio no final).

## 5. Prévia e aprovação

- Prévia vai para o **Telegram** do Moacir (bot do ViralPanel) e
  para a pasta do Google Drive “Zunto — Vídeos para análise”, para
  o Coragem analisar e atualizar o documento-ponte.
- **Nada publica sem a aprovação do Moacir para o vídeo exato.**

## 6. Publicação

- **Código:** `src/viralpanel/publishing/` — `service.py`
  (`PublishingService.publish_asset()`), `tiktok.py`,
  `youtube.py`, `facebook.py`, `instagram.py`, `metadata.py`,
  `record.py`.
- **Como publica:** YouTube agenda nativamente (`publishAt`);
  Facebook agenda nativamente; TikTok não aceita agendar pela API —
  usa disparo programado na hora exata
  (`scripts/publish_tiktok_slot.py`); Instagram é manual pelo Moacir.
- **Registo:** cada publicação (ou tentativa) é registada em
  `publications` — ver `06-publicacoes.md`.

## 7. Disparo

- **CLI:** `python -m viralpanel.cli run-pipeline --niche <id>` e
  `python -m viralpanel.cli niches`.
- **API:** disparo da esteira com `{"niche": "<id>"}`.
- **Front-end:** botão “Rodar esteira” na página de nichos.
- **Agendamento:** Celery Beat / cron para os horários de cada
  nicho; a trava é por nicho e por dia.
