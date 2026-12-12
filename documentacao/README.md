# Documentação — ViralPanel SaaS

> **Projeto:** ViralPanel SaaS — fork SaaS do ViralPanel original
> **Repo:** https://github.com/moaaskt/viralpanel-saas
> **Branch de implementação:** `feature/nichos-saas`
> **ViralPanel original:** https://github.com/moaaskt/viralpanel — fica **intacto**, nada é alterado lá.
> **Última atualização desta documentação:** 12/12/2026

## O que é

O ViralPanel SaaS é o ViralPanel transformado numa plataforma de vídeos
virais por nicho. O usuário escolhe um nicho (curiosidades, animais,
finanças, memes…) e o sistema garimpa vídeos virais daquele nicho,
cria o roteiro, renderiza o vídeo e publica — tudo com a cara daquele
nicho: tema, tom da voz e cor da legenda (e, como amostra, avatar e
legenda personalizáveis no nicho animais).

O nicho **curiosidades é o Zunto** (perfil nº 1): ele reproduz exatamente
o que já funciona hoje, com o padrão final v8 de legenda/avatar. Os
outros 8 nichos copiam esse padrão e mudam só o que o nicho define.

## Índice

| Arquivo | Assunto |
|---|---|
| `01-visao-geral.md` | Objetivo, o que é SaaS aqui, o que muda para o usuário |
| `02-arquitetura.md` | Back-end, front-end, banco, fila, esteira |
| `03-nichos.md` | Os 9 nichos e o que cada um personaliza |
| `04-esteira.md` | Garimpagem, roteiro, renderização, publicação |
| `05-frontend.md` | Telas, botões, UX do SaaS |
| `06-publicacoes.md` | Publicações e histórico |
| `07-tokens-apis-bloqueios.md` | Tokens, APIs e bloqueios conhecidos |
| `08-como-rodar-e-testar.md` | Como rodar, testar e contribuir |
| `09-cronograma.md` | O que já foi feito e o que falta |

## Como ler os estados

- ✅ **Pronto** — existe no código, testado.
- 🔄 **Em andamento** — existe em parte ou está sendo feito agora.
- ⏳ **Falta** — ainda não foi feito.

## Regra de ouro

Nada publica sem a aprovação do Moacir para o vídeo exato. Prévias vão
para o Telegram dele e para a pasta do Google Drive
“Zunto — Vídeos para análise”, para o Coragem analisar. O sistema só
publica depois de aprovado.
