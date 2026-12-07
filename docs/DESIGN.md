# ClipForge · DESIGN.md

Regras visuais do painel de revisão (`panel/`). Qualquer harness que mexer na UI segue este arquivo.
Os tokens vivem em `panel/src/index.css` (`@theme`); não crie cores fora desta lista.

## Princípio
O vídeo é a estrela. A UI é neutra, baixa e densa como uma ferramenta profissional (referência: Linear, Frame.io).
Uma tela, uma decisão por corte, o lote sempre visível.

## Cores
| Token | Valor | Uso |
|---|---|---|
| `bg` | `#111113` | Fundo da aplicação. Nunca preto puro. |
| `surface` | `#18181B` | Colunas, cabeçalho, barra inferior. |
| `surface-2` | `#1F1F23` | Item selecionado, hover, botões secundários. |
| `border` | `#2A2A30` | Todas as bordas e divisórias. |
| `fg` | `#EDEDEF` | Texto principal. |
| `muted` | `#8B8B94` | Texto secundário, rótulos, metadados. |
| `accent` | `#F5A524` | **Único acento.** Foco, seleção e ação primária. |
| `approved` | `#3FB950` | Só para "aprovado" / "renderizado". |
| `discarded` | `#F85149` | Só para "descartado" e erros. |
| `adjust` | `#58A6FF` | Só para "ajuste pedido". |
| `silence` | `#8B7CF6` | Só para silêncio removido (lacuna hachurada na linha do tempo, chip na transcrição). |
| `cut` | `#E86FA8` | Só para trecho removido à mão (hachura na linha do tempo, tachado na transcrição). |

Cor de status nunca vira decoração. Fora dos estados acima, use `fg`/`muted`.

## Tipografia
- Inter (`public/fonts/inter/Inter.ttf`, servida em `/fonts/inter/Inter.ttf`).
- UI em 13 px; títulos de corte 14 px semibold; rótulos e metadados 12 px; rótulos de seção 11 px maiúsculos, `tracking 0.06em`.
- `tabular-nums` em todo tempo, duração, contagem e progresso.

## Espaço e forma
- Grade de 4 px (Tailwind: 1 = 4 px). Padding de painel 16 px; linhas de lista 36 px; barra inferior 56 px; cabeçalho 40 px.
- Raio de 6 px em botões, cartões e o quadro do player (4 px em `kbd`).
- Separação por borda de 1 px, não por sombra.

## Componentes
- Botões: `primary` (âmbar, texto `bg`), `secondary` (`surface-2` + borda), `ghost`, `danger` (texto vermelho). Altura 32 px (28 px no `sm`).
- Atalho sempre visível no botão com `<Kbd>`.
- Cartões de preset: miniatura de 64 px + nome; selecionado = borda âmbar. Use a amostra Remotion de `review-samples` quando existir.
- Ícones: Lucide, 14–16 px, só onde transmitem estado ou ação (status, play, navegação).

## Proibido
Gradientes, glassmorphism, glow, sombras grandes, emoji em botão, card dentro de card, ícones decorativos,
textos de marketing, mais de um acento, preto puro (`#000`) fora da área do vídeo.

## Layout
```
┌ cabeçalho 40px ──────────────────────────────────────────────── Editor antigo ↗ ┐
│ Lote 260px         │ Player 9:16 (Remotion, mesma composição │ Inspector 380px     │
│ status + progresso │ do render) + timecode                   │ Editorial           │
│                    ├─────────────────────────────────────────┤ Estilo: legenda,    │
│ Renderizar         │ Transcrição clicável + waveform fina    │ hook, efeitos, capa │
├ barra 56px: ‹ 3 de 9 › status · Descartar X · Pedir ajuste à IA N · Aprovar A · Renderizar ┤
```
Atalhos: `A` aprovar e próximo, `N` nota para a IA, `X` descartar/restaurar, `J/K/L` player, `←/→` corte.
Na transcrição, com palavra selecionada: `I` início aqui, `O` fim aqui, `E` ênfase, `Del` remover/restaurar trecho.
Palavras: mantidas em `fg`; removidas (silêncio ou manual) riscadas em `muted`; fora das bordas em `muted` a 50%; ênfase sublinhada.
Status "Editado, aguardando aprovação" usa ícone de lápis em `fg` (sem cor de status).

