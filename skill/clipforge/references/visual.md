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

## Legenda e visual do canal
Vêm do preset do canal (`presets/<nome>.yaml`, ex.: `ivp-culto`), aplicado automaticamente na fase `dress`.
O usuário muda no painel e salva como padrão. Fundo com gradiente só embaixo (atrás da legenda), nunca em cima.

## Capa
Um frame do próprio corte (rosto legível), escolhido pelo redator e ajustável no painel. Sai como PNG 1080×1920
com o mesmo nome do MP4.

## Copy (textos-para-postagem.txt)
Dois parágrafos de 25 a 30 palavras. O segundo termina com
`Assista ao episodio completo no Youtube (link na bio)` (conta nas palavras). O validador confere.
