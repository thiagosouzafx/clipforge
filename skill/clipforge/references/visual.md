# Opções visuais (para explicar no briefing)

## Modelo de hook (`modelo_hook`) — o título animado nos primeiros segundos
| Modelo | Visual |
| --- | --- |
| `minimal` (padrão) | Só tipografia centralizada, sem fundo. Sóbrio, serve para tudo. |
| `podcast` | Gradiente preto, barra coral, rótulo discreto, uma linha em laranja. |
| `impacto` | Faixa vinho com destaque amarelo, linhas deslizando da esquerda. |
| `editorial` | Faixa verde petróleo com linha horizontal, revelação linha a linha. |

O hook tem 1 a 3 linhas e no máximo 9 palavras, sai aos ~8 s. `rotulo` é o texto pequeno acima (ex.: "PR. JOÃO").
`podcast` e `impacto` usam a fonte comercial Widescreen Ex Black (precisa estar instalada; o `CF doctor` avisa).

## Edição (`edicao`)
- `natural` (padrão): corte limpo, só hook, legenda e zoom. Os 3 destaques ganham estilo de edição.
- `dinamico`: todos os cortes ganham estilo de edição (textos na tela no momento da fala).
- `misto`: o redator decide por corte, só onde a fala pede.

## Estilos de edição (escolhidos pelo redator criativo)
| Estilo | Quando |
| --- | --- |
| `virada` | A expectativa se inverte ("eu ia desistir" → "até que ela voltou"). |
| `evidencia` | Um dado, detalhe ou demonstração dá peso à tese. |
| `dialogo` | Pergunta e resposta, dois pontos de vista. |
| `relato` | Memória, testemunho, vulnerabilidade. |
| `cadencia` | Enumeração, contraste, progressão. |

## Opcionais por execução
- **Imagens na tela dividida** (como na edvid): pergunta 9 do briefing, `"imagens": "auto"` liga nesta execução.
  Ligada, o redator criativo propõe de 0 a 3 momentos por corte, só onde a fala cita algo concreto e visual (lugar,
  pessoa, objeto, evento, dado, passagem); na maioria dos cortes, nenhum. Depois do dress o `next` acha a frase na
  fala, busca nas fontes prontas, baixa e põe sozinho (passo `imagens`); o que não achar vira aviso no `next`.
  Desligada (padrão), só se o usuário pedir: `clip-editor --imagem` (ver `tecnico.md`) nos momentos que ele indicar.
  Em qualquer caso ele troca, muda a posição ou tira na aba Imagens do painel.
- **Transições com efeito e som**: `"transicoes": "auto"` no briefing põe flash com som (entrada/saída das imagens e
  trocas de câmera) em todo corte que ainda não tem transição escolhida. Desligada, só se ele pedir:
  `clip-editor --transicoes` em cada corte. Ajuste no painel → Movimento → Transições com som.
- **Duas câmeras no plano aberto**: ligado por padrão; desliga no painel.

## Legenda e visual do canal
Vêm do preset do canal (`presets/<nome>.yaml`, ex.: `ivp-culto`), aplicado automaticamente na fase `dress`.
O usuário muda no painel e salva como padrão. Fundo com gradiente só embaixo (atrás da legenda), nunca em cima.

## Capa
Desenhada: o frame escolhido (rosto legível), sem legenda, com o hook diagramado na metade de baixo. Rosto e texto
ficam dentro da área 3:4 central (1080×1440, a grade do perfil do Instagram e de outras redes). O redator sugere o
frame; o usuário ajusta no painel (Capa → Usar este frame / Ver capa). Sai como PNG 1080×1920 com o mesmo nome do MP4.

## Copy (textos-para-postagem.txt)
Dois parágrafos de 25 a 30 palavras (o validador aceita de 23 a 32). O segundo termina com
`Assista ao episodio completo no Youtube (link na bio)` (conta nas palavras). O validador confere.

## Tema central do vídeo (topo do textos-para-postagem.txt)
Na mesma chamada do criativo (1º lote, uma vez por job), o redator lê a lista de todos os cortes e devolve 3
sugestões de tema central com até 4 palavras cada, na língua do vídeo (podcast, culto, entrevista ou outra conversa):
o resumo da conversa inteira ou do seu assunto mais importante, para o título do vídeo principal ou a apresentação
da série de cortes. Ficam em `<job>/tema-central.json` e abrem o `textos-para-postagem.txt` (e o `-todos`):

```
Tema central do vídeo (sugestões para o título do vídeo principal):
1. Cura nos relacionamentos
2. Laços que curam
3. Ninguém se cura sozinho
```

Fora da regra (mais de 4 palavras, menos de 3 sugestões) vira aviso (`avisos_tema` no `curate creative`), nunca
erro: o lote segue. O `next` mostra as sugestões (`tema_central`) na aprovação e na entrega.