### Inspector · abas
O inspector é dividido por objeto, uma aba de cada vez (a aba escolhida fica salva): **Corte** (editorial, pareceres, capa),
**Legenda** (estilo, texto, frase em destaque), **Hook** (estilo e texto do hook, visual, posição, pill) e **Movimento**
(zoom de ênfase e efeitos). Desfazer/refazer ficam como ícones ao lado das abas; "Usar em todos os cortes" e
"Salvar como padrão" ficam num rodapé fixo do inspector (ações raras, longe do trabalho do dia a dia).
- Mesclagem (blend mode) por parte: hook (linhas / linha em destaque), legenda (palavras / ênfase) e frase (frase / ênfase).
- Frase em destaque: na transcrição, selecione e aperte `F`; a frase sai da legenda e entra com o estilo da seção
  "Frase em destaque" (alinhamento com justificado, palavras por linha, tamanho, altura, cor, fontes, efeitos e mesclagem).
  Na transcrição, fundo `fg` a 10%. Enquanto a frase está na tela, a legenda normal some (a linha anterior quebra antes
  da frase). "Posição" recolhível como a da legenda (âncora, altura, alinhar, palavras por linha, tamanho; arrastável no player).
- Capa (aba Corte): frame, "Imagem" (zoom, horizontal, vertical, degradê; com "Ver capa" ligado, arrastar na prévia move
  e rolar dá zoom, sem nunca descobrir a borda) e "Texto" com os ajustes do hook. Sem ajuste próprio mostra "igual ao hook
  do vídeo"; com ajuste, "Igual ao hook" volta. Editar qualquer campo liga a prévia da capa.
- Ocultar palavra (`H`): some da legenda sem cortar o vídeo; na transcrição, `muted` com tachado tracejado.
- Animação (blocos "Animação da frase" e "Animação do hook"): prévia em loop no topo, desenhada pelo mesmo motor do render
  (`remotion/shortform/motion.ts` + `MotionText.tsx`) no tamanho real do vídeo reduzido; clique reinicia. Abaixo, presets
  em grade 3 colunas (passar o mouse toca o preset na prévia); escolher grava a especificação inteira e qualquer ajuste
  marca "· ajustado" no chip, com "Restaurar <preset>". Depois: "Anima por" (Letra/Palavra/Linha/Bloco), "Ritmo" só na
  frase (Na fala / Escalonado) e um cartão com abas Entrada | Saída: duração, curva (6 ícones da curva desenhada; na
  saída, espelhados), intervalo entre unidades, máscara e "De onde vem / Para onde vai" (vertical, horizontal, escala,
  rotação, opacidade, desfoque, espaçamento). Na saída, atalhos "Seguir o movimento" e "Voltar por onde entrou".
  Hook sem animação nova mostra o chip "Clássica" (a entrada antiga, para cortes já aprovados não mudarem).

### Inspector · Texto
- Hook e Legenda: seletor de fonte com o nome desenhado na própria fonte (lista = `public/fonts`; soltar um .ttf basta).
  Estilos com duas fontes (empilhada, hook misto) mostram "Base" e "Ênfase".
- Efeitos como chips (`Caixa alta`, `Sombra`, `Contorno`, `Brilho`, `Fundo`): só os que o estilo suporta. Contorno e Fundo abrem um slider.
- Cor do destaque: 6 amostras + seletor livre. Ausente = cor do estilo.
- "Posição do hook" (recolhível): âncora Topo/Centro/Base, vertical em %, alinhamento, largura, tamanho, entrada/saída e animação.
  Aberta, mostra as guias da área segura (linhas tracejadas em `muted`) e o hook arrastável no player (borda âmbar).
- Pill do hook: mostrar/ocultar, texto, acima/abaixo, fonte, caixa alta, cores de fundo e texto.
- "Posição da legenda" (recolhível, como a do hook): âncora, altura em % da base, alinhamento, largura, tamanho, palavras por tela.
  Aviso em âmbar quando a legenda encosta no hook.
- Prévia instantânea no player; grava com debounce.
- Topo do inspector: "Usar este visual em todos os cortes" (estilo, fontes, cores, efeitos, posições e pill; nunca texto do hook,
  ênfases ou bordas) com confirmação inline que lista os aprovados que voltam para aprovação; "Salvar como padrão do projeto"
  grava o mesmo conjunto em `presets/<canal>.yaml` (bloco `panel:`).

