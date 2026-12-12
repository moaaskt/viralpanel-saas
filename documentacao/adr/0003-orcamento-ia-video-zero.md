# ADR 0003 — Orçamento de IA de vídeo continua zero (V4)

- **Status:** aceito (decisão do Moacir, 12/12/2026)
- **Data:** 2026-12-12
- **Contexto:** o plano (V4) previa geração por IA (Gemini Omni Flash)
  como complemento do banco gratuito, com teto de custo por vídeo e por
  dia — e o orçamento por vídeo era decisão do dono do produto.

## Decisão

1. **O orçamento continua zero** (`BROLL_BUDGET_PER_VIDEO_USD=0` e
   `BROLL_BUDGET_PER_DAY_USD=0`): nenhuma chamada paga de geração de
   vídeo acontece, em nenhum nicho.
2. O `OmniProvider` já recusa gerar sem orçamento (verificado por
   teste em `test_broll_v4_omni.py`); a cascata cai para foto com
   movimento (V5) quando o banco não cobre a cena.
3. O endpoint/modelo do Gemini Omni **nunca foi validado ao vivo**
   (sem chave, sem gasto): antes do primeiro uso pago, revalidar
   modelo e endpoint no AI Studio — a Google já descontinuou um modelo
   de vídeo antes (Veo 3.1, 22/10/2026).
4. Quando o Moacir liberar um valor, ele define o teto por vídeo e por
   dia; esta ADR é revisada com os números.

## Consequências

- Custo zero garantido por construção (não por promessa): o provedor
  nem é chamado com orçamento zero.
- Vídeos 100% de banco licenciado + foto com movimento; o gancho
  gerado por IA fica indisponível até a liberação.
