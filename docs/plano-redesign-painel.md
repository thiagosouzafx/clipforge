# Clipforge · Plano de redesign do painel de revisão

## 1. O que está errado hoje
O painel foi desenhado como um "mini editor de vídeo". Mas o trabalho real que você faz nele é **aprovar um lote de cortes que a IA já montou**. Por isso, a tela atual atrapalha:

1. **Pede aprovação sem mostrar o motivo do corte.** Não aparecem hook, ideia central, pareceres A/B/C, voz do destaque nem o texto do trecho. Você aprova sem saber por que aquele corte existe.
2. **Não há visão do lote.** O corte é selecionado em dois lugares (dropdown e faixa de cartões), e não existe um "3 de 9 aprovados" nem um "próximo".
3. **A prévia real (9:16 com hook e legenda) só aparece na fase Visual.** Na fase Corte, a legenda fica por cima do vídeo 16:9 e você não vê o que vai ser publicado.
4. **Estilo:** as miniaturas são pequenas e não têm nome, e aparecem opções que não se aplicam ao corte.
5. **Ruído visual:** o cabeçalho muda de altura entre as abas, a faixa de legenda na timeline é ilegível, e há três "fases" quando o fluxo real tem uma decisão.
6. **A prévia é uma aproximação.** O painel imita o Remotion em HTML/CSS. O que você vê não é o que o render entrega.

## 2. Princípio do novo painel
**Uma tela, uma decisão por corte, o lote sempre visível.** É o modelo de ferramentas de review como Frame.io, e não de um editor como o Premiere. Editar fica como exceção, a um clique.

```
┌──────────────┬──────────────────────────────┬─────────────────────────┐
│ LOTE  4/9 ✓  │                              │ EDITORIAL               │
│ ● 01 Futuro  │       PLAYER 9:16 REAL       │ Hook: "O futuro de..."  │
│ ✓ 02 Levanta │   (mesma composição Remotion │ Ideia: ...              │
│ ◐ 03 Machado │    do render final)          │ A ✓  B ✓ ajustou borda  │
│ ○ 04 Grite   │                              │ C ✓                     │
│ ...          │                              │ Destaque: narrador      │
│              │                              ├─────────────────────────┤
│ [Renderizar  │                              │ ESTILO (presets grandes │
│  aprovados]  │                              │  com nome, 1 clique)    │
├──────────────┴──────────────────────────────┴─────────────────────────┤
│ TRANSCRIÇÃO DO TRECHO (clique na palavra = borda)  ▁▃▅▇▅▃ waveform    │
├───────────────────────────────────────────────────────────────────────┤
│  [A] Aprovar e próximo   [N] Pedir ajuste (nota)   [X] Descartar       │
└───────────────────────────────────────────────────────────────────────┘
```

- **Coluna Lote:** status por corte (pendente, aprovado, ajuste pedido, renderizado) e progresso. O botão "Renderizar aprovados" sai do chat e passa a ficar aqui.
- **Player:** o `@remotion/player` roda a mesma composição `ClipForge-Shortform-9x16` usada no render. O que você aprova é exatamente o que sai.
- **Inspector:** em cima, o editorial (o porquê do corte); embaixo, o estilo (hook, legenda, ênfases), com troca ao vivo.
- **Transcrição clicável no lugar da timeline de vídeo:** para ajustar a borda você clica na palavra, como no Descript. O snap acústico continua automático. A timeline de waveform vira uma faixa fina de apoio.
- **Pedir ajuste:** uma nota em texto livre, que vira `ajustes` no job. O `clipforge next` entrega isso à LLM, que corrige, e o corte volta para a fila.
- **Teclado:** `A` aprova e vai para o próximo, `N` abre a nota, `J/K/L` controlam o player, `←/→` trocam de corte, `X` descarta. Dá para aprovar um lote de 9 em poucos minutos.

## 3. Design system
**Recomendação: shadcn/ui (Radix + Tailwind v4), tema escuro próprio, com densidade de ferramenta profissional.**
- É o mesmo stack do OpenCut, um editor de vídeo open source. Os componentes que mais importam aqui (painéis redimensionáveis, sidebar, tabs, tooltips e atalhos) já vêm prontos.
- React é o mesmo do Remotion, então o player real entra sem gambiarra.
- O código fica no repositório, sem dependência de serviço externo, e isso é portável.

**Direção visual, para fugir do "AI slop":**
- Referência: o estilo Linear no Refero ("midnight precision instrument"). Fundo grafite neutro e não preto puro, uma única cor de acento (âmbar, combinando com a etiqueta da IVP), e o verde só para "aprovado".
- O vídeo é a estrela. A UI fica neutra e baixa, para não competir com as cores do corte.
- Tipografia: Inter (já está em `public/fonts`) em 13–14 px, números tabulares nos timecodes.
- **Proibido:** gradientes roxos, glassmorphism, glow, emojis em botão, card dentro de card, ícones decorativos e textos de marketing.
- O Refero fornece um DESIGN.md por estilo. A ideia é gerar o nosso `DESIGN.md` (tokens de cor, espaçamento e tipografia) a partir do estilo Linear, ajustado. Qualquer harness (Claude, Codex, Antigravity) lê esse arquivo e mantém a UI consistente.

## 4. Ajustes no sistema
1. **API do painel:** o servidor Python continua. Ganha um `GET /api/batch`, que devolve o lote inteiro em um JSON, com editorial, pareceres, status e props da composição. Os endpoints atuais (aplicar corte, estilo, aprovar, renderizar) são reaproveitados.
2. **Front novo em `panel/`** (Vite + React + TS). Ele compila para `assets/preview/`, e o Python serve os arquivos estáticos como hoje. Não precisa de Node rodando para usar o painel.
3. **`clipforge next` abre o painel sozinho** na fase de aprovação, desanexado e sem refazer as prévias que já existem. O ganho de 15 min para 4 s já foi confirmado hoje.
4. **Notas de ajuste viram trabalho da LLM:** o `next` passa a ter a fase "ajustes pedidos", que lê só as notas e o trecho afetado.
5. **UTF-8 em todas as gravações**, para que acentos quebrados como os de hoje não voltem.
6. **Prévia única:** as prévias aproximadas em HTML e os MP4 de prévia saem, e entra o Remotion Player. Isso também elimina a geração de `cut.mp4` por corte.

## 5. Entrega em fases
| Fase | Conteúdo | Valor |
|---|---|---|
| 1 | Layout novo, coluna do lote, inspector editorial, aprovar/ajuste/descartar, atalhos, "Renderizar aprovados" | Aprovação rápida e informada (o maior ganho) |
| 2 | Remotion Player 9:16 real e seletor de estilo com troca ao vivo | O que você vê é o que sai |
| 3 | Ajuste de borda pela transcrição clicável, com waveform de apoio | Edição fina sem timeline confusa |

Antes de codar, o próximo passo é um **protótipo visual clicável** da tela (Fase 1), para você aprovar o visual.

Fontes: [Refero Styles](https://styles.refero.design/) · [OpenCut UI (shadcn)](https://deepwiki.com/OpenCut-app/OpenCut/3-ui-component-library) · [Linear design system](https://open-design.ai/plugins/design-system-linear-app/)