### Layout do centro
- Player (vertical) e transcrição lado a lado; o player cresce com a altura da tela, a transcrição rola por dentro. A linha do tempo
  fica na base, na largura toda. Colunas laterais encolhem em telas pequenas (cabe em 1366×768).

### Linha do tempo (base do centro)
- Cabeçalho: Fonte | Resultado, resumo ("4 silêncios · −6,0 s · 24,2 s finais"), "Cortar pausas ≥" + slider.
- Fonte: trechos mantidos com waveform; silêncios removidos = hachura `silence` com a duração; cortes à mão = hachura `cut`;
  fora das bordas escurecido; bordas = alças âmbar arrastáveis com snap na palavra. Clique na lacuna restaura;
  clique no trecho toca dali; Alt+clique ou Del remove o trecho. Ctrl+rolagem dá zoom.
- Resultado: lacunas colapsadas, junções marcadas na cor do tipo. Playhead âmbar sincronizado com o player.
- Transcrição: chip `⏸ 0,8 s` (cor `silence`) no ponto do silêncio removido, clicável; palavra cortada à mão em tachado `cut`
  com fundo sutil. Passar o mouse destaca o mesmo trecho na linha do tempo e vice-versa.
- Pausas vêm da energia do áudio (limiar adaptativo ao corte, janelas de 10 ms); fica uma folga curta (50 ms antes do
  ataque, 70 ms depois do decaimento, configurável em `silences.pad_before_ms/pad_after_ms` no preset). As palavras só
  protegem o miolo.

- Lacunas: alças nas duas bordas (aparecem no hover) para estender/encolher o trecho removido, com encaixe na palavra
  ou no ponto mais baixo da energia (Shift desliga). Borda ajustada à mão = borda sólida de 2 px; o slider não a refaz.
- Trecho selecionado: ações "Ênfase (Z)" e "Remover (Del)" no cabeçalho. Ênfase = barra âmbar no topo do trecho e
  sublinhado âmbar nas palavras da transcrição.
- Emenda: Seca | J-cut | L-cut + ms (0–400). Desloca só o corte de imagem (o áudio fica onde a remoção deixou);
  duração total igual, prévia e render iguais.

### Inspector · Zoom
- Modo: Desligado | Todas as emendas | Só marcados (padrão do preset do culto). Âncora: Rosto (tracking) | Centro |
  Terço sup. | Livre (clique na prévia). Intensidade 2–40% e curva Suave/Seco. Override por trecho via zoomSegments.

### Histórico
- Topo do inspector: "↶ Desfazer · n" e "↷ Refazer" discretos (texto `muted`, hover `fg`), com o rótulo do passo no title.
- Ctrl+Z / Ctrl+Shift+Z (ou Ctrl+Y). Cobre bordas, trechos, pausas, estilo, texto, posição, pill e "aplicar a todos"
  (que volta inteiro, em todos os cortes). Guardado em `<job>/.history/<corte>/`, até 50 passos; desfazer nunca
  devolve uma aprovação.

## Pastas do job

- Raiz: só estado (source.json, transcript.json, map.md, edit-plan.json, dress.json, production-state.json…).
- `entrega/`: o que se publica (`03 - Título.mp4`, capa `.png`, `textos-para-postagem.txt`). Uma nova entrega move a anterior para `_trabalho/entregas-antigas/`.
- `_trabalho/`: proxies, preview (mídia; os `.json` de edição ficam na limpeza), masters, renders técnicos, render-public, sfx, logs, backups, histórico, áudio extraído.
- Limpeza: `python -m clipforge.clean --job-dir <job> [--keep-history]` ou o botão "Limpar arquivos de trabalho (X GB)" no painel (só sem render rodando; mantém histórico). Proxies e masters são refeitos quando precisar.
- Jobs antigos: `python -m clipforge.jobpaths migrate --job-dir <job>` (só move).

## Qualidade do render

O render nunca lê o proxy: o master sai da fonte original (CRF 12, intermediário) e o QC reprova se a mídia exposta ao Remotion não for esse master na resolução nativa. Encode final: CRF 17, x264 medium, frames do Chromium em JPEG 95, AAC 192k, BT.709.
