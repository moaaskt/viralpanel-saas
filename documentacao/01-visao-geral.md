# 01 — Visão geral

## Objetivo

Transformar o ViralPanel, que hoje só sabe fazer um canal (o Zunto,
de curiosidades), numa plataforma SaaS de vídeos virais por nicho:
o usuário escolhe o nicho e o sistema faz o resto com a cara daquele
nicho.

## O que muda para o usuário

| Antes (ViralPanel original) | Depois (ViralPanel SaaS) |
|---|---|
| 1 canal fixo: Zunto / curiosidades | 9 nichos escolhíveis |
| Nicho, voz e cores fixos no código | Nicho escolhido num botão (front-end) ou `--niche` (CLI) |
| Vídeo feito à mão pelo editor | Esteira cria o vídeo do nicho escolhido |
| Publicação por rede, caso a caso | Publicação e histórico por nicho no painel |

## O que cada nicho personaliza

Decisão do Moacir (11/12/2026), ampliada no mesmo dia:

1. **Tema** — o que a garimpagem busca (tópicos, hashtags, buscas).
2. **Tom da voz** — o tom da narração e do roteiro.
3. **Cor da legenda** — a cor de destaque da legenda (palavra-chave).
4. **Avatar** — imagem, tamanho, posição, cor e largura da borda.
5. **Legenda** — fonte, tamanho, cor do texto, cor de fundo e posição.

Tudo o que o nicho não define usa o **padrão v8 do Zunto** como
fallback: avatar 262px embaixo à direita, borda 6px `#FFD400`;
legenda Montserrat Bold 44px, texto branco, fundo preto, embaixo à
esquerda, base y=1570, no máximo 2 linhas por cartão.

## O que NÃO é SaaS (ainda)

- 🔄 **Login multi-usuário, isolamento de contas, cobrança e planos:**
  implementados na branch `fase-2-3-seguranca-multitenant` (S1–S4,
  M1–M3: JWT, tenants, canais, conexões com token criptografado),
  mas **não mergeados** em `feature/nichos-saas`. Na branch principal
  do SaaS continua valendo: um único dono/uma única conta por rede.
  Cobrança não existe em nenhuma branch.
- 🔄 **Edição de nicho pelo front-end:** implementada na mesma
  branch (M4: tabela `niches` semeada do YAML, CRUD na API e na
  tela), mas também **não mergeada**. Na branch principal, os
  nichos continuam definidos em `config/niches.yaml`.
- ⏳ **Seletor de nicho em produção:** a página existe no front-end
  (ver `05-frontend.md`), mas ainda está em validação.

> ⚠️ **Correção (D7):** versões anteriores desta documentação
> diziam que "a base (nicho = perfil de canal) já está pronta".
> Não estava: não havia entidade canal nem credenciais por canal.
> O canal e as conexões por canal só passam a existir com a
> branch `fase-2-3-seguranca-multitenant` (M1/M2), mergida em
> `feature/nichos-saas` em 12/12/2026 (migrations 005–008; ver
> `10-plano-claude-estado.md`).

## Princípios

- O Zunto não muda: o nicho `curiosidades` reproduz exatamente o que
  já funciona.
- Nada publica sem aprovação do Moacir para o vídeo exato.
- Cada mudança vai numa branch e é testada antes de ir para a
  `developer`/`master`.
- O ViralPanel original fica intacto, no repo dele.
